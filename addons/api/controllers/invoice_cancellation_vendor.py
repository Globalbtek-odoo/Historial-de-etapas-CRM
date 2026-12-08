
import json
import logging

from odoo import http
from odoo.http import request
from odoo.addons.api.services.partner_code import VENDOR, find_partner_by_code, partner_totvs_code

_logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers base de autenticación
# ---------------------------------------------------------------------------

def _get_api_key():
    auth = request.httprequest.headers.get('Authorization', '')
    if auth.startswith('Bearer '):
        return auth[7:]
    return request.httprequest.headers.get('X-API-Key', '')


def _authenticate():
    api_key = _get_api_key()
    if not api_key:
        _logger.debug('Custom API Vendor Invoice Cancellation: no API key provided')
        return None

    try:
        uid = request.env['res.users.apikeys']._check_credentials(
            scope='json',
            key=api_key,
        )
        if uid:
            _logger.debug(
                'Custom API Vendor Invoice Cancellation: user %s authenticated successfully',
                uid,
            )
        return uid
    except Exception as e:
        _logger.error(
            'Custom API Vendor Invoice Cancellation: auth error - %s',
            str(e),
            exc_info=True,
        )
        return None


def _get_env(user_id):
    request.update_env(user=int(user_id))
    return request.env


# ---------------------------------------------------------------------------
# Helpers base de respuesta
# ---------------------------------------------------------------------------

def _json(data, status=200):
    return request.make_response(
        json.dumps(data, ensure_ascii=False),
        headers=[('Content-Type', 'application/json; charset=utf-8')],
        status=status,
    )


def _ok_payload(data):
    return {'success': True, 'data': data, 'error': None}


def _err_payload(message):
    return {'success': False, 'data': None, 'error': message}


# ---------------------------------------------------------------------------
# Helpers base de log
# ---------------------------------------------------------------------------

def _get_request_headers():
    try:
        return dict(request.httprequest.headers)
    except Exception:
        return {}


def _create_api_log(payload=None, response_data=None, user_id=False):
    try:
        request.env['custom.log'].sudo().create_log(
            custom_url=request.httprequest.url,
            custom_request={
                'headers': _get_request_headers(),
                'payload': payload or {},
            },
            custom_response=response_data or {},
            custom_user_id=user_id or False,
        )
    except Exception as e:
        _logger.warning(
            'Custom API Vendor Invoice Cancellation: error creating custom.log - %s',
            str(e),
        )


# ---------------------------------------------------------------------------
# Helpers base de resolución
# ---------------------------------------------------------------------------

def _get_first_value(body, keys):
    for key in keys:
        value = body.get(key)
        if value not in (None, ''):
            return value
    return None


def _field_exists(env, model_name, field_name):
    return field_name in env[model_name]._fields


def _resolve_company(env, company_code):
    if not company_code:
        return None

    Company = env['res.company']
    # TOTVS envía el RFC de la compañía (ej. DCE100226632) como company_code;
    # se busca primero por vat y, si no hay match, por nombre (compatibilidad).
    company = Company.search([('vat', '=', company_code)], limit=1)
    if not company:
        company = Company.search([('name', '=', company_code)], limit=1)
    if not company:
        raise ValueError(f"Compañía no encontrada: {company_code}")
    return company


def _resolve_vendor(env, supplier_code):
    if not supplier_code:
        return None

    partner_model = env['res.partner']
    if 'supplier_rank' in partner_model._fields:
        vendor = find_partner_by_code(partner_model, supplier_code, [('supplier_rank', '>', 0)], kind=VENDOR)
        if vendor:
            return vendor

    vendor = find_partner_by_code(partner_model, supplier_code, kind=VENDOR)
    if not vendor:
        raise ValueError(f"Proveedor no encontrado con código: {supplier_code}")

    return vendor


def _get_cfdi_uuid_from_body(body):
    return _get_first_value(body, [
        'cfdi_uuid',
        'uuid_factura',
        'uuid',
        'l10n_mx_edi_cfdi_uuid',
    ])


def _get_cfdi_uuid_field(env):
    candidates = [
        'l10n_mx_edi_cfdi_uuid',
        'cfdi_uuid',
        'x_cfdi_uuid',
        'x_studio_cfdi_uuid',
    ]
    for field_name in candidates:
        if _field_exists(env, 'account.move', field_name):
            return field_name
    return False


