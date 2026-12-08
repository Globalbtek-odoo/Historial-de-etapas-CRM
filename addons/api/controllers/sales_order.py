import json
import logging
import urllib.parse

from odoo import http
from odoo.http import request
from odoo.addons.api.services.partner_code import partner_totvs_code

from odoo.addons.api.services.product_code import totvs_product_code

_logger = logging.getLogger(__name__)


def _fmt_dt(dt):
    if not dt:
        return None
    return dt.strftime('%Y-%m-%dT%H:%M:%S-06:00')


def _get_api_key():
    auth = request.httprequest.headers.get('Authorization', '')
    if auth.startswith('Bearer '):
        return auth[7:]
    return request.httprequest.headers.get('X-API-Key', '')


def _authenticate():
    api_key = _get_api_key()
    if not api_key:
        return None
    try:
        uid = request.env['res.users.apikeys']._check_credentials(scope='json', key=api_key)
        return uid
    except Exception:
        return None


def _json(data, status=200):
    return request.make_response(
        json.dumps(data, ensure_ascii=False),
        headers=[('Content-Type', 'application/json; charset=utf-8')],
        status=status,
    )


def _ok_payload(data):
    return {'success': True, 'data': data, 'error': None}


def _err_payload(msg):
    return {'success': False, 'data': None, 'error': msg}


def _get_request_headers():
    try:
        return dict(request.httprequest.headers)
    except Exception:
        return {}


def _create_api_log(payload=None, response_data=None, user_id=False):
    try:
        request.env['custom.log'].sudo().create_log(
            custom_url=request.httprequest.url,
            custom_request={'headers': _get_request_headers(), 'payload': payload or {}},
            custom_response=response_data or {},
            custom_user_id=user_id or False,
        )
    except Exception as e:
        _logger.warning('Custom API: error creating custom.log - %s', str(e))


_IDODOO_BODY_KEYS = ('idodoo', 'IDODOO', 'id_odoo', 'IdOdoo')


def _find_idodoo_key(body):
    for key in _IDODOO_BODY_KEYS:
        if key in body:
            return key
    return None


def _serialize_order(order):
    lines = []
    for line in order.order_line:
        lines.append({
            'product_code': totvs_product_code(line.product_id) or None,
            'quantity': line.product_uom_qty,
            'unit_price': line.price_unit,
            'discount_percent': line.discount,
            'tax_names': [t.name for t in line.tax_ids],
        })
    return {
        'idodoo': order.id,
        'order_number': order.name,
        'customer_code': partner_totvs_code(order.partner_id) if order.partner_id else None,
        'customer_name': order.partner_id.name if order.partner_id else None,
        'order_date': str(order.date_order) if order.date_order else None,
        'order_status': order.state,
        'currency_code': order.currency_id.name if order.currency_id else None,
        'payment_term_name': order.payment_term_id.name if order.payment_term_id else None,
        'warehouse_code': order.warehouse_id.code if order.warehouse_id else None,
        'subtotal_amount': order.amount_untaxed,
        'tax_amount': order.amount_tax,
        'total_amount': order.amount_total,
        'order_lines': lines,
        'custom_project_code': order.custom_project_code or None,
        'custom_customer_po_status': order.custom_customer_po_status or None,
        'custom_po_quote_match_status': order.custom_po_quote_match_status or None,
        'custom_quote_status': order.custom_quote_status or None,
        'custom_margin_approval_status': order.custom_margin_approval_status or None,
        'custom_approved_margin_percent': order.custom_approved_margin_percent,
        'custom_erp_order_status': order.custom_erp_order_status or None,
        'custom_billing_status': order.custom_billing_status or None,
        'custom_collection_status': order.custom_collection_status or None,
        'custom_sync_status': order.custom_sync_status or None,
        'write_date': _fmt_dt(order.write_date),
        'create_date': _fmt_dt(order.create_date),
    }


CUSTOM_ORDER_FIELDS = [
    'custom_project_code', 'custom_customer_po_status', 'custom_po_quote_match_status',
    'custom_po_difference_reason', 'custom_quote_status', 'custom_margin_approval_status',
    'custom_approved_margin_percent', 'custom_government_project', 'custom_direct_assignment',
    'custom_discount_applied', 'custom_installation_required', 'custom_installation_system',
    'custom_billing_conditions', 'custom_material_reception_date', 'custom_special_billing_required',
    'custom_special_billing_reason', 'custom_erp_order_status', 'custom_billing_status',
    'custom_collection_status', 'custom_lost_reason', 'custom_lost_competitor_name',
    'custom_requote_reason', 'custom_sync_status', 'custom_sync_log',
]


