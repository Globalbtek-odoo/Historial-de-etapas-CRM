import json
import logging
import urllib.parse

from odoo import http
from odoo.http import request

_logger = logging.getLogger(__name__)


_EXAMPLE_VALUE_CLASS = {
    'idodoo': 601,
    'analytic_plan_name': 'Clase de Valor',
    'default_applicability': 'optional',
    'analytic_account_codes': ['CV-RETAIL', 'CV-GASTOS'],
    'company_code': 'DCE100226632',
    'sequence': 10,
    'analytic_account_name': 'Proyectos Retail',
    'analytic_account_code': 'CV-RETAIL',
    'active': True,
    'analytic_distribution': {
        'CV-RETAIL': 100,
    },
    'custom_value_class_type': 'project',
    'custom_allocation_policy': 'by_project',
    'custom_requires_project_code': True,
    'custom_requires_cost_center_code': True,
    'custom_requires_company_code': True,
    'custom_active_for_purchase_flow': True,
    'custom_active_for_crm_reporting': True,
    'create_date': '2026-05-12T09:14:00-06:00',
    'write_date': '2026-05-12T16:00:00-06:00',
}

_EXAMPLE_VALUE_CLASS_UPDATED = {
    **_EXAMPLE_VALUE_CLASS,
    'analytic_account_name': 'Proyectos Retail Actualizado',
    'write_date': '2026-05-13T10:30:00-06:00',
}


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
        return uid
    except Exception as e:
        _logger.warning('Custom API: authentication failed - %s', str(e))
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


class ValueClassController(http.Controller):

    @http.route(
        '/api/v1/custom/value-class',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def upsert_value_class(self, **_kwargs):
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

        if not body.get('analytic_account_code'):
            response_data = _err_payload("El campo 'analytic_account_code' es obligatorio")
            _create_api_log(
                payload=body,
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        idodoo_key = _find_idodoo_key(body)
        if idodoo_key is not None:
            response_data = _err_payload(
                "El campo '%s' no debe enviarse al crear una clase de valor (POST); Odoo "
                "asigna el idodoo internamente. Use PUT con 'idodoo' para actualizar una "
                "clase de valor existente." % idodoo_key
            )
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=422)

        data = {
            **_EXAMPLE_VALUE_CLASS,
            **body,
        }

        response_data = _ok_payload(data)
        _create_api_log(
            payload=body,
            response_data=response_data,
            user_id=user_id,
        )
        return _json(response_data)

    @http.route(
        '/api/v1/custom/value-class',
        type='http',
        auth='none',
        methods=['GET'],
        csrf=False,
        cors='*',
    )
    def list_value_classes(self, **_kwargs):
        """
        Demo temporal para GET /api/v1/custom/value-class.

        Retorna data como array.

        Parámetros opcionales:
        - analytic_account_code
        - create_date_from
        - create_date_to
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

        analytic_account_code = params.get('analytic_account_code')
        create_date_from = params.get('create_date_from')
        create_date_to = params.get('create_date_to')

        demo_value_classes = [
            {
                'idodoo': 601,
                'analytic_plan_name': 'Clase de Valor',
                'default_applicability': 'optional',
                'analytic_account_codes': ['CV-RETAIL', 'CV-GASTOS'],
                'company_code': 'DCE100226632',
                'sequence': 10,
                'analytic_account_name': 'Proyectos Retail',
                'analytic_account_code': 'CV-RETAIL',
                'active': True,
                'analytic_distribution': {
                    'CV-RETAIL': 100,
                },
                'custom_value_class_type': 'project',
                'custom_allocation_policy': 'by_project',
                'custom_requires_project_code': True,
                'custom_requires_cost_center_code': True,
                'custom_requires_company_code': True,
                'custom_active_for_purchase_flow': True,
                'custom_active_for_crm_reporting': True,
                'create_date': '2026-05-12T09:14:00-06:00',
                'write_date': '2026-05-12T16:00:00-06:00',
            },
            {
                'idodoo': 602,
                'analytic_plan_name': 'Clase de Valor',
                'default_applicability': 'optional',
                'analytic_account_codes': ['CV-GASTOS'],
                'company_code': 'DCE100226632',
                'sequence': 20,
                'analytic_account_name': 'Gastos Operativos',
                'analytic_account_code': 'CV-GASTOS',
                'active': True,
                'analytic_distribution': {
                    'CV-GASTOS': 100,
                },
                'custom_value_class_type': 'expense',
                'custom_allocation_policy': 'by_cost_center',
                'custom_requires_project_code': False,
                'custom_requires_cost_center_code': True,
                'custom_requires_company_code': True,
                'custom_active_for_purchase_flow': True,
                'custom_active_for_crm_reporting': True,
                'create_date': '2026-05-20T10:00:00-06:00',
                'write_date': '2026-05-20T10:00:00-06:00',
            },
            {
                'idodoo': 603,
                'analytic_plan_name': 'Clase de Valor',
                'default_applicability': 'optional',
                'analytic_account_codes': ['CV-ADMIN'],
                'company_code': 'CRM Norte',
                'sequence': 30,
                'analytic_account_name': 'Administración',
                'analytic_account_code': 'CV-ADMIN',
                'active': False,
                'analytic_distribution': {
                    'CV-ADMIN': 100,
                },
                'custom_value_class_type': 'admin',
                'custom_allocation_policy': 'manual',
                'custom_requires_project_code': False,
                'custom_requires_cost_center_code': False,
                'custom_requires_company_code': True,
                'custom_active_for_purchase_flow': False,
                'custom_active_for_crm_reporting': False,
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

        for value_class in demo_value_classes:
            if (
                analytic_account_code
                and value_class['analytic_account_code'] != analytic_account_code
            ):
                continue

            if not _date_in_range(
                value_class['create_date'],
                create_date_from,
                create_date_to,
            ):
                continue

            filtered.append(value_class)

        response_data = _ok_payload(filtered)
        _create_api_log(
            payload={
                'params': dict(params),
            },
            response_data=response_data,
            user_id=user_id,
        )
        return _json(response_data)

    @http.route(
        '/api/v1/custom/value-class/<string:analytic_account_code>',
        type='http',
        auth='none',
        methods=['PUT'],
        csrf=False,
        cors='*',
    )
    def update_value_class(self, analytic_account_code, **_kwargs):
        user_id = _authenticate()

        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(
                payload={
                    'analytic_account_code': analytic_account_code,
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
                    'analytic_account_code': analytic_account_code,
                    'raw_body': request.httprequest.data.decode('utf-8', errors='ignore')
                    if request.httprequest.data else '',
                },
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        code = urllib.parse.unquote(analytic_account_code)

        if not code:
            response_data = _err_payload("El parámetro 'analytic_account_code' es obligatorio")
            _create_api_log(
                payload={
                    'analytic_account_code': analytic_account_code,
                    'body': body,
                },
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        data = {
            **_EXAMPLE_VALUE_CLASS_UPDATED,
            **body,
            'analytic_account_code': code,
        }

        response_data = _ok_payload(data)
        _create_api_log(
            payload={
                'analytic_account_code': code,
                'body': body,
            },
            response_data=response_data,
            user_id=user_id,
        )
        return _json(response_data)
