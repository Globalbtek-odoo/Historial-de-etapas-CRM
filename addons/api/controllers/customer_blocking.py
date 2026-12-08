
import json
import logging

from odoo import http
from odoo.http import request
from odoo.addons.api.services.partner_code import partner_totvs_code, totvs_code_domain

_logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers base

# ---------------------------------------------------------------------------

def _get_api_key():
    auth = request.httprequest.headers.get('Authorization', '')
    if auth.startswith('Bearer '):
        return auth[7:]
    return request.httprequest.headers.get('X-API-Key', '')


def _authenticate():
    api_key = _get_api_key()
    if not api_key:
        _logger.debug('Custom API INT-007: no API key provided')
        return None

    try:
        uid = request.env['res.users.apikeys']._check_credentials(
            scope='json',
            key=api_key,
        )
        return uid
    except Exception as e:
        _logger.warning('Custom API INT-007: authentication failed - %s', str(e))
        return None


def _json(data, status=200):
    return request.make_response(
        json.dumps(data, ensure_ascii=False, default=str),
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


def _get_request_headers():
    try:
        return dict(request.httprequest.headers)
    except Exception:
        return {}


def _create_api_log(payload=None, response_data=None, user_id=False):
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
        _logger.warning('Custom API INT-007: error creating custom.log - %s', str(e))


def _has_value(data, key):
    return key in data and data.get(key) not in (None, '')


def _field_exists(model_or_record, field_name):
    try:
        return field_name in model_or_record._fields
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Helpers específicos del endpoint — localizar cliente
# ---------------------------------------------------------------------------

def _resolve_branch(env, branch_code):
    """Sucursal por A1_LOJA; sin A1_LOJA, la '01' (compatibilidad). Devuelve
    (sucursal, error)."""
    sent = branch_code not in (None, '')
    code = str(branch_code).strip() if sent else '01'
    branch = env['res.company']._custom_get_branch(code)
    if sent and not branch:
        return branch, "no existe una sucursal con código A1_LOJA '%s'" % code
    return branch, None


def _resolve_customer(env, codigo_cliente, rfc, branch=None):
    """
    Localiza al cliente de la sucursal (A1_LOJA) por:
    codigo_cliente -> res.partner.custom_customer_code (fallback res.partner.name)
    rfc            -> res.partner.vat (fallback)
    Clientes anteriores a las sucursales (sin sucursal) también cuentan.
    """
    Partner = env['res.partner']

    codigo_cliente = (codigo_cliente or '').strip()
    rfc = (rfc or '').strip()
    branch_domain = [('custom_branch_id', 'in', [branch.id, False])] if branch else []

    def _find(domain):
        records = Partner.search(domain + branch_domain)
        exact = records.filtered(lambda p: p.custom_branch_id == branch) if branch else records
        return (exact or records)[:1]

    partner = False

    if codigo_cliente:
        partner = _find(totvs_code_domain(Partner, codigo_cliente))

    if not partner and codigo_cliente:
        partner = _find([('name', '=', codigo_cliente)])

    if not partner and rfc:
        partner = _find([('vat', '=', rfc)])

    return partner


def _read_customer_payload(partner, blocked_requested):
    return {
        'codigo_cliente': partner_totvs_code(partner) or partner.name if partner else None,
        'rfc': partner.vat if partner else None,
        'blocked': bool(partner.custom_customer_blocked) if partner else blocked_requested,
        'A1_LOJA': partner.custom_branch_id.custom_branch_code or None if partner else None,
    }


# ---------------------------------------------------------------------------
# Controller INT-007 — Bloqueo de clientes
# ---------------------------------------------------------------------------

class CustomerBlockController(http.Controller):

    @http.route(
        '/api/v1/custom/customer-blocking',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def customer_blocking(self, **_kwargs):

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
        items = body if isinstance(body, list) else body.get('items') or body.get('clientes')

        if not isinstance(items, list) or not items:
            response_data = _err_payload(
                "El body debe ser un array de items, o un objeto con 'items'/'clientes' como lista no vacía"
            )
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=400)

        try:
            env = request.env(user=user_id)

            results = []

            for idx, item in enumerate(items):

                codigo_cliente = item.get('codigo_cliente')
                rfc = item.get('rfc')
                blocked = item.get('blocked')

                # ── 4. Validación mínima por item ───────────────────────────
                if not _has_value(item, 'codigo_cliente') and not _has_value(item, 'rfc'):
                    results.append({
                        'codigo_cliente': codigo_cliente,
                        'rfc': rfc,
                        'blocked': blocked,
                        'successful': False,
                        'error': f"Item índice {idx}: debe enviar 'codigo_cliente' o 'rfc'",
                    })
                    continue

                if blocked is None:
                    results.append({
                        'codigo_cliente': codigo_cliente,
                        'rfc': rfc,
                        'blocked': blocked,
                        'successful': False,
                        'error': f"Item índice {idx}: el campo 'blocked' es obligatorio",
                    })
                    continue

                # ── 5. Localizar cliente de la sucursal (A1_LOJA) ───────────
                branch, branch_error = _resolve_branch(env, item.get('A1_LOJA'))
                if branch_error:
                    results.append({
                        'codigo_cliente': codigo_cliente,
                        'rfc': rfc,
                        'A1_LOJA': item.get('A1_LOJA'),
                        'blocked': blocked,
                        'successful': False,
                        'error': f"Item índice {idx}: {branch_error}",
                    })
                    continue

                partner = _resolve_customer(env, codigo_cliente, rfc, branch)

                if not partner:
                    results.append({
                        'codigo_cliente': codigo_cliente,
                        'rfc': rfc,
                        'A1_LOJA': item.get('A1_LOJA'),
                        'blocked': blocked,
                        'successful': False,
                        'error': f"Item índice {idx}: no se encontró cliente con codigo_cliente='{codigo_cliente}', rfc='{rfc}', A1_LOJA='{item.get('A1_LOJA') or ''}'",
                    })
                    continue

                # ── 6. Escribir custom_customer_blocked ─────────────────────
                try:
                    if _field_exists(partner, 'custom_customer_blocked'):
                        block_vals = {'custom_customer_blocked': bool(blocked)}
                        if branch and not partner.custom_branch_id:
                            block_vals['custom_branch_id'] = branch.id
                        partner.write(block_vals)
                    else:
                        results.append({
                            'codigo_cliente': codigo_cliente,
                            'rfc': rfc,
                            'blocked': blocked,
                            'successful': False,
                            'error': f"Item índice {idx}: el campo 'custom_customer_blocked' no existe en res.partner",
                        })
                        continue

                    result_payload = _read_customer_payload(partner, blocked)
                    result_payload['successful'] = True
                    results.append(result_payload)

                    _logger.info(
                        'Custom API INT-007: cliente id=%s codigo_cliente=%s blocked=%s',
                        partner.id,
                        partner.name,
                        partner.custom_customer_blocked,
                    )

                except Exception as e:
                    results.append({
                        'codigo_cliente': codigo_cliente,
                        'rfc': rfc,
                        'blocked': blocked,
                        'successful': False,
                        'error': f"Item índice {idx}: no se pudo actualizar el cliente. Error: {str(e)}",
                    })

            # ── 7. Respuesta ─────────────────────────────────────────────────
            response_data = _ok_payload(results)

            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data)

        except Exception as e:
            _logger.exception('Custom API INT-007: error en customer_blocking - %s', str(e))
            response_data = _err_payload(f'Error interno: {str(e)}')
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=500)
