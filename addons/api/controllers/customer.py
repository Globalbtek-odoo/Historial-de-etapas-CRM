import json
import logging
import urllib.parse

from odoo import http
from odoo.http import request
from odoo.addons.api.services.partner_code import find_partner_by_code, partner_totvs_code

_logger = logging.getLogger(__name__)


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
    except Exception as e:
        _logger.warning('Custom API: error creating custom.log - %s', str(e))


_IDODOO_BODY_KEYS = ('idodoo', 'IDODOO', 'id_odoo', 'IdOdoo')


def _find_idodoo_key(body):
    for key in _IDODOO_BODY_KEYS:
        if key in body:
            return key
    return None


# ---------------------------------------------------------------------------
# Helpers de resolución de relaciones
# ---------------------------------------------------------------------------

def _resolve_country(env, country_code):
    """Retorna el ID de res.country por código ISO (ej. 'MX')."""
    if not country_code:
        return False
    country = env['res.country'].search([('code', '=', country_code.upper())], limit=1)
    return country.id if country else False


def _resolve_state(env, state_code, country_id):
    """Retorna el ID de res.country.state por código (ej. 'CMX') dentro de un país."""
    if not state_code:
        return False
    domain = [('code', '=', state_code.upper())]
    if country_id:
        domain.append(('country_id', '=', country_id))
    state = env['res.country.state'].search(domain, limit=1)
    return state.id if state else False


def _resolve_user(env, login):
    """Retorna el ID de res.users por login."""
    if not login:
        return False
    user = env['res.users'].search([('login', '=', login)], limit=1)
    return user.id if user else False


def _resolve_sales_team(env, team_name):
    """Retorna el ID de crm.team por nombre."""
    if not team_name:
        return False
    team = env['crm.team'].search([('name', '=', team_name)], limit=1)
    return team.id if team else False


def _resolve_payment_term(env, term_name):
    """Retorna el ID de account.payment.term por nombre."""
    if not term_name:
        return False
    term = env['account.payment.term'].search([('name', '=', term_name)], limit=1)
    return term.id if term else False


def _resolve_account(env, account_code):
    """Retorna el ID de account.account por código."""
    if not account_code:
        return False
    account = env['account.account'].search([('code', '=', account_code)], limit=1)
    return account.id if account else False


def _resolve_partner(env, partner_ref):
    """Retorna el ID de res.partner por Código cliente TOTVS (customer_code)."""
    if not partner_ref:
        return False
    partner = find_partner_by_code(env['res.partner'], partner_ref)
    return partner.id if partner else False


class BranchNotFound(Exception):
    """A1_LOJA no corresponde a ninguna sucursal (res.company.custom_branch_code)."""


_DEFAULT_BRANCH_CODE = '01'


def _resolve_branch(env, branch_code):
    """Sucursal de CRM por su código (A1_LOJA). Sin A1_LOJA se usa la
    sucursal '01' (compatibilidad mientras TOTVS lo agrega); si tampoco
    existe, el cliente queda sin sucursal como antes."""
    sent = branch_code not in (None, '')
    code = str(branch_code).strip() if sent else _DEFAULT_BRANCH_CODE
    branch = env['res.company']._custom_get_branch(code)
    if sent and not branch:
        raise BranchNotFound("No existe una sucursal con código A1_LOJA '%s'" % code)
    return branch


def _branch_domain(branch):
    """Registros de esa sucursal o, si son anteriores a las sucursales, sin
    sucursal (se les asigna al encontrarlos)."""
    return [('custom_branch_id', 'in', [branch.id, False])] if branch else []


def _pick_branch_record(records, branch):
    exact = records.filtered(lambda p: p.custom_branch_id == branch)
    return (exact or records)[:1]


def _tax_id_list_to_csv(value):
    """Convierte purchase_tax_id/sale_tax_id (string o array) a CSV para almacenar en un Char field."""
    if value is None:
        return False
    if isinstance(value, str):
        return value.strip() or False
    if isinstance(value, list):
        return ','.join(str(v).strip() for v in value if str(v).strip()) or False
    return False


