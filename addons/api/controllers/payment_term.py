import json
import logging
import urllib.parse

from odoo import http
from odoo.http import request

_logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Datos de ejemplo (INT-007 – openapi.yaml)
# ---------------------------------------------------------------------------

_EXAMPLE_TERM = {
    'idodoo': 5,
    'payment_term_name': '30 días',
    'active': True,
    'company_code': 'DCE100226632',
    'note': 'Pago a 30 días naturales',
    'display_on_invoice': True,
    'lines': [
        {
            'value_type': 'percent',
            'value_amount': 100,
            'delay_type': 'days_after',
            'days': 30,
            'days_next_month': 0,
        }
    ],
    'create_date': '2026-05-12T08:00:00-06:00',
    'write_date': '2026-05-12T08:00:00-06:00',
}

_EXAMPLE_TERM_UPDATED = {
    **_EXAMPLE_TERM,
    'note': 'Pago a 30 días naturales — actualizado',
    'lines': [
        {
            'value_type': 'percent',
            'value_amount': 50,
            'delay_type': 'days_after',
            'days': 15,
            'days_next_month': 0,
        },
        {
            'value_type': 'balance',
            'value_amount': 0,
            'delay_type': 'days_after',
            'days': 30,
            'days_next_month': 0,
        },
    ],
    'write_date': '2026-05-12T14:20:00-06:00',
}

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _get_api_key():
    auth = request.httprequest.headers.get('Authorization', '')
    if auth.startswith('Bearer '):
        return auth[7:]
    return request.httprequest.headers.get('X-API-Key', '')


def _authenticate():
    """
    Valida la API Key contra las llaves generadas por Odoo (res.users.apikeys).
    Retorna el user_id si es válida, None en caso contrario.
    """
    api_key = _get_api_key()
    if not api_key:
        _logger.debug('Verus API: no API key provided')
        return None
    
    try:
        # scope='json' is common for JSON/2 API access; adjust as needed
        uid = request.env['res.users.apikeys']._check_credentials(
            scope='json',  # specify the scope, or None if unrestricted
            key=api_key
        )
        if uid:
            _logger.debug(f'Verus API: user {uid} authenticated successfully')
        return uid
    except request.env['res.users.apikeys'].AccessDenied as e:
        _logger.warning(f'Verus API: authentication failed - {str(e)}')
        return None
    except Exception as e:
        _logger.error(f'Verus API: unexpected error during authentication - {str(e)}', 
                     exc_info=True)
        return None


def _json(data, status=200):
    return request.make_response(
        json.dumps(data, ensure_ascii=False),
        headers=[('Content-Type', 'application/json; charset=utf-8')],
        status=status,
    )


def _ok_payload(data):
    return {
        'success': True,
        'data': data,
        'error': None,
    }


def _err_payload(msg):
    return {
        'success': False,
        'data': None,
        'error': msg,
    }


def _ok(data):
    return _json(_ok_payload(data))


def _err(msg, status=400):
    return _json(_err_payload(msg), status=status)


def _get_request_headers():
    """
    Convierte headers a dict.
    El modelo custom.log se encarga de ocultar api-key / Authorization.
    """
    try:
        return dict(request.httprequest.headers)
    except Exception:
        return {}


def _create_api_log(payload=None, response_data=None, user_id=False):
    """
    Inserta log en custom.log usando el método create_log del modelo.
    """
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
        # No se rompe la API si falla el log
        _logger.warning('Verus API: error creating custom.log - %s', str(e))


# ---------------------------------------------------------------------------
# Controlador
# ---------------------------------------------------------------------------


_IDODOO_BODY_KEYS = ('idodoo', 'IDODOO', 'id_odoo', 'IdOdoo')


def _find_idodoo_key(body):
    for key in _IDODOO_BODY_KEYS:
        if key in body:
            return key
    return None


