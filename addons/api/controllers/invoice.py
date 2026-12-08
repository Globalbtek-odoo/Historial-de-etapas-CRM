import json
import logging

from odoo import http, models
from odoo.http import request

from odoo.addons.api.services.product_code import find_product_by_code
from odoo.addons.api.services.partner_code import find_partner_by_code, partner_totvs_code

_logger = logging.getLogger(__name__)


class AccountMoveExternalUuid(models.Model):
    """Permite usar el UUID externo como número sólo desde este endpoint."""

    _inherit = 'account.move'

    def _must_check_constrains_date_sequence(self):
        # account.move.name normalmente debe coincidir con el año/mes de la
        # fecha contable. El UUID de TOTVS no es una secuencia por fecha, por
        # lo que se omite esa comparación únicamente con este contexto
        # controlado por el endpoint. El resto de Odoo conserva la validación.
        if self.env.context.get('custom_external_uuid_as_move_name'):
            return False
        return super()._must_check_constrains_date_sequence()


# ---------------------------------------------------------------------------
# Helpers de autenticación
# ---------------------------------------------------------------------------

def _get_api_key():
    auth = request.httprequest.headers.get('Authorization', '')
    if auth.startswith('Bearer '):
        return auth[7:]
    return request.httprequest.headers.get('X-API-Key', '')


def _authenticate():
    api_key = _get_api_key()
    if not api_key:
        _logger.debug('Custom API: no API key provided')
        return None
    try:
        uid = request.env['res.users.apikeys']._check_credentials(
            scope='json',
            key=api_key,
        )
        if uid:
            _logger.debug('Custom API: user %s authenticated successfully', uid)
        return uid
    except Exception as e:
        _logger.error('Custom API: auth error - %s', str(e), exc_info=True)
        return None


def _get_env(user_id):
    """
    En Odoo 19 no se debe llamar request.env(cr=..., uid=...).
    El Environment ya no acepta el keyword uid; se debe actualizar
    el usuario de la request con request.update_env(user=...).
    """
    request.update_env(user=int(user_id))
    return request.env


# ---------------------------------------------------------------------------
# Helpers de respuesta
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
# Helpers de log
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
        _logger.warning('Custom API: error creating custom.log - %s', str(e))


# ---------------------------------------------------------------------------
# Helpers de resolución de registros
# ---------------------------------------------------------------------------

def _resolve_partner(env, customer_code):
    partner = find_partner_by_code(env['res.partner'], customer_code)
    if not partner:
        raise ValueError(f"Cliente no encontrado con código: {customer_code}")
    return partner


def _resolve_company(env, company_code):
    Company = env['res.company']
    # TOTVS envía el RFC de la compañía (ej. DCE100226632) como company_code;
    # se busca primero por vat y, si no hay match, por nombre (compatibilidad).
    company = Company.search([('vat', '=', company_code)], limit=1)
    if not company:
        company = Company.search([('name', '=', company_code)], limit=1)
    if not company:
        raise ValueError(f"Compañía no encontrada: {company_code}")
    return company


def _resolve_product(env, product_code):
    if not product_code:
        return None
    return find_product_by_code(env['product.product'], product_code)


def _resolve_currency(env, code):
    currency = env['res.currency'].search([('name', '=', code)], limit=1)
    return currency.id if currency else env.ref('base.MXN').id


def _resolve_payment_method(env, code):
    if not code:
        return False
    method = env['l10n_mx_edi.payment.method'].search(
        [('code', '=', code)], limit=1
    )
    return method.id if method else False


def _field_exists(env, model_name, field_name):
    return field_name in env[model_name]._fields


_PAYMENT_POLICY_VALUES = ('PUE', 'PPD')


