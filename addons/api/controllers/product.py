import json
import logging
import urllib.parse

from odoo import http
from odoo.http import request

from odoo.addons.api.services.product_code import find_product_by_code, totvs_product_code
from odoo.addons.api.services.partner_code import VENDOR, find_partner_by_code

_logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class ApiValidationError(Exception):
    """Error controlado para responder 422 sin ocultar el campo que fallo."""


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


def _model_available(env, model_name):
    try:
        env[model_name]
        return True
    except KeyError:
        return False


def _field_exists(model, field_name):
    return field_name in model._fields


def _selection_values(model, field_name):
    field = model._fields.get(field_name)
    if not field:
        return []
    selection = field.selection
    if callable(selection):
        selection = selection(model.env[model._name])
    return [key for key, _label in selection or []]


def _set_if_field(model, vals, field_name, value):
    if field_name in model._fields:
        vals[field_name] = value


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


def _resolve_category(env, category_name):
    if not category_name:
        return False

    ProductCategory = env['product.category']
    parts = [part.strip() for part in str(category_name).split('/') if part.strip()]
    if not parts:
        return False

    parent = False
    category = False
    for part in parts:
        domain = [('name', '=', part)]
        if parent:
            domain.append(('parent_id', '=', parent.id))
        else:
            domain.append(('parent_id', '=', False))
        category = ProductCategory.search(domain, limit=1)
        if not category:
            category = ProductCategory.create({
                'name': part,
                'parent_id': parent.id if parent else False,
            })
        parent = category
    return category.id if category else False


def _resolve_uom(env, uom_name):
    if not uom_name:
        return False
    Uom = env['uom.uom']
    uom = Uom.search([('name', '=', uom_name)], limit=1)
    if not uom:
        uom = Uom.search([('name', 'ilike', uom_name)], limit=1)
    if not uom:
        raise ApiValidationError("No se encontró la unidad de medida '%s'" % uom_name)
    return uom.id


def _resolve_taxes(env, tax_names, tax_use):
    if tax_names in (None, '', []):
        return []
    if isinstance(tax_names, str):
        tax_names = [tax_names]
    if not isinstance(tax_names, list):
        raise ApiValidationError('Los impuestos deben enviarse como string o array de strings')

    Tax = env['account.tax']
    tax_ids = []
    missing = []
    for tax_name in tax_names:
        name = str(tax_name).strip()
        if not name:
            continue
        domain = ['&', ('name', '=', name), ('type_tax_use', 'in', [tax_use, 'none'])]
        tax = Tax.search(domain, limit=1)
        if not tax:
            domain = ['&', ('name', 'ilike', name), ('type_tax_use', 'in', [tax_use, 'none'])]
            tax = Tax.search(domain, limit=1)
        if not tax:
            missing.append(name)
        else:
            tax_ids.append(tax.id)

    if missing:
        raise ApiValidationError(
            'No se encontraron impuestos de %s en Odoo: %s'
            % (tax_use, ', '.join(missing))
        )
    return tax_ids


def _resolve_unspsc(env, code):
    if not code or not _model_available(env, 'product.unspsc.code'):
        return False
    unspsc = env['product.unspsc.code'].search([('code', '=', code)], limit=1)
    return unspsc.id if unspsc else False


def _format_datetime(dt):
    if not dt:
        return None
    return dt.strftime('%Y-%m-%dT%H:%M:%S')


