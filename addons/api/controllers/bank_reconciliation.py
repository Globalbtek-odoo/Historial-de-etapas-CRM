import json
import logging
import urllib.parse

from odoo import http
from odoo.http import request

_logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Datos demo temporales
# INT-013 – Conciliación Bancaria
# ---------------------------------------------------------------------------

_EXAMPLE_BANK_RECONCILIATION = {
    'idodoo': 301,
    'custom_reconciliation_reference': 'REC-2026-000345',
    'custom_difference_amount': 0.00,
    'custom_difference_reason': None,
    'custom_manual_review_required': False,
    'custom_bank_proof_url': 'https://files.demo.com/banco/REC-2026-000345.pdf',
    'custom_reconciliation_notes': 'Conciliado automáticamente',
    'statement_reference': 'BBVA 2026-07-20',
    'journal_name': 'BBVA MXN',
    'statement_date': '2026-07-20',
    'opening_balance': 1000000.00,
    'closing_balance': 1214600.00,
    'transaction_date': '2026-07-20',
    'payment_reference': 'PAY-WAL-2026-000781',
    'customer_code': 'C-WALMART-001',
    'amount': 214600.00,
    'accounting_entry_number': 'BNK1/2026/00045',
    'is_reconciled': True,
    'account_code': '102.01',
    'matching_number': 'M2026-00045',
    'create_date': '2026-07-20T09:14:00-06:00',
    'write_date': '2026-07-20T16:00:00-06:00',
}

