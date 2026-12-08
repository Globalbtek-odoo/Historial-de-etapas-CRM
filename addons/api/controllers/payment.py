import json
import logging
import urllib.parse

from odoo import http
from odoo.http import request

_logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Datos demo temporales
# INT-00x – Pagos Recibidos
# ---------------------------------------------------------------------------

_EXAMPLE_PAYMENT = {
    'idodoo': 201,
    'payment_reference': 'PAY-WAL-2026-000781',
    'customer_code': 'C-WALMART-001',
    'customer_name': 'Walmart México S.A. de C.V.',
    'partner_type': 'customer',
    'payment_type': 'inbound',
    'amount': 214600.00,
    'currency_code': 'MXN',
    'payment_date': '2026-07-20',
    'journal_name': 'BBVA MXN',
    'payment_method_name': 'Transferencia bancaria',
    'payment_status': 'posted',
    'memo': 'Pago factura F-2026-WAL-009812',
    'company_code': 'DCE100226632',
    'reconciled_invoice_numbers': ['F-2026-WAL-009812'],
    'cfdi_uuid': '9bd1e9ab-52d3-4a41-8f48-112233445566',
    'cfdi_status': 'sent',
    'custom_payment_policy_range': 'D+25_D+35',
    'custom_payment_dispersion_status': 'paid',
    'custom_bank_proof_url': 'https://files.demo.com/pagos/PAY-WAL-2026-000781.pdf',
    'custom_payment_complement_required': True,
    'custom_payment_complement_url': 'https://files.demo.com/complementos/CP-000781.xml',
    'custom_payment_rejection_reason': None,
    'custom_payment_trace_key': 'F-2026-WAL-009812',
    'create_date': '2026-07-20T09:14:00-06:00',
    'write_date': '2026-07-20T16:00:00-06:00',
}