class PaymentTermController(http.Controller):

    # ── POST /api/v1/custom/payment-term ────────────────────────────────────

    @http.route(
        '/api/v1/custom/payment-term',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def upsert_payment_term(self, **_kwargs):
        user_id = _authenticate()

        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada DEBUG')
            _create_api_log(
                payload={},
                response_data=response_data,
                user_id=False,
            )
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

        if not body.get('payment_term_name'):
            response_data = _err_payload("El campo 'payment_term_name' es obligatorio")
            _create_api_log(
                payload=body,
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        if not body.get('company_code'):
            response_data = _err_payload("El campo 'company_code' es obligatorio")
            _create_api_log(
                payload=body,
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        idodoo_key = _find_idodoo_key(body)
        if idodoo_key is not None:
            response_data = _err_payload(
                "El campo '%s' no debe enviarse al crear una condición de pago (POST); Odoo "
                "asigna el idodoo internamente. Use PUT con 'idodoo' para actualizar una "
                "condición de pago existente." % idodoo_key
            )
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=422)

        # Respuesta estática (ejemplo de la documentación)
        response_data = _ok_payload(_EXAMPLE_TERM)
        _create_api_log(
            payload=body,
            response_data=response_data,
            user_id=user_id,
        )
        return _json(response_data)

    # ── GET /api/v1/custom/payment-term/{payment_term_name} ─────────────────

    @http.route(
        '/api/v1/custom/payment-term/<string:payment_term_name>',
        type='http',
        auth='none',
        methods=['GET'],
        csrf=False,
        cors='*',
    )
    def get_payment_term(self, payment_term_name, **_kwargs):
        user_id = _authenticate()

        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada DEBUG')
            _create_api_log(
                payload={
                    'payment_term_name': payment_term_name,
                },
                response_data=response_data,
                user_id=False,
            )
            return _json(response_data, status=401)

        name = urllib.parse.unquote(payment_term_name)

        if not name:
            response_data = _err_payload("El parámetro 'payment_term_name' es obligatorio")
            _create_api_log(
                payload={
                    'payment_term_name': payment_term_name,
                },
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        # Respuesta estática (ejemplo de la documentación)
        data = {**_EXAMPLE_TERM, 'payment_term_name': name}
        response_data = _ok_payload(data)
        _create_api_log(
            payload={
                'payment_term_name': name,
            },
            response_data=response_data,
            user_id=user_id,
        )
        return _json(response_data)

    # ── PUT /api/v1/custom/payment-term/{payment_term_name} ─────────────────

    @http.route(
        '/api/v1/custom/payment-term/<string:payment_term_name>',
        type='http',
        auth='none',
        methods=['PUT'],
        csrf=False,
        cors='*',
    )
    def update_payment_term(self, payment_term_name, **_kwargs):
        user_id = _authenticate()

        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada DEBUG')
            _create_api_log(
                payload={
                    'payment_term_name': payment_term_name,
                },
                response_data=response_data,
                user_id=False,
            )
            return _json(response_data, status=401)

        try:
            body = json.loads(request.httprequest.data or '{}')
        except json.JSONDecodeError:
            response_data = _err_payload('El cuerpo de la solicitud no es JSON válido')
            _create_api_log(
                payload={
                    'payment_term_name': payment_term_name,
                    'raw_body': request.httprequest.data.decode('utf-8', errors='ignore')
                    if request.httprequest.data else '',
                },
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        if not body.get('company_code'):
            response_data = _err_payload("El campo 'company_code' es obligatorio")
            _create_api_log(
                payload={
                    'payment_term_name': payment_term_name,
                    'body': body,
                },
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        name = urllib.parse.unquote(payment_term_name)

        # Respuesta estática (ejemplo de la documentación)
        data = {**_EXAMPLE_TERM_UPDATED, 'payment_term_name': name}
        response_data = _ok_payload(data)
        _create_api_log(
            payload={
                'payment_term_name': name,
                'body': body,
            },
            response_data=response_data,
            user_id=user_id,
        )
        return _json(response_data)