_EXAMPLE_BANK_RECONCILIATION_UPDATED = {
    **_EXAMPLE_BANK_RECONCILIATION,
    'custom_reconciliation_notes': 'Conciliación actualizada',
    'write_date': '2026-07-21T10:30:00-06:00',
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


class BankReconciliationController(http.Controller):

    # -----------------------------------------------------------------------
    # POST /api/v1/custom/bank-reconciliation
    # -----------------------------------------------------------------------

    @http.route(
        '/api/v1/custom/bank-reconciliation',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def upsert_bank_reconciliation(self, **_kwargs):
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

        if not body.get('custom_reconciliation_reference'):
            response_data = _err_payload("El campo 'custom_reconciliation_reference' es obligatorio")
            _create_api_log(
                payload=body,
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        idodoo_key = _find_idodoo_key(body)
        if idodoo_key is not None:
            response_data = _err_payload(
                "El campo '%s' no debe enviarse al crear una conciliación bancaria (POST); "
                "Odoo asigna el idodoo internamente. Use PUT con 'idodoo' para actualizar una "
                "conciliación existente." % idodoo_key
            )
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=422)

        data = {
            **_EXAMPLE_BANK_RECONCILIATION,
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
    # GET /api/v1/custom/bank-reconciliation
    # -----------------------------------------------------------------------

    @http.route(
        '/api/v1/custom/bank-reconciliation',
        type='http',
        auth='none',
        methods=['GET'],
        csrf=False,
        cors='*',
    )
    def list_bank_reconciliations(self, **_kwargs):
        """
        Demo temporal para GET /api/v1/custom/bank-reconciliation.

        Retorna data como array y permite filtrar por parámetros opcionales.
        Todos los parámetros pueden omitirse, enviarse vacíos o enviarse como null.

        Filtros opcionales:
        - idodoo
        - custom_reconciliation_reference
        - custom_difference_amount
        - custom_difference_reason
        - custom_manual_review_required
        - custom_bank_proof_url
        - custom_reconciliation_notes
        - statement_reference
        - journal_name
        - statement_date_from
        - statement_date_to
        - opening_balance
        - closing_balance
        - transaction_date_from
        - transaction_date_to
        - payment_reference
        - customer_code
        - amount
        - accounting_entry_number
        - is_reconciled
        - account_code
        - matching_number
        - create_date_from
        - create_date_to
        - write_date_from
        - write_date_to
        """

        user_id = _authenticate()

        params = request.httprequest.args

        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(
                payload={
                    'params': dict(params),
                },
                response_data=response_data,
                user_id=False,
            )
            return _json(response_data, status=401)

        demo_reconciliations = [
            {
                'idodoo': 301,
                'custom_reconciliation_reference': 'REC-2026-000345',
                'custom_difference_amount': 0.00,
                'custom_difference_reason': None,
                'custom_manual_review_required': False,
                'custom_bank_proof_url': 'https://files.demo.com/banco/REC-2026-000345.pdf',
                'custom_reconciliation_notes': 'Conciliado automáticamente',
                'statement_reference': 'BBVA 2026-07-20',
                'journal_name': 'BBVA MXN',
                'statement_date': '2026-07-20',
                'opening_balance': 1000000.00,
                'closing_balance': 1214600.00,
                'transaction_date': '2026-07-20',
                'payment_reference': 'PAY-WAL-2026-000781',
                'customer_code': 'C-WALMART-001',
                'amount': 214600.00,
                'accounting_entry_number': 'BNK1/2026/00045',
                'is_reconciled': True,
                'account_code': '102.01',
                'matching_number': 'M2026-00045',
                'create_date': '2026-07-20T09:14:00-06:00',
                'write_date': '2026-07-20T16:00:00-06:00',
            },
            {
                'idodoo': 302,
                'custom_reconciliation_reference': 'REC-2026-000346',
                'custom_difference_amount': 500.00,
                'custom_difference_reason': 'Pago menor por retención',
                'custom_manual_review_required': True,
                'custom_bank_proof_url': 'https://files.demo.com/banco/REC-2026-000346.pdf',
                'custom_reconciliation_notes': 'Pendiente de revisión manual',
                'statement_reference': 'Santander 2026-07-25',
                'journal_name': 'Santander MXN',
                'statement_date': '2026-07-25',
                'opening_balance': 500000.00,
                'closing_balance': 609700.00,
                'transaction_date': '2026-07-25',
                'payment_reference': 'PAY-COM-2026-000782',
                'customer_code': 'C-COMERCIAL-002',
                'amount': 109700.00,
                'accounting_entry_number': 'BNK2/2026/00046',
                'is_reconciled': False,
                'account_code': '102.02',
                'matching_number': None,
                'create_date': '2026-07-25T10:15:00-06:00',
                'write_date': '2026-07-25T10:15:00-06:00',
            },
            {
                'idodoo': 303,
                'custom_reconciliation_reference': 'REC-2026-000347',
                'custom_difference_amount': 0.00,
                'custom_difference_reason': None,
                'custom_manual_review_required': False,
                'custom_bank_proof_url': 'https://files.demo.com/banco/REC-2026-000347.pdf',
                'custom_reconciliation_notes': 'Conciliado con pago de gobierno',
                'statement_reference': 'BBVA 2026-08-05',
                'journal_name': 'BBVA MXN',
                'statement_date': '2026-08-05',
                'opening_balance': 1214600.00,
                'closing_balance': 2164600.00,
                'transaction_date': '2026-08-05',
                'payment_reference': 'PAY-GOB-2026-000783',
                'customer_code': 'C-GOB-003',
                'amount': 950000.00,
                'accounting_entry_number': 'BNK1/2026/00047',
                'is_reconciled': True,
                'account_code': '102.01',
                'matching_number': 'M2026-00047',
                'create_date': '2026-08-05T09:00:00-06:00',
                'write_date': '2026-08-05T13:30:00-06:00',
            },
        ]

        def _param(name):
            value = params.get(name)

            if value is None:
                return None

            value = str(value).strip()

            if value == '' or value.lower() in ('null', 'none'):
                return None

            return value

        def _bool_param(name):
            value = _param(name)

            if value is None:
                return None

            value = value.lower()

            if value in ('true', '1', 'yes', 'y', 'si', 'sí'):
                return True

            if value in ('false', '0', 'no', 'n'):
                return False

            return None

        def _float_param(name):
            value = _param(name)

            if value is None:
                return None

            try:
                return float(value)
            except (TypeError, ValueError):
                return None

        def _int_param(name):
            value = _param(name)

            if value is None:
                return None

            try:
                return int(value)
            except (TypeError, ValueError):
                return None

        def _date_value(value):
            if not value:
                return None

            return str(value)[:10]

        def _date_in_range(value, date_from=None, date_to=None):
            date_value = _date_value(value)

            if not date_value:
                return False

            if date_from and date_value < date_from:
                return False

            if date_to and date_value > date_to:
                return False

            return True

        def _matches_text(record, field_name, param_name=None):
            param_value = _param(param_name or field_name)

            if param_value is None:
                return True

            record_value = record.get(field_name)

            if record_value is None:
                return False

            return str(record_value) == param_value

        def _matches_number(record, field_name, param_name=None):
            param_value = _float_param(param_name or field_name)

            if param_value is None:
                return True

            record_value = record.get(field_name)

            if record_value is None:
                return False

            try:
                return float(record_value) == param_value
            except (TypeError, ValueError):
                return False

        id_param = _int_param('idodoo')
        custom_manual_review_required = _bool_param('custom_manual_review_required')
        is_reconciled = _bool_param('is_reconciled')

        statement_date_from = _param('statement_date_from')
        statement_date_to = _param('statement_date_to')
        transaction_date_from = _param('transaction_date_from')
        transaction_date_to = _param('transaction_date_to')
        create_date_from = _param('create_date_from')
        create_date_to = _param('create_date_to')
        write_date_from = _param('write_date_from')
        write_date_to = _param('write_date_to')

        filtered = []

        for reconciliation in demo_reconciliations:
            if id_param is not None and reconciliation.get('idodoo') != id_param:
                continue

            if not _matches_text(reconciliation, 'custom_reconciliation_reference'):
                continue

            if not _matches_number(reconciliation, 'custom_difference_amount'):
                continue

            if not _matches_text(reconciliation, 'custom_difference_reason'):
                continue

            if (
                custom_manual_review_required is not None
                and reconciliation.get('custom_manual_review_required') != custom_manual_review_required
            ):
                continue

            if not _matches_text(reconciliation, 'custom_bank_proof_url'):
                continue

            if not _matches_text(reconciliation, 'custom_reconciliation_notes'):
                continue

            if not _matches_text(reconciliation, 'statement_reference'):
                continue

            if not _matches_text(reconciliation, 'journal_name'):
                continue

            if not _date_in_range(
                reconciliation.get('statement_date'),
                statement_date_from,
                statement_date_to,
            ):
                continue

            if not _matches_number(reconciliation, 'opening_balance'):
                continue

            if not _matches_number(reconciliation, 'closing_balance'):
                continue

            if not _date_in_range(
                reconciliation.get('transaction_date'),
                transaction_date_from,
                transaction_date_to,
            ):
                continue

            if not _matches_text(reconciliation, 'payment_reference'):
                continue

            if not _matches_text(reconciliation, 'customer_code'):
                continue

            if not _matches_number(reconciliation, 'amount'):
                continue

            if not _matches_text(reconciliation, 'accounting_entry_number'):
                continue

            if is_reconciled is not None and reconciliation.get('is_reconciled') != is_reconciled:
                continue

            if not _matches_text(reconciliation, 'account_code'):
                continue

            if not _matches_text(reconciliation, 'matching_number'):
                continue

            if not _date_in_range(
                reconciliation.get('create_date'),
                create_date_from,
                create_date_to,
            ):
                continue

            if not _date_in_range(
                reconciliation.get('write_date'),
                write_date_from,
                write_date_to,
            ):
                continue

            filtered.append(reconciliation)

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
    # PUT /api/v1/custom/bank-reconciliation/{reconciliation_reference}
    # -----------------------------------------------------------------------

    @http.route(
        '/api/v1/custom/bank-reconciliation/<string:reconciliation_reference>',
        type='http',
        auth='none',
        methods=['PUT'],
        csrf=False,
        cors='*',
    )
    def update_bank_reconciliation(self, reconciliation_reference, **_kwargs):
        user_id = _authenticate()

        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(
                payload={
                    'reconciliation_reference': reconciliation_reference,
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
                    'reconciliation_reference': reconciliation_reference,
                    'raw_body': request.httprequest.data.decode('utf-8', errors='ignore')
                    if request.httprequest.data else '',
                },
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        reference = urllib.parse.unquote(reconciliation_reference)

        if not reference:
            response_data = _err_payload("El parámetro 'reconciliation_reference' es obligatorio")
            _create_api_log(
                payload={
                    'reconciliation_reference': reconciliation_reference,
                    'body': body,
                },
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        data = {
            **_EXAMPLE_BANK_RECONCILIATION_UPDATED,
            **body,
            'custom_reconciliation_reference': reference,
        }

        response_data = _ok_payload(data)
        _create_api_log(
            payload={
                'reconciliation_reference': reference,
                'body': body,
            },
            response_data=response_data,
            user_id=user_id,
        )
        return _json(response_data)
