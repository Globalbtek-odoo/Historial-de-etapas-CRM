import json
import logging

from odoo import http
from odoo.http import request

_logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers base (mismo patrón que customer_blocking.py / lead_massive.py)
# ---------------------------------------------------------------------------

def _get_api_key():
    auth = request.httprequest.headers.get('Authorization', '')
    if auth.startswith('Bearer '):
        return auth[7:]
    return request.httprequest.headers.get('X-API-Key', '')


def _authenticate():
    api_key = _get_api_key()
    if not api_key:
        _logger.debug('Custom API credit-status-massive: no API key provided')
        return None
    try:
        uid = request.env['res.users.apikeys']._check_credentials(scope='json', key=api_key)
        return uid
    except Exception as e:
        _logger.warning('Custom API credit-status-massive: authentication failed - %s', str(e))
        return None


def _json(data, status=200):
    return request.make_response(
        json.dumps(data, ensure_ascii=False, default=str),
        headers=[('Content-Type', 'application/json; charset=utf-8')],
        status=status,
    )


def _ok_payload(data):
    return {'success': True, 'data': data, 'error': None}


def _err_payload(message):
    return {'success': False, 'data': None, 'error': message}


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
        _logger.warning('Custom API credit-status-massive: error creating custom.log - %s', str(e))


def _has_value(data, key):
    return key in data and data.get(key) not in (None, '')


# ---------------------------------------------------------------------------
# Helpers específicos del endpoint
# ---------------------------------------------------------------------------

# Misma etapa "En revisión de crédito" que usa el flujo síncrono de
# Conexión 15 (custom_crm_totvs/models/hide_buttons_crm.py).
CREDIT_REVIEW_STAGE_NAME = 'En revisión de crédito'

# Misma etapa destino que ya usa _move_to_validated_customer_stage() en el
# flujo síncrono (custom_crm_totvs/models/hide_buttons_crm.py).
VALIDATED_STAGE_NAME = 'Oportunidad validada'


# estatus (enum requerido por item) -> custom_credit_status (res.partner).
# Mismos labels que la selección custom_credit_status.
ESTATUS_TO_CREDIT_STATUS = {
    'Aprobado': 'approved',
    'Suspendido': 'suspended',
    'Bloqueado': 'blocked',
    'Rechazado': 'rejected',
}


def _resolve_partner_by_rfc(env, rfc):
    rfc = (rfc or '').strip()
    if not rfc:
        return env['res.partner']
    return env['res.partner'].sudo().search([('vat', '=', rfc)], limit=1)


def _validate_item(item):
    """Campos requeridos por item: rfc, monto, estatus. El resto (ej.
    id_totvs, disponible, condicionpago) es opcional."""
    missing = []
    if not _has_value(item, 'rfc') and not _has_value(item, 'RFC'):
        missing.append('rfc')
    if not _has_value(item, 'monto'):
        missing.append('monto')

    estatus = item.get('estatus')
    if not _has_value(item, 'estatus'):
        missing.append('estatus')
    elif estatus not in ESTATUS_TO_CREDIT_STATUS:
        return "el campo 'estatus' debe ser uno de: %s (recibido: '%s')" % (
            ', '.join(ESTATUS_TO_CREDIT_STATUS), estatus,
        )

    if missing:
        return "faltan campos obligatorios: %s" % ', '.join(missing)

    return None


def _credit_approved(item):
    """Aprobado cuando estatus == 'Aprobado'."""
    return item.get('estatus') == 'Aprobado'


# ---------------------------------------------------------------------------
# Controller — Consulta masiva de línea de crédito (inbound)
# ---------------------------------------------------------------------------

