
import json
import logging
from datetime import datetime

from odoo import http
from odoo.http import request

from odoo.addons.api.services.product_code import find_product_by_code, totvs_product_code

_logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers base API
# ---------------------------------------------------------------------------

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
        json.dumps(data, ensure_ascii=False, default=str),
        headers=[('Content-Type', 'application/json; charset=utf-8')],
        status=status,
    )


def _ok_payload(data):
    return {'success': True, 'data': data, 'error': None}


def _err_payload(msg, data=None):
    return {'success': False, 'data': data, 'error': msg}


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


def _get_value(data, *keys, default=None):
    """Obtiene valores aceptando nombres TOTVS, snake_case y case-insensitive."""
    if not isinstance(data, dict):
        return default

    for key in keys:
        if key in data:
            return data.get(key)

    lower_map = {str(k).lower(): k for k in data.keys()}
    for key in keys:
        real_key = lower_map.get(str(key).lower())
        if real_key is not None:
            return data.get(real_key)

    return default


def _has_value(value):
    return value is not None and str(value).strip() != ''


def _to_float(value, default=0.0):
    if value is None or str(value).strip() == '':
        return default
    try:
        return float(value)
    except Exception:
        return default


def _parse_date(value):
    if not _has_value(value):
        return False
    value = str(value).strip()
    for fmt in ('%Y-%m-%d', '%d/%m/%Y', '%Y/%m/%d'):
        try:
            return datetime.strptime(value, fmt).date()
        except Exception:
            continue
    return False


def _set_first_existing(vals, record, field_names, value):
    if not _has_value(value):
        return False
    for field_name in field_names:
        if field_name in record._fields:
            vals[field_name] = value
            return field_name
    return False


# ---------------------------------------------------------------------------
# Resolución de registros
# ---------------------------------------------------------------------------

def _resolve_sale_order(env, body):
    id_odoo = _get_value(
        body,
        'IDODOO', 'IDOODOO', 'id_odoo', 'id_odoo_venta', 'sale_order_id', 'order_id'
    )

    # Compatibilidad: si por error viene IDODOO dentro del primer item, también lo toma.
    if not _has_value(id_odoo):
        items = _get_items(body)
        if items:
            id_odoo = _get_value(
                items[0],
                'IDODOO', 'IDOODOO', 'id_odoo', 'id_odoo_venta', 'sale_order_id', 'order_id'
            )

    if not _has_value(id_odoo):
        raise ValueError("El campo 'IDODOO' es obligatorio y debe ser el ID de la venta en Odoo")

    try:
        order_id = int(id_odoo)
    except Exception:
        raise ValueError("El campo 'IDODOO' debe ser numérico")

    order = env['sale.order'].sudo().browse(order_id)
    if not order.exists():
        raise LookupError("No se encontró una venta con IDODOO='%s'" % id_odoo)

    return order


def _resolve_picking(env, order):
    Picking = env['stock.picking'].sudo()

    picking = Picking.search([
        ('sale_id', '=', order.id),
        ('picking_type_code', '=', 'outgoing'),
        ('state', 'not in', ['done', 'cancel']),
    ], order='id asc', limit=1)

    if picking:
        return picking

    picking = Picking.search([
        ('sale_id', '=', order.id),
        ('picking_type_code', '=', 'outgoing'),
    ], order='id asc', limit=1)

    if picking:
        return picking

    picking = Picking.search([
        ('origin', '=', order.name),
        ('picking_type_code', '=', 'outgoing'),
        ('state', 'not in', ['done', 'cancel']),
    ], order='id asc', limit=1)

    if picking:
        return picking

    picking = Picking.search([
        ('origin', '=', order.name),
        ('picking_type_code', '=', 'outgoing'),
    ], order='id asc', limit=1)

    if not picking:
        raise LookupError("No se encontró una entrega asociada a la venta '%s'" % order.name)

    return picking


def _resolve_product(env, item):
    producto = _get_value(item, 'Producto', 'producto', 'product_id', 'id_producto')
    sku = _get_value(item, 'Sku', 'SKU', 'sku', 'codigo_producto', 'product_code')

    Product = env['product.product'].sudo()
    Template = env['product.template'].sudo()

    if _has_value(producto):
        try:
            product = Product.browse(int(producto))
            if product.exists():
                return product

            tmpl = Template.browse(int(producto))
            if tmpl.exists() and tmpl.product_variant_id:
                return tmpl.product_variant_id
        except Exception:
            pass

    if _has_value(sku):
        sku = str(sku).strip()

        # 1. Buscar primero por SKU / código estándar
        product = find_product_by_code(Product, sku)
        if product:
            return product

        tmpl = find_product_by_code(Template, sku)
        if tmpl and tmpl.product_variant_id:
            return tmpl.product_variant_id

        # 2. Si no existe por SKU, buscar por custom_CRM_product_code
        if 'custom_CRM_product_code' in Product._fields:
            product = Product.search([
                ('custom_CRM_product_code', '=', sku)
            ], limit=1)

            if product:
                return product

        if 'custom_CRM_product_code' in Template._fields:
            tmpl = Template.search([
                ('custom_CRM_product_code', '=', sku)
            ], limit=1)

            if tmpl and tmpl.product_variant_id:
                return tmpl.product_variant_id

    raise LookupError(
        "No se encontró producto por Producto='%s', Sku='%s' ni custom_CRM_product_code='%s'"
        % (producto or '', sku or '', sku or '')
    )

