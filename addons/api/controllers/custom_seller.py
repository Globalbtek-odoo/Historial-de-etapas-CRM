import json
import logging
import urllib.parse

from odoo import http
from odoo.http import request

_logger = logging.getLogger(__name__)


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
        return request.env['res.users.apikeys']._check_credentials(
            scope='json',
            key=api_key,
        )
    except Exception as exc:
        _logger.warning('Custom API seller: authentication failed - %s', exc)
        return None


_IDODOO_BODY_KEYS = ('idodoo', 'IDODOO', 'id_odoo', 'IdOdoo')


def _find_idodoo_key(body):
    for key in _IDODOO_BODY_KEYS:
        if key in body:
            return key
    return None


def _set_request_user(user_id):
    try:
        request.update_env(user=user_id)
    except AttributeError:
        pass


def _json(data, status=200):
    return request.make_response(
        json.dumps(data, ensure_ascii=False),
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
            custom_request={
                'headers': _get_request_headers(),
                'payload': payload or {},
            },
            custom_response=response_data or {},
            custom_user_id=user_id or False,
        )
    except Exception as exc:
        _logger.warning('Custom API seller: error creating custom.log - %s', exc)


def _fmt_dt(value):
    if not value:
        return None
    return value.strftime('%Y-%m-%dT%H:%M:%S')


def _decode_json_body(user_id):
    try:
        return json.loads(request.httprequest.data or '{}')
    except json.JSONDecodeError:
        response_data = _err_payload('El cuerpo de la solicitud no es JSON válido')
        _create_api_log(
            payload={
                'raw_body': (request.httprequest.data or b'').decode(
                    'utf-8',
                    errors='ignore',
                )
            },
            response_data=response_data,
            user_id=user_id,
        )
        return response_data


def _resolve_company(env, company_code):
    if not company_code:
        return False
    code = str(company_code).strip()
    Company = env['res.company'].sudo()
    # TOTVS envía el RFC de la compañía (ej. DCE100226632) como company_code;
    # se busca primero por vat y, si no hay match, por nombre (compatibilidad).
    company = Company.search([('vat', '=', code)], limit=1)
    if not company:
        company = Company.search([('name', '=', code)], limit=1)
    if not company:
        company = Company.search([('name', 'ilike', code)], limit=1)
    return company


def _resolve_companies(env, company_codes):
    if not isinstance(company_codes, list):
        return []
    ids = []
    for code in company_codes:
        company = _resolve_company(env, code)
        if company:
            ids.append(company.id)
    return ids


def _resolve_lang(env, lang_code):
    if not lang_code:
        return False
    lang = env['res.lang'].sudo().search([
        ('code', '=', lang_code),
        ('active', '=', True),
    ], limit=1)
    return lang.code if lang else False


def _resolve_groups(env, group_names):
    if not isinstance(group_names, list):
        return []
    Group = env['res.groups'].sudo()
    ids = []
    for raw_name in group_names:
        name = str(raw_name or '').strip()
        if not name:
            continue
        group = Group.search([('full_name', '=', name)], limit=1)
        if not group:
            group = Group.search([('name', '=', name.split('/')[-1].strip())], limit=1)
        if group:
            ids.append(group.id)
    return ids


def _upsert_sales_team(env, team_name, user):
    if not team_name:
        return False
    Team = env['crm.team'].sudo()
    team = Team.search([('name', '=', team_name)], limit=1)
    if not team:
        vals = {'name': team_name}
        if 'user_id' in Team._fields:
            vals['user_id'] = user.id
        team = Team.create(vals)
    else:
        vals = {}
        if 'user_id' in Team._fields and not team.user_id:
            vals['user_id'] = user.id
        if vals:
            team.write(vals)
    if 'member_ids' in Team._fields and user not in team.member_ids:
        team.write({'member_ids': [(4, user.id)]})
    return team


def _seller_vals_from_body(env, body, require_name=True):
    login = str(body.get('salesperson_login') or '').strip()
    if not login:
        raise ValueError("El campo 'salesperson_login' es obligatorio")

    vals = {}
    name = str(body.get('salesperson_name') or body.get('employee_name') or '').strip()
    if require_name and not name:
        name = login
    if name:
        vals['name'] = name
    vals['login'] = login

    if 'email' in body:
        vals['email'] = body.get('email') or False
    elif 'work_email' in body:
        vals['email'] = body.get('work_email') or False

    if 'timezone' in body:
        vals['tz'] = body.get('timezone') or False

    if 'language' in body:
        lang = _resolve_lang(env, body.get('language'))
        if lang:
            vals['lang'] = lang

    if 'active' in body:
        vals['active'] = bool(body.get('active'))

    company = _resolve_company(env, body.get('main_company_code'))
    if company:
        vals['company_id'] = company.id

    allowed_company_ids = _resolve_companies(env, body.get('allowed_company_codes'))
    if allowed_company_ids:
        vals['company_ids'] = [(6, 0, allowed_company_ids)]

    group_ids = _resolve_groups(env, body.get('security_groups'))
    if group_ids:
        group_field = 'groups_id' if 'groups_id' in env['res.users']._fields else 'group_ids'
        if group_field in env['res.users']._fields:
            vals[group_field] = [(4, group_id) for group_id in group_ids]

    custom_fields = {
        'custom_salesperson_code',
        'custom_salesperson_employee_code',
        'custom_default_assignment_rule',
        'custom_portfolio_zone',
        'custom_can_reassign_customers',
        'custom_reassignment_approval_required',
        'custom_interaction_metrics_enabled',
        'custom_outlook_integration_enabled',
        'custom_calendar_integration_enabled',
        'custom_teams_integration_enabled',
        'custom_salesperson_status',
    }
    Users = env['res.users']
    for field_name in custom_fields:
        if field_name in body and field_name in Users._fields:
            vals[field_name] = body[field_name] if body[field_name] not in (None, '') else False

    return vals