class CreditStatusMassiveController(http.Controller):

    @http.route(
        ['/api/v1/custom/credit-status-massive', '/api/v1/custom/leads-massive'],
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def credit_status_massive(self, **_kwargs):

        # ── 1. Autenticación ────────────────────────────────────────────────
        user_id = _authenticate()
        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(payload={}, response_data=response_data, user_id=False)
            return _json(response_data, status=401)

        # ── 2. Parse JSON ───────────────────────────────────────────────────
        try:
            body = json.loads(request.httprequest.data or '{}')
        except json.JSONDecodeError:
            response_data = _err_payload('El cuerpo de la solicitud no es JSON válido')
            _create_api_log(
                payload={'raw_body': (request.httprequest.data or b'').decode('utf-8', errors='ignore')},
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        # ── 3. El body debe ser un array de items ───────────────────────────
        items = body if isinstance(body, list) else body.get('items') or body.get('creditos')

        if not isinstance(items, list) or not items:
            response_data = _err_payload(
                "El body debe ser un array de items, o un objeto con 'items'/'creditos' como lista no vacía"
            )
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=400)

        try:
            env = request.env(user=user_id)
            validated_stage = env['crm.stage'].sudo().search(
                [('name', '=', VALIDATED_STAGE_NAME)], limit=1
            )

            results = []

            for idx, item in enumerate(items):
                rfc = item.get('rfc') or item.get('RFC')

                validation_error = _validate_item(item)
                if validation_error:
                    results.append({
                        'rfc': rfc,
                        'successful': False,
                        'action': None,
                        'error': f"Item índice {idx}: {validation_error}",
                    })
                    continue

                partner = _resolve_partner_by_rfc(env, rfc)
                if not partner:
                    results.append({
                        'rfc': rfc,
                        'successful': False,
                        'action': None,
                        'error': f"Item índice {idx}: no se encontró ningún cliente con rfc='{rfc}'",
                    })
                    continue

                # estatus es la fuente de verdad del estatus de crédito del
                # contacto (Aprobado/Suspendido/Bloqueado/Rechazado); se
                # aplica al partner sin importar si hay o no una oportunidad
                # esperando en "En revisión de crédito" — igual que hace el
                # flujo síncrono (hide_buttons_crm.py:_call_conn_15_credit_check).
                # Solo 'Aprobado' además mueve oportunidades de etapa.
                # monto es obligatorio por item (_validate_item lo exige) y es
                # la fuente de verdad de la Línea de crédito (custom_credit_line_amount).
                partner_vals = {
                    'custom_credit_status': ESTATUS_TO_CREDIT_STATUS[item['estatus']],
                    'custom_credit_line_amount': item['monto'],
                }
                if item.get('id_totvs'):
                    partner_vals['custom_customer_code'] = item['id_totvs']

                partner.with_context(conn_15_applying=True).write(partner_vals)

                if not _credit_approved(item):
                    results.append({
                        'rfc': rfc,
                        'successful': True,
                        'action': 'skipped_not_approved',
                        'opportunities_updated': [],
                    })
                    continue

                opportunities = env['crm.lead'].sudo().search([
                    ('type', '=', 'opportunity'),
                    ('partner_id', '=', partner.id),
                    ('stage_id.name', '=', CREDIT_REVIEW_STAGE_NAME),
                ])

                if not opportunities:
                    results.append({
                        'rfc': rfc,
                        'successful': True,
                        'action': 'skipped_no_opportunity_in_review',
                        'opportunities_updated': [],
                    })
                    continue

                if not validated_stage:
                    results.append({
                        'rfc': rfc,
                        'successful': False,
                        'action': None,
                        'error': f"No existe la etapa '{VALIDATED_STAGE_NAME}' en crm.stage",
                    })
                    continue

                # Mismos campos que ya actualiza el flujo síncrono de
                # Conexión 15: custom_customer_account_status debe quedar
                # 'active' ANTES de mover stage_id, porque la validación de
                # etapas por estado de cuenta (sellers_crm.py) solo permite
                # 'Oportunidad validada' cuando el estado es 'active'.
                partner.with_context(conn_15_applying=True).write({
                    'custom_customer_account_status': 'active',
                })

                for opportunity in opportunities:
                    opportunity.with_context(conn_15_applying=True).write({
                        'stage_id': validated_stage.id,
                    })
                    opportunity.message_post(body=(
                        'Conexión 15 (consulta masiva): línea de crédito '
                        'disponible confirmada por RFC. Oportunidad movida '
                        'automáticamente a "%s".'
                    ) % VALIDATED_STAGE_NAME)

                results.append({
                    'rfc': rfc,
                    'successful': True,
                    'action': 'moved_to_validated',
                    'opportunities_updated': opportunities.ids,
                })

            response_data = _ok_payload(results)
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data)

        except Exception as e:
            _logger.exception('Custom API credit-status-massive: error - %s', str(e))
            response_data = _err_payload(f'Error interno: {str(e)}')
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=500)