def _format_product(product):
    Product = product.env['product.template']

    def _value(field_name, default=None):
        if field_name not in Product._fields:
            return default
        value = product[field_name]
        if hasattr(value, 'ids'):
            return value
        return value if value not in (False, '') else default

    product_type = None
    if _field_exists(Product, 'detailed_type'):
        product_type = product.detailed_type
    elif _field_exists(Product, 'type'):
        product_type = product.type

    return {
        'idodoo': product.id,
        'product_name': product.name,
        'product_code': totvs_product_code(product) or None,
        'barcode': _value('barcode'),
        'internal_description': _value('description'),
        'sales_description': _value('description_sale'),
        'purchase_description': _value('description_purchase'),
        'product_type': product_type,
        'category_name': product.categ_id.complete_name if product.categ_id else None,
        'sales_uom_name': product.uom_id.name if product.uom_id else None,
        'purchase_uom_name': (
            product.uom_po_id.name
            if _field_exists(Product, 'uom_po_id') and product.uom_po_id
            else None
        ),
        'sales_price': product.list_price,
        'cost': product.standard_price,
        'sales_tax_names': [tax.name for tax in product.taxes_id],
        'purchase_tax_names': [tax.name for tax in product.supplier_taxes_id],
        'can_be_sold': product.sale_ok,
        'can_be_purchased': product.purchase_ok,
        'tracking': _value('tracking'),
        'unspsc_code': (
            product.unspsc_code_id.code
            if _field_exists(Product, 'unspsc_code_id') and product.unspsc_code_id
            else None
        ),
        'tax_object_code': _value('l10n_mx_edi_tax_object'),
        'active': product.active,
        'custom_CRM_product_code': _value('custom_CRM_product_code'),
        'custom_vendor_code': _value('custom_vendor_code'),
        'custom_vendor_product_code': _value('custom_vendor_product_code'),
        'custom_brand_code': _value('custom_brand_code'),
        'custom_brand_name': _value('custom_brand_name'),
        'custom_part_number': _value('custom_part_number'),
        'custom_vendor_cost_currency': _value('custom_vendor_cost_currency'),
        'custom_vendor_unit_cost': _value('custom_vendor_unit_cost'),
        'custom_vendor_lead_time_days': _value('custom_vendor_lead_time_days'),
        'custom_sku_status': _value('custom_sku_status'),
        'custom_duplicate_validation_key': _value('custom_duplicate_validation_key'),
        'custom_technical_sheet_status': _value('custom_technical_sheet_status'),
        'custom_technical_sheet_url': _value('custom_technical_sheet_url'),
        'create_date': _format_datetime(product.create_date),
        'write_date': _format_datetime(product.write_date),
    }


def _keep_sku_when_matched_by_CRM_code(product, code, vals):
    """Si el producto se localizó por CRMCode, el product_code recibido no
    es su SKU: no sobrescribir default_code con él."""
    if product.custom_CRM_product_code == code and product.default_code != code:
        vals.pop('default_code', None)


def _product_vals_from_body(env, body, require_name=True):
    Product = env['product.template']
    vals = {}

    product_name = str(body.get('product_name') or '').strip()
    product_code = str(body.get('product_code') or '').strip()

    if require_name and not product_name:
        raise ApiValidationError("El campo 'product_name' es obligatorio")
    if require_name and not product_code:
        raise ApiValidationError("El campo 'product_code' es obligatorio")

    if product_name:
        vals['name'] = product_name
    if product_code:
        _set_if_field(Product, vals, 'default_code', product_code)

    simple_fields = {
        'barcode': 'barcode',
        'internal_description': 'description',
        'sales_description': 'description_sale',
        'purchase_description': 'description_purchase',
        'sales_price': 'list_price',
        'cost': 'standard_price',
        'can_be_sold': 'sale_ok',
        'can_be_purchased': 'purchase_ok',
        'active': 'active',
        'tax_object_code': 'l10n_mx_edi_tax_object',
        'custom_CRM_product_code': 'custom_CRM_product_code',
        'custom_vendor_code': 'custom_vendor_code',
        'custom_vendor_product_code': 'custom_vendor_product_code',
        'custom_brand_code': 'custom_brand_code',
        'custom_brand_name': 'custom_brand_name',
        'custom_part_number': 'custom_part_number',
        'custom_vendor_cost_currency': 'custom_vendor_cost_currency',
        'custom_vendor_unit_cost': 'custom_vendor_unit_cost',
        'custom_vendor_lead_time_days': 'custom_vendor_lead_time_days',
        'custom_duplicate_validation_key': 'custom_duplicate_validation_key',
        'custom_technical_sheet_url': 'custom_technical_sheet_url',
    }
    for body_key, field_name in simple_fields.items():
        if body_key in body and field_name in Product._fields:
            vals[field_name] = body[body_key] if body[body_key] not in ('', None) else False

    if 'product_type' in body:
        type_field = 'detailed_type' if 'detailed_type' in Product._fields else 'type'
        _set_selection_if_field(Product, vals, type_field, body.get('product_type'))

    for body_key, field_name in {
        'tracking': 'tracking',
        'custom_sku_status': 'custom_sku_status',
        'custom_technical_sheet_status': 'custom_technical_sheet_status',
    }.items():
        if body_key in body:
            _set_selection_if_field(Product, vals, field_name, body.get(body_key))

    if 'category_name' in body:
        category_id = _resolve_category(env, body.get('category_name'))
        if category_id:
            vals['categ_id'] = category_id

    if 'sales_uom_name' in body:
        vals['uom_id'] = _resolve_uom(env, body.get('sales_uom_name'))
    if 'purchase_uom_name' in body and 'uom_po_id' in Product._fields:
        vals['uom_po_id'] = _resolve_uom(env, body.get('purchase_uom_name'))

    if 'sales_tax_names' in body:
        vals['taxes_id'] = [(6, 0, _resolve_taxes(env, body.get('sales_tax_names'), 'sale'))]
    if 'purchase_tax_names' in body:
        vals['supplier_taxes_id'] = [
            (6, 0, _resolve_taxes(env, body.get('purchase_tax_names'), 'purchase'))
        ]

    if 'unspsc_code' in body and 'unspsc_code_id' in Product._fields:
        vals['unspsc_code_id'] = _resolve_unspsc(env, body.get('unspsc_code')) or False

    return vals


