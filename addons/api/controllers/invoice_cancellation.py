
import json
import logging

from odoo import http
from odoo.http import request
from odoo.addons.api.services.partner_code import find_partner_by_code, partner_totvs_code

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
        _logger.debug('Custom API Sale Invoice Cancellation: no API key provided')
        return None

    try:
        uid = request.env['res.users.apikeys']._check_credentials(
            scope='json',
            key=api_key,
        )
        if uid:
            _logger.debug(
                'Custom API Sale Invoice Cancellation: user %s authenticated successfully',
                uid,
            )
        return uid
    except Exception as e:
        _logger.error(
            'Custom API Sale Invoice Cancellation: auth error - %s',
            str(e),
            exc_info=True,
        )
        return None


def _get_env(user_id):
    # Odoo 19: no usar request.env(cr=..., uid=...).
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
            'Custom API Sale Invoice Cancellation: error creating custom.log - %s',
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


def _resolve_customer(env, customer_code):
    if not customer_code:
        return None

    partner_model = env['res.partner']
    if 'customer_rank' in partner_model._fields:
        customer = find_partner_by_code(partner_model, customer_code, [('customer_rank', '>', 0)])
        if customer:
            return customer

    customer = find_partner_by_code(partner_model, customer_code)
    if not customer:
        raise ValueError(f"Cliente no encontrado con código: {customer_code}")

    return customer


def _get_cfdi_uuid_from_body(body):
    return _get_first_value(body, [
        'cfdi_uuid',
        'uuid_factura',
        'uuid',
        'l10n_mx_edi_cfdi_uuid',
    ])


def _get_record_cfdi_uuid(record):
    for field_name in [
        'l10n_mx_edi_cfdi_uuid',
        'cfdi_uuid',
        'x_cfdi_uuid',
        'x_studio_cfdi_uuid',
        'custom_cfdi_uuid',
        'custom_uuid_factura',
        'custom_invoice_uuid',
    ]:
        if field_name in record._fields:
            value = record[field_name]
            if value:
                return value
    # Respaldo: el endpoint de alta (/invoice) guarda el UUID únicamente en
    # name (ver invoice.py _build_vals), sin poblar ningún campo CFDI
    # dedicado. _search_customer_invoice_by_uuid ya contempla este respaldo
    # para *localizar* la factura (ver el bucle sobre 'name'/'ref' más
    # arriba); sin este mismo respaldo aquí, la respuesta de cancelación
    # devuelve cfdi_uuid=null para esas facturas aunque sí tengan UUID.
    for field_name in ['name', 'ref']:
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


def _get_invoice_number(body):
    return _get_first_value(body, [
        'invoice_number',
        'folio_documento',
        'folio_factura',
        'external_reference',
        'ref',
    ])


def _normalize_uuid(value):
    if value in (None, ''):
        return None
    return str(value).strip()


def _get_customer_move_types(body):
    """
    Por defecto cancela facturas de cliente.
    Si se envía document_type=out_refund o tipo_cfdi=E, también permite nota de crédito.
    """
    document_type = body.get('document_type')
    if document_type in ('out_invoice', 'out_refund'):
        return [document_type]

    tipo_cfdi = str(body.get('tipo_cfdi') or '').upper()
    if tipo_cfdi == 'E':
        return ['out_refund']

    # Respaldo práctico: permite encontrar factura o nota de crédito por UUID.
    # Si quieres hacerlo más estricto, cambia a ['out_invoice'].
    return ['out_invoice', 'out_refund']


def _build_invoice_domain(body, company=None, customer=None):
    domain = [('move_type', 'in', _get_customer_move_types(body))]
    if company:
        domain.append(('company_id', '=', company.id))
    if customer:
        domain.append(('partner_id', '=', customer.id))
    return domain


def _search_customer_invoice_by_uuid(env, cfdi_uuid, body, company=None, customer=None):
    """
    Busca factura/nota de crédito de cliente por UUID CFDI.

    Este lookup NO requiere idodoo, cliente, compañía ni folio.
    Si vienen company_code o customer_code, se usan sólo para acotar la búsqueda.
    """
    cfdi_uuid = _normalize_uuid(cfdi_uuid)
    if not cfdi_uuid:
        return env['account.move']

    move_model = env['account.move']
    base_domain = _build_invoice_domain(body, company=company, customer=customer)

    uuid_fields = [
        'l10n_mx_edi_cfdi_uuid',
        'cfdi_uuid',
        'x_cfdi_uuid',
        'x_studio_cfdi_uuid',
        'custom_cfdi_uuid',
        'custom_uuid_factura',
        'custom_invoice_uuid',
    ]

    for field_name in uuid_fields:
        if not _field_exists(env, 'account.move', field_name):
            continue

        # Primero exacto.
        record = move_model.search(
            base_domain + [(field_name, '=', cfdi_uuid)],
            limit=1,
        )
        if record:
            return record

        # Respaldo tolerante a mayúsculas/minúsculas.
        record = move_model.search(
            base_domain + [(field_name, '=ilike', cfdi_uuid)],
            limit=1,
        )
        if record:
            return record

    # Respaldo por si el endpoint de alta dejó el UUID en name/ref.
    for field_name in ['name', 'ref']:
        record = move_model.search(
            base_domain + [(field_name, '=', cfdi_uuid)],
            limit=1,
        )
        if record:
            return record

        record = move_model.search(
            base_domain + [(field_name, '=ilike', cfdi_uuid)],
            limit=1,
        )
        if record:
            return record

    return move_model