def _get_cfdi_uuid_from_body(body):
    for key in (
        'cfdi_uuid',
        'uuid_factura',
        'uuid',
        'l10n_mx_edi_cfdi_uuid',
    ):
        value = body.get(key)
        if value not in (None, ''):
            if not isinstance(value, str):
                raise ValueError(f"El campo '{key}' debe ser texto")
            value = value.strip()
            if value:
                return value
    raise ValueError("El campo 'cfdi_uuid' es obligatorio y no puede estar vacío")


# ---------------------------------------------------------------------------
# Helpers para ligar factura con Pedido de Venta por IDODOO
# ---------------------------------------------------------------------------

def _get_idodoo_from_body(body):
    """
    IDODOO será el ID interno de la venta (sale.order) enviada por TOTVS.
    Se aceptan alias para evitar fallas por mayúsculas/minúsculas o variantes.
    """
    for key in ('IDODOO', 'IDOODOO', 'id_odoo', 'id_odoo_venta', 'sale_order_id', 'order_id'):
        value = body.get(key)
        if value not in (None, ''):
            return value
    return None


def _resolve_sale_order_from_idodoo(env, body):
    """
    Busca la venta por IDODOO. Si no existe, regresa (False, mensaje) para
    permitir crear la factura sin ligarla, como se solicitó.
    """
    raw_idodoo = _get_idodoo_from_body(body)
    if raw_idodoo in (None, ''):
        return False, 'No se recibió IDODOO; la factura se creó sin ligar a venta.'

    try:
        sale_order_id = int(raw_idodoo)
    except Exception:
        return False, f"IDODOO='{raw_idodoo}' no es numérico; la factura se creó sin ligar a venta."

    sale_order = env['sale.order'].browse(sale_order_id)
    if not sale_order.exists():
        return False, f"No se encontró venta con IDODOO='{sale_order_id}'; la factura se creó sin ligar a venta."

    return sale_order, None


def _resolve_partner_from_body_or_sale(env, body, sale_order=False):
    if body.get('customer_code'):
        return _resolve_partner(env, body['customer_code'])
    if sale_order:
        return sale_order.partner_invoice_id or sale_order.partner_id
    raise ValueError("El campo 'customer_code' es obligatorio cuando IDODOO no existe o no localiza una venta")


def _resolve_company_from_body_or_sale(env, body, sale_order=False):
    if body.get('company_code'):
        return _resolve_company(env, body['company_code'])
    if sale_order:
        return sale_order.company_id
    raise ValueError("El campo 'company_code' es obligatorio cuando IDODOO no existe o no localiza una venta")


def _find_sale_line_for_invoice_line(sale_order, product=False, line_index=0):
    if not sale_order:
        return False
    sale_lines = sale_order.order_line.filtered(lambda line: not line.display_type)
    if not sale_lines:
        return False
    if product:
        exact = sale_lines.filtered(lambda line: line.product_id.id == product.id)
        if exact:
            return exact[0]
        template = sale_lines.filtered(
            lambda line: line.product_id.product_tmpl_id.id == product.product_tmpl_id.id
        )
        if template:
            return template[0]
    if line_index < len(sale_lines):
        return sale_lines[line_index]
    return False


def _link_existing_invoice_lines_to_sale(invoice, sale_order):
    if not invoice or not sale_order:
        return
    if 'sale_line_ids' not in invoice.env['account.move.line']._fields:
        return
    sale_lines = sale_order.order_line.filtered(lambda line: not line.display_type)
    if not sale_lines:
        return
    invoice_lines = invoice.invoice_line_ids.filtered(lambda line: not line.display_type)
    for index, inv_line in enumerate(invoice_lines):
        product = inv_line.product_id if inv_line.product_id else False
        sale_line = _find_sale_line_for_invoice_line(sale_order, product, index)
        if sale_line and not inv_line.sale_line_ids:
            inv_line.write({'sale_line_ids': [(6, 0, [sale_line.id])]})
    if hasattr(invoice, 'invoice_origin') and sale_order.name and not invoice.invoice_origin:
        invoice.write({'invoice_origin': sale_order.name})


