import json
import logging
import urllib.parse

from odoo import http
from odoo.http import request

_logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class ApiValidationError(Exception):
    """Error controlado para responder 422."""


_IDODOO_BODY_KEYS = ('idodoo', 'IDODOO', 'id_odoo', 'IdOdoo')


def _find_idodoo_key(body):
    for key in _IDODOO_BODY_KEYS:
        if key in body:
            return key
    return None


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
            custom_request={
                'headers': _get_request_headers(),
                'payload': payload or {},
            },
            custom_response=response_data or {},
            custom_user_id=user_id or False,
        )
    except Exception as exc:
        _logger.warning('Custom API: error creating custom.log - %s', exc)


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
                ),
            },
            response_data=response_data,
            user_id=user_id,
        )
        return response_data


def _selection_values(model, field_name):
    field = model._fields.get(field_name)
    if not field:
        return []
    selection = field.selection
    if callable(selection):
        selection = selection(model.env[model._name])
    return [key for key, _label in selection or []]


def _set_selection_if_field(model, vals, field_name, value):
    if field_name not in model._fields or value in (None, ''):
        return
    value = str(value)
    allowed = _selection_values(model, field_name)
    if allowed and value not in allowed:
        raise ApiValidationError(
            "Valor inválido para '%s': '%s'. Valores permitidos: %s"
            % (field_name, value, ', '.join(allowed))
        )
    vals[field_name] = value


def _resolve_company(env, company_code):
    if not company_code:
        raise ApiValidationError("El campo 'company_code' es obligatorio")

    Company = env['res.company']
    code = str(company_code).strip()
    # TOTVS envía el RFC de la compañía (ej. DCE100226632) como company_code;
    # se busca primero por vat y, si no hay match, por nombre (compatibilidad).
    company = Company.search([('vat', '=', code)], limit=1)
    if not company:
        company = Company.search([('name', '=', code)], limit=1)
    if not company:
        company = Company.search([('name', 'ilike', code)], limit=1)
    if not company and code.isdigit():
        company = Company.browse(int(code)).exists()
    if not company:
        raise ApiValidationError("No se encontró compañía en Odoo para company_code '%s'" % code)
    return company


def _resolve_partner(env, address_code):
    if not address_code:
        return False
    partner = env['res.partner'].search([('ref', '=', address_code)], limit=1)
    if not partner:
        partner = env['res.partner'].search([('name', '=', address_code)], limit=1)
    return partner.id if partner else False


def _format_datetime(dt):
    if not dt:
        return None
    return dt.strftime('%Y-%m-%dT%H:%M:%S')


def _format_warehouse(warehouse):
    Warehouse = warehouse.env['stock.warehouse']

    def _value(field_name, default=None):
        if field_name not in Warehouse._fields:
            return default
        value = warehouse[field_name]
        if hasattr(value, 'ids'):
            return value
        return value if value not in (False, '') else default

    return {
        'idodoo': warehouse.id,
        'warehouse_name': warehouse.name,
        'warehouse_code': warehouse.code,
        'company_code': warehouse.company_id.name if warehouse.company_id else None,
        'address_code': warehouse.partner_id.ref if warehouse.partner_id else None,
        'active': warehouse.active if 'active' in Warehouse._fields else True,
        'custom_warehouse_erp_code': _value('custom_warehouse_erp_code'),
        'custom_warehouse_type': _value('custom_warehouse_type'),
        'custom_region': _value('custom_region'),
        'custom_crm_visibility': _value('custom_crm_visibility', False),
        'create_date': _format_datetime(warehouse.create_date),
        'write_date': _format_datetime(warehouse.write_date),
    }