def _find_customer_invoice(env, body):
    company = _resolve_company(env, body.get('company_code'))
    customer = _resolve_customer(
        env,
        _get_first_value(body, [
            'customer_code',
            'client_code',
            'partner_code',
        ]),
    )

    move_model = env['account.move']
    base_domain = _build_invoice_domain(body, company=company, customer=customer)

    # IMPORTANTE:
    # El UUID tiene prioridad. Con que TOTVS mande uuid/cfdi_uuid/uuid_factura,
    # debe ser suficiente para localizar y cancelar la factura de cliente.
    cfdi_uuid = _get_cfdi_uuid_from_body(body)
    if cfdi_uuid:
        record = _search_customer_invoice_by_uuid(
            env,
            cfdi_uuid,
            body,
            company=company,
            customer=customer,
        )
        if record:
            return record

        raise ValueError(
            "No se encontró factura de cliente con el UUID CFDI recibido: "
            f"{cfdi_uuid}"
        )

    # Fallback opcional por ID interno de Odoo.
    id_odoo = _get_id_odoo_from_body(body)
    if id_odoo:
        record = move_model.search(
            base_domain + [('id', '=', id_odoo)],
            limit=1,
        )
        if record:
            return record
        raise ValueError(
            f"No se encontró factura de cliente con id_odoo/idodoo='{id_odoo}'"
        )

    # Fallback opcional por número de factura.
    invoice_number = _get_invoice_number(body)
    if invoice_number:
        for field_name in ['name', 'ref']:
            records = move_model.search(
                base_domain + [(field_name, '=', invoice_number)],
                limit=2,
            )
            if len(records) > 1:
                raise ValueError(
                    f"Se encontró más de una factura con el folio '{invoice_number}'. "
                    "Envía 'uuid' / 'cfdi_uuid' para identificar cuál cancelar."
                )
            if records:
                return records

    raise ValueError(
        "No se encontró la factura de cliente. Envía al menos 'uuid', "
        "'cfdi_uuid' o 'uuid_factura'. También se aceptan como respaldo "
        "idodoo/id_odoo o invoice_number/folio_documento."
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


def _get_bool_default_true(body, key):
    value = body.get(key)
    if value is None:
        return True
    return bool(value)


def _unreconcile_if_requested(record, body):
    # Para que mandar sólo UUID sea suficiente, por default intenta quitar conciliación.
    if not _get_bool_default_true(body, 'unreconcile_if_needed'):
        return False

    try:
        receivable_lines = record.line_ids.filtered(
            lambda line: line.account_id.account_type == 'asset_receivable'
        )
        lines_to_unreconcile = receivable_lines.filtered(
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


def _cancel_customer_invoice(record, body):
    if record.move_type not in ('out_invoice', 'out_refund'):
        raise ValueError(
            f"El registro encontrado no es factura/nota de crédito de cliente. move_type='{record.move_type}'"
        )

    if record.state == 'cancel':
        return 'already_cancelled', False

    unreconciled = _unreconcile_if_requested(record, body)

    try:
        record.button_cancel()
    except Exception as first_error:
        allow_reset = _get_bool_default_true(body, 'allow_reset_to_draft')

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
                "No se pudo cancelar la factura de cliente. "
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

def _serialize_customer_invoice_cancellation(record, action, metadata_written=None, unreconciled=False):
    return {
        # idodoo = ID interno de la factura/nota dentro de Odoo: account.move.id
        'idodoo': record.id,
        'id': record.id,
        'invoice_number': record.name,
        'document_type': record.move_type,
        'customer_code': partner_totvs_code(record.partner_id),
        'customer_name': record.partner_id.name or '',
        'external_reference': record.ref or None,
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
# Controller - Cancelación factura cliente
# ---------------------------------------------------------------------------

class InvoiceCancellationSaleController(http.Controller):

    @http.route(
        '/api/v1/custom/invoice-cancellation-sale',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def cancel_invoice_sale(self, **_kwargs):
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
            record = _find_customer_invoice(env, body)

            # Savepoint: escribir metadata y cancelar son dos pasos mutables
            # separados. Si _cancel_customer_invoice falla (ej. Odoo bloquea
            # la cancelación por conciliación), sin esto la metadata ya
            # escrita quedaría comiteada aunque la factura siga sin cancelar
            # — el controlador responde 422/500 normalmente y Odoo comitea.
            with env.cr.savepoint():
                metadata_written = _write_cancellation_metadata(record, body)
                action, unreconciled = _cancel_customer_invoice(record, body)

            response_data = _ok_payload(
                _serialize_customer_invoice_cancellation(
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
                'Custom API Sale Invoice Cancellation: error en invoice-cancellation-sale - %s',
                str(e),
                exc_info=True,
            )
            response_data = _err_payload(f'Error interno: {str(e)}')
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=500)