def _csv_to_tax_id_list(value):
    """Convierte el CSV almacenado en Odoo de vuelta a un array para la respuesta del API."""
    if not value:
        return []
    return [v.strip() for v in value.split(',') if v.strip()]


def _resolve_tags(env, tag_names):
    """
    Retorna lista de IDs de res.partner.category por nombre.
    Crea la etiqueta si no existe.
    """
    if not tag_names or not isinstance(tag_names, list):
        return []
    ids = []
    for name in tag_names:
        tag = env['res.partner.category'].search([('name', '=', name)], limit=1)
        if not tag:
            tag = env['res.partner.category'].create({'name': name})
        ids.append(tag.id)
    return ids


def _format_partner(partner):
    """
    Serializa un res.partner a la estructura de respuesta del API.
    Todos los campos many2one se resuelven a su código/nombre de negocio.
    """
    tz_offset = '-06:00'
    Partner = partner.env['res.partner']

    def _fmt_dt(dt):
        if not dt:
            return None
        return dt.strftime('%Y-%m-%dT%H:%M:%S') + tz_offset

    def _fmt_date(d):
        if not d:
            return None
        return d.strftime('%Y-%m-%d')

    def _value(field_name, default=None):
        if field_name not in Partner._fields:
            return default
        value = partner[field_name]
        if hasattr(value, 'ids'):
            return value
        return value if value not in (False, '') else default

    return {
        'idodoo': partner.id,
        'customer_name': partner.name,
        'customer_code': partner_totvs_code(partner) or None,
        'purchase_tax_id': _csv_to_tax_id_list(_value('custom_purchase_tax_id')),
        'sale_tax_id': _csv_to_tax_id_list(_value('custom_sale_tax_id')),
        #'fiscal_regime_code': partner.l10n_mcustom_edi_fiscal_regime or None,
        'company_type': partner.company_type or None,
        'street': partner.street or None,
        'street2': partner.street2 or None,
        'city': partner.city or None,
        'state_code': partner.state_id.code if partner.state_id else None,
        'zip': partner.zip or None,
        'country_code': partner.country_id.code if partner.country_id else None,
        'email': partner.email or None,
        'phone': partner.phone or None,
        'rfc': partner.vat,
        #'mobile': partner.mobile or None,
        'website': partner.website or None,
        'parent_customer_code': partner_totvs_code(partner.parent_id) or None if partner.parent_id else None,
        'salesperson_code': partner.user_id.login if partner.user_id else None,
        #'sales_team_name': partner.team_id.name if partner.team_id else None,
        'is_customer': partner.customer_rank > 0,
        'is_vendor': partner.supplier_rank > 0,
        'tags': [t.name for t in partner.category_id],
        'payment_term_name': partner.property_payment_term_id.name if partner.property_payment_term_id else None,
        'receivable_account_code': partner.property_account_receivable_id.code if partner.property_account_receivable_id else None,
        'payable_account_code': partner.property_account_payable_id.code if partner.property_account_payable_id else None,
        'active': partner.active,
        'A1_LOJA': partner.custom_branch_id.custom_branch_code or None,
        # Campos custom_
        'custom_customer_code': _value('custom_customer_code'),
        'custom_customer_account_status': _value('custom_customer_account_status'),
        'custom_customer_type': _value('custom_customer_type'),
        'custom_blacklist_status': _value('custom_blacklist_status'),
        'custom_blacklist_reason': _value('custom_blacklist_reason'),
        'custom_credit_line_amount': _value('custom_credit_line_amount'),
        'custom_credit_status': _value('custom_credit_status'),
        'custom_corporate_group_code': _value('custom_corporate_group_code'),
        'custom_customer_relation_type': _value('custom_customer_relation_type'),
        'custom_final_customer_code': _value('custom_final_customer_code'),
        'custom_sales_history_summary': _value('custom_sales_history_summary'),
        'custom_requires_salesperson_reassignment': _value('custom_requires_salesperson_reassignment', False),
        'custom_last_quote_date': _fmt_date(_value('custom_last_quote_date')) if _value('custom_last_quote_date') else None,
        'create_date': _fmt_dt(partner.create_date),
        'write_date': _fmt_dt(partner.write_date),
    }