def _warehouse_vals_from_body(env, body, require_name=True):
    Warehouse = env['stock.warehouse']
    vals = {}

    warehouse_name = str(body.get('warehouse_name') or '').strip()
    warehouse_code = str(body.get('warehouse_code') or '').strip()

    if require_name and not warehouse_name:
        raise ApiValidationError("El campo 'warehouse_name' es obligatorio")
   

    if warehouse_name:
        vals['name'] = warehouse_name
  
    if 'company_code' in body:
        vals['company_id'] = _resolve_company(env, body.get('company_code')).id
    elif require_name:
        raise ApiValidationError("El campo 'company_code' es obligatorio")

    if 'address_code' in body and 'partner_id' in Warehouse._fields:
        vals['partner_id'] = _resolve_partner(env, body.get('address_code')) or False

    for body_key, field_name in {
        'active': 'active',
        'custom_warehouse_erp_code': 'custom_warehouse_erp_code',
        'custom_region': 'custom_region',
        'custom_crm_visibility': 'custom_crm_visibility',
    }.items():
        if body_key in body and field_name in Warehouse._fields:
            vals[field_name] = body[body_key] if body[body_key] not in ('', None) else False

    if 'custom_warehouse_type' in body:
        _set_selection_if_field(
            Warehouse,
            vals,
            'custom_warehouse_type',
            body.get('custom_warehouse_type'),
        )

    return vals


def _diff_vals(record, vals):
    """Conserva solo los campos cuyo valor difiere del actual.

    Evita escrituras "no-op" (p.ej. active=True cuando ya es True) que
    disparan lógica interna de stock.warehouse/stock.picking.type -como el
    archivado de tipos de operación- innecesariamente. Un cambio real de
    'active' sigue llegando a write() y respeta la validación nativa de
    Odoo que bloquea archivar un almacén con transferencias pendientes.
    """
    diff = {}
    for field_name, new_value in vals.items():
        field = record._fields.get(field_name)
        current_value = record[field_name]
        if field and field.type == 'many2one':
            current_value = current_value.id if current_value else False
        if current_value != new_value:
            diff[field_name] = new_value
    return diff


# ---------------------------------------------------------------------------
# Controlador
# ---------------------------------------------------------------------------