def _resolve_location(env, almacen):
    if not _has_value(almacen):
        return False

    almacen = str(almacen).strip()
    Location = env['stock.location'].sudo()

    domain = ['|', ('complete_name', '=', almacen), ('name', '=', almacen)]
    location = Location.search(domain, limit=1)
    return location or False


def _resolve_lot(env, product, picking, lot_or_serial):
    if not _has_value(lot_or_serial):
        return False

    lot_or_serial = str(lot_or_serial).strip()
    Lot = env['stock.lot'].sudo()

    lot = Lot.search([
        ('name', '=', lot_or_serial),
        ('product_id', '=', product.id),
    ], limit=1)

    if lot:
        return lot

    # Si el producto está rastreado y no existe el lote/serie, se crea para permitir asignarlo.
    if getattr(product, 'tracking', 'none') != 'none':
        vals = {
            'name': lot_or_serial,
            'product_id': product.id,
        }
        if 'company_id' in Lot._fields and picking.company_id:
            vals['company_id'] = picking.company_id.id
        return Lot.create(vals)

    return False


def _get_items(body):
    items = _get_value(body, 'items', 'Items', 'ITEMS', 'lines', 'Lineas', 'lineas')
    if items is None:
        return []
    if isinstance(items, list):
        return items
    return []


# ---------------------------------------------------------------------------
# Escritura en picking y líneas
# ---------------------------------------------------------------------------

def _write_picking_header(picking, order, body):
    folio = _get_value(body, 'FolioRemision', 'folio_remision', 'folioRemision')
    fecha = _get_value(body, 'FechaRemision', 'fecha_remision', 'fechaRemision')
    serie = _get_value(body, 'SerieRemision', 'serie_remision', 'serieRemision')
    usuario = _get_value(body, 'Usuario', 'usuario')

    vals = {}

    _set_first_existing(vals, picking, [
        'custom_delivery_number',
        'custom_folio_remision',
        'x_folio_remision',
        'x_folio_remision_venta',
    ], folio)

    _set_first_existing(vals, picking, [
        'custom_sales_order_number',
        'x_sales_order_number',
        'x_pedido_venta',
    ], order.name)

    _set_first_existing(vals, picking, [
        'custom_serie_remision',
        'custom_remision_serie',
        'x_serie_remision',
        'x_serie_remision_venta',
    ], serie)

    _set_first_existing(vals, picking, [
        'custom_remision_user',
        'custom_usuario_remision',
        'x_usuario_remision',
    ], usuario)

    parsed_date = _parse_date(fecha)
    if parsed_date:
        _set_first_existing(vals, picking, [
            'custom_remision_date',
            'custom_fecha_remision',
            'x_fecha_remision',
            'x_fecha_remision_venta',
        ], parsed_date)

        # FechaRemision también se refleja en los campos nativos de Odoo
        # "Fecha programada" (scheduled_date) y "Fecha efectiva" (date_done)
        # del picking, para que el inventario quede alineado con la fecha
        # real de remisión que envía TOTVS.
        scheduled_datetime = datetime.combine(parsed_date, datetime.min.time())
        if 'scheduled_date' in picking._fields:
            vals['scheduled_date'] = scheduled_datetime
        if 'date_done' in picking._fields:
            vals['date_done'] = scheduled_datetime

    if vals:
        picking.write(vals)

    if _has_value(usuario):
        picking.message_post(body='Remisionado por: %s' % usuario)

    return vals


def _find_or_create_move_line(env, picking, product):
    MoveLine = env['stock.move.line'].sudo()

    move_line = MoveLine.search([
        ('picking_id', '=', picking.id),
        ('product_id', '=', product.id),
    ], order='id asc', limit=1)

    if move_line:
        return move_line

    moves = picking.move_ids.filtered(lambda m: m.product_id.id == product.id)
    if not moves and hasattr(picking, 'move_ids_without_package'):
        moves = picking.move_ids_without_package.filtered(lambda m: m.product_id.id == product.id)

    move = moves[:1]
    if not move:
        raise LookupError(
            "El producto '%s' no tiene movimiento en la entrega '%s'" % (product.display_name, picking.name)
        )

    vals = {
        'picking_id': picking.id,
        'move_id': move.id,
        'product_id': product.id,
        'product_uom_id': move.product_uom.id or product.uom_id.id,
        'location_id': picking.location_id.id,
        'location_dest_id': picking.location_dest_id.id,
    }
    if 'company_id' in MoveLine._fields and picking.company_id:
        vals['company_id'] = picking.company_id.id

    return MoveLine.create(vals)


