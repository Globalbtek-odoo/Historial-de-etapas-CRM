import json
import logging

from odoo import http
from odoo.http import request

_logger = logging.getLogger(__name__)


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


class PurchaseOrderCancellationController(http.Controller):

    # ── POST /api/v1/custom/purchase-order-cancellation ────────────────────

    @http.route(
        '/api/v1/custom/purchase-order-cancellation',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def cancel_purchase_order(self, **_kwargs):
        user_id = _authenticate()

        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(payload={}, response_data=response_data)
            return _json(response_data, status=401)

        try:
            body = json.loads(request.httprequest.data or '{}')
        except json.JSONDecodeError:
            response_data = _err_payload('El cuerpo de la solicitud no es JSON válido')
            _create_api_log(
                payload={'raw_body': request.httprequest.data.decode('utf-8', errors='ignore') if request.httprequest.data else ''},
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        if not isinstance(body, dict):
            response_data = _err_payload('El body debe ser un objeto JSON')
            _create_api_log(payload={'raw': body}, response_data=response_data, user_id=user_id)
            return _json(response_data, status=400)

        if not body.get('purchase_order_number'):
            response_data = _ok_payload({'successful': False, 'error': "El campo 'purchase_order_number' es obligatorio"})
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=400)

        if not body.get('purchase_order_status'):
            response_data = _ok_payload({'successful': False, 'error': "El campo 'purchase_order_status' es obligatorio"})
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=400)

        valid_states = ('draft', 'sent', 'purchase', 'done', 'cancel')
        if body['purchase_order_status'] not in valid_states:
            response_data = _ok_payload({
                'successful': False,
                'error': f"'purchase_order_status' inválido. Valores permitidos: {', '.join(valid_states)}",
            })
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=400)

        try:
            env = request.env(user=user_id)

            order = env['purchase.order'].sudo().search(
                [('name', '=', body['purchase_order_number'])], limit=1
            )

            if not order:
                response_data = _ok_payload({
                    'successful': False,
                    'error': f"No se encontró la orden de compra '{body['purchase_order_number']}'",
                })
                _create_api_log(payload=body, response_data=response_data, user_id=user_id)
                return _json(response_data, status=404)

            target_status = body['purchase_order_status']

            try:
                if target_status == 'cancel':
                    if order.state != 'cancel':
                        order.button_cancel()
                else:
                    # Permite también reutilizar el endpoint para sincronizar
                    # otros estados funcionales enviados por TOTVS.
                    order.write({'state': target_status})

                response_data = _ok_payload({'successful': True, 'idodoo': order.id, 'id': order.id})
                _logger.info(
                    'Custom API purchase-order-cancellation: OC %s -> %s',
                    order.name, target_status,
                )

            except Exception as e:
                response_data = _ok_payload({'successful': False, 'idodoo': order.id, 'id': order.id, 'error': str(e)})
                _logger.warning(
                    'Custom API purchase-order-cancellation: error al cambiar estado de %s - %s',
                    order.name, str(e),
                )

            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data)

        except Exception as e:
            _logger.error('POST /purchase-order-cancellation error: %s', str(e), exc_info=True)
            response_data = _err_payload(f'Error interno: {str(e)}')
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=500)