# ---------------------------------------------------------------------------
# Helpers de construcción de valores
# ---------------------------------------------------------------------------

def _get_product_income_account(product, company):
    if not product:
        return False

    product_company = product.with_company(company)

    return (
        product_company.property_account_income_id
        or product_company.categ_id.property_account_income_categ_id
    )


def _build_invoice_lines(env, lines, company_id, sale_order=False):
    result = []
    sale_line_field_exists = 'sale_line_ids' in env['account.move.line']._fields
    company = env['res.company'].browse(company_id)

    for index, line in enumerate(lines):
        product_code = line.get('product_code')
        if not product_code:
            raise ValueError(
                f"Línea {index + 1}: el campo 'product_code' es obligatorio"
            )

        product = _resolve_product(env, product_code)
        if not product:
            raise ValueError(
                f"Línea {index + 1}: no se encontró el producto "
                f"con product_code '{product_code}'"
            )

        account = _get_product_income_account(product, company)
        if not account:
            raise ValueError(
                f"Línea {index + 1}: el producto '{product_code}' no tiene "
                f"una cuenta de ingreso configurada"
            )

        line_vals = {
            'quantity': line.get('quantity', 1),
            'price_unit': line.get('unit_price', 0.0),
            'product_id': product.id,
            'name': product.display_name,
            'account_id': account.id,
        }

        if line.get('analytic_distribution'):
            line_vals['analytic_distribution'] = line['analytic_distribution']

        # Si existe la venta, liga esta línea de factura a una línea de venta.
        # Esto es lo que hace que la factura quede relacionada al pedido.
        if sale_order and sale_line_field_exists:
            sale_line = _find_sale_line_for_invoice_line(sale_order, product, index)
            if sale_line:
                line_vals['sale_line_ids'] = [(6, 0, [sale_line.id])]

        result.append((0, 0, line_vals))

    return result


def _build_vals(env, body, partner, company, sale_order=False):
    cfdi_uuid = _get_cfdi_uuid_from_body(body)

    vals = {
        # El UUID enviado por TOTVS es el número único de la factura en Odoo.
        'name': cfdi_uuid,
        'move_type': body.get('document_type', 'out_invoice'),
        'partner_id': partner.id,
        'company_id': company.id,
        'invoice_date': body.get('invoice_date') or False,
        'invoice_date_due': body.get('due_date') or False,
        'ref': body.get('external_reference') or False,
        'invoice_origin': body.get('origin_reference') or (sale_order.name if sale_order else False),
        'currency_id': _resolve_currency(env, body.get('currency_code') or (sale_order.currency_id.name if sale_order else 'MXN')),
    }

    if sale_order:
        if 'partner_shipping_id' in env['account.move']._fields and sale_order.partner_shipping_id:
            vals['partner_shipping_id'] = sale_order.partner_shipping_id.id
        if 'invoice_user_id' in env['account.move']._fields and sale_order.user_id:
            vals['invoice_user_id'] = sale_order.user_id.id
        if 'team_id' in env['account.move']._fields and sale_order.team_id:
            vals['team_id'] = sale_order.team_id.id

    payment_method_id = _resolve_payment_method(env, body.get('payment_method_code'))
    if payment_method_id:
        vals['l10n_mx_edi_payment_method_id'] = payment_method_id

    # payment_policy (PUE/PPD, "Método de pago" SAT) es un campo distinto de
    # payment_method_code (01/02/03/..., "Forma de pago" SAT) — no confundir.
    payment_policy = body.get('payment_policy')
    if payment_policy:
        if payment_policy not in _PAYMENT_POLICY_VALUES:
            raise ValueError(
                "El campo 'payment_policy' debe ser 'PUE' o 'PPD' "
                f"(recibido: '{payment_policy}')"
            )
        if _field_exists(env, 'account.move', 'l10n_mx_edi_payment_policy'):
            vals['l10n_mx_edi_payment_policy'] = payment_policy

    if body.get('cfdi_usage_code'):
        vals['l10n_mx_edi_usage'] = body['cfdi_usage_code']

    if body.get('invoice_lines'):
        vals['invoice_line_ids'] = _build_invoice_lines(
            env, body['invoice_lines'], company.id, sale_order=sale_order
        )

    return vals