# ---------------------------------------------------------------------------
# Controller
# ---------------------------------------------------------------------------

class CustomerController(http.Controller):

    # -----------------------------------------------------------------------
    # POST /api/v1/custom/customer  — upsert real en res.partner
    # -----------------------------------------------------------------------

    @http.route(
        '/api/v1/custom/customer',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def upsert_customer(self, **_kwargs):
        # ── 1. Autenticación ────────────────────────────────────────────────
        user_id = _authenticate()
        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(payload={}, response_data=response_data, user_id=False)
            return _json(response_data, status=401)

        # ── 2. Parse del body ───────────────────────────────────────────────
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

        # ── 3. Validación de campos requeridos ──────────────────────────────
        customer_name = body.get('customer_name', '').strip()
        customer_code = body.get('customer_code', '').strip()

        if not customer_name:
            response_data = _err_payload("El campo 'customer_name' es obligatorio")
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=400)

        if not customer_code:
            response_data = _err_payload("El campo 'customer_code' es obligatorio")
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=400)

        idodoo_key = _find_idodoo_key(body)
        if idodoo_key is not None:
            response_data = _err_payload(
                "El campo '%s' no debe enviarse al crear un cliente (POST); Odoo asigna el "
                "idodoo internamente. Use PUT con 'idodoo' para actualizar un cliente existente."
                % idodoo_key
            )
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=422)

        try:
            env = request.env(user=user_id)
            branch = _resolve_branch(env, body.get('A1_LOJA'))

            # ── 4. Resolver relaciones ──────────────────────────────────────
            country_id = _resolve_country(env, body.get('country_code'))
            state_id = _resolve_state(env, body.get('state_code'), country_id)
            user_id_rel = _resolve_user(env, body.get('salesperson_code'))
           # team_id = _resolve_sales_team(env, body.get('sales_team_name'))
            payment_term_id = _resolve_payment_term(env, body.get('payment_term_name'))
            receivable_account_id = _resolve_account(env, body.get('receivable_account_code'))
            payable_account_id = _resolve_account(env, body.get('payable_account_code'))
            parent_id = _resolve_partner(env, body.get('parent_customer_code'))
            tag_ids = _resolve_tags(env, body.get('tags'))

            # ── 5. Construir valores para create/write ──────────────────────
            # custom_customer_code se llena siempre a partir de customer_code
            # (no sólo si TOTVS manda un campo separado llamado literalmente
            # 'custom_customer_code'): otros endpoints (ej. /invoice,
            # InvoiceController._resolve_partner) localizan al cliente por
            # custom_customer_code, no por 'ref'. Sin esto, un cliente creado
            # aquí nunca se puede facturar después — 'Cliente no encontrado
            # con código: X' pese a que el cliente sí existe.
            vals = {
                'name': customer_name,
                'custom_customer_code': customer_code,
            }

            # Campos opcionales — solo se incluyen si vienen en el body
            _str_fields = {
                #'l10n_mx_edi_fiscal_regime': 'fiscal_regime_code',
                'company_type': 'company_type',
                'street': 'street',
                'street2': 'street2',
                'city': 'city',
                'zip': 'zip',
                'email': 'email',
                'phone': 'phone',
                #'mobile': 'mobile',
                'website': 'website',
                # Campos custom_
                'custom_customer_code': 'custom_customer_code',
                'custom_customer_account_status': 'custom_customer_account_status',
                'custom_customer_type': 'custom_customer_type',
                'custom_blacklist_status': 'custom_blacklist_status',
                'custom_blacklist_reason': 'custom_blacklist_reason',
                'custom_credit_status': 'custom_credit_status',
                'custom_corporate_group_code': 'custom_corporate_group_code',
                'custom_customer_relation_type': 'custom_customer_relation_type',
                'custom_final_customer_code': 'custom_final_customer_code',
                'custom_sales_history_summary': 'custom_sales_history_summary',
                'custom_last_quote_date': 'custom_last_quote_date',
            }
            for odoo_field, body_key in _str_fields.items():
                if body_key in body:
                    vals[odoo_field] = body[body_key] or False

            if 'purchase_tax_id' in body:
                vals['custom_purchase_tax_id'] = _tax_id_list_to_csv(body['purchase_tax_id'])
            if 'sale_tax_id' in body:
                vals['custom_sale_tax_id'] = _tax_id_list_to_csv(body['sale_tax_id'])

            _float_fields = {
                'custom_credit_line_amount': 'custom_credit_line_amount',
            }
            for odoo_field, body_key in _float_fields.items():
                if body_key in body and body[body_key] is not None:
                    vals[odoo_field] = float(body[body_key])

            _bool_fields = {
                'custom_requires_salesperson_reassignment': 'custom_requires_salesperson_reassignment',
            }
            for odoo_field, body_key in _bool_fields.items():
                if body_key in body:
                    vals[odoo_field] = bool(body[body_key])

            # active
            if 'active' in body:
                vals['active'] = bool(body['active'])
            if 'rfc' in body:
                vals['vat'] = body['rfc']
                # La referencia interna guarda el RFC; el código va en
                # custom_customer_code.
                vals['ref'] = body['rfc']

            # customer_rank / supplier_rank
            if 'is_customer' in body:
                vals['customer_rank'] = 1 if body['is_customer'] else 0
            if 'is_vendor' in body:
                vals['supplier_rank'] = 1 if body['is_vendor'] else 0

            # Many2one resueltos
            if country_id:
                vals['country_id'] = country_id
            if state_id:
                vals['state_id'] = state_id
            if user_id_rel:
                vals['user_id'] = user_id_rel
            #if team_id:
            #    vals['team_id'] = team_id
            if payment_term_id:
                vals['property_payment_term_id'] = payment_term_id
            if receivable_account_id:
                vals['property_account_receivable_id'] = receivable_account_id
            if payable_account_id:
                vals['property_account_payable_id'] = payable_account_id
            if parent_id:
                vals['parent_id'] = parent_id

            # Many2many tags: siempre reemplaza si viene en el body
            if 'tags' in body:
                vals['category_id'] = [(6, 0, tag_ids)]

            if branch:
                vals['custom_branch_id'] = branch.id

            # ── 6. Buscar si ya existe por customer_code + sucursal ─────────
            existing = _pick_branch_record(
                env['res.partner'].search([('custom_customer_code', '=', customer_code)] + _branch_domain(branch)),
                branch,
            )

            if existing:
                existing.write(vals)
                partner = existing
                _logger.info('Custom API: cliente actualizado id=%s ref=%s', partner.id, customer_code)
            else:
                rfc = body.get('rfc')
                customer_code = body.get('customer_code')

                if rfc and customer_code:
                    duplicate = env['res.partner'].search([
                        ('vat', '=', rfc),
                        ('custom_customer_code', '=', customer_code),
                    ] + _branch_domain(branch), limit=1)

                    if duplicate:
                        response_data = _err_payload(
                            "Ya existe un cliente con el RFC '%s', customer_code '%s' y A1_LOJA '%s'"
                            % (rfc, customer_code, branch.custom_branch_code if branch else '')
                        )
                        _create_api_log(payload=body, response_data=response_data, user_id=user_id)
                        return _json(response_data, status=400)

                partner = env['res.partner']
                if rfc:
                    partner = env['res.partner'].search([
                        ('vat', '=', rfc),
                        '|',
                        ('custom_customer_code', '=', False),
                        ('custom_customer_code', '=', ''),
                    ] + _branch_domain(branch), limit=1)

                if partner:
                    partner.write(vals)
                    _logger.info(
                        'Custom API: cliente reutilizado id=%s customer_code=%s',
                        partner.id, customer_code
                    )
                else:
                    partner = env['res.partner'].create(vals)
                    _logger.info(
                        'Custom API: cliente creado id=%s customer_code=%s',
                        partner.id, customer_code
                    )
                _logger.info('Custom API: cliente creado id=%s ref=%s', partner.id, customer_code)

            # ── 7. Serializar y responder ───────────────────────────────────
            data = _format_partner(partner)
            response_data = _ok_payload(data)
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data)

        except BranchNotFound as e:
            response_data = _err_payload(str(e))
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=422)

        except Exception as e:
            request.env.cr.rollback()
            _logger.exception('Custom API: error en upsert_customer - %s', str(e))
            response_data = _err_payload(f'Error interno: {str(e)}')
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=500)

    # -----------------------------------------------------------------------
    # GET /api/v1/custom/customer
    # -----------------------------------------------------------------------

    @http.route(
        '/api/v1/custom/customer',
        type='http',
        auth='none',
        methods=['GET'],
        csrf=False,
        cors='*',
    )
    def list_customers(self, **_kwargs):
        """
        GET /api/v1/custom/customer

        Parámetros opcionales:
        - customer_code
        - customer_name
        - purchase_tax_id
        - sale_tax_id
        - custom_customer_account_status
        - custom_customer_type
        - custom_blacklist_status
        - custom_credit_status
        - custom_last_quote_date_from
        - custom_last_quote_date_to
        - active
        """
        user_id = _authenticate()
        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(
                payload={'params': dict(request.httprequest.args)},
                response_data=response_data,
                user_id=False,
            )
            return _json(response_data, status=401)

        params = request.httprequest.args

        customer_code = params.get('customer_code')
        customer_name = params.get('customer_name')
        purchase_tax_id = params.get('purchase_tax_id')
        sale_tax_id = params.get('sale_tax_id')
        custom_customer_account_status = params.get('custom_customer_account_status')
        custom_customer_type = params.get('custom_customer_type')
        custom_blacklist_status = params.get('custom_blacklist_status')
        custom_credit_status = params.get('custom_credit_status')
        custom_last_quote_date_from = params.get('custom_last_quote_date_from')
        custom_last_quote_date_to = params.get('custom_last_quote_date_to')
        active = params.get('active')

        def _bool_param(value):
            if value is None:
                return None
            value = str(value).strip().lower()
            if value in ('true', '1', 'yes', 'y', 'si', 'sí'):
                return True
            if value in ('false', '0', 'no', 'n'):
                return False
            return None

        try:
            env = request.env(user=user_id)
            Partner = env['res.partner']
            domain = []

            if customer_code:
                domain.append(('custom_customer_code', '=', customer_code))
            if params.get('A1_LOJA'):
                domain.append(('custom_branch_id.custom_branch_code', '=', params.get('A1_LOJA').strip()))
            if customer_name:
                domain.append(('name', 'ilike', customer_name))
            if purchase_tax_id and 'custom_purchase_tax_id' in Partner._fields:
                domain.append(('custom_purchase_tax_id', 'ilike', purchase_tax_id))
            if sale_tax_id and 'custom_sale_tax_id' in Partner._fields:
                domain.append(('custom_sale_tax_id', 'ilike', sale_tax_id))
            if (
                custom_customer_account_status
                and 'custom_customer_account_status' in Partner._fields
            ):
                domain.append(('custom_customer_account_status', '=', custom_customer_account_status))
            if custom_customer_type and 'custom_customer_type' in Partner._fields:
                domain.append(('custom_customer_type', '=', custom_customer_type))
            if custom_blacklist_status and 'custom_blacklist_status' in Partner._fields:
                domain.append(('custom_blacklist_status', '=', custom_blacklist_status))
            if custom_credit_status and 'custom_credit_status' in Partner._fields:
                domain.append(('custom_credit_status', '=', custom_credit_status))
            if custom_last_quote_date_from and 'custom_last_quote_date' in Partner._fields:
                domain.append(('custom_last_quote_date', '>=', custom_last_quote_date_from))
            if custom_last_quote_date_to and 'custom_last_quote_date' in Partner._fields:
                domain.append(('custom_last_quote_date', '<=', custom_last_quote_date_to))

            active_bool = _bool_param(active)
            context = {}
            if active_bool is not None:
                domain.append(('active', '=', active_bool))
                context['active_test'] = False

            limit = params.get('limit') or 80
            try:
                limit = max(1, min(int(limit), 500))
            except (TypeError, ValueError):
                limit = 80

            partners = Partner.with_context(**context).search(
                domain,
                limit=limit,
                order='id desc',
            )
            data = [_format_partner(partner) for partner in partners]

            response_data = _ok_payload(data)
            _create_api_log(payload={'params': dict(params)}, response_data=response_data, user_id=user_id)
            return _json(response_data)

        except Exception as e:
            _logger.exception('Custom API: error en list_customers - %s', str(e))
            response_data = _err_payload(f'Error interno: {str(e)}')
            _create_api_log(payload={'params': dict(params)}, response_data=response_data, user_id=user_id)
            return _json(response_data, status=500)

    # -----------------------------------------------------------------------
    # PUT /api/v1/custom/customer/{customer_code} — update real en res.partner
    # -----------------------------------------------------------------------

    @http.route(
        '/api/v1/custom/customer/<string:customer_code>',
        type='http',
        auth='none',
        methods=['PUT'],
        csrf=False,
        cors='*',
    )
    def update_customer(self, customer_code, **_kwargs):
        # ── 1. Autenticación ────────────────────────────────────────────────
        user_id = _authenticate()
        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(
                payload={'customer_code': customer_code},
                response_data=response_data,
                user_id=False,
            )
            return _json(response_data, status=401)

        # ── 2. Parse del body ───────────────────────────────────────────────
        try:
            body = json.loads(request.httprequest.data or '{}')
        except json.JSONDecodeError:
            response_data = _err_payload('El cuerpo de la solicitud no es JSON válido')
            _create_api_log(
                payload={
                    'customer_code': customer_code,
                    'raw_body': (request.httprequest.data or b'').decode('utf-8', errors='ignore'),
                },
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        # ── 3. Validar parámetro de ruta ────────────────────────────────────
        code = urllib.parse.unquote(customer_code or '').strip()

        if not code:
            response_data = _err_payload("El parámetro 'customer_code' es obligatorio")
            _create_api_log(
                payload={'customer_code': customer_code, 'body': body},
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        try:
            env = request.env(user=user_id)
            Partner = env['res.partner']

            # ── 4. Buscar cliente por customer_code + sucursal (A1_LOJA) ────
            branch_code = body.get('A1_LOJA')
            if branch_code in (None, ''):
                branch_code = request.httprequest.args.get('A1_LOJA')
            branch = _resolve_branch(env, branch_code)
            partner = _pick_branch_record(
                Partner.search([('custom_customer_code', '=', code)] + _branch_domain(branch)),
                branch,
            )

            if not partner:
                response_data = _err_payload(
                    f"No se encontró ningún cliente con customer_code '{code}'"
                    + (f" en la sucursal A1_LOJA '{branch.custom_branch_code}'" if branch else '')
                )
                _create_api_log(
                    payload={'customer_code': code, 'body': body},
                    response_data=response_data,
                    user_id=user_id,
                )
                return _json(response_data, status=404)

            idodoo_key = _find_idodoo_key(body)
            if idodoo_key is not None and body.get(idodoo_key) not in (None, ''):
                try:
                    idodoo_value = int(body.get(idodoo_key))
                except (TypeError, ValueError):
                    response_data = _err_payload("El campo '%s' debe ser numérico" % idodoo_key)
                    _create_api_log(
                        payload={'customer_code': code, 'body': body},
                        response_data=response_data,
                        user_id=user_id,
                    )
                    return _json(response_data, status=422)
                if idodoo_value != partner.id:
                    response_data = _err_payload(
                        "El '%s' recibido (%s) no corresponde al cliente localizado por "
                        "customer_code '%s' (idodoo real: %s)"
                        % (idodoo_key, idodoo_value, code, partner.id)
                    )
                    _create_api_log(
                        payload={'customer_code': code, 'body': body},
                        response_data=response_data,
                        user_id=user_id,
                    )
                    return _json(response_data, status=422)

            # ── 5. Construir vals solo con campos recibidos ─────────────────
            vals = {}
            # Registro anterior a las sucursales: se le asigna la recibida.
            if branch and not partner.custom_branch_id:
                vals['custom_branch_id'] = branch.id

            # No permitir cambiar la clave de negocio por accidente.
            if (
                'customer_code' in body
                and body.get('customer_code')
                and body.get('customer_code') != code
            ):
                response_data = _err_payload(
                    "El campo 'customer_code' del body no debe ser diferente al customer_code de la URL"
                )
                _create_api_log(
                    payload={'customer_code': code, 'body': body},
                    response_data=response_data,
                    user_id=user_id,
                )
                return _json(response_data, status=400)

            # Nombre del cliente.
            if 'customer_name' in body:
                customer_name = (body.get('customer_name') or '').strip()
                if not customer_name:
                    response_data = _err_payload("El campo 'customer_name' no puede ir vacío")
                    _create_api_log(
                        payload={'customer_code': code, 'body': body},
                        response_data=response_data,
                        user_id=user_id,
                    )
                    return _json(response_data, status=400)

                vals['name'] = customer_name

            if 'rfc' in body:
                vals['vat'] = body['rfc']
                # La referencia interna guarda el RFC; el código va en
                # custom_customer_code.
                vals['ref'] = body['rfc']
            # ── 6. Campos string estándar ───────────────────────────────────
            # Campos custom_ comentados temporalmente porque aún no existen.
            _str_fields = {
                # 'l10n_mx_edi_fiscal_regime': 'fiscal_regime_code',

                'company_type': 'company_type',
                'street': 'street',
                'street2': 'street2',
                'city': 'city',
                'zip': 'zip',
                'email': 'email',
                'phone': 'phone',

               
                # "'res.partner' object has no attribute 'mobile'"
                # 'mobile': 'mobile',

                'website': 'website',

                'custom_customer_code': 'custom_customer_code',
                'custom_customer_account_status': 'custom_customer_account_status',
                'custom_customer_type': 'custom_customer_type',
                'custom_blacklist_status': 'custom_blacklist_status',
                'custom_blacklist_reason': 'custom_blacklist_reason',
                'custom_credit_status': 'custom_credit_status',
                'custom_corporate_group_code': 'custom_corporate_group_code',
                'custom_customer_relation_type': 'custom_customer_relation_type',
                'custom_final_customer_code': 'custom_final_customer_code',
                'custom_sales_history_summary': 'custom_sales_history_summary',
                'custom_last_quote_date': 'custom_last_quote_date',
            }

            for odoo_field, body_key in _str_fields.items():
                if body_key in body and odoo_field in Partner._fields:
                    vals[odoo_field] = body[body_key] or False

            if 'purchase_tax_id' in body and 'custom_purchase_tax_id' in Partner._fields:
                vals['custom_purchase_tax_id'] = _tax_id_list_to_csv(body['purchase_tax_id'])
            if 'sale_tax_id' in body and 'custom_sale_tax_id' in Partner._fields:
                vals['custom_sale_tax_id'] = _tax_id_list_to_csv(body['sale_tax_id'])

            _float_fields = {
                'custom_credit_line_amount': 'custom_credit_line_amount',
            }

            for odoo_field, body_key in _float_fields.items():
                if body_key in body and odoo_field in Partner._fields:
                    if body[body_key] is None or body[body_key] == '':
                        vals[odoo_field] = False
                    else:
                        vals[odoo_field] = float(body[body_key])

            _bool_fields = {
                'custom_requires_salesperson_reassignment': 'custom_requires_salesperson_reassignment',
            }

            for odoo_field, body_key in _bool_fields.items():
                if body_key in body and odoo_field in Partner._fields:
                    vals[odoo_field] = bool(body[body_key])

            # ── 9. Campos boolean estándar ──────────────────────────────────
            if 'active' in body:
                vals['active'] = bool(body['active'])

            if 'is_customer' in body:
                vals['customer_rank'] = 1 if body['is_customer'] else 0

            if 'is_vendor' in body:
                vals['supplier_rank'] = 1 if body['is_vendor'] else 0

            # ── 10. Relaciones many2one ─────────────────────────────────────
            if 'country_code' in body:
                country_id = _resolve_country(env, body.get('country_code'))
                vals['country_id'] = country_id or False

            if 'state_code' in body:
                country_id_for_state = vals.get('country_id') or partner.country_id.id
                state_id = _resolve_state(env, body.get('state_code'), country_id_for_state)
                vals['state_id'] = state_id or False

            if 'salesperson_code' in body:
                user_id_rel = _resolve_user(env, body.get('salesperson_code'))
                vals['user_id'] = user_id_rel or False

            # team_id se deja protegido porque en tu POST ya lo comentaste.
            if 'sales_team_name' in body and 'team_id' in Partner._fields:
                team_id = _resolve_sales_team(env, body.get('sales_team_name'))
                vals['team_id'] = team_id or False

            if 'payment_term_name' in body:
                payment_term_id = _resolve_payment_term(env, body.get('payment_term_name'))
                vals['property_payment_term_id'] = payment_term_id or False

            if 'receivable_account_code' in body:
                receivable_account_id = _resolve_account(env, body.get('receivable_account_code'))
                vals['property_account_receivable_id'] = receivable_account_id or False

            if 'payable_account_code' in body:
                payable_account_id = _resolve_account(env, body.get('payable_account_code'))
                vals['property_account_payable_id'] = payable_account_id or False

            if 'parent_customer_code' in body:
                parent_id = _resolve_partner(env, body.get('parent_customer_code'))
                vals['parent_id'] = parent_id or False

            # ── 11. Tags many2many ──────────────────────────────────────────
            # Si viene "tags" en el body, reemplaza las etiquetas del contacto.
            if 'tags' in body:
                tag_ids = _resolve_tags(env, body.get('tags'))
                vals['category_id'] = [(6, 0, tag_ids)]

            # ── 12. Validar que haya campos válidos para actualizar ─────────
            if not vals:
                response_data = _err_payload('No se recibió ningún campo válido para actualizar')
                _create_api_log(
                    payload={'customer_code': code, 'body': body},
                    response_data=response_data,
                    user_id=user_id,
                )
                return _json(response_data, status=400)

            # ── 13. Actualizar registro real ────────────────────────────────
            partner.write(vals)

            _logger.info(
                'Custom API: cliente actualizado por PUT id=%s ref=%s',
                partner.id,
                code,
            )

            # ── 14. Serializar y responder ─────────────────────────────────
            data = _format_partner(partner)
            response_data = _ok_payload(data)

            _create_api_log(
                payload={'customer_code': code, 'body': body},
                response_data=response_data,
                user_id=user_id,
            )

            return _json(response_data, status=200)

        except BranchNotFound as e:
            response_data = _err_payload(str(e))
            _create_api_log(
                payload={'customer_code': code, 'body': body},
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=422)

        except Exception as e:
            _logger.exception('Custom API: error en update_customer - %s', str(e))
            response_data = _err_payload(f'Error interno: {str(e)}')
            _create_api_log(
                payload={'customer_code': code, 'body': body},
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=500)