def _get_user_team(env, user):
    Team = env['crm.team'].sudo()
    domain = []
    if 'user_id' in Team._fields:
        domain = [('user_id', '=', user.id)]
    if 'member_ids' in Team._fields:
        if domain:
            domain = ['|'] + domain + [('member_ids', 'in', [user.id])]
        else:
            domain = [('member_ids', 'in', [user.id])]
    return Team.search(domain, limit=1) if domain else Team.browse()


def _format_seller(env, user):
    team = _get_user_team(env, user)
    Users = env['res.users']

    def _value(field_name, default=None):
        if field_name not in Users._fields:
            return default
        value = user[field_name]
        return value if value not in (False, '') else default

    return {
        'idodoo': user.id,
        'salesperson_name': user.name,
        'salesperson_login': user.login,
        'email': user.email or None,
        'main_company_code': user.company_id.name if user.company_id else None,
        'allowed_company_codes': [company.name for company in user.company_ids],
        'security_groups': [
            group.full_name
            for group in (
                user.groups_id
                if 'groups_id' in Users._fields
                else user.group_ids
                if 'group_ids' in Users._fields
                else []
            )
        ],
        'sales_team_name': team.name if team else None,
        'timezone': user.tz or None,
        'language': user.lang or None,
        'active': user.active,
        'custom_salesperson_code': _value('custom_salesperson_code'),
        'custom_salesperson_employee_code': _value('custom_salesperson_employee_code'),
        'custom_default_assignment_rule': _value('custom_default_assignment_rule'),
        'custom_portfolio_zone': _value('custom_portfolio_zone'),
        'custom_can_reassign_customers': _value('custom_can_reassign_customers', False),
        'custom_reassignment_approval_required': _value(
            'custom_reassignment_approval_required',
            False,
        ),
        'custom_interaction_metrics_enabled': _value(
            'custom_interaction_metrics_enabled',
            False,
        ),
        'custom_outlook_integration_enabled': _value(
            'custom_outlook_integration_enabled',
            False,
        ),
        'custom_calendar_integration_enabled': _value(
            'custom_calendar_integration_enabled',
            False,
        ),
        'custom_teams_integration_enabled': _value(
            'custom_teams_integration_enabled',
            False,
        ),
        'custom_salesperson_status': _value('custom_salesperson_status'),
        'create_date': _fmt_dt(user.create_date),
        'write_date': _fmt_dt(user.write_date),
    }