def _attach_file_to_chatter(env, record, b64_content, filename, mimetype):
    if not b64_content:
        return
    try:
        attachment = env['ir.attachment'].create({
            'name': filename,
            'type': 'binary',
            'datas': b64_content,
            'res_model': 'account.move',
            'res_id': record.id,
            'mimetype': mimetype,
        })
        record.message_post(
            body=f'Archivo adjunto desde ERP externo: <b>{filename}</b>',
            attachment_ids=[attachment.id],
        )
    except Exception as e:
        _logger.warning(
            'Custom API: error adjuntando %s al chatter - %s', filename, str(e)
        )


# ---------------------------------------------------------------------------
# Serialización
# ---------------------------------------------------------------------------

def _serialize_invoice(record):
    return {
        'id': record.id,
        # account.move.name contiene el UUID recibido por el endpoint.
        'cfdi_uuid': record.name or None,
        'document_type': record.move_type,
        'customer_code': partner_totvs_code(record.partner_id),
        'customer_name': record.partner_id.name or '',
        'invoice_date': str(record.invoice_date) if record.invoice_date else None,
        'due_date': str(record.invoice_date_due) if record.invoice_date_due else None,
        'origin_reference': record.invoice_origin or None,
        'currency_code': record.currency_id.name if record.currency_id else None,
        'company_code': record.company_id.name if record.company_id else None,
        'accounting_status': record.state,
        'payment_status': record.payment_state,
        'external_reference': record.ref or None,
        'subtotal_amount': record.amount_untaxed,
        'tax_amount': record.amount_tax,
        'total_amount': record.amount_total,
        'residual_amount': record.amount_residual,
        'payment_method_code': (
            record.l10n_mx_edi_payment_method_id.code
            if getattr(record, 'l10n_mx_edi_payment_method_id', False)
            else None
        ),
        'payment_policy': getattr(record, 'l10n_mx_edi_payment_policy', None) or None,
        'cfdi_usage_code': getattr(record, 'l10n_mx_edi_usage', None) or None,
        'create_date': record.create_date.isoformat() if record.create_date else None,
        'write_date': record.write_date.isoformat() if record.write_date else None,
    }


# ---------------------------------------------------------------------------
# Controller
# ---------------------------------------------------------------------------

