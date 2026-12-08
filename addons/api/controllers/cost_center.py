import json
import logging
import urllib.parse

from odoo import http
from odoo.http import request

_logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Datos demo temporales
# INT-014 – Centro de Costos
# ---------------------------------------------------------------------------

_EXAMPLE_COST_CENTER = {
    'idodoo': 401,
    'cost_center_name': 'Ventas Norte Retail',
    'cost_center_code': 'CC-VENTAS-NORTE',
    'analytic_plan_name': 'Centros de Costo',
    'related_partner_code': 'C-WALMART-001',
    'company_code': 'DCE100226632',
    'active': True,
    'analytic_distribution': {
        'CC-VENTAS-NORTE': 100,
    },
    'custom_budget_period': '2026-05',
    'custom_available_budget_amount': 500000.00,
    'custom_committed_budget_amount': 125000.00,
    'custom_budget_exceeded': False,
    'custom_extraordinary_approval_required': False,
    'custom_cost_distribution_required': True,
    'custom_cost_distribution_percent': 60.00,
    'custom_active_for_crm_reporting': True,
    'create_date': '2026-05-12T09:14:00-06:00',
    'write_date': '2026-05-12T16:00:00-06:00',
}

_EXAMPLE_COST_CENTER_UPDATED = {
    **_EXAMPLE_COST_CENTER,
    'custom_available_budget_amount': 450000.00,
    'custom_committed_budget_amount': 175000.00,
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


# ---------------------------------------------------------------------------
# Controller
# ---------------------------------------------------------------------------

_IDODOO_BODY_KEYS = ('idodoo', 'IDODOO', 'id_odoo', 'IdOdoo')


def _find_idodoo_key(body):
    for key in _IDODOO_BODY_KEYS:
        if key in body:
            return key
    return None


class CostCenterController(http.Controller):

    # -----------------------------------------------------------------------
    # POST /api/v1/custom/cost-center
    # -----------------------------------------------------------------------

    @http.route(
        '/api/v1/custom/cost-center',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def upsert_cost_center(self, **_kwargs):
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

        if not body.get('cost_center_code'):
            response_data = _err_payload("El campo 'cost_center_code' es obligatorio")
            _create_api_log(
                payload=body,
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        idodoo_key = _find_idodoo_key(body)
        if idodoo_key is not None:
            response_data = _err_payload(
                "El campo '%s' no debe enviarse al crear un centro de costos (POST); Odoo "
                "asigna el idodoo internamente. Use PUT con 'idodoo' para actualizar un "
                "centro de costos existente." % idodoo_key
            )
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=422)

        data = {
            **_EXAMPLE_COST_CENTER,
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
    # GET /api/v1/custom/cost-center
    # -----------------------------------------------------------------------

    @http.route(
        '/api/v1/custom/cost-center',
        type='http',
        auth='none',
        methods=['GET'],
        csrf=False,
        cors='*',
    )
    def list_cost_centers(self, **_kwargs):
        """
        Demo temporal para GET /api/v1/custom/cost-center.

        Retorna data como array, alineado al OpenAPI.

        Parámetros opcionales:
        - cost_center_code
        - cost_center_name
        - analytic_plan_name
        - related_partner_code
        - company_code
        - active
        - custom_budget_period
        - custom_budget_exceeded
        - custom_cost_distribution_required
        - custom_active_for_crm_reporting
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

        cost_center_code = params.get('cost_center_code')
        cost_center_name = params.get('cost_center_name')
        analytic_plan_name = params.get('analytic_plan_name')
        related_partner_code = params.get('related_partner_code')
        company_code = params.get('company_code')
        active = params.get('active')
        custom_budget_period = params.get('custom_budget_period')
        custom_budget_exceeded = params.get('custom_budget_exceeded')
        custom_cost_distribution_required = params.get('custom_cost_distribution_required')
        custom_active_for_crm_reporting = params.get('custom_active_for_crm_reporting')
        create_date_from = params.get('create_date_from')
        create_date_to = params.get('create_date_to')

        demo_cost_centers = [
            {
                'idodoo': 401,
                'cost_center_name': 'Ventas Norte Retail',
                'cost_center_code': 'CC-VENTAS-NORTE',
                'analytic_plan_name': 'Centros de Costo',
                'related_partner_code': 'C-WALMART-001',
                'company_code': 'DCE100226632',
                'active': True,
                'analytic_distribution': {
                    'CC-VENTAS-NORTE': 100,
                },
                'custom_budget_period': '2026-05',
                'custom_available_budget_amount': 500000.00,
                'custom_committed_budget_amount': 125000.00,
                'custom_budget_exceeded': False,
                'custom_extraordinary_approval_required': False,
                'custom_cost_distribution_required': True,
                'custom_cost_distribution_percent': 60.00,
                'custom_active_for_crm_reporting': True,
                'create_date': '2026-05-12T09:14:00-06:00',
                'write_date': '2026-05-12T16:00:00-06:00',
            },
            {
                'idodoo': 402,
                'cost_center_name': 'Ventas Gobierno',
                'cost_center_code': 'CC-VENTAS-GOB',
                'analytic_plan_name': 'Centros de Costo',
                'related_partner_code': 'C-GOB-003',
                'company_code': 'DCE100226632',
                'active': True,
                'analytic_distribution': {
                    'CC-VENTAS-GOB': 100,
                },
                'custom_budget_period': '2026-06',
                'custom_available_budget_amount': 900000.00,
                'custom_committed_budget_amount': 750000.00,
                'custom_budget_exceeded': False,
                'custom_extraordinary_approval_required': True,
                'custom_cost_distribution_required': True,
                'custom_cost_distribution_percent': 100.00,
                'custom_active_for_crm_reporting': True,
                'create_date': '2026-06-01T10:00:00-06:00',
                'write_date': '2026-06-03T12:30:00-06:00',
            },
            {
                'idodoo': 403,
                'cost_center_name': 'Administración General',
                'cost_center_code': 'CC-ADMIN-GRAL',
                'analytic_plan_name': 'Centros de Costo',
                'related_partner_code': None,
                'company_code': 'DCE100226632',
                'active': False,
                'analytic_distribution': {
                    'CC-ADMIN-GRAL': 100,
                },
                'custom_budget_period': '2026-05',
                'custom_available_budget_amount': 100000.00,
                'custom_committed_budget_amount': 120000.00,
                'custom_budget_exceeded': True,
                'custom_extraordinary_approval_required': True,
                'custom_cost_distribution_required': False,
                'custom_cost_distribution_percent': 0.00,
                'custom_active_for_crm_reporting': False,
                'create_date': '2026-05-20T09:30:00-06:00',
                'write_date': '2026-05-21T14:00:00-06:00',
            },
        ]

        def _bool_param(value):
            if value is None:
                return None

            value = str(value).strip().lower()

            if value in ('true', '1', 'yes', 'y', 'si', 'sí'):
                return True

            if value in ('false', '0', 'no', 'n'):
                return False

            return None

        def _datetime_date(value):
            """
            Convierte '2026-05-12T09:14:00-06:00' a '2026-05-12'
            para comparar contra create_date_from/create_date_to.
            """
            if not value:
                return None

            return value[:10]

        def _date_in_range(value, date_from=None, date_to=None):
            value_date = _datetime_date(value)

            if not value_date:
                return False

            if date_from and value_date < date_from:
                return False

            if date_to and value_date > date_to:
                return False

            return True

        active_bool = _bool_param(active)
        budget_exceeded_bool = _bool_param(custom_budget_exceeded)
        cost_distribution_required_bool = _bool_param(custom_cost_distribution_required)
        active_for_crm_reporting_bool = _bool_param(custom_active_for_crm_reporting)

        filtered = []

        for cost_center in demo_cost_centers:
            if cost_center_code and cost_center['cost_center_code'] != cost_center_code:
                continue

            if (
                cost_center_name
                and cost_center_name.lower() not in cost_center['cost_center_name'].lower()
            ):
                continue

            if analytic_plan_name and cost_center['analytic_plan_name'] != analytic_plan_name:
                continue

            if related_partner_code and cost_center['related_partner_code'] != related_partner_code:
                continue

            if company_code and cost_center['company_code'] != company_code:
                continue

            if active_bool is not None and cost_center['active'] != active_bool:
                continue

            if (
                custom_budget_period
                and cost_center['custom_budget_period'] != custom_budget_period
            ):
                continue

            if (
                budget_exceeded_bool is not None
                and cost_center['custom_budget_exceeded'] != budget_exceeded_bool
            ):
                continue

            if (
                cost_distribution_required_bool is not None
                and cost_center['custom_cost_distribution_required'] != cost_distribution_required_bool
            ):
                continue

            if (
                active_for_crm_reporting_bool is not None
                and cost_center['custom_active_for_crm_reporting'] != active_for_crm_reporting_bool
            ):
                continue

            if not _date_in_range(
                cost_center['create_date'],
                create_date_from,
                create_date_to,
            ):
                continue

            filtered.append(cost_center)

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
    # PUT /api/v1/custom/cost-center/{cost_center_code}
    # -----------------------------------------------------------------------

    @http.route(
        '/api/v1/custom/cost-center/<string:cost_center_code>',
        type='http',
        auth='none',
        methods=['PUT'],
        csrf=False,
        cors='*',
    )
    def update_cost_center(self, cost_center_code, **_kwargs):
        user_id = _authenticate()

        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(
                payload={
                    'cost_center_code': cost_center_code,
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
                    'cost_center_code': cost_center_code,
                    'raw_body': request.httprequest.data.decode('utf-8', errors='ignore')
                    if request.httprequest.data else '',
                },
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        code = urllib.parse.unquote(cost_center_code)

        if not code:
            response_data = _err_payload("El parámetro 'cost_center_code' es obligatorio")
            _create_api_log(
                payload={
                    'cost_center_code': cost_center_code,
                    'body': body,
                },
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        data = {
            **_EXAMPLE_COST_CENTER_UPDATED,
            **body,
            'cost_center_code': code,
        }

        response_data = _ok_payload(data)
        _create_api_log(
            payload={
                'cost_center_code': code,
                'body': body,
            },
            response_data=response_data,
            user_id=user_id,
        )
        return _json(response_data)