_EXAMPLE_PAYMENT_UPDATED = {
    **_EXAMPLE_PAYMENT,
    'payment_status': 'posted',
    'custom_payment_dispersion_status': 'paid',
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


def _ok(data):
    return _json(_ok_payload(data))


def _err(message, status=400):
    return _json(_err_payload(message), status=status)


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


class PaymentController(http.Controller):

    # -----------------------------------------------------------------------
    # POST /api/v1/custom/payment
    # -----------------------------------------------------------------------

    @http.route(
        '/api/v1/custom/payment',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def upsert_payment(self, **_kwargs):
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

        if not body.get('payment_reference'):
            response_data = _err_payload("El campo 'payment_reference' es obligatorio")
            _create_api_log(
                payload=body,
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        idodoo_key = _find_idodoo_key(body)
        if idodoo_key is not None:
            response_data = _err_payload(
                "El campo '%s' no debe enviarse al crear un pago (POST); Odoo asigna el "
                "idodoo internamente. Use PUT con 'idodoo' para actualizar un pago existente."
                % idodoo_key
            )
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=422)

        data = {
            **_EXAMPLE_PAYMENT,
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
    # GET /api/v1/custom/payment
    # -----------------------------------------------------------------------

    @http.route(
        '/api/v1/custom/payment',
        type='http',
        auth='none',
        methods=['GET'],
        csrf=False,
        cors='*',
    )
    def list_payments(self, **_kwargs):
        """
        Demo temporal para GET /api/v1/custom/payment.

        Retorna data como array, alineado al OpenAPI.

        Parámetros opcionales:
        - payment_reference
        - customer_code
        - customer_name
        - partner_type
        - payment_type
        - payment_status
        - currency_code
        - journal_name
        - cfdi_uuid
        - cfdi_status
        - custom_payment_dispersion_status
        - custom_payment_complement_required
        - payment_date_from
        - payment_date_to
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

        payment_reference = params.get('payment_reference')
        customer_code = params.get('customer_code')
        customer_name = params.get('customer_name')
        partner_type = params.get('partner_type')
        payment_type = params.get('payment_type')
        payment_status = params.get('payment_status')
        currency_code = params.get('currency_code')
        journal_name = params.get('journal_name')
        cfdi_uuid = params.get('cfdi_uuid')
        cfdi_status = params.get('cfdi_status')
        custom_payment_dispersion_status = params.get('custom_payment_dispersion_status')
        custom_payment_complement_required = params.get('custom_payment_complement_required')
        payment_date_from = params.get('payment_date_from')
        payment_date_to = params.get('payment_date_to')

        demo_payments = [
            {
                'idodoo': 201,
                'payment_reference': 'PAY-WAL-2026-000781',
                'customer_code': 'C-WALMART-001',
                'customer_name': 'Walmart México S.A. de C.V.',
                'partner_type': 'customer',
                'payment_type': 'inbound',
                'amount': 214600.00,
                'currency_code': 'MXN',
                'payment_date': '2026-07-20',
                'journal_name': 'BBVA MXN',
                'payment_method_name': 'Transferencia bancaria',
                'payment_status': 'posted',
                'memo': 'Pago factura F-2026-WAL-009812',
                'company_code': 'DCE100226632',
                'reconciled_invoice_numbers': ['F-2026-WAL-009812'],
                'cfdi_uuid': '9bd1e9ab-52d3-4a41-8f48-112233445566',
                'cfdi_status': 'sent',
                'custom_payment_policy_range': 'D+25_D+35',
                'custom_payment_dispersion_status': 'paid',
                'custom_bank_proof_url': 'https://files.demo.com/pagos/PAY-WAL-2026-000781.pdf',
                'custom_payment_complement_required': True,
                'custom_payment_complement_url': 'https://files.demo.com/complementos/CP-000781.xml',
                'custom_payment_rejection_reason': None,
                'custom_payment_trace_key': 'F-2026-WAL-009812',
                'create_date': '2026-07-20T09:14:00-06:00',
                'write_date': '2026-07-20T16:00:00-06:00',
            },
            {
                'idodoo': 202,
                'payment_reference': 'PAY-COM-2026-000782',
                'customer_code': 'C-COMERCIAL-002',
                'customer_name': 'Comercial Norte S.A. de C.V.',
                'partner_type': 'customer',
                'payment_type': 'inbound',
                'amount': 110200.00,
                'currency_code': 'MXN',
                'payment_date': '2026-07-25',
                'journal_name': 'Santander MXN',
                'payment_method_name': 'Transferencia bancaria',
                'payment_status': 'draft',
                'memo': 'Pago factura F-2026-COM-009813',
                'company_code': 'DCE100226632',
                'reconciled_invoice_numbers': ['F-2026-COM-009813'],
                'cfdi_uuid': None,
                'cfdi_status': None,
                'custom_payment_policy_range': 'D+15_D+20',
                'custom_payment_dispersion_status': 'pending',
                'custom_bank_proof_url': None,
                'custom_payment_complement_required': False,
                'custom_payment_complement_url': None,
                'custom_payment_rejection_reason': None,
                'custom_payment_trace_key': 'F-2026-COM-009813',
                'create_date': '2026-07-25T10:15:00-06:00',
                'write_date': '2026-07-25T10:15:00-06:00',
            },
            {
                'idodoo': 203,
                'payment_reference': 'PAY-GOB-2026-000783',
                'customer_code': 'C-GOB-003',
                'customer_name': 'Gobierno Municipal Demo',
                'partner_type': 'customer',
                'payment_type': 'inbound',
                'amount': 950000.00,
                'currency_code': 'MXN',
                'payment_date': '2026-08-05',
                'journal_name': 'BBVA MXN',
                'payment_method_name': 'Transferencia bancaria',
                'payment_status': 'cancel',
                'memo': 'Pago rechazado factura F-2026-GOB-009900',
                'company_code': 'DCE100226632',
                'reconciled_invoice_numbers': ['F-2026-GOB-009900'],
                'cfdi_uuid': None,
                'cfdi_status': 'cancelled',
                'custom_payment_policy_range': 'D+45_D+60',
                'custom_payment_dispersion_status': 'rejected',
                'custom_bank_proof_url': None,
                'custom_payment_complement_required': False,
                'custom_payment_complement_url': None,
                'custom_payment_rejection_reason': 'Cuenta bancaria inválida',
                'custom_payment_trace_key': 'F-2026-GOB-009900',
                'create_date': '2026-08-05T09:00:00-06:00',
                'write_date': '2026-08-05T13:30:00-06:00',
            },
        ]

        def _date_in_range(value, date_from=None, date_to=None):
            if not value:
                return False

            if date_from and value < date_from:
                return False

            if date_to and value > date_to:
                return False

            return True

        def _bool_param(value):
            if value is None:
                return None

            value = str(value).strip().lower()

            if value in ('true', '1', 'yes', 'y', 'si', 'sí'):
                return True

            if value in ('false', '0', 'no', 'n'):
                return False

            return None

        complement_required_bool = _bool_param(custom_payment_complement_required)

        filtered = []

        for payment in demo_payments:
            if payment_reference and payment['payment_reference'] != payment_reference:
                continue

            if customer_code and payment['customer_code'] != customer_code:
                continue

            if customer_name and customer_name.lower() not in payment['customer_name'].lower():
                continue

            if partner_type and payment['partner_type'] != partner_type:
                continue

            if payment_type and payment['payment_type'] != payment_type:
                continue

            if payment_status and payment['payment_status'] != payment_status:
                continue

            if currency_code and payment['currency_code'] != currency_code:
                continue

            if journal_name and payment['journal_name'] != journal_name:
                continue

            if cfdi_uuid and payment['cfdi_uuid'] != cfdi_uuid:
                continue

            if cfdi_status and payment['cfdi_status'] != cfdi_status:
                continue

            if (
                custom_payment_dispersion_status
                and payment['custom_payment_dispersion_status'] != custom_payment_dispersion_status
            ):
                continue

            if (
                complement_required_bool is not None
                and payment['custom_payment_complement_required'] != complement_required_bool
            ):
                continue

            if not _date_in_range(
                payment['payment_date'],
                payment_date_from,
                payment_date_to,
            ):
                continue

            filtered.append(payment)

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
    # PUT /api/v1/custom/payment/{payment_reference}
    # -----------------------------------------------------------------------

    @http.route(
        '/api/v1/custom/payment/<string:payment_reference>',
        type='http',
        auth='none',
        methods=['PUT'],
        csrf=False,
        cors='*',
    )
    def update_payment(self, payment_reference, **_kwargs):
        if not _authenticate():
            return _err('API Key inválida o no proporcionada', 401)

        try:
            body = json.loads(request.httprequest.data or '{}')
        except json.JSONDecodeError:
            return _err('El cuerpo de la solicitud no es JSON válido', 400)

        reference = urllib.parse.unquote(payment_reference)

        if not reference:
            return _err("El parámetro 'payment_reference' es obligatorio", 400)

        data = {
            **_EXAMPLE_PAYMENT_UPDATED,
            **body,
            'payment_reference': reference,
        }

        return _ok(data)