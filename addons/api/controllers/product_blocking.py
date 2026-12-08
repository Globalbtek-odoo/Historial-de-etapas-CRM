import json
import logging

from odoo import http
from odoo.http import request

from odoo.addons.api.services.product_code import find_product_by_code, totvs_product_code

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


def _field_exists(model_or_record, field_name):
    try:
        return field_name in model_or_record._fields
    except Exception:
        return False


def _has_value(data, key):
    return key in data and data.get(key) not in (None, '')


class ProductBlockController(http.Controller):

    # ── POST /api/v1/custom/product-blocking ────────────────────────────────

    @http.route(
        '/api/v1/custom/product-blocking',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def product_blocking(self, **_kwargs):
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

        # Permite array directo o envuelto en "items"/"productos"
        items = body if isinstance(body, list) else body.get('items') or body.get('productos')

        if not isinstance(items, list) or not items:
            response_data = _err_payload(
                "El body debe ser un array de items, o un objeto con 'items'/'productos' como lista no vacía"
            )
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=400)

        try:
            env = request.env(user=user_id)
            Product = env['product.template'].sudo()

            results = []

            for idx, item in enumerate(items):

                if not isinstance(item, dict):
                    results.append({
                        'codigo_producto': None,
                        'blocked': None,
                        'successful': False,
                        'error': f"Item índice {idx}: debe ser un objeto JSON",
                    })
                    continue

                codigo_producto = item.get('codigo_producto')
                blocked = item.get('blocked')

                if not _has_value(item, 'codigo_producto'):
                    results.append({
                        'codigo_producto': codigo_producto,
                        'blocked': blocked,
                        'successful': False,
                        'error': f"Item índice {idx}: el campo 'codigo_producto' es obligatorio",
                    })
                    continue

                if blocked is None:
                    results.append({
                        'codigo_producto': codigo_producto,
                        'blocked': blocked,
                        'successful': False,
                        'error': f"Item índice {idx}: el campo 'blocked' es obligatorio",
                    })
                    continue

                product = find_product_by_code(Product, codigo_producto)

                if not product:
                    results.append({
                        'codigo_producto': codigo_producto,
                        'blocked': blocked,
                        'successful': False,
                        'error': f"Item índice {idx}: no se encontró producto con codigo_producto='{codigo_producto}'",
                    })
                    continue

                try:
                    if not _field_exists(product, 'custom_product_blocked'):
                        results.append({
                            'codigo_producto': codigo_producto,
                            'blocked': blocked,
                            'successful': False,
                            'error': f"Item índice {idx}: el campo 'custom_product_blocked' no existe en product.template",
                        })
                        continue

                    product.write({'custom_product_blocked': bool(blocked)})

                    results.append({
                        'codigo_producto': totvs_product_code(product),
                        'blocked': bool(product.custom_product_blocked),
                        'successful': True,
                    })

                    _logger.info(
                        'Custom API product-blocking: producto id=%s codigo=%s blocked=%s',
                        product.id, product.default_code, product.custom_product_blocked,
                    )

                except Exception as e:
                    results.append({
                        'codigo_producto': codigo_producto,
                        'blocked': blocked,
                        'successful': False,
                        'error': f"Item índice {idx}: no se pudo actualizar el producto. Error: {str(e)}",
                    })

            response_data = _ok_payload(results)
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data)

        except Exception as e:
            _logger.error('POST /product-blocking error: %s', str(e), exc_info=True)
            response_data = _err_payload(f'Error interno: {str(e)}')
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=500)