def _get_record_cfdi_uuid(record):
    for field_name in [
        'l10n_mx_edi_cfdi_uuid',
        'cfdi_uuid',
        'x_cfdi_uuid',
        'x_studio_cfdi_uuid',
    ]:
        if field_name in record._fields:
            value = record[field_name]
            if value:
                return value
    return None


def _get_id_odoo_from_body(body):
    value = _get_first_value(body, [
        'idodoo',
        'id_odoo',
        'id_odoo_factura',
        'id',
    ])
    if value in (None, ''):
        return None

    try:
        return int(value)
    except Exception:
        raise ValueError("El campo 'id_odoo' / 'idodoo' debe ser numérico")


def _get_supplier_invoice_number(body):
    return _get_first_value(body, [
        'supplier_invoice_number',
        'folio_documento',
        'folio_factura',
        'invoice_number',
        'external_reference',
        'ref',
    ])


def _build_invoice_domain(company=None, vendor=None):
    domain = [('move_type', '=', 'in_invoice')]
    if company:
        domain.append(('company_id', '=', company.id))
    if vendor:
        domain.append(('partner_id', '=', vendor.id))
    return domain


def _find_vendor_invoice(env, body):
    company = _resolve_company(env, body.get('company_code'))
    vendor = _resolve_vendor(
        env,
        _get_first_value(body, [
            'supplier_code',
            'vendor_code',
            'provider_code',
            'partner_code',
        ]),
    )

    move_model = env['account.move']
    base_domain = _build_invoice_domain(company=company, vendor=vendor)

    id_odoo = _get_id_odoo_from_body(body)
    if id_odoo:
        record = move_model.search(
            base_domain + [('id', '=', id_odoo)],
            limit=1,
        )
        if record:
            return record
        raise ValueError(
            f"No se encontró factura de proveedor con id_odoo/idodoo='{id_odoo}'"
        )

    cfdi_uuid = _get_cfdi_uuid_from_body(body)
    if cfdi_uuid:
        cfdi_field = _get_cfdi_uuid_field(env)
        if not cfdi_field:
            raise ValueError(
                "Se recibió UUID CFDI, pero no existe campo de UUID CFDI en account.move"
            )

        record = move_model.search(
            base_domain + [(cfdi_field, '=', cfdi_uuid)],
            limit=1,
        )
        if record:
            return record

    supplier_invoice_number = _get_supplier_invoice_number(body)
    if supplier_invoice_number:
        # En facturas de proveedor el folio del proveedor normalmente está en ref.
        record = move_model.search(
            base_domain + [('ref', '=', supplier_invoice_number)],
            limit=1,
        )
        if record:
            return record

        # Respaldo por número interno de Odoo: BILL/2026/...
        record = move_model.search(
            base_domain + [('name', '=', supplier_invoice_number)],
            limit=1,
        )
        if record:
            return record

    raise ValueError(
        "No se encontró la factura de proveedor. Envía al menos uno de estos datos: "
        "idodoo/id_odoo, cfdi_uuid/uuid_factura/uuid o supplier_invoice_number/folio_documento."
    )


# ---------------------------------------------------------------------------
# Helpers de cancelación
# ---------------------------------------------------------------------------

def _get_allowed_cancellation_fields(record):
    """
    Campos funcionales/custom que se llenan sólo si existen en la instancia.
    No se crean campos nuevos desde el endpoint.
    """
    return {
        'custom_tipo_cfdi_cancelacion': 'tipo_cfdi',
        'custom_fecha_cancelacion': 'fecha_cancelacion',
        'custom_motivo_cancelacion': 'motivo',
        'custom_uuid_sustituto': 'uuid_sustituto',
        'custom_cancellation_status': 'cancellation_status',
        'custom_invoice_cancellation_status': 'cancellation_status',
        'custom_fecha_cancelacion_sat': 'fecha_cancelacion',
        'custom_cancelacion_motivo': 'motivo',
    }


def _write_cancellation_metadata(record, body):
    vals = {}

    for field_name, body_key in _get_allowed_cancellation_fields(record).items():
        if field_name not in record._fields:
            continue

        value = body.get(body_key)
        if body_key == 'cancellation_status' and value in (None, ''):
            value = 'cancelled'

        if value not in (None, ''):
            vals[field_name] = value

    if vals:
        record.write(vals)

    return vals


