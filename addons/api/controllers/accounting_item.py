import json
import logging
import urllib.parse

from odoo import http
from odoo.http import request

_logger = logging.getLogger(__name__)


_EXAMPLE_ACCOUNTING_ITEM = {
    'idodoo': 501,
    'account_code': '401.01',
    'account_name': 'Ventas Nacionales',
    'account_type': 'income',
    'company_codes': ['DCE100226632'],
    'allow_reconciliation': False,
    'default_tax_names': ['IVA 16%'],
    'account_tags': ['Ingresos'],
    'deprecated': False,
    'category_name': 'Equipos Comerciales',
    'income_account_code': '401.01',
    'expense_account_code': '501.01',
    'stock_valuation_account_code': '115.01',
    'custom_corporate_catalog_code': 'CAT-REFRIGERADORES',
    'custom_expense_type': 'viaticos',
    'custom_purchase_category_code': 'EQUIPOS-COMERCIALES',
    'custom_cost_distribution_required': True,
    'custom_bridge_account_required': False,
    'custom_bridge_account_status': 'not_required',
    'custom_active_for_purchase_flow': True,
    'create_date': '2026-05-12T09:14:00-06:00',
    'write_date': '2026-05-12T16:00:00-06:00',
}

_EXAMPLE_ACCOUNTING_ITEM_UPDATED = {
    **_EXAMPLE_ACCOUNTING_ITEM,
    'account_name': 'Ventas Nacionales Actualizado',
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


class AccountingItemController(http.Controller):

    @http.route(
        '/api/v1/custom/accounting-item',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def upsert_accounting_item(self, **_kwargs):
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

        if not body.get('account_code'):
            response_data = _err_payload("El campo 'account_code' es obligatorio")
            _create_api_log(
                payload=body,
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        idodoo_key = _find_idodoo_key(body)
        if idodoo_key is not None:
            response_data = _err_payload(
                "El campo '%s' no debe enviarse al crear una partida contable (POST); Odoo "
                "asigna el idodoo internamente. Use PUT con 'idodoo' para actualizar una "
                "partida existente." % idodoo_key
            )
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=422)

        data = {
            **_EXAMPLE_ACCOUNTING_ITEM,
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
        '/api/v1/custom/accounting-item',
        type='http',
        auth='none',
        methods=['GET'],
        csrf=False,
        cors='*',
    )
    def list_accounting_items(self, **_kwargs):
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

        account_code = params.get('account_code')
        create_date_from = params.get('create_date_from')
        create_date_to = params.get('create_date_to')

        demo_items = [
            {
                'idodoo': 501,
                'account_code': '401.01',
                'account_name': 'Ventas Nacionales',
                'account_type': 'income',
                'company_codes': ['DCE100226632'],
                'allow_reconciliation': False,
                'default_tax_names': ['IVA 16%'],
                'account_tags': ['Ingresos'],
                'deprecated': False,
                'category_name': 'Equipos Comerciales',
                'income_account_code': '401.01',
                'expense_account_code': '501.01',
                'stock_valuation_account_code': '115.01',
                'custom_corporate_catalog_code': 'CAT-REFRIGERADORES',
                'custom_expense_type': 'viaticos',
                'custom_purchase_category_code': 'EQUIPOS-COMERCIALES',
                'custom_cost_distribution_required': True,
                'custom_bridge_account_required': False,
                'custom_bridge_account_status': 'not_required',
                'custom_active_for_purchase_flow': True,
                'create_date': '2026-05-12T09:14:00-06:00',
                'write_date': '2026-05-12T16:00:00-06:00',
            },
            {
                'idodoo': 502,
                'account_code': '501.01',
                'account_name': 'Costo de Ventas Nacional',
                'account_type': 'expense',
                'company_codes': ['DCE100226632'],
                'allow_reconciliation': False,
                'default_tax_names': ['IVA 16%'],
                'account_tags': ['Costos'],
                'deprecated': False,
                'category_name': 'Equipos Comerciales',
                'income_account_code': '401.01',
                'expense_account_code': '501.01',
                'stock_valuation_account_code': '115.01',
                'custom_corporate_catalog_code': 'CAT-COSTOS',
                'custom_expense_type': 'compra_producto',
                'custom_purchase_category_code': 'EQUIPOS-COMERCIALES',
                'custom_cost_distribution_required': True,
                'custom_bridge_account_required': True,
                'custom_bridge_account_status': 'pending',
                'custom_active_for_purchase_flow': True,
                'create_date': '2026-05-20T10:00:00-06:00',
                'write_date': '2026-05-20T10:00:00-06:00',
            },
            {
                'idodoo': 503,
                'account_code': '601.01',
                'account_name': 'Gastos de Administración',
                'account_type': 'expense',
                'company_codes': ['DCE100226632', 'CRM Norte'],
                'allow_reconciliation': False,
                'default_tax_names': [],
                'account_tags': ['Gastos'],
                'deprecated': False,
                'category_name': 'Administración',
                'income_account_code': None,
                'expense_account_code': '601.01',
                'stock_valuation_account_code': None,
                'custom_corporate_catalog_code': 'CAT-ADMIN',
                'custom_expense_type': 'administrativo',
                'custom_purchase_category_code': 'ADMIN',
                'custom_cost_distribution_required': False,
                'custom_bridge_account_required': False,
                'custom_bridge_account_status': 'not_required',
                'custom_active_for_purchase_flow': False,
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

        for item in demo_items:
            if account_code and item['account_code'] != account_code:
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

    @http.route(
        '/api/v1/custom/accounting-item/<string:account_code>',
        type='http',
        auth='none',
        methods=['PUT'],
        csrf=False,
        cors='*',
    )
    def update_accounting_item(self, account_code, **_kwargs):
        user_id = _authenticate()

        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(
                payload={
                    'account_code': account_code,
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
                    'account_code': account_code,
                    'raw_body': request.httprequest.data.decode('utf-8', errors='ignore')
                    if request.httprequest.data else '',
                },
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        code = urllib.parse.unquote(account_code)

        if not code:
            response_data = _err_payload("El parámetro 'account_code' es obligatorio")
            _create_api_log(
                payload={
                    'account_code': account_code,
                    'body': body,
                },
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        data = {
            **_EXAMPLE_ACCOUNTING_ITEM_UPDATED,
            **body,
            'account_code': code,
        }

        response_data = _ok_payload(data)
        _create_api_log(
            payload={
                'account_code': code,
                'body': body,
            },
            response_data=response_data,
            user_id=user_id,
        )
        return _json(response_data)