class WarehouseController(http.Controller):

    @http.route(
        '/api/v1/custom/warehouse',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def upsert_warehouse(self, **_kwargs):
        user_id = _authenticate()
        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(payload={}, response_data=response_data, user_id=False)
            return _json(response_data, status=401)

        body = _decode_json_body(user_id)
        if isinstance(body, dict) and body.get('success') is False:
            return _json(body, status=400)

        idodoo_key = _find_idodoo_key(body)
        if idodoo_key is not None:
            response_data = _err_payload(
                "El campo '%s' no debe enviarse al crear un almacén (POST); Odoo asigna el "
                "idodoo internamente. Use PUT con 'idodoo' para actualizar un almacén existente."
                % idodoo_key
            )
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=422)

        try:
            env = request.env(user=user_id)
            warehouse_code = str(body.get('warehouse_code') or '').strip()
            vals = _warehouse_vals_from_body(env, body, require_name=True)

            Warehouse = env['stock.warehouse'].with_context(active_test=False)
            warehouse = Warehouse.search([('code', '=', warehouse_code)], limit=1)
            if warehouse:
                changed_vals = _diff_vals(warehouse, vals)
                if changed_vals:
                    warehouse.write(changed_vals)
                action = 'actualizado'
            else:
                warehouse = Warehouse.create(vals)
                action = 'creado'

            _logger.info(
                'Custom API: almacén %s id=%s code=%s',
                action,
                warehouse.id,
                warehouse_code,
            )

            response_data = _ok_payload(_format_warehouse(warehouse))
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data)

        except ApiValidationError as exc:
            response_data = _err_payload(str(exc))
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=422)
        except Exception as exc:
            _logger.exception('Custom API: error en upsert_warehouse - %s', exc)
            response_data = _err_payload('Error interno: %s' % exc)
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=500)

    @http.route(
        '/api/v1/custom/warehouse/<string:warehouse_code>',
        type='http',
        auth='none',
        methods=['GET'],
        csrf=False,
        cors='*',
    )
    def get_warehouse(self, warehouse_code, **_kwargs):
        user_id = _authenticate()
        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(
                payload={'warehouse_code': warehouse_code},
                response_data=response_data,
                user_id=False,
            )
            return _json(response_data, status=401)

        code = urllib.parse.unquote(warehouse_code or '').strip()
        if not code:
            response_data = _err_payload("El parámetro 'warehouse_code' es obligatorio")
            _create_api_log(payload={'warehouse_code': warehouse_code}, response_data=response_data, user_id=user_id)
            return _json(response_data, status=400)

        env = request.env(user=user_id)
        warehouse = env['stock.warehouse'].with_context(active_test=False).search(
            [('code', '=', code)],
            limit=1,
        )
        if not warehouse:
            response_data = _err_payload("No se encontró ningún almacén con warehouse_code '%s'" % code)
            _create_api_log(payload={'warehouse_code': code}, response_data=response_data, user_id=user_id)
            return _json(response_data, status=404)

        response_data = _ok_payload(_format_warehouse(warehouse))
        _create_api_log(payload={'warehouse_code': code}, response_data=response_data, user_id=user_id)
        return _json(response_data)

    @http.route(
        '/api/v1/custom/warehouse/<string:warehouse_code>',
        type='http',
        auth='none',
        methods=['PUT'],
        csrf=False,
        cors='*',
    )
    def update_warehouse(self, warehouse_code, **_kwargs):
        user_id = _authenticate()
        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(
                payload={'warehouse_code': warehouse_code},
                response_data=response_data,
                user_id=False,
            )
            return _json(response_data, status=401)

        body = _decode_json_body(user_id)
        if isinstance(body, dict) and body.get('success') is False:
            return _json(body, status=400)

        code = urllib.parse.unquote(warehouse_code or '').strip()
        if not code:
            response_data = _err_payload("El parámetro 'warehouse_code' es obligatorio")
            _create_api_log(
                payload={'warehouse_code': warehouse_code, 'body': body},
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)



        try:
            env = request.env(user=user_id)
            warehouse = env['stock.warehouse'].with_context(active_test=False).search(
                [('code', '=', code)],
                limit=1,
            )
            if not warehouse:
                response_data = _err_payload("No se encontró ningún almacén con warehouse_code '%s'" % code)
                _create_api_log(
                    payload={'warehouse_code': code, 'body': body},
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
                        payload={'warehouse_code': code, 'body': body},
                        response_data=response_data,
                        user_id=user_id,
                    )
                    return _json(response_data, status=422)
                if idodoo_value != warehouse.id:
                    response_data = _err_payload(
                        "El '%s' recibido (%s) no corresponde al almacén localizado por "
                        "warehouse_code '%s' (idodoo real: %s)"
                        % (idodoo_key, idodoo_value, code, warehouse.id)
                    )
                    _create_api_log(
                        payload={'warehouse_code': code, 'body': body},
                        response_data=response_data,
                        user_id=user_id,
                    )
                    return _json(response_data, status=422)

            vals = _warehouse_vals_from_body(env, body, require_name=False)
            if not vals:
                response_data = _err_payload('No se recibió ningún campo válido para actualizar')
                _create_api_log(
                    payload={'warehouse_code': code, 'body': body},
                    response_data=response_data,
                    user_id=user_id,
                )
                return _json(response_data, status=400)

            changed_vals = _diff_vals(warehouse, vals)
            if changed_vals:
                warehouse.write(changed_vals)

            response_data = _ok_payload(_format_warehouse(warehouse))
            _create_api_log(
                payload={'warehouse_code': code, 'body': body},
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data)

        except ApiValidationError as exc:
            response_data = _err_payload(str(exc))
            _create_api_log(
                payload={'warehouse_code': code, 'body': body},
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=422)
        except Exception as exc:
            _logger.exception('Custom API: error en update_warehouse - %s', exc)
            response_data = _err_payload('Error interno: %s' % exc)
            _create_api_log(
                payload={'warehouse_code': code, 'body': body},
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=500)