def _unreconcile_if_requested(record, body):
    if not body.get('unreconcile_if_needed'):
        return False

    try:
        payable_lines = record.line_ids.filtered(
            lambda line: line.account_id.account_type == 'liability_payable'
        )
        lines_to_unreconcile = payable_lines.filtered(
            lambda line: line.matched_debit_ids or line.matched_credit_ids
        )

        if lines_to_unreconcile:
            lines_to_unreconcile.remove_move_reconcile()
            return True

        return False
    except Exception as e:
        raise ValueError(
            f"No se pudo quitar la conciliación/pagos de la factura: {str(e)}"
        )


def _cancel_vendor_invoice(record, body):
    if record.move_type != 'in_invoice':
        raise ValueError(
            f"El registro encontrado no es factura de proveedor. move_type='{record.move_type}'"
        )

    if record.state == 'cancel':
        return 'already_cancelled', False

    unreconciled = _unreconcile_if_requested(record, body)

    try:
        record.button_cancel()
    except Exception as first_error:
        allow_reset = body.get('allow_reset_to_draft')
        if allow_reset is None:
            allow_reset = True

        if not allow_reset:
            raise ValueError(
                f"No se pudo cancelar la factura por flujo estándar: {str(first_error)}"
            )

        try:
            # En varias configuraciones Odoo primero requiere volver a borrador.
            if record.state == 'posted' and hasattr(record, 'button_draft'):
                record.button_draft()

            if record.state == 'draft':
                record.button_cancel()
        except Exception as second_error:
            raise ValueError(
                "No se pudo cancelar la factura de proveedor. "
                f"Error estándar: {str(first_error)}. "
                f"Error al regresar a borrador/cancelar: {str(second_error)}"
            )

    if record.state != 'cancel':
        raise ValueError(
            f"La operación terminó, pero la factura no quedó cancelada. Estado actual: {record.state}"
        )

    return 'cancelled', unreconciled


# ---------------------------------------------------------------------------
# Serialización
# ---------------------------------------------------------------------------

def _serialize_vendor_invoice_cancellation(record, action, metadata_written=None, unreconciled=False):
    return {
        'idodoo': record.id,
        'id': record.id,
        'invoice_number': record.name,
        'document_type': record.move_type,
        'supplier_code': partner_totvs_code(record.partner_id, VENDOR),
        'supplier_name': record.partner_id.name or '',
        'supplier_invoice_number': record.ref or None,
        'cfdi_uuid': _get_record_cfdi_uuid(record),
        'invoice_date': str(record.invoice_date) if record.invoice_date else None,
        'company_code': record.company_id.name if record.company_id else None,
        'accounting_status': record.state,
        'payment_status': record.payment_state,
        'total_amount': record.amount_total,
        'residual_amount': record.amount_residual,
        'cancellation_status': action,
        'unreconciled': bool(unreconciled),
        'metadata_written': metadata_written or {},
        'write_date': record.write_date.isoformat() if record.write_date else None,
    }


# ---------------------------------------------------------------------------
# Controller - Cancelación factura proveedor
# ---------------------------------------------------------------------------

class InvoiceCancellationVendorController(http.Controller):

    @http.route(
        '/api/v1/custom/invoice-cancellation-vendor',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def cancel_invoice_vendor(self, **_kwargs):
        user_id = _authenticate()

        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(payload={}, response_data=response_data, user_id=False)
            return _json(response_data, status=401)

        try:
            body = json.loads(request.httprequest.data or '{}')
        except json.JSONDecodeError:
            response_data = _err_payload('El cuerpo de la solicitud no es JSON válido')
            _create_api_log(
                payload={
                    'raw_body': request.httprequest.data.decode(
                        'utf-8',
                        errors='ignore',
                    ) if request.httprequest.data else '',
                },
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        try:
            if not isinstance(body, dict):
                raise ValueError('El body debe ser un objeto JSON')

            env = _get_env(user_id)
            record = _find_vendor_invoice(env, body)

            metadata_written = _write_cancellation_metadata(record, body)
            action, unreconciled = _cancel_vendor_invoice(record, body)

            response_data = _ok_payload(
                _serialize_vendor_invoice_cancellation(
                    record,
                    action=action,
                    metadata_written=metadata_written,
                    unreconciled=unreconciled,
                )
            )
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data)

        except ValueError as e:
            response_data = _err_payload(str(e))
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=422)

        except Exception as e:
            _logger.error(
                'Custom API Vendor Invoice Cancellation: error en invoice-cancellation-vendor - %s',
                str(e),
                exc_info=True,
            )
            response_data = _err_payload(f'Error interno: {str(e)}')
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=500)