class InvoiceController(http.Controller):

    @http.route(
        '/api/v1/custom/invoice',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def upsert_invoice(self, **_kwargs):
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
                    'raw_body': request.httprequest.data.decode('utf-8', errors='ignore')
                    if request.httprequest.data else '',
                },
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        try:
            env = _get_env(user_id)

            # La creación/actualización y la publicación son atómicas. Si
            # action_post() falla, el savepoint evita conservar una factura
            # nueva en borrador o una actualización parcial.
            with env.cr.savepoint():
                # IDODOO es el ID interno de la venta (sale.order) a la que se
                # debe ligar la factura. Si no existe, se crea sin liga.
                sale_order, sale_link_warning = (
                    _resolve_sale_order_from_idodoo(env, body)
                )

                partner = _resolve_partner_from_body_or_sale(
                    env,
                    body,
                    sale_order=sale_order,
                )
                company = _resolve_company_from_body_or_sale(
                    env,
                    body,
                    sale_order=sale_order,
                )
                cfdi_uuid = _get_cfdi_uuid_from_body(body)
                move_type = body.get('document_type', 'out_invoice')

                # El UUID se guarda directamente en account.move.name. Una
                # repetición del mismo UUID localiza la factura existente y
                # hace que el endpoint sea idempotente.
                Move = env['account.move'].with_context(
                    custom_external_uuid_as_move_name=True,
                )
                existing = Move.search(
                    [
                        ('name', '=', cfdi_uuid),
                        ('company_id', '=', company.id),
                        ('move_type', '=', move_type),
                    ],
                    limit=1,
                )

                if existing:
                    vals = _build_vals(
                        env,
                        body,
                        partner,
                        company,
                        sale_order=sale_order,
                    )
                    vals.pop('invoice_line_ids', None)
                    vals.pop('move_type', None)
                    vals.pop('name', None)

                    # Los campos principales de una factura publicada son de
                    # solo lectura. Una repetición idéntica debe ser idempotente
                    # y no intentar reescribir partner/fecha/moneda.
                    if existing.state == 'draft':
                        existing.write(vals)
                        _link_existing_invoice_lines_to_sale(
                            existing,
                            sale_order,
                        )
                    record = existing
                    action = (
                        'updated'
                        if existing.state == 'draft'
                        else 'existing'
                    )
                else:
                    vals = _build_vals(
                        env,
                        body,
                        partner,
                        company,
                        sale_order=sale_order,
                    )
                    record = Move.create(vals)
                    action = 'created'

                # Todas las facturas creadas o actualizadas mediante este
                # endpoint deben quedar publicadas. El estado ya no depende
                # de ningún campo recibido en el JSON.
                if record.state == 'draft':
                    # La notificación se manda al final de la petición.
                    record.with_context(
                        custom_skip_document_notification=True,
                    ).action_post()

                if record.state != 'posted':
                    raise ValueError(
                        f"No se pudo publicar la factura. "
                        f"Estado actual: {record.state}"
                    )

                # El endpoint no puede responder success si Odoo sustituyó el
                # UUID que debe identificar la factura en los endpoints
                # posteriores.
                if record.name != cfdi_uuid:
                    raise ValueError(
                        "Odoo no conservó el cfdi_uuid como número de factura. "
                        f"Recibido: '{cfdi_uuid}', "
                        f"guardado: '{record.name}'"
                    )

            if body.get('pdf_contenido') and body.get('pdf_nombre'):
                _attach_file_to_chatter(
                    env, record,
                    b64_content=body['pdf_contenido'],
                    filename=body['pdf_nombre'],
                    mimetype='application/pdf',
                )

            if body.get('xml_contenido') and body.get('xml_nombre'):
                _attach_file_to_chatter(
                    env, record,
                    b64_content=body['xml_contenido'],
                    filename=body['xml_nombre'],
                    mimetype='application/xml',
                )

            sale_link_data = {
                'idodoo': _get_idodoo_from_body(body),
                'sale_order_linked': bool(sale_order),
                'sale_order_id': sale_order.id if sale_order else None,
                'sale_order_name': sale_order.name if sale_order else None,
                'sale_link_message': (
                    f"Factura ligada a la venta {sale_order.name}."
                    if sale_order else sale_link_warning
                ),
            }

            # Notificación al usuario final: factura de cliente recibida por
            # el endpoint (queda en el chatter). Nunca rompe la respuesta.
            if record.move_type == 'out_invoice' and hasattr(record, '_notify_customer_invoice_posted'):
                record._notify_customer_invoice_posted(
                    source={
                        'created': 'Endpoint de TOTVS (factura creada)',
                        'updated': 'Endpoint de TOTVS (factura actualizada)',
                    }.get(action, 'Endpoint de TOTVS (factura ya registrada)'),
                )

            response_data = _ok_payload({
                **_serialize_invoice(record),
                **sale_link_data,
                '_action': action,
            })
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data)

        except ValueError as e:
            response_data = _err_payload(str(e))
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=422)

        except Exception as e:
            _logger.error(
                'Custom API: error en upsert_invoice - %s', str(e), exc_info=True
            )
            response_data = _err_payload(f'Error interno: {str(e)}')
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=500)