import json
import logging
import urllib.parse

from odoo import http
from odoo.http import request

_logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Datos demo temporales
# INT-006 – Lista Negra
# ---------------------------------------------------------------------------

_EXAMPLE_BLACKLIST = {
    'idodoo': 801,
    'custom_blacklist_reference': 'BL-2026-00018',
    'custom_entity_type': 'customer',
    'custom_entity_code': 'C-WALMART-001',
    'custom_restriction_status': 'blocked',
    'custom_restriction_reason': 'Incumplimiento de pago',
    'custom_restriction_date': '2026-04-30',
    'custom_restricted_by': 'credito_y_cobranza',
    'custom_override_approval_required': True,
    'custom_override_approval_status': 'pending',
    'custom_rehabilitation_status': 'not_requested',
    'custom_incident_history_summary': '3 atrasos de pago en últimos 12 meses',
    'tag_name': 'Lista Negra',
    'partner_tags': ['Lista Negra', 'Riesgo Crédito'],
    'active': False,
    'credit_limit': 0.00,
    'sales_warning_type': 'block',
    'sales_warning_message': 'Cliente bloqueado por crédito vencido',
    'purchase_warning_type': 'warning',
    'purchase_warning_message': 'Vendor con incidencias de entrega',
    'invoice_warning_type': 'block',
    'invoice_warning_message': 'No facturar sin autorización de Dirección',
    'picking_warning_type': 'warning',
    'picking_warning_message': 'Validar entrega antes de procesar',
    'create_date': '2026-05-12T09:14:00-06:00',
    'write_date': '2026-05-12T16:00:00-06:00',
}