def _sync_vendor_info(product, body):
    vendor_code = body.get('vendor_code') or body.get('custom_vendor_code')
    if not vendor_code:
        return

    env = product.env
    partner = find_partner_by_code(env['res.partner'], vendor_code, kind=VENDOR)
    if not partner:
        return

    if _field_exists(product, 'custom_vendor_id') and partner.custom_vendor_code:
        product.custom_vendor_id = partner

    SupplierInfo = env['product.supplierinfo']
    supplier = SupplierInfo.search([
        ('partner_id', '=', partner.id),
        ('product_tmpl_id', '=', product.id),
    ], limit=1)
    vals = {'partner_id': partner.id, 'product_tmpl_id': product.id}
    if 'custom_vendor_unit_cost' in body and 'price' in SupplierInfo._fields:
        vals['price'] = body.get('custom_vendor_unit_cost') or 0.0
    if 'custom_vendor_lead_time_days' in body and 'delay' in SupplierInfo._fields:
        vals['delay'] = body.get('custom_vendor_lead_time_days') or 0

    if supplier:
        supplier.write(vals)
    else:
        SupplierInfo.create(vals)


# ---------------------------------------------------------------------------
# Controlador
# ---------------------------------------------------------------------------


class ProductController(http.Controller):

    @http.route(
        '/api/v1/custom/product',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def upsert_product(self, **_kwargs):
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
                "El campo '%s' no debe enviarse al crear un producto (POST); Odoo asigna el "
                "idodoo internamente. Use PUT con 'idodoo' para actualizar un producto existente."
                % idodoo_key
            )
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=422)

        try:
            env = request.env(user=user_id)
            product_code = str(body.get('product_code') or '').strip()
            vals = _product_vals_from_body(env, body, require_name=True)

            Product = env['product.template'].with_context(active_test=False)
            product = find_product_by_code(Product, product_code)
            if product:
                _keep_sku_when_matched_by_CRM_code(product, product_code, vals)
                product.write(vals)
                action = 'actualizado'
            else:
                product = Product.create(vals)
                action = 'creado'

            _sync_vendor_info(product, body)
            _logger.info('Custom API: producto %s id=%s code=%s', action, product.id, product_code)

            response_data = _ok_payload(_format_product(product))
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data)

        except ApiValidationError as exc:
            response_data = _err_payload(str(exc))
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=422)
        except Exception as exc:
            _logger.exception('Custom API: error en upsert_product - %s', exc)
            response_data = _err_payload('Error interno: %s' % exc)
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=500)

    @http.route(
        '/api/v1/custom/product/<string:product_code>',
        type='http',
        auth='none',
        methods=['GET'],
        csrf=False,
        cors='*',
    )
    def get_product(self, product_code, **_kwargs):
        user_id = _authenticate()
        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(
                payload={'product_code': product_code},
                response_data=response_data,
                user_id=False,
            )
            return _json(response_data, status=401)

        code = urllib.parse.unquote(product_code or '').strip()
        if not code:
            response_data = _err_payload("El parámetro 'product_code' es obligatorio")
            _create_api_log(payload={'product_code': product_code}, response_data=response_data, user_id=user_id)
            return _json(response_data, status=400)

        env = request.env(user=user_id)
        product = find_product_by_code(
            env['product.template'].with_context(active_test=False), code,
        )
        if not product:
            response_data = _err_payload("No se encontró ningún producto con product_code '%s'" % code)
            _create_api_log(payload={'product_code': code}, response_data=response_data, user_id=user_id)
            return _json(response_data, status=404)

        response_data = _ok_payload(_format_product(product))
        _create_api_log(payload={'product_code': code}, response_data=response_data, user_id=user_id)
        return _json(response_data)

    @http.route(
        '/api/v1/custom/product/<string:product_code>',
        type='http',
        auth='none',
        methods=['PUT'],
        csrf=False,
        cors='*',
    )
    def update_product(self, product_code, **_kwargs):
        user_id = _authenticate()
        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(
                payload={'product_code': product_code},
                response_data=response_data,
                user_id=False,
            )
            return _json(response_data, status=401)

        body = _decode_json_body(user_id)
        if isinstance(body, dict) and body.get('success') is False:
            return _json(body, status=400)

        code = urllib.parse.unquote(product_code or '').strip()
        if not code:
            response_data = _err_payload("El parámetro 'product_code' es obligatorio")
            _create_api_log(
                payload={'product_code': product_code, 'body': body},
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

      
        body['product_code'] = code

        try:
            env = request.env(user=user_id)
            product = find_product_by_code(
                env['product.template'].with_context(active_test=False), code,
            )
            if not product:
                response_data = _err_payload("No se encontró ningún producto con product_code '%s'" % code)
                _create_api_log(
                    payload={'product_code': code, 'body': body},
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
                        payload={'product_code': code, 'body': body},
                        response_data=response_data,
                        user_id=user_id,
                    )
                    return _json(response_data, status=422)
                if idodoo_value != product.id:
                    response_data = _err_payload(
                        "El '%s' recibido (%s) no corresponde al producto localizado por "
                        "product_code '%s' (idodoo real: %s)"
                        % (idodoo_key, idodoo_value, code, product.id)
                    )
                    _create_api_log(
                        payload={'product_code': code, 'body': body},
                        response_data=response_data,
                        user_id=user_id,
                    )
                    return _json(response_data, status=422)

            vals = _product_vals_from_body(env, body, require_name=False)
            if not vals:
                response_data = _err_payload('No se recibió ningún campo válido para actualizar')
                _create_api_log(
                    payload={'product_code': code, 'body': body},
                    response_data=response_data,
                    user_id=user_id,
                )
                return _json(response_data, status=400)

            _keep_sku_when_matched_by_CRM_code(product, code, vals)
            product.write(vals)
            _sync_vendor_info(product, body)

            response_data = _ok_payload(_format_product(product))
            _create_api_log(
                payload={'product_code': code, 'body': body},
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data)

        except ApiValidationError as exc:
            response_data = _err_payload(str(exc))
            _create_api_log(
                payload={'product_code': code, 'body': body},
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=422)
        except Exception as exc:
            _logger.exception('Custom API: error en update_product - %s', exc)
            response_data = _err_payload('Error interno: %s' % exc)
            _create_api_log(
                payload={'product_code': code, 'body': body},
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=500)
