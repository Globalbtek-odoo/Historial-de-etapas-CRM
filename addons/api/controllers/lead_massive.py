import json
import logging

from odoo import http
from odoo.http import request
from odoo.addons.api.services.partner_code import find_partner_by_code

_logger = logging.getLogger(__name__)


def _fmt_dt(dt):
    if not dt:
        return None
    return dt.strftime('%Y-%m-%dT%H:%M:%S-06:00')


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


class LeadBatchController(http.Controller):

    # ── POST /api/v1/custom/leads ───────────────────────────────────────────
    # 2026-09-08: TOTVS llama a /leads-massive con el payload de crédito
    # (rfc/monto/estatus), no con este formato (lead_name/...). Esa ruta
    # ahora la sirve CreditStatusMassiveController.credit_status_massive
    # (credit_status_massive.py). Este upsert de crm.lead sigue vivo bajo
    # -legacy por si algo más lo usa, pero ya no responde en /leads-massive.

    @http.route(
        '/api/v1/custom/leads-massive-legacy',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def upsert_leads(self, **_kwargs):
        user_id = _authenticate()

        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(payload={}, response_data=response_data)
            return _json(response_data, status=401)

        # La validación manual del API Key devuelve el usuario, pero una ruta
        # con auth='none' no lo asigna automáticamente al entorno principal.
        # Es necesario actualizar request.env para que los flush/recompute que
        # Odoo ejecuta al final de la petición tengan un env.user válido.
        request.update_env(user=user_id)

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

        # Permite array directo o envuelto en "leads"
        leads_payload = body if isinstance(body, list) else body.get('leads')

        if not isinstance(leads_payload, list) or not leads_payload:
            response_data = _err_payload(
                "El body debe ser un array de leads, o un objeto con 'leads' como lista no vacía"
            )
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=400)

        try:
            env = request.env
            no_track_ctx = {
                'mail_create_nosubscribe': True,
                'tracking_disable': True,
                'mail_notrack': True,
            }

            results = []
            processed = 0
            created_count = 0
            updated_count = 0

            for idx, item in enumerate(leads_payload):

                if not isinstance(item, dict):
                    results.append({
                        'lead_index': idx,
                        'successful': False,
                        'error': 'El item debe ser un objeto JSON',
                    })
                    continue

                if not item.get('lead_name'):
                    results.append({
                        'lead_index': idx,
                        'successful': False,
                        'error': "El campo 'lead_name' es obligatorio",
                    })
                    continue

                try:
                    partner = None
                    if item.get('customer_code'):
                        partner = find_partner_by_code(env['res.partner'].sudo(), item['customer_code'])
                    if not partner:
                        tax_id_candidates = []
                        for key in ('sale_tax_id', 'purchase_tax_id'):
                            value = item.get(key)
                            if isinstance(value, list):
                                tax_id_candidates.extend(v for v in value if v)
                            elif value:
                                tax_id_candidates.append(value)
                        for candidate in tax_id_candidates:
                            partner = env['res.partner'].sudo().search([
                                '|',
                                ('custom_sale_tax_id', 'like', candidate),
                                ('custom_purchase_tax_id', 'like', candidate),
                            ], limit=1)
                            if partner:
                                break

                    domain = [('name', '=', item['lead_name'])]
                    if partner:
                        domain.append(('partner_id', '=', partner.id))
                    lead = env['crm.lead'].sudo().search(domain, limit=1)

                    vals = {}
                    if 'lead_name' in item:
                        vals['name'] = item['lead_name']
                    if 'lead_type' in item:
                        vals['type'] = item['lead_type']
                    if 'partner_name' in item:
                        vals['partner_name'] = item['partner_name']
                    if 'email' in item:
                        vals['email_from'] = item['email']
                    if 'phone' in item:
                        vals['phone'] = item['phone']
                    if 'expected_revenue' in item:
                        vals['expected_revenue'] = item['expected_revenue']
                    if 'active' in item:
                        vals['active'] = item['active']
                    if partner:
                        vals['partner_id'] = partner.id
                    if 'salesperson_login' in item:
                        sp = env['res.users'].sudo().search(
                            [('login', '=', item['salesperson_login'])], limit=1
                        )
                        if sp:
                            vals['user_id'] = sp.id
                    if 'stage_name' in item:
                        stage = env['crm.stage'].sudo().search(
                            [('name', '=', item['stage_name'])], limit=1
                        )
                        if stage:
                            vals['stage_id'] = stage.id

                    created = False
                    if lead:
                        if vals:
                            lead.with_context(**no_track_ctx).write(vals)
                        updated_count += 1
                    else:
                        lead = env['crm.lead'].sudo().with_context(**no_track_ctx).create(vals)
                        created = True
                        created_count += 1

                    blacklist_status = None
                    credit_status = None
                    credit_line_amount = None
                    p = partner or lead.partner_id
                    if p:
                        blacklist_status = p.custom_blacklist_status or None
                        credit_status = p.custom_credit_status or None
                        credit_line_amount = p.custom_credit_line_amount or None

                    processed += 1

                    results.append({
                        'lead_index': idx,
                        'successful': True,
                        'created': created,
                        'id': lead.id,
                        'lead_name': lead.name,
                        'customer_code': item.get('customer_code'),
                        'blacklist_status': blacklist_status,
                        'credit_status': credit_status,
                        'credit_line_amount': credit_line_amount,
                        'write_date': _fmt_dt(lead.write_date),
                    })

                except Exception as e:
                    _logger.warning(
                        'Custom API leads batch: error en item índice %s - %s', idx, str(e)
                    )
                    results.append({
                        'lead_index': idx,
                        'successful': False,
                        'lead_name': item.get('lead_name'),
                        'customer_code': item.get('customer_code'),
                        'error': str(e),
                    })

            response_data = _ok_payload({
                'leads_processed': processed,
                'leads_created': created_count,
                'leads_updated': updated_count,
                'results': results,
            })

            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data)

        except Exception as e:
            _logger.error('POST /leads error: %s', str(e), exc_info=True)
            response_data = _err_payload(f'Error interno: {str(e)}')
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=500)