_EXAMPLE_BLACKLIST_UPDATED = {
    **_EXAMPLE_BLACKLIST,
    'custom_override_approval_status': 'approved',
    'active': True,
    'sales_warning_type': 'warning',
    'sales_warning_message': 'Cliente rehabilitado con autorización',
    'write_date': '2026-05-13T10:30:00-06:00',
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

    except request.env['res.users.apikeys'].AccessDenied as e:
        _logger.warning('Custom API: authentication failed - %s', str(e))
        return None

    except Exception as e:
        _logger.error(
            'Custom API: unexpected error during authentication - %s',
            str(e),
            exc_info=True,
        )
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


def _err_payload(message):
    return {
        'success': False,
        'data': None,
        'error': message,
    }


def _ok(data):
    return _json(_ok_payload(data))


def _err(message, status=400):
    return _json(_err_payload(message), status=status)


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
        _logger.warning('Custom API: error creating custom.log - %s', str(e))


_IDODOO_BODY_KEYS = ('idodoo', 'IDODOO', 'id_odoo', 'IdOdoo')


def _find_idodoo_key(body):
    for key in _IDODOO_BODY_KEYS:
        if key in body:
            return key
    return None


# ---------------------------------------------------------------------------
# Controller
# ---------------------------------------------------------------------------

class BlacklistController(http.Controller):

    # -----------------------------------------------------------------------
    # POST /api/v1/custom/blacklist
    # -----------------------------------------------------------------------

    @http.route(
        '/api/v1/custom/blacklist',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def upsert_blacklist(self, **_kwargs):
        user_id = _authenticate()

        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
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

        if not body.get('custom_blacklist_reference'):
            response_data = _err_payload("El campo 'custom_blacklist_reference' es obligatorio")
            _create_api_log(
                payload=body,
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        idodoo_key = _find_idodoo_key(body)
        if idodoo_key is not None:
            response_data = _err_payload(
                "El campo '%s' no debe enviarse al crear un registro de lista negra (POST); "
                "Odoo asigna el idodoo internamente. Use PUT con 'idodoo' para actualizar un "
                "registro existente." % idodoo_key
            )
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=422)

        data = {
            **_EXAMPLE_BLACKLIST,
            **body,
        }

        response_data = _ok_payload(data)
        _create_api_log(
            payload=body,
            response_data=response_data,
            user_id=user_id,
        )
        return _json(response_data)

    # -----------------------------------------------------------------------
    # GET /api/v1/custom/blacklist
    # -----------------------------------------------------------------------

    @http.route(
        '/api/v1/custom/blacklist',
        type='http',
        auth='none',
        methods=['GET'],
        csrf=False,
        cors='*',
    )
    def list_blacklist(self, **_kwargs):
        """
        Demo temporal para GET /api/v1/custom/blacklist.

        Retorna data como array.

        Parámetros opcionales según index:
        - tag_name
        - create_date_from
        - create_date_to

        Nota:
        - No se usan campos custom_ como filtros.
        """

        user_id = _authenticate()

        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(
                payload={
                    'params': dict(request.httprequest.args),
                },
                response_data=response_data,
                user_id=False,
            )
            return _json(response_data, status=401)

        params = request.httprequest.args

        tag_name = params.get('tag_name')
        create_date_from = params.get('create_date_from')
        create_date_to = params.get('create_date_to')

        demo_blacklist = [
            {
                'idodoo': 801,
                'custom_blacklist_reference': 'BL-2026-00018',
                'custom_entity_type': 'customer',
                'custom_entity_code': 'C-WALMART-001',
                'custom_restriction_status': 'blocked',
                'custom_restriction_reason': 'Incumplimiento de pago',
                'custom_restriction_date': '2026-04-30',
                'custom_restricted_by': 'credito_y_cobranza',
                'custom_override_approval_required': True,
                'custom_override_approval_status': 'pending',
                'custom_rehabilitation_status': 'not_requested',
                'custom_incident_history_summary': '3 atrasos de pago en últimos 12 meses',
                'tag_name': 'Lista Negra',
                'partner_tags': ['Lista Negra', 'Riesgo Crédito'],
                'active': False,
                'credit_limit': 0.00,
                'sales_warning_type': 'block',
                'sales_warning_message': 'Cliente bloqueado por crédito vencido',
                'purchase_warning_type': 'warning',
                'purchase_warning_message': 'Vendor con incidencias de entrega',
                'invoice_warning_type': 'block',
                'invoice_warning_message': 'No facturar sin autorización de Dirección',
                'picking_warning_type': 'warning',
                'picking_warning_message': 'Validar entrega antes de procesar',
                'create_date': '2026-05-12T09:14:00-06:00',
                'write_date': '2026-05-12T16:00:00-06:00',
            },
            {
                'idodoo': 802,
                'custom_blacklist_reference': 'BL-2026-00019',
                'custom_entity_type': 'vendor',
                'custom_entity_code': 'VEND-COCA-001',
                'custom_restriction_status': 'conditional',
                'custom_restriction_reason': 'Incidencias de entrega',
                'custom_restriction_date': '2026-05-20',
                'custom_restricted_by': 'compras',
                'custom_override_approval_required': True,
                'custom_override_approval_status': 'approved',
                'custom_rehabilitation_status': 'in_review',
                'custom_incident_history_summary': '2 entregas tardías en últimos 6 meses',
                'tag_name': 'Riesgo Proveedor',
                'partner_tags': ['Riesgo Proveedor'],
                'active': True,
                'credit_limit': 0.00,
                'sales_warning_type': 'warning',
                'sales_warning_message': 'Validar autorización antes de cotizar',
                'purchase_warning_type': 'warning',
                'purchase_warning_message': 'Proveedor con incidencias de entrega',
                'invoice_warning_type': 'warning',
                'invoice_warning_message': 'Validar con Compras',
                'picking_warning_type': 'warning',
                'picking_warning_message': 'Validar entrega contra OC',
                'create_date': '2026-05-20T10:00:00-06:00',
                'write_date': '2026-05-20T12:30:00-06:00',
            },
            {
                'idodoo': 803,
                'custom_blacklist_reference': 'BL-2026-00020',
                'custom_entity_type': 'customer',
                'custom_entity_code': 'C-GOB-003',
                'custom_restriction_status': 'blocked',
                'custom_restriction_reason': 'Autorización pendiente de Dirección',
                'custom_restriction_date': '2026-06-01',
                'custom_restricted_by': 'direccion',
                'custom_override_approval_required': True,
                'custom_override_approval_status': 'pending',
                'custom_rehabilitation_status': 'not_requested',
                'custom_incident_history_summary': 'Cuenta bloqueada por validación interna',
                'tag_name': 'Lista Negra',
                'partner_tags': ['Lista Negra', 'Gobierno'],
                'active': False,
                'credit_limit': 0.00,
                'sales_warning_type': 'block',
                'sales_warning_message': 'No vender sin autorización de Dirección',
                'purchase_warning_type': 'warning',
                'purchase_warning_message': None,
                'invoice_warning_type': 'block',
                'invoice_warning_message': 'No facturar sin autorización de Dirección',
                'picking_warning_type': 'warning',
                'picking_warning_message': 'Validar salida antes de procesar',
                'create_date': '2026-06-01T09:30:00-06:00',
                'write_date': '2026-06-01T09:30:00-06:00',
            },
        ]

        def _date_from_datetime(value):
            if not value:
                return None
            return value[:10]

        def _date_in_range(value, date_from=None, date_to=None):
            value_date = _date_from_datetime(value)

            if not value_date:
                return False

            if date_from and value_date < date_from:
                return False

            if date_to and value_date > date_to:
                return False

            return True

        filtered = []

        for item in demo_blacklist:
            if tag_name and item['tag_name'] != tag_name:
                continue

            if not _date_in_range(
                item['create_date'],
                create_date_from,
                create_date_to,
            ):
                continue

            filtered.append(item)

        response_data = _ok_payload(filtered)
        _create_api_log(
            payload={
                'params': dict(params),
            },
            response_data=response_data,
            user_id=user_id,
        )
        return _json(response_data)

    # -----------------------------------------------------------------------
    # PUT /api/v1/custom/blacklist/{blacklist_reference}
    # -----------------------------------------------------------------------

    @http.route(
        '/api/v1/custom/blacklist/<string:blacklist_reference>',
        type='http',
        auth='none',
        methods=['PUT'],
        csrf=False,
        cors='*',
    )
    def update_blacklist(self, blacklist_reference, **_kwargs):
        user_id = _authenticate()

        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(
                payload={
                    'blacklist_reference': blacklist_reference,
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
                    'blacklist_reference': blacklist_reference,
                    'raw_body': request.httprequest.data.decode('utf-8', errors='ignore')
                    if request.httprequest.data else '',
                },
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        reference = urllib.parse.unquote(blacklist_reference)

        if not reference:
            response_data = _err_payload("El parámetro 'blacklist_reference' es obligatorio")
            _create_api_log(
                payload={
                    'blacklist_reference': blacklist_reference,
                    'body': body,
                },
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        data = {
            **_EXAMPLE_BLACKLIST_UPDATED,
            **body,
            'custom_blacklist_reference': reference,
        }

        response_data = _ok_payload(data)
        _create_api_log(
            payload={
                'blacklist_reference': reference,
                'body': body,
            },
            response_data=response_data,
            user_id=user_id,
        )
        return _json(response_data)