def _write_move_line(env, picking, item, item_index):
    product = _resolve_product(env, item)
    move_line = _find_or_create_move_line(env, picking, product)

    cantidad = _to_float(_get_value(item, 'Cantidad', 'cantidad', 'quantity'), default=0.0)
    lote = _get_value(item, 'Lote', 'lote', 'lot')
    serie = _get_value(item, 'Serie', 'serie', 'serial')
    almacen = _get_value(item, 'Almacen', 'almacen', 'warehouse', 'location')
    observacion = _get_value(item, 'Observacion', 'observacion', 'note')

    lot_or_serial = False
    if getattr(product, 'tracking', 'none') == 'serial':
        lot_or_serial = serie or lote
        if _has_value(lot_or_serial) and cantidad not in (0.0, 1.0):
            raise ValueError(
                "El producto '%s' está rastreado por serie; debe enviarse una línea por serie con Cantidad=1" % product.display_name
            )
    else:
        lot_or_serial = lote or serie

    vals = {}

    if 'quantity' in move_line._fields:
        vals['quantity'] = cantidad
    elif 'qty_done' in move_line._fields:
        vals['qty_done'] = cantidad
    else:
        raise ValueError("No se encontró campo quantity/qty_done en stock.move.line")

    lot = _resolve_lot(env, product, picking, lot_or_serial)
    if lot and 'lot_id' in move_line._fields:
        vals['lot_id'] = lot.id

    location = _resolve_location(env, almacen)
    if location and 'location_id' in move_line._fields:
        vals['location_id'] = location.id

    _set_first_existing(vals, move_line, [
        'custom_observacion_remision',
        'x_observacion_remision',
        'custom_remission_note',
    ], observacion)

    move_line.write(vals)

    return {
        'item_index': item_index,
        'successful': True,
        'product_id': product.id,
        'product_code': totvs_product_code(product),
        'quantity': cantidad,
        'lot_or_serial': lot_or_serial or None,
        'move_line_id': move_line.id,
        'error': None,
    }


# ---------------------------------------------------------------------------
# Controller
# ---------------------------------------------------------------------------

class RemissionController(http.Controller):

    @http.route(
        '/api/v1/custom/remission',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def upsert_remission(self, **_kwargs):
        user_id = _authenticate()

        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(payload={}, response_data=response_data)
            return _json(response_data, status=401)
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

        try:
            folio = _get_value(body, 'FolioRemision', 'folio_remision', 'folioRemision')
            if not _has_value(folio):
                response_data = _err_payload("El campo 'FolioRemision' es obligatorio")
                _create_api_log(payload=body, response_data=response_data, user_id=user_id)
                return _json(response_data, status=400)

            items = _get_items(body)
            if not items:
                response_data = _err_payload("El campo 'items' es obligatorio y debe ser una lista no vacía")
                _create_api_log(payload=body, response_data=response_data, user_id=user_id)
                return _json(response_data, status=400)

            env = request.env
            order = _resolve_sale_order(env, body)
            picking = _resolve_picking(env, order)

            header_written = _write_picking_header(picking, order, body)

            line_results = []
            lines_processed = 0
            lines_failed = 0

            for index, item in enumerate(items):
                try:
                    result = _write_move_line(env, picking, item, index)
                    line_results.append(result)
                    lines_processed += 1
                except Exception as line_error:
                    lines_failed += 1
                    line_results.append({
                        'item_index': index,
                        'successful': False,
                        'product_id': _get_value(item, 'Producto', 'producto', 'product_id'),
                        'sku': _get_value(item, 'Sku', 'SKU', 'sku', 'product_code'),
                        'quantity': _get_value(item, 'Cantidad', 'cantidad', 'quantity'),
                        'error': str(line_error),
                    })

           # Si todas las líneas fueron correctas
            if not lines_failed:
                picking.move_line_ids.write({
                    'state': 'done',
                })

                picking.move_ids.write({
                    'state': 'done',
                })

                picking.write({
                    'state': 'done',
                })

            data = {
                'folio_remision': folio,
                'sale_order_id': order.id,
                'sale_order_number': order.name,
                'picking_id': picking.id,
                'picking_name': picking.name,
                'header_written': header_written,
                'lines_received': len(items),
                'lines_processed': lines_processed,
                'lines_failed': lines_failed,
                'line_results': line_results,
            }

            if lines_failed:
                response_data = _err_payload('La remisión fue localizada, pero una o más líneas no pudieron procesarse', data=data)
                _create_api_log(payload=body, response_data=response_data, user_id=user_id)
                return _json(response_data, status=422)

            response_data = _ok_payload(data)
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data)

        except LookupError as e:
            response_data = _err_payload(str(e))
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=404)

        except ValueError as e:
            response_data = _err_payload(str(e))
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=400)

        except Exception as e:
            _logger.error('POST /remission error: %s', str(e), exc_info=True)
            response_data = _err_payload('Error interno: %s' % str(e))
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=500)