class SellerController(http.Controller):

    @http.route(
        '/api/v1/custom/seller',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def upsert_seller(self, **_kwargs):
        user_id = _authenticate()
        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(payload={}, response_data=response_data, user_id=False)
            return _json(response_data, status=401)
        _set_request_user(user_id)

        body = _decode_json_body(user_id)
        if isinstance(body, dict) and body.get('success') is False:
            return _json(body, status=400)

        idodoo_key = _find_idodoo_key(body)
        if idodoo_key is not None:
            response_data = _err_payload(
                "El campo '%s' no debe enviarse al crear un vendedor (POST); Odoo asigna el "
                "idodoo internamente. Use PUT con 'idodoo' para actualizar un vendedor existente."
                % idodoo_key
            )
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=422)

        try:
            env = request.env(user=user_id)
            vals = _seller_vals_from_body(env, body, require_name=True)
            login = vals['login']
            Users = env['res.users'].sudo().with_context(
                no_reset_password=True,
                mail_create_nosubscribe=True,
                tracking_disable=True,
            )
            user = Users.with_context(active_test=False).search([('login', '=', login)], limit=1)
            if user:
                user.write(vals)
                action = 'actualizado'
            else:
                user = Users.create(vals)
                action = 'creado'

            _upsert_sales_team(env, body.get('sales_team_name'), user)

            response_data = _ok_payload(_format_seller(env, user))
            _logger.info('Custom API seller: usuario %s id=%s login=%s', action, user.id, login)
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data)

        except ValueError as exc:
            response_data = _err_payload(str(exc))
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=400)
        except Exception as exc:
            _logger.exception('Custom API seller: error en upsert_seller - %s', exc)
            response_data = _err_payload('Error interno: %s' % exc)
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=500)

    @http.route(
        '/api/v1/custom/seller',
        type='http',
        auth='none',
        methods=['GET'],
        csrf=False,
        cors='*',
    )
    def list_sellers(self, **_kwargs):
        user_id = _authenticate()
        params = request.httprequest.args
        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(payload={'params': dict(params)}, response_data=response_data, user_id=False)
            return _json(response_data, status=401)
        _set_request_user(user_id)

        try:
            env = request.env(user=user_id)
            domain = []
            salesperson_login = params.get('salesperson_login')
            if salesperson_login:
                domain.append(('login', '=', salesperson_login))

            create_date_from = params.get('create_date_from')
            create_date_to = params.get('create_date_to')
            if create_date_from:
                domain.append(('create_date', '>=', create_date_from))
            if create_date_to:
                domain.append(('create_date', '<=', create_date_to + ' 23:59:59'))

            limit = params.get('limit') or 80
            try:
                limit = max(1, min(int(limit), 500))
            except (TypeError, ValueError):
                limit = 80

            users = env['res.users'].sudo().with_context(active_test=False).search(
                domain,
                limit=limit,
                order='id desc',
            )
            response_data = _ok_payload([_format_seller(env, user) for user in users])
            _create_api_log(payload={'params': dict(params)}, response_data=response_data, user_id=user_id)
            return _json(response_data)

        except Exception as exc:
            _logger.exception('Custom API seller: error en list_sellers - %s', exc)
            response_data = _err_payload('Error interno: %s' % exc)
            _create_api_log(payload={'params': dict(params)}, response_data=response_data, user_id=user_id)
            return _json(response_data, status=500)

    @http.route(
        '/api/v1/custom/seller/<string:salesperson_login>',
        type='http',
        auth='none',
        methods=['PUT'],
        csrf=False,
        cors='*',
    )
    def update_seller(self, salesperson_login, **_kwargs):
        user_id = _authenticate()
        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(payload={'salesperson_login': salesperson_login}, response_data=response_data, user_id=False)
            return _json(response_data, status=401)
        _set_request_user(user_id)

        body = _decode_json_body(user_id)
        if isinstance(body, dict) and body.get('success') is False:
            return _json(body, status=400)

        login = urllib.parse.unquote(salesperson_login or '').strip()
        if not login:
            response_data = _err_payload("El parámetro 'salesperson_login' es obligatorio")
            _create_api_log(payload={'salesperson_login': salesperson_login, 'body': body}, response_data=response_data, user_id=user_id)
            return _json(response_data, status=400)

        if body.get('salesperson_login') and body.get('salesperson_login') != login:
            response_data = _err_payload(
                "El campo 'salesperson_login' del body no debe ser diferente al salesperson_login de la URL"
            )
            _create_api_log(payload={'salesperson_login': login, 'body': body}, response_data=response_data, user_id=user_id)
            return _json(response_data, status=400)
        body['salesperson_login'] = login

        try:
            env = request.env(user=user_id)
            Users = env['res.users'].sudo().with_context(
                active_test=False,
                no_reset_password=True,
                mail_create_nosubscribe=True,
                tracking_disable=True,
            )
            user = Users.search([('login', '=', login)], limit=1)
            if not user:
                response_data = _err_payload("No se encontró vendedor con salesperson_login '%s'" % login)
                _create_api_log(payload={'salesperson_login': login, 'body': body}, response_data=response_data, user_id=user_id)
                return _json(response_data, status=404)

            idodoo_key = _find_idodoo_key(body)
            if idodoo_key is not None and body.get(idodoo_key) not in (None, ''):
                try:
                    idodoo_value = int(body.get(idodoo_key))
                except (TypeError, ValueError):
                    response_data = _err_payload("El campo '%s' debe ser numérico" % idodoo_key)
                    _create_api_log(payload={'salesperson_login': login, 'body': body}, response_data=response_data, user_id=user_id)
                    return _json(response_data, status=422)
                if idodoo_value != user.id:
                    response_data = _err_payload(
                        "El '%s' recibido (%s) no corresponde al vendedor localizado por "
                        "salesperson_login '%s' (idodoo real: %s)"
                        % (idodoo_key, idodoo_value, login, user.id)
                    )
                    _create_api_log(payload={'salesperson_login': login, 'body': body}, response_data=response_data, user_id=user_id)
                    return _json(response_data, status=422)

            vals = _seller_vals_from_body(env, body, require_name=False)
            user.write(vals)
            _upsert_sales_team(env, body.get('sales_team_name'), user)

            response_data = _ok_payload(_format_seller(env, user))
            _create_api_log(payload={'salesperson_login': login, 'body': body}, response_data=response_data, user_id=user_id)
            return _json(response_data)

        except ValueError as exc:
            response_data = _err_payload(str(exc))
            _create_api_log(payload={'salesperson_login': login, 'body': body}, response_data=response_data, user_id=user_id)
            return _json(response_data, status=400)
        except Exception as exc:
            _logger.exception('Custom API seller: error en update_seller - %s', exc)
            response_data = _err_payload('Error interno: %s' % exc)
            _create_api_log(payload={'salesperson_login': login, 'body': body}, response_data=response_data, user_id=user_id)
            return _json(response_data, status=500)
