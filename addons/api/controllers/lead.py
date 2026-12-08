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


class LeadController(http.Controller):

    # ── POST /api/v1/custom/lead ────────────────────────────────────────────

    @http.route(
        '/api/v1/custom/lead',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def upsert_lead(self, **_kwargs):
        user_id = _authenticate()

        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(payload={}, response_data=response_data)
            return _json(response_data, status=401)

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

        if not body.get('lead_name'):
            response_data = _err_payload("El campo 'lead_name' es obligatorio")
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=400)

        try:
            env = request.env(user=user_id)
            no_track_ctx = {
                'mail_create_nosubscribe': True,
                'tracking_disable': True,
                'mail_notrack': True,
            }

            partner = None
            if body.get('customer_code'):
                partner = find_partner_by_code(env['res.partner'].sudo(), body['customer_code'])
            if not partner:
                tax_id_candidates = []
                for key in ('sale_tax_id', 'purchase_tax_id'):
                    value = body.get(key)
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

            domain = [('name', '=', body['lead_name'])]
            if partner:
                domain.append(('partner_id', '=', partner.id))
            lead = env['crm.lead'].sudo().search(domain, limit=1)

            vals = {}
            if 'lead_name' in body:
                vals['name'] = body['lead_name']
            if 'lead_type' in body:
                vals['type'] = body['lead_type']
            if 'partner_name' in body:
                vals['partner_name'] = body['partner_name']
            if 'email' in body:
                vals['email_from'] = body['email']
            if 'phone' in body:
                vals['phone'] = body['phone']
            if 'expected_revenue' in body:
                vals['expected_revenue'] = body['expected_revenue']
            if 'active' in body:
                vals['active'] = body['active']
            if partner:
                vals['partner_id'] = partner.id
            if 'salesperson_login' in body:
                sp = env['res.users'].sudo().search([('login', '=', body['salesperson_login'])], limit=1)
                if sp:
                    vals['user_id'] = sp.id
            if 'stage_name' in body:
                stage = env['crm.stage'].sudo().search([('name', '=', body['stage_name'])], limit=1)
                if stage:
                    vals['stage_id'] = stage.id

            if lead:
                if vals:
                    lead.with_context(**no_track_ctx).write(vals)
            else:
                lead = env['crm.lead'].sudo().with_context(**no_track_ctx).create(vals)

            blacklist_status = None
            credit_status = None
            credit_line_amount = None
            p = partner or lead.partner_id
            if p:
                blacklist_status = p.custom_blacklist_status or None
                credit_status = p.custom_credit_status or None
                credit_line_amount = p.custom_credit_line_amount or None

            data = {
                'id': lead.id,
                'lead_name': lead.name,
                'customer_code': body.get('customer_code'),
                'blacklist_status': blacklist_status,
                'credit_status': credit_status,
                'credit_line_amount': credit_line_amount,
                'write_date': _fmt_dt(lead.write_date),
            }
            response_data = _ok_payload(data)
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data)
        except Exception as e:
            _logger.error('POST /lead error: %s', str(e), exc_info=True)
            response_data = _err_payload(f'Error interno: {str(e)}')
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=500)

    # ── GET /api/v1/custom/lead/{customer_code} ─────────────────────────────

    @http.route(
        '/api/v1/custom/lead/<string:customer_code>',
        type='http',
        auth='none',
        methods=['GET'],
        csrf=False,
        cors='*',
    )
    def get_lead(self, customer_code, **_kwargs):
        user_id = _authenticate()

        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(payload={'customer_code': customer_code}, response_data=response_data)
            return _json(response_data, status=401)

        try:
            import urllib.parse
            code = urllib.parse.unquote(customer_code)

            partner = find_partner_by_code(request.env['res.partner'].sudo(), code)
            if not partner:
                partner = request.env['res.partner'].sudo().search([('vat', '=', code)], limit=1)

            if not partner:
                response_data = _err_payload(f"No se encontró un cliente con código '{code}'")
                _create_api_log(payload={'customer_code': code}, response_data=response_data, user_id=user_id)
                return _json(response_data, status=404)

            lead = request.env['crm.lead'].sudo().search([('partner_id', '=', partner.id)], limit=1, order='write_date desc')

            data = {
                'id': lead.id if lead else None,
                'lead_name': lead.name if lead else None,
                'customer_code': code,
                'blacklist_status': partner.custom_blacklist_status or None,
                'credit_status': partner.custom_credit_status or None,
                'credit_line_amount': partner.custom_credit_line_amount or None,
                'write_date': _fmt_dt(lead.write_date) if lead else None,
            }
            response_data = _ok_payload(data)
            _create_api_log(payload={'customer_code': code}, response_data=response_data, user_id=user_id)
            return _json(response_data)
        except Exception as e:
            _logger.error('GET /lead/%s error: %s', customer_code, str(e), exc_info=True)
            response_data = _err_payload(f'Error interno: {str(e)}')
            _create_api_log(payload={'customer_code': customer_code}, response_data=response_data, user_id=user_id)
            return _json(response_data, status=500)