class SalesOrderController(http.Controller):

    # ── PUT /api/v1/custom/sales-order/{order_number} ───────────────────────

    @http.route(
        '/api/v1/custom/sales-order/<string:order_number>',
        type='http',
        auth='none',
        methods=['PUT'],
        csrf=False,
        cors='*',
    )
    def update_sales_order(self, order_number, **_kwargs):
        user_id = _authenticate()

        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(payload={'order_number': order_number}, response_data=response_data)
            return _json(response_data, status=401)

        try:
            body = json.loads(request.httprequest.data or '{}')
        except json.JSONDecodeError:
            response_data = _err_payload('El cuerpo de la solicitud no es JSON válido')
            _create_api_log(
                payload={'order_number': order_number, 'raw_body': request.httprequest.data.decode('utf-8', errors='ignore') if request.httprequest.data else ''},
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        number = urllib.parse.unquote(order_number)

        order = request.env['sale.order'].sudo().search([('name', '=', number)], limit=1)
        if not order:
            response_data = _err_payload(f"No se encontró un pedido con número '{number}'")
            _create_api_log(payload={'order_number': number, 'body': body}, response_data=response_data, user_id=user_id)
            return _json(response_data, status=404)

        idodoo_key = _find_idodoo_key(body)
        if idodoo_key is not None and body.get(idodoo_key) not in (None, ''):
            try:
                idodoo_value = int(body.get(idodoo_key))
            except (TypeError, ValueError):
                response_data = _err_payload("El campo '%s' debe ser numérico" % idodoo_key)
                _create_api_log(payload={'order_number': number, 'body': body}, response_data=response_data, user_id=user_id)
                return _json(response_data, status=422)
            if idodoo_value != order.id:
                response_data = _err_payload(
                    "El '%s' recibido (%s) no corresponde al pedido localizado por "
                    "order_number '%s' (idodoo real: %s)"
                    % (idodoo_key, idodoo_value, number, order.id)
                )
                _create_api_log(payload={'order_number': number, 'body': body}, response_data=response_data, user_id=user_id)
                return _json(response_data, status=422)

        try:
            vals = {}
            for f in CUSTOM_ORDER_FIELDS:
                if f in body:
                    vals[f] = body[f]
            if vals:
                order.write(vals)

            data = _serialize_order(order)
            response_data = _ok_payload(data)
            _create_api_log(payload={'order_number': number, 'body': body}, response_data=response_data, user_id=user_id)
            return _json(response_data)
        except Exception as e:
            _logger.error('PUT /sales-order/%s error: %s', number, str(e), exc_info=True)
            response_data = _err_payload(f'Error interno: {str(e)}')
            _create_api_log(payload={'order_number': number, 'body': body}, response_data=response_data, user_id=user_id)
            return _json(response_data, status=500)

    # ── GET /api/v1/custom/sales-order/{order_number} ───────────────────────

    @http.route(
        '/api/v1/custom/sales-order/<string:order_number>',
        type='http',
        auth='none',
        methods=['GET'],
        csrf=False,
        cors='*',
    )
    def get_sales_order(self, order_number, **_kwargs):
        user_id = _authenticate()

        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(payload={'order_number': order_number}, response_data=response_data)
            return _json(response_data, status=401)

        try:
            number = urllib.parse.unquote(order_number)
            order = request.env['sale.order'].sudo().search([('name', '=', number)], limit=1)
            if not order:
                response_data = _err_payload(f"No se encontró un pedido con número '{number}'")
                _create_api_log(payload={'order_number': number}, response_data=response_data, user_id=user_id)
                return _json(response_data, status=404)

            data = _serialize_order(order)
            response_data = _ok_payload(data)
            _create_api_log(payload={'order_number': number}, response_data=response_data, user_id=user_id)
            return _json(response_data)
        except Exception as e:
            _logger.error('GET /sales-order/%s error: %s', order_number, str(e), exc_info=True)
            response_data = _err_payload(f'Error interno: {str(e)}')
            _create_api_log(payload={'order_number': order_number}, response_data=response_data, user_id=user_id)
            return _json(response_data, status=500)
