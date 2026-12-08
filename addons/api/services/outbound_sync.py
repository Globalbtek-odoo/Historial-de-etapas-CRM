import json
import logging
import unicodedata

from odoo import fields as odoo_fields

from . import erp_client
from .product_code import totvs_product_code

_logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Bookkeeping de última sincronización (custom.outbound.sync)
# ---------------------------------------------------------------------------

def get_last_sync(env, connection_name):
    try:
        sync = env['custom.outbound.sync'].sudo().search(
            [('connection_name', '=', connection_name)],
            limit=1
        )
        return sync.last_sync_date if sync else None
    except Exception:
        return None


def get_or_create_sync_record(env, connection_name):
    """
    Devuelve (creando si hace falta) el registro custom.outbound.sync de una
    conexión. Sirve como "record" por defecto para call_erp() en conexiones
    que no tienen un registro de negocio propio al que colgar el log del
    chatter (ej. Conexión 13: se dispara desde un name_search() de un
    Many2one, sin una línea de pedido concreta a la mano).
    """
    Sync = env['custom.outbound.sync'].sudo()
    sync = Sync.search([('connection_name', '=', connection_name)], limit=1)
    if not sync:
        sync = Sync.create({'connection_name': connection_name})
    return sync


def save_sync(env, connection_name, status, sent, processed=0):
    try:
        vals = {
            'last_sync_date': odoo_fields.Datetime.now(),
            'last_status': status,
            'records_sent': sent,
            'records_processed': processed,
        }

        sync = env['custom.outbound.sync'].sudo().search(
            [('connection_name', '=', connection_name)],
            limit=1
        )

        if sync:
            sync.write(vals)
        else:
            vals['connection_name'] = connection_name
            env['custom.outbound.sync'].sudo().create(vals)

    except Exception as exc:
        _logger.warning(
            'outbound_sync: no se pudo actualizar sync log para %s: %s',
            connection_name,
            exc
        )


# ---------------------------------------------------------------------------
# Serializadores (payload que se manda a TOTVS)
# ---------------------------------------------------------------------------

def _get_totvs_filial_code(env):
    return env['ir.config_parameter'].sudo().get_param('custom_crm_totvs.totvs_filial_code') or None


def _get_totvs_default_location_code(env):
    return env['ir.config_parameter'].sudo().get_param(
        'custom_crm_totvs.totvs_default_location_code'
    ) or None


# Tamaño del campo de descripción en TOTVS (SB1.B1_DESC), confirmado por
# CRM el 2026-12-02. TOTVS lo mide en bytes UTF-8, no en caracteres: con
# acentos/ñ (2 bytes cada uno) un texto de 95 caracteres no cabe y TOTVS
# responde "Valor atribuido difiere del tamaño del campo".
B1_DESC_MAX_BYTES = 95


def _truncate_utf8_bytes(text, max_bytes):
    """Recorta text para que ocupe como máximo max_bytes en UTF-8, sin
    partir un carácter a la mitad."""
    return (text or '').encode('utf-8')[:max_bytes].decode('utf-8', errors='ignore')


def serialize_product(product, product_code=None):
    """
    Conexiones 39/40 — ProductDto (v1.json /api/Totvs/Odoo/product/{product_code}).

    Los campos custom_* se envían directamente; TOTVS Protheus usa B1_ internamente
    pero el middleware acepta el formato Odoo de v1.json.
    """
    env = product.env

    # Las líneas de venta trabajan con product.product, mientras la
    # integración guarda el código TOTVS en product.template. En productos de
    # una sola variante normalmente coinciden, pero no debemos asumirlo.
    if not product_code:
        product_code = product.default_code
    if not product_code and 'product_variant_ids' in product._fields:
        variant = product.product_variant_ids.filtered(
            lambda item: bool(item.default_code)
        )[:1]
        product_code = variant.default_code if variant else ''
    # B1_COD/product_code: CRMCode si el producto ya tiene alta en TOTVS
    # (Conexión 39); en el alta (Conexión 40) todavía no existe y va el SKU.
    sku = product_code
    product_code = product.custom_CRM_product_code or sku

    def field_value(field_name, default=None):
        """Lee campos opcionales sin romper por diferencias entre versiones."""
        return product[field_name] if field_name in product._fields else default

    sales_uom = field_value('uom_id')
    # uom_po_id ya no está disponible en todas las instalaciones de Odoo 19.
    # Cuando no existe, la unidad de compra es la misma unidad principal.
    purchase_uom = field_value('uom_po_id') or sales_uom

    purchase_description = (
        field_value('description_purchase')
        or field_value('description_pickingin')
        or field_value('description_pickingout')
    )

    currency = field_value('currency_id') or product.env.company.currency_id

    unspsc_code = None
    if 'unspsc_code_id' in product._fields and product.unspsc_code_id:
        unspsc_code = product.unspsc_code_id.code or None

    vendor_unit_cost = None
    if 'custom_vendor_unit_cost' in product._fields:
        vendor_unit_cost = product.custom_vendor_unit_cost or None

    product_type = field_value('type', 'consu') or 'consu'
    tracking = field_value('tracking', 'none') or 'none'
    totvs_tracking_map = {'none': 'N', 'lot': 'L', 'serial': 'S'}
    b1_rastro = totvs_tracking_map.get(tracking, 'N')
    tes_te = field_value('custom_tes_group_te_id')
    tes_ts = field_value('custom_tes_group_ts_id')
    warehouse_code = None
    if 'custom_warehouse_id' in product._fields and product.custom_warehouse_id:
        warehouse_code = product.custom_warehouse_id.code or None
    if not warehouse_code:
        warehouse_code = env['ir.config_parameter'].sudo().get_param(
            'custom_crm_totvs.totvs_default_location_code'
        )
    return {
        # B1_COD es el único campo requerido por TotvsProductUpdateDto (conexión 39)
        # y, junto con B1_TIPO/B1_UM/B1_LOCPAD/B1_TE/B1_TS/B1_RASTRO/B1_LOCALIZ/
        # B1_PRODSAT/B1_DESC/B1_IDODO, también por TotvsProductUpsertDto
        # (conexión 40, requirements/v1.yaml).
        # Sin B1_COD el middleware rechaza la petición con 400 "The B1Cod field is required."
        'B1_COD': product_code or '',
        # B1_XSKU es el SKU de Odoo. El DTO en vivo al 2026-10-02 aún no
        # lista B1_XSKU/B1_XGRP (el middleware los ignora hasta desplegarlos).
        'B1_XSKU': sku or '',
        'B1_XGRP': field_value('custom_product_group') or None,
        'B1_DESC': _truncate_utf8_bytes(product.name, B1_DESC_MAX_BYTES),
        'B1_TIPO': 'SV' if product_type == 'service' else 'PA',
        'B1_UM': sales_uom.name if sales_uom else 'PZ',
        'B1_IDODO': str(product.id),
        'B1_RASTRO': b1_rastro,
        'B1_LOCALIZ': 'S' if tracking != 'none' else 'N',
        'B1_PRODSAT': unspsc_code or '01010101',
        'B1_PV1': product.list_price,
        # B1_CONTA: cuenta contable fija solicitada por CRM para alta (40) y
        # modificación (39) de SKU.
        'B1_CONTA': '11121001',
        # B1_LOCPAD: parámetro de sistema "custom_crm_totvs.totvs_default_location_code"
        # (Ajustes > Configuración General > Conexiones TOTVS). B1_TE/B1_TS salen de
        # los campos "TES Entrada"/"TES Salida" del producto — TOTVS los exige a los
        # dos llenos siempre, no solo el que aplique según el tipo de movimiento.
        'B1_LOCPAD': warehouse_code or '',
        'product_name': product.name or '',
        'product_code': product_code or '',
        'barcode': field_value('barcode') or None,
        'internal_description': field_value('description') or None,
        'sales_description': field_value('description_sale') or None,
        'purchase_description': purchase_description or None,
        'product_type': product_type,
        'category_name': product.categ_id.complete_name if product.categ_id else '',
        'sales_uom_name': sales_uom.name if sales_uom else '',
        'purchase_uom_name': purchase_uom.name if purchase_uom else '',
        'sales_price': product.list_price,
        'cost': product.standard_price,
        'currency_code': currency.name if currency else 'MXN',
        'sales_tax_names': (
            field_value('taxes_id').mapped('name')
            if field_value('taxes_id') else []
        ),
        'purchase_tax_names': (
            field_value('supplier_taxes_id').mapped('name')
            if field_value('supplier_taxes_id') else []
        ),
        'can_be_sold': product.sale_ok,
        'can_be_purchased': product.purchase_ok,
        'vendor_code': product.custom_vendor_code if 'custom_vendor_code' in product._fields else None,
        'tracking': tracking,
        'company_code': _get_totvs_filial_code(env),
        'unspsc_code': unspsc_code,
        'tax_object_code': None,
        'active': product.active,
        'custom_CRM_product_code': product.custom_CRM_product_code or '',
        'custom_vendor_code': product.custom_vendor_code if 'custom_vendor_code' in product._fields else '',
        'custom_vendor_product_code': product.custom_vendor_product_code or '',
        'custom_brand_code': None,
        'custom_brand_name': product.custom_brand_name or '',
        'custom_part_number': product.custom_part_number or '',
        'custom_vendor_cost_currency': 'MXN',
        'custom_vendor_unit_cost': vendor_unit_cost,
        'custom_vendor_lead_time_days': None,
        'custom_sku_status': product.custom_status or '',
        'custom_duplicate_validation_key': None,
        'custom_technical_sheet_status': None,
        'custom_technical_sheet_url': None,
        'B1_TE': tes_te.custom_tes_code if tes_te else '',
        'B1_TS': tes_ts.custom_tes_code if tes_ts else '',
    }


def serialize_project_alta(project):
    """
    Conexión 42 (alta) — TotvsProjectUpsertDto. AF8_IDODO es el id interno
    de Odoo (str(project.id)), igual que A3_IDODOO en conn_47 seller —
    identifica el proyecto solo para esta llamada de alta. La respuesta sí
    trae un id_totvs real (confirmado en producción 2026-09-07, ver
    apply_project_alta_result), que es el código de proyecto propiamente
    dicho del lado de TOTVS: se guarda en custom_project_code y es lo que
    serialize_project_update() manda como AF8_PROJET en la modificación
    (conn_43) — no el AF8_IDODO.
    """
    return {
        'AF8_DATA': str(project.date_start or odoo_fields.Date.context_today(project)),
        'AF8_DESCRI': project.name or '',
        'AF8_IDODO': str(project.id),
        'AF8_CLIENT': _project_customer_code(project),
        'AF8_OBS': project.description or None,
        'AF8_TPPRJ': project.custom_project_type or None,
        'CUSTOM_COST_CENTER': project.custom_cost_center or None,
    }


def _project_customer_code(project):
    """AF8_CLIENT: código TOTVS del "Cliente" de la pestaña TOTVS del
    proyecto (si está vacío, el cliente nativo del proyecto), sin los dos
    últimos dígitos (tienda)."""
    customer = project.custom_customer_id or project.partner_id
    code = customer.custom_customer_code if customer else None
    if isinstance(code, str):
        return code[:-2]
    return code or None


def _currency_totvs_code(currency):
    """C5_MOEDA: "Código TOTVS" capturado en Contabilidad > Configuración >
    Monedas (MXN = "1", USD = "2"). Se lee siempre del catálogo para que
    CRM pueda cambiarlo sin tocar código."""
    if not currency or 'custom_totvs_code' not in currency._fields:
        return ''
    return (currency.custom_totvs_code or '').strip()


def _order_exchange_rate(order):
    """C5_TXMOEDA: pesos por unidad de la moneda del pedido. MXN siempre 1;
    otra moneda, el tipo de cambio que capturó el usuario en "Moneda" del
    pedido o, si no hay fila para esa moneda (ej. todas las líneas en
    pesos), el último configurado en Contabilidad."""
    currency = order.currency_id
    if not currency or currency.name == 'MXN':
        return 1
    rate = order.custom_exchange_rate_ids.filtered(lambda r: r.currency_id == currency)[:1]
    if rate and rate.exchange_rate:
        return rate.exchange_rate
    return order._custom_default_exchange_rate(currency)


def _order_project_code(order):
    """C5_PROYEC: código TOTVS del proyecto elegido en "Nombre del Proyecto"
    (leído del proyecto, por si su código cambió después de elegirlo). Si
    la venta no tiene proyecto elegido, el código capturado en la venta."""
    project = order.custom_project_id.sudo() if 'custom_project_id' in order._fields else None
    return (project and project.custom_project_code) or order.custom_project_code or None


def serialize_project_update(project):
    """
    Conexión 43 (modificación) — TotvsProjectUpdateDto. AF8_PROJET es el
    código de proyecto de TOTVS (id_totvs devuelto por el alta, guardado en
    custom_project_code) — no el AF8_IDODO (id interno de Odoo), que solo
    se usa en la conexión de alta.
    """
    return {
        'AF8_PROJET': project.custom_project_code or str(project.id),
        'AF8_DESCRI': project.name or None,
        'AF8_CLIENT': _project_customer_code(project),
        'AF8_OBS': project.description or None,
        'AF8_TPPRJ': project.custom_project_type or None,
        'CUSTOM_COST_CENTER': project.custom_cost_center or None,
    }


def _first_existing_field_value(record, field_names):
    for field_name in field_names:
        if field_name in record._fields and record[field_name]:
            value = record[field_name]
            return value.name if hasattr(value, 'name') else value
    return None


def _order_payment_method_code(order):
    """C5_TPDOC (c_FormaPago). Con Política de pago PPD el SAT exige forma
    de pago 99 "Por definir": se fuerza aunque la cotización tenga otra
    capturada (petición CRM 12/11/2026)."""
    if 'l10n_mx_edi_payment_policy' in order._fields and order.l10n_mx_edi_payment_policy == 'PPD':
        return '99'
    if 'l10n_mx_edi_payment_method_id' in order._fields:
        return order.l10n_mx_edi_payment_method_id.code or None
    return None


def serialize_order_line(line, order=None):
    order = order or line.order_id
    # C6_TES es tipo Character en TOTVS (Campos interfaz_01062026.xlsx); null
    # rompe la conexión de Pedido Venta porque el campo es requerido ahí
    # aunque conceptualmente sea "automático" (se toma del producto).
    tes_code = (
        line.custom_tes_group_id.custom_tes_code
        if 'custom_tes_group_id' in line._fields and line.custom_tes_group_id
        else ''
    )
    # Importes C6_* en la moneda del pedido (currency_code), igual que los
    # totales. unit_price conserva el precio capturado en Moneda Precio.
    price_unit = line._custom_price_in_order_currency()
    price_with_discount = price_unit * (1 - (line.discount or 0.0) / 100.0)
    return {
        'product_code': totvs_product_code(line.product_id) or None,
        'quantity': line.product_uom_qty,
        'unit_price': line.price_unit,
        'discount_percent': line.discount,
        'tax_names': line.tax_ids.mapped('name'),
        # Nombres exactos que pide TOTVS (TotvsSalesOrderUpsertItemDto)
        # Almacén del perfil del producto; si no tiene, el del pedido.
        'C6_LOCAL': (
            line.product_id.product_tmpl_id.custom_warehouse_id.custom_warehouse_erp_code
            or order.warehouse_id.custom_warehouse_erp_code
            or None
        ),
        'C6_PRCVEN': price_with_discount,
        # C6_PRODUTO es Character y "Requerido" (CRM envía el dato); nunca
        # mandar null, aunque falte código en Odoo.
        'C6_PRODUTO': totvs_product_code(line.product_id),
        'C6_QTDLIB': line.product_uom_qty,
        'C6_QTDVEN': line.product_uom_qty,
        'C6_TES': tes_code,
        # Importes redondeados con la moneda del pedido (2 decimales, mitad
        # hacia arriba), igual que el subtotal que muestra Odoo en la línea:
        # TOTVS rechaza C6_VALOR con más decimales (ej. 7072.5 × 0.03 =
        # 212.175 → 212.18).
        'C6_VALOR': order.currency_id.round(price_with_discount * line.product_uom_qty),
        'C6_VALDESC': order.currency_id.round((price_unit - price_with_discount) * line.product_uom_qty),
        # Columna "Notas" de la línea: el texto que el vendedor redacta para
        # que salga tal cual en la línea de la factura.
        'C6_DESMEMO': line.custom_line_note or '' if 'custom_line_note' in line._fields else '',
        'CUSTOM_PRICE_CURRENCY': line.custom_price_currency_id.name or '',
        'CUSTOM_COST_CURRENCY': line.custom_cost_currency_id.name or '',
        'CUSTOM_INVOICE_DATE': (
            str(line.custom_invoice_date)
            if 'custom_invoice_date' in line._fields and line.custom_invoice_date
            else ''
        ),
        'CUSTOM_ITEM_DESTINATION': (
            dict(line._fields['custom_item_destination'].selection).get(line.custom_item_destination, '')
            if 'custom_item_destination' in line._fields
            else ''
        ),
    }


CUSTOMER_DESTINATIONS = ('invoice_customer', 'invoice_customer_purchase_vendor')
VENDOR_DESTINATIONS = ('purchase_vendor', 'invoice_customer_purchase_vendor')


def _line_destination(line):
    return (line.custom_item_destination if 'custom_item_destination' in line._fields else '') or 'invoice_customer'


def _line_goes_to_customer(line):
    return _line_destination(line) in CUSTOMER_DESTINATIONS


def _line_goes_to_vendor(line):
    return _line_destination(line) in VENDOR_DESTINATIONS


# ---------------------------------------------------------------------------
# Conexiones 60/61/62: solicitud de almacén desde pedido de venta. Odoo llama
# al middleware y este la retransmite a la API WSSA105 de Protheus (rutina
# MATA105, tabla SCP); spec de TOTVS "MIT044 API REST Solicitudes al almacén
# WSSA105" (2026-11-24). Una solicitud por pedido de venta, ligada por idOdoo.
# ---------------------------------------------------------------------------

# WSSA105: fechas AAAA-MM-DD.
WAREHOUSE_REQUEST_DATE_FORMAT = '%Y-%m-%d'


def warehouse_request_id_odoo(order):
    """CP_IDODOO (texto, máx. 10): el ID del pedido de venta, el mismo que se
    manda como id_odoo_pv en el resto de la integración."""
    return str(order.id)


def _warehouse_request_emission_date(order):
    """Fecha de confirmación del pedido en la zona del usuario."""
    moment = order.date_order or odoo_fields.Datetime.now()
    return odoo_fields.Datetime.context_timestamp(order, moment).date()


def _warehouse_request_location(line):
    product_tmpl = line.product_id.product_tmpl_id
    return (
        product_tmpl.custom_warehouse_id.custom_warehouse_erp_code
        or line.order_id.warehouse_id.custom_warehouse_erp_code
        or ''
    )


def validate_warehouse_request_lines(lines):
    """Datos obligatorios de WSSA105 por partida. Lista de mensajes (vacía si
    todo está completo)."""
    problems = []
    for line in lines:
        missing = []
        if not totvs_product_code(line.product_id):
            missing.append('código de producto TOTVS')
        if line.product_uom_qty <= 0:
            missing.append('cantidad mayor a 0')
        if not _warehouse_request_location(line):
            missing.append('almacén TOTVS')
        if not line.custom_vendor_delivery_date:
            missing.append('Fecha estimada de entrega Proveedor (fecha de necesidad)')
        if missing:
            problems.append('%s (%s): falta %s' % (
                line.product_id.display_name or line.name, line.sequence, ', '.join(missing)))
    return problems


def serialize_warehouse_request_item(line, item, alta):
    payload = {
        'item': item,
        'producto': totvs_product_code(line.product_id),
        'cantidad': line.product_uom_qty,
        'almacen': _warehouse_request_location(line),
        'fechaNecesidad': line.custom_vendor_delivery_date.strftime(WAREHOUSE_REQUEST_DATE_FORMAT),
    }
    # WSSA105: en la modificación un opcional que no se envía conserva su valor
    # y uno enviado vacío se limpia. Por eso en la modificación la observación
    # va siempre (vacía si se borraron las Notas); en el alta, solo si hay.
    if line.custom_line_note or not alta:
        payload['observacion'] = line.custom_line_note or ''
    return payload


def serialize_warehouse_request(order, items, alta):
    """items: lista de (línea, número de partida). En el alta lleva la fecha de
    emisión; en la modificación (solicitud completa) Protheus conserva la
    original."""
    payload = {'idOdoo': warehouse_request_id_odoo(order)}
    if alta:
        payload['emision'] = _warehouse_request_emission_date(order).strftime(WAREHOUSE_REQUEST_DATE_FORMAT)
    payload['items'] = [serialize_warehouse_request_item(line, item, alta) for line, item in items]
    return payload


def _warehouse_request_messages(node):
    if not isinstance(node, dict):
        return ''
    messages = node.get('mensajes') or []
    if isinstance(messages, str):
        messages = [messages]
    texts = [str(message) for message in messages if message]
    texts += [str(node[key]) for key in ('mensaje', 'message', 'errorMessage') if node.get(key)]
    # El middleware repite el mismo texto en mensajes, message y errorMessage.
    return '; '.join(dict.fromkeys(text.strip() for text in texts if text.strip()))


def parse_warehouse_request_result(result):
    """Resultado de WSSA105 ({success, numero, mensaje | mensajes[], items[]}),
    venga en la raíz o envuelto en result/errorMessage como en el resto del
    middleware. Los rechazos llegan como HTTP 4xx (400, 404, 409, 422) con el
    detalle en el cuerpo. Devuelve {'success', 'numero', 'message'}."""
    if not result.get('success'):
        error = result.get('error') or 'Sin respuesta del middleware.'
        body = error.split('Body: ', 1)[1] if 'Body: ' in error else ''
        try:
            parsed = json.loads(body) if body else None
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            node = parsed.get('result') if isinstance(parsed.get('result'), dict) else parsed
            detail = '; '.join(dict.fromkeys(
                text for text in (_warehouse_request_messages(node), _warehouse_request_messages(parsed)) if text
            ))
            detail = '; '.join(dict.fromkeys(part.strip() for part in detail.split(';') if part.strip()))
            if detail:
                error = '%s | %s' % (error.split(' | Body: ', 1)[0], detail)
        return {'success': False, 'numero': None, 'message': error}
    data = result.get('data')
    if not isinstance(data, dict):
        return {'success': False, 'numero': None, 'message': 'Respuesta del middleware sin cuerpo JSON: %s' % data}
    node = data.get('result') if isinstance(data.get('result'), dict) else data
    succeeded = node.get('success') is True and not data.get('errorMessage')
    numero = str(node.get('numero') or '').strip() or None
    message = _warehouse_request_messages(node) or _warehouse_request_messages(data)
    return {'success': succeeded, 'numero': numero, 'message': message}


def serialize_order(order):
    """Conexiones 35/36 (TotvsSalesOrderDto real)."""
    env = order.env
    customer = order.partner_id
    delivery_partner = order.partner_shipping_id or order.partner_id
    invoice_partner = order.partner_invoice_id or order.partner_id

    return {
        'order_number': order.name,
        'customer_code': customer.custom_customer_code or None,
        'customer_name': customer.name or None,
        'invoice_customer_code': invoice_partner.custom_customer_code or None,
        'shipping_customer_code': delivery_partner.custom_customer_code or None,
        'order_date': str(order.date_order) if order.date_order else None,
        'validity_date': str(order.validity_date) if order.validity_date else None,
        'order_status': order.state,
        'salesperson_login': order.user_id.login or None,
        'sales_team_name': order.team_id.name or None,
        'company_code': _get_totvs_filial_code(env),
        'currency_code': order.currency_id.name or None,
        'pricelist_name': order.pricelist_id.name or None,
        'payment_term_name': order.payment_term_id.name or None,
        'customer_po_number': order.custom_customer_po_number or None,
        'exchange_rate': [
            {'currency': rate.currency_id.name, 'exchange_rate': rate.exchange_rate}
            for rate in order.custom_exchange_rate_ids
        ],
        'origin_reference': order.origin or None,
        'warehouse_code': order.warehouse_id.custom_warehouse_erp_code or None,
        'commitment_date': (
            str(order.commitment_date)
            if 'commitment_date' in order._fields and order.commitment_date
            else None
        ),
        'invoice_status': order.invoice_status or None,
        'subtotal_amount': order.amount_untaxed,
        'tax_amount': order.amount_tax,
        'total_amount': order.amount_total,
        'invoice_numbers': order.invoice_ids.mapped('name'),
        'delivery_numbers': [
            picking.custom_delivery_number or picking.name
            for picking in order.picking_ids
        ],
        # Solo partidas con Destino "Facturar al cliente" o "Facturar al
        # cliente y Comprar al proveedor"; las de "Comprar al proveedor" van
        # en la solicitud de almacén (Conexiones 60/61/62).
        'items': [
            serialize_order_line(line, order=order)
            for line in order.order_line
            if not line.display_type and _line_goes_to_customer(line)
        ],
        # Nombres exactos que pide TOTVS 
        'CLIENTETOTVS': customer.commercial_partner_id.vat or None,
        'C5_PROYEC': _order_project_code(order),
        # Moneda del pedido (los importes C6_* van en esa moneda) y su tipo
        # de cambio: el capturado en "Moneda" del pedido; MXN siempre 1.
        'C5_MOEDA': _currency_totvs_code(order.currency_id),
        'C5_TXMOEDA': _order_exchange_rate(order),
        'C5_CONDPAG': order.payment_term_id.name or None,
        'C5_DOCGER': '1',
        # TOTVS espera el código SAT (c_FormaPago, ej. "03"), no la
        # descripción ("Transferencia electrónica de fondos") que trae
        # l10n_mx_edi_payment_method_id.name.
        'C5_TPDOC': _order_payment_method_code(order),
        'C5_USOCFDI': _first_existing_field_value(order, ['l10n_mx_edi_usage']),
        # C5_NUM es Character y requerido en la conexión de Pedido Venta,
        # aunque en Protheus sea "automático" (lo asigna TOTVS al crear). En
        # updates trae el C5_NUM real (guardado en custom_sync_log tras el
        # alta); en el alta inicial va '' en vez de null.
        'C5_NUM': order.custom_sync_log or '',
        'custom_project_code': order.custom_project_code or None,
        'custom_customer_po_status': order.custom_customer_po_status or None,
        'custom_po_quote_match_status': order.custom_po_quote_match_status or None,
        'custom_po_difference_reason': order.custom_po_difference_reason or None,
        'custom_quote_status': order.custom_quote_status or None,
        'custom_margin_approval_status': order.custom_margin_approval_status or None,
        'custom_approved_margin_percent': order.custom_approved_margin_percent,
        'custom_government_project': order.custom_government_project,
        'custom_direct_assignment': order.custom_direct_assignment,
        'custom_discount_applied': order.custom_discount_applied,
        'custom_installation_required': order.custom_installation_required,
        'custom_installation_system': order.custom_installation_system or None,
        'custom_billing_conditions': order.custom_billing_conditions or None,
        'custom_material_reception_date': (
            str(order.custom_material_reception_date)
            if order.custom_material_reception_date else None
        ),
        'custom_special_billing_required': order.custom_special_billing_required,
        'custom_special_billing_reason': order.custom_special_billing_reason or None,
        'custom_erp_order_status': order.custom_erp_order_status or None,
        'custom_billing_status': order.custom_billing_status or None,
        'custom_collection_status': order.custom_collection_status or None,
        'custom_lost_reason': order.custom_lost_reason or None,
        'custom_lost_competitor_name': order.custom_lost_competitor_name or None,
        'custom_requote_reason': order.custom_requote_reason or None,
        'custom_sync_status': order.custom_sync_status or None,
    }


def is_seller_partner(partner):
    """
    Conexión 47 se dispara solo para contactos marcados como vendedores.
    Criterio principal: campo custom_is_seller = True (campo explícito per
    Mockup doc). Fallback a category tag 'vendedor' para compatibilidad con
    registros existentes que no tengan el campo seteado.
    """
    if 'custom_is_seller' in partner._fields and partner.custom_is_seller:
        return True
    return bool(partner.category_id.filtered(
        lambda category: 'vendedor' in (category.name or '').lower()
    ))


def serialize_seller_alta(partner):
    """
    Conexión 47 alta — TotvsSellerUpsertDto.

    A3_NOME se llama así en TOTVS, pero su valor proviene de res.partner.name.
    A3_IDODOO es el identificador interno del contacto en Odoo.
    """
    return {
        'A3_NOME': partner.name or '',
        'A3_IDODOO': str(partner.id),
        'A3_EMAIL': partner.email or '',
        'A3_CGC': partner.vat or '',

    }


def serialize_seller_update(partner):
    """
    Conexión 47 modificación — TotvsSellerUpdateDto.

    A3_COD es el id_totvs que TOTVS devolvió en el alta (conn_47_seller_alta,
    guardado en custom_seller_code) — es la llave con la que TOTVS localiza
    el registro del lado de Protheus. A3_CGC es el RFC del cliente, enviado
    aparte. En Protheus, A3_MSBLQL usa "1" para bloqueado y "2" para no
    bloqueado. Un contacto archivado en Odoo se envía como vendedor
    bloqueado.
    """
    return {
        'A3_CGC': partner.vat or '',
        'A3_COD': _get_partner_seller_code(partner) or '',
        'A3_NOME': partner.name or '',
        'A3_MSBLQL': '2' if partner.active else '1',
        'A3_IDODOO': str(partner.id),
        'A3_EMAIL': partner.email or '',
    }


def serialize_seller(partner):
    """Alias compatible para llamadas antiguas de modificación."""
    return serialize_seller_update(partner)


# ---------------------------------------------------------------------------
# Aplicar respuesta de TOTVS de vuelta en Odoo
# ---------------------------------------------------------------------------

def apply_product_result(product, result_data):
    """
    Aplica la respuesta de Conexión 40/39 al producto.

    Regla (requirements/image.png): según 'found' se define custom_status.
    Si el producto ya existe en TOTVS (duplicado), además de traer su
    CRMCode se rellenan los datos de catálogo que TOTVS ya tenía
    registrados para ese SKU.
    """
    if not result_data:
        return False

    totvs_code = next((value.strip() for root in [result_data] if isinstance(root, dict) for node in [root.get('data'), root] if isinstance(node, dict) for obj in [node.get('result'), node] if isinstance(obj, dict) for key in ('id_totvs', 'totvs_code', 'CRM_code') if isinstance(value := obj.get(key), str) and value.strip()), None)
    found = result_data.get('found')

    if not totvs_code and found is None:
        return False

    vals = {}

    if totvs_code:
        vals['custom_CRM_product_code'] = totvs_code

    if found is not None:
        vals['custom_status'] = 'exists' if found else 'not_exists'

        if found:
            if result_data.get('vendor_code'):
                vals['custom_vendor_code'] = result_data['vendor_code']
            if result_data.get('brand_name'):
                vals['custom_brand_name'] = result_data['brand_name']
            if result_data.get('part_number'):
                vals['custom_part_number'] = result_data['part_number']
            if result_data.get('sales_price') is not None:
                vals['list_price'] = result_data['sales_price']
            if result_data.get('purchase_cost') is not None:
                vals['standard_price'] = result_data['purchase_cost']

    if not vals:
        return False

    product.write(vals)
    return True


def apply_order_result(order, result_data):
    """
    Aplica la respuesta de conn_35_sale_order_alta / conn_36_sale_order_update.

    El middleware TOTVS devuelve el identificador del pedido como id_totvs al
    confirmar el alta (puede venir en la raíz del body o anidado en
    result/data, igual que otras conexiones — ej. login: token en
    result.token). Se guarda en custom_sync_log para reutilizarlo como C5_NUM
    en conn_36 (ver serialize_order): TOTVS requiere C5_NUM en la
    modificación para identificar qué pedido actualizar.

    Si la respuesta de esta llamada no trae id_totvs (ej. conn_36 solo
    confirma "actualizado" sin repetirlo), no se borra el valor ya guardado.
    """
    if not isinstance(result_data, dict):
        return False

    response_nodes = [result_data]
    for key in ('result', 'data'):
        nested = result_data.get(key)
        if isinstance(nested, dict):
            response_nodes.append(nested)

    totvs_order_id = next((
        node.get('id_totvs') or node.get('C5_NUM') or node.get('totvs_order_code')
        for node in response_nodes
        if node.get('id_totvs') or node.get('C5_NUM') or node.get('totvs_order_code')
    ), None)

    vals = {
        'custom_sync_status': 'synced',
        'custom_erp_order_status': (
            'cancelled'
            if order.state == 'cancel'
            else result_data.get('erp_order_status') or 'confirmed'
        ),
    }

    if totvs_order_id:
        vals['custom_sync_log'] = str(totvs_order_id).strip()

    order.write(vals)
    return True


def apply_project_alta_result(project, result_data):
    """
    Aplica la respuesta de conn_42_project_alta. Confirmado en producción
    (2026-09-07, chatter real) que el middleware SÍ devuelve body — al
    revés de lo asumido al escribir esta conexión: viene anidado en
    result.id_totvs (mismo patrón que login: token en result.token). Ese es
    el código de proyecto real de TOTVS y reemplaza el fallback de AF8_IDODO
    (str(project.id)) que se manda en el alta.
    """
    if not isinstance(result_data, dict):
        return False

    response_nodes = [result_data]
    for key in ('result', 'data'):
        nested = result_data.get(key)
        if isinstance(nested, dict):
            response_nodes.append(nested)

    totvs_code = next((
        node.get('id_totvs')
        for node in response_nodes
        if node.get('id_totvs')
    ), None)

    if not totvs_code:
        return False

    project.write({'custom_project_code': str(totvs_code).strip()})
    return True


def _get_partner_seller_code(partner):
    """
    Obtiene el id_totvs devuelto por el alta (conn_47_seller_alta) y
    guardado en custom_seller_code. Se usa como A3_COD en la modificación
    (conn_47_seller_update) — TOTVS lo requiere como llave del registro del
    lado de Protheus.
    """

    if 'custom_seller_code' in partner._fields:
        value = partner.custom_seller_code
        if value:
            return str(value).strip()

    return False


def apply_seller_result(partner, result_data):
    """
    Aplica únicamente la respuesta del alta de vendedor al contacto.

    Si TOTVS devuelve A3_COD, A3_CODE o totvs_seller_code, se almacena en
    custom_seller_code. La modificación no debe llamar esta función.
    """

    if not isinstance(result_data, dict):
        return False

    response_nodes = [result_data]
    for key in ('result', 'data'):
        nested = result_data.get(key)
        if isinstance(nested, dict):
            response_nodes.append(nested)

    totvs_code = next((
        node.get('A3_COD')
        or node.get('A3_CODE')
        or node.get('id_totvs')
        for node in response_nodes
        if (
            node.get('A3_COD')
            or node.get('A3_CODE')
            or node.get('id_totvs')
        )
    ), None)

    if not totvs_code:
        return False

    vals = {}

    if 'custom_seller_code' in partner._fields:
        vals['custom_seller_code'] = str(totvs_code).strip()

    if vals:
        partner.with_context(skip_conn_47_seller_sync=True).write(vals)
        return True

    return False


# ---------------------------------------------------------------------------
# Conexión 24: Lista negra (GET por RFC individual)
# ---------------------------------------------------------------------------


def sync_blacklist_catalog(env, partners=None):
    """
    GET /api/OdooCRM/blacklist/{rfc} — una llamada por RFC (ya no un POST
    batch con el catálogo completo). El spec guardado (v1.json) no documenta
    un body de respuesta, pero desde 2026-09-08 el servidor real sí devuelve
    uno: {"result": {"rfc", "cliente", "loja", "status", "descripcion"}, ...}.
    status == 'B' (descripcion "Bloqueado") indica que el RFC está en lista
    negra.

    Si el RFC ni siquiera está dado de alta como cliente en TOTVS, el
    servidor responde HTTP 400 con errorMessage "RFC no encontrado en el
    padron de clientes" (confirmado contra el servidor real, 2026-09-08) —
    se trata igual que "sin bloqueo": un RFC que no existe como cliente no
    puede estar en su lista negra. Cualquier otro error (auth, timeout, RFC
    inválido, etc.) no se interpreta y se deja el partner sin tocar.
    """
    RFC_NOT_FOUND_MARKER = 'RFC no encontrado en el padron de clientes'

    if partners is None:
        partners = env['res.partner'].sudo().search([('vat', '!=', False), ('vat', '!=', '')])

    checked = 0
    matched = 0

    for partner in partners:
        if not partner.vat:
            continue

        checked += 1

        result = erp_client.call_erp(
            'conn_24_blacklist_check',
            path_params={'rfc': partner.vat},
            record=partner,
        )

        if result.get('success'):
            blacklist_result = (result.get('data') or {}).get('result') or {}
            status_code = (blacklist_result.get('status') or '').strip().upper()
            description = blacklist_result.get('descripcion') or None
            is_blocked = status_code == 'B'
        elif RFC_NOT_FOUND_MARKER in (result.get('error') or ''):
            is_blocked = False
            description = None
        else:
            continue

        matched += 1

        partner.with_context(conn_24_applying=True).write({
            'custom_blacklist_status': 'blocked' if is_blocked else 'clear',
            'custom_blacklist_reason': description if is_blocked else False,
        })

        # El avance de etapa aplica siempre que se resuelva el check (esté o
        # no en lista negra), no solo cuando hay match — es el siguiente
        # paso del flujo de captación, no una consecuencia del bloqueo.
        leads = env['crm.lead'].sudo().search([
            ('partner_id', '=', partner.id),
            ('stage_id.name', '=', 'Prospecto'),
        ])
        if leads:
            leads._move_to_stage_programmatic('En revisión de crédito')

    save_sync(env, 'conn_24_blacklist_check', 'success' if checked else 'error', checked, matched)

    return {'checked': checked, 'matched': matched}


# ---------------------------------------------------------------------------
# Sincronizaciones batch (una llamada HTTP por registro)
# ---------------------------------------------------------------------------

def sync_products_alta(env, limit=100):
    # El cron solo reintenta productos que ya forman parte de un pedido
    # confirmado. Las precargas de cotizaciones draft/sent se conservan
    # únicamente en Odoo y no deben enviarse anticipadamente.
    confirmed_lines = env['sale.order.line'].sudo().search([
        ('display_type', '=', False),
        ('product_id', '!=', False),
        ('order_id.state', 'in', ('sale', 'done')),
    ])

    products = confirmed_lines.mapped('product_id.product_tmpl_id').filtered(
        lambda product: not product.custom_CRM_product_code
    )[:limit]

    sent = 0
    updated = 0

    for product in products:
        # _call_conn_40_product_alta() usa product.default_code y pasa
        # path_params internamente; no acepta override de sku.
        if not product.default_code:
            continue

        sent += 1
        if product._call_conn_40_product_alta():
            updated += 1

    save_sync(
        env,
        'conn_40_product_alta',
        'success' if sent else 'error',
        sent,
        updated,
    )

    return {
        'sent': sent,
        'updated': updated,
    }


def sync_products_update(env):
    last_sync = get_last_sync(env, 'conn_39_product_update')

    # Solo productos que ya pasaron por Conexión 40 (custom_CRM_product_code
    # con valor) — de lo contrario TOTVS no tiene el producto que actualizar
    # y la conexión 39 falla en vano (mismo criterio que product.template.write()).
    domain = [('custom_CRM_product_code', '!=', False)]
    if last_sync:
        domain.append(('write_date', '>', last_sync))

    products = env['product.template'].sudo().search(domain)

    tenant_id = erp_client.get_middleware_tenant_id(env)

    sent = 0
    updated = 0

    for product in products:
        code = product.default_code

        if not code or not tenant_id:
            continue

        sent += 1

        result = erp_client.call_erp(
            'conn_39_product_update',
            serialize_product(product),
            path_params={'tenant_id': tenant_id},
            record=product,
        )

        if result['success'] and result.get('data'):
            if apply_product_result(product, result['data']):
                updated += 1

    save_sync(
        env,
        'conn_39_product_update',
        'success' if sent else 'error',
        sent,
        updated,
    )

    return {
        'sent': sent,
        'updated': updated,
        'last_sync': last_sync,
    }


def sync_projects_alta_batch(env):
    if not erp_client.project_connections_enabled(env):
        return {'sent': 0, 'updated': 0, 'paused': True}
    projects = env['project.project'].sudo().search(
        [
            '|',
            ('custom_project_code', '=', False),
            ('custom_project_code', '=', ''),
        ]
    )

    sent = 0
    updated = 0

    for project in projects:
        sent += 1

        result = erp_client.call_erp(
            'conn_42_project_alta',
            serialize_project_alta(project),
            record=project,
        )

        if result['success']:
            applied = apply_project_alta_result(
                project.with_context(totvs_project_sync_applying=True),
                result.get('data'),
            )
            if not applied:
                # TOTVS no devolvió id_totvs (ej. mock sin body): usar el
                # mismo valor que se mandó como AF8_IDODO.
                project.with_context(totvs_project_sync_applying=True).write({
                    'custom_project_code': str(project.id),
                })
            updated += 1

    save_sync(
        env,
        'conn_42_project_alta',
        'success' if sent else 'error',
        sent,
        updated,
    )

    return {
        'sent': sent,
        'updated': updated,
    }


def sync_projects_update(env):
    # Sin save_sync durante la pausa: al reactivar, se mandan los proyectos
    # modificados mientras estuvo pausada.
    if not erp_client.project_connections_enabled(env):
        return {'sent': 0, 'updated': 0, 'paused': True}
    last_sync = get_last_sync(env, 'conn_43_project_update')
    domain = [('custom_project_code', '!=', False)]
    if last_sync:
        domain.append(('write_date', '>', last_sync))

    projects = env['project.project'].sudo().search(domain)

    sent = 0
    updated = 0

    for project in projects:
        sent += 1

        result = erp_client.call_erp(
            'conn_43_project_update',
            serialize_project_update(project),
            record=project,
        )

        if result['success']:
            updated += 1

    save_sync(
        env,
        'conn_43_project_update',
        'success' if sent else 'error',
        sent,
        updated,
    )

    return {
        'sent': sent,
        'updated': updated,
        'last_sync': last_sync,
    }


def sync_orders_update(env):
    last_sync = get_last_sync(env, 'conn_36_sale_order_update')

    # custom_sync_log != False: solo pedidos donde ya corrió conn_35 (alta)
    # con éxito. Sin esto, serialize_order() manda C5_NUM en blanco (viene de
    # custom_sync_log) y TOTVS rechaza el pedido completo por ese campo
    # requerido — mismo criterio que sync_products_update() usa con
    # custom_CRM_product_code para conn_39.
    domain = [
        ('state', 'in', ['sale', 'done']),
        ('custom_sync_log', '!=', False),
    ]

    if last_sync:
        domain.append(('write_date', '>', last_sync))

    orders = env['sale.order'].sudo().search(domain)

    sent = 0
    updated = 0

    for order in orders:
        # Sin partidas para facturar al cliente no hay nada que mandar en el
        # Pedido de Venta (las de "Comprar al proveedor" van en la
        # solicitud de almacén, Conexiones 60/61/62).
        if not any(not line.display_type and _line_goes_to_customer(line) for line in order.order_line):
            continue
        sent += 1

        # Igual que la alta: primero los SKU nuevos (Conexión 40).
        if hasattr(order, '_sync_missing_skus_before_update'):
            order._sync_missing_skus_before_update()

        result = erp_client.call_erp(
            'conn_36_sale_order_update',
            serialize_order(order),
            path_params={'order_number': order.name},
            record=order,
        )

        if result['success'] and result.get('data'):
            apply_order_result(order, result['data'])
            updated += 1

    save_sync(
        env,
        'conn_36_sale_order_update',
        'success' if sent else 'error',
        sent,
        updated,
    )

    return {
        'sent': sent,
        'updated': updated,
        'last_sync': last_sync,
    }


def sync_sellers(env):
    """
    Conexión 47 desde Contactos.

    """

    last_sync = get_last_sync(env, 'conn_47_seller_sync')

    domain = []

    if last_sync:
        domain.append(('write_date', '>', last_sync))

    partners = env['res.partner'].with_context(active_test=False).sudo().search(domain)
    partners = partners.filtered(is_seller_partner)

    sent = 0
    updated = 0

    for partner in partners:
        sent += 1

        seller_code = _get_partner_seller_code(partner)
        is_alta = not seller_code

        if is_alta:
            result = erp_client.call_erp(
                'conn_47_seller_alta',
                serialize_seller_alta(partner),
                record=partner,
            )
        else:
            payload = serialize_seller_update(partner)
            result = erp_client.call_erp(
                'conn_47_seller_update',
                payload,
                record=partner,
            )

        if result.get('success'):
            updated += 1
            if is_alta and result.get('data'):
                apply_seller_result(partner, result['data'])

    save_sync(
        env,
        'conn_47_seller_sync',
        'success' if sent and updated == sent else 'error',
        sent,
        updated,
    )

    return {
        'sent': sent,
        'updated': updated,
        'last_sync': last_sync,
    }


# ---------------------------------------------------------------------------
# Conexión 13: Catálogo de entradas y salidas (TES)
# ---------------------------------------------------------------------------

def _clean_tes_value(value):
    return str(value or '').strip()


def _normalize_tes_token(value):
    value = unicodedata.normalize('NFKD', _clean_tes_value(value))
    value = ''.join(character for character in value if not unicodedata.combining(character))
    return value.lower().replace('_', ' ').replace('-', ' ').strip()


def _normalize_tes_movement_type(value):
    value = _normalize_tes_token(value)
    if value == 'entrada':
        return 'entrada'
    if value == 'salida':
        return 'salida'
    return False


def _normalize_tes_transfer_type(value):
    value = ' '.join(_normalize_tes_token(value).split())
    if value == 'traslado':
        return 'traslado'
    if value == 'retencion':
        return 'retencion'
    if value in ('no aplica', 'noaplica', 'n/a', 'na'):
        return 'no_aplica'
    return False


def _parse_tes_percentage(value):
    value = _clean_tes_value(value).replace(',', '.')
    if not value:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _extract_tes_rows(response_data):
    """
    Acepta tanto la respuesta real:
        {"result": {"codigo": "00", "datos": [...]}, ...}
    como una lista directa, para no romper respuestas simuladas antiguas.
    """
    payload = response_data
    outer_error = (
        _clean_tes_value(payload.get('errorMessage'))
        if isinstance(payload, dict)
        else ''
    )
    if isinstance(payload, dict) and isinstance(payload.get('result'), dict):
        payload = payload['result']

    if isinstance(payload, list):
        return payload, None

    if not isinstance(payload, dict):
        return [], outer_error or 'La respuesta TES no contiene un objeto o una lista válida.'

    result_code = _clean_tes_value(payload.get('codigo'))
    if result_code and result_code != '00':
        return [], (
            payload.get('mensaje')
            or f'La conexión 13 devolvió el código de error {result_code}.'
        )

    if 'ok' in payload and _normalize_tes_token(payload.get('ok')) not in (
        '1', 'true', 'si', 'yes',
    ):
        return [], payload.get('mensaje') or 'La conexión 13 indicó una respuesta no exitosa.'

    rows = payload.get('datos')
    if rows is None:
        rows = payload.get('data')

    if not isinstance(rows, list):
        return [], outer_error or 'La respuesta TES no contiene el arreglo "datos".'

    return rows, None


def _tes_tax_use(movement_type):
    return 'sale' if movement_type == 'salida' else 'purchase'


def _tes_native_tax_amount(percentage, transfer_type):
    # En account.tax las retenciones se representan con importe negativo.
    if transfer_type == 'retencion':
        return -abs(percentage)
    return abs(percentage)


def _format_tes_percentage(percentage):
    return f'{percentage:.6f}'.rstrip('0').rstrip('.') or '0'


def _build_tes_tax_name(description, tax_code, percentage, transfer_type):
    description = description or tax_code or 'Impuesto TOTVS'
    transfer_label = transfer_type.replace('_', ' ').upper()
    return (
        f'{description} '
        f'[TOTVS {tax_code} / {transfer_label} / {_format_tes_percentage(percentage)}%]'
    )


def _get_tes_tax_group_name(
    transfer_type,
    tax_code,
    tax_description,
    percentage,
    sat_tax_code,
):
    """
    Nombre mostrado en el resumen de totales de la cotización.

    Odoo muestra tax_group_id.name en ese resumen; no muestra directamente el
    porcentaje de account.tax. Por eso cada impuesto debe quedar asociado a un
    grupo fiscal explícito y no al primer grupo que encuentre la compañía.
    """
    tax_identity = _normalize_tes_token(f'{tax_code} {tax_description}')

    if transfer_type == 'retencion':
        if sat_tax_code == '001' or 'isr' in tax_identity.split():
            return 'Retención ISR'
        if sat_tax_code == '002' or 'iva' in tax_identity.split():
            return 'Retención IVA'
        return 'Retenciones'

    percentage_label = _format_tes_percentage(abs(percentage))
    if sat_tax_code == '002' or 'iva' in tax_identity.split():
        return f'IVA {percentage_label}%'
    if sat_tax_code == '001' or 'isr' in tax_identity.split():
        return f'ISR {percentage_label}%'
    return f'{tax_description or tax_code} {percentage_label}%'


def _find_or_create_tes_tax_group(
    env,
    transfer_type,
    tax_code,
    tax_description,
    percentage,
    sat_tax_code,
):
    TaxGroup = env['account.tax.group'].sudo()
    group_name = _get_tes_tax_group_name(
        transfer_type=transfer_type,
        tax_code=tax_code,
        tax_description=tax_description,
        percentage=percentage,
        sat_tax_code=sat_tax_code,
    )
    company = env.company
    fiscal_country = (
        getattr(company, 'account_fiscal_country_id', False)
        or company.country_id
    )

    domain = [('name', '=', group_name)]
    if hasattr(TaxGroup, '_check_company_domain'):
        domain += TaxGroup._check_company_domain(company)
    elif 'company_id' in TaxGroup._fields:
        domain.append(('company_id', 'in', [False, company.id]))
    if fiscal_country and 'country_id' in TaxGroup._fields:
        domain.append(('country_id', 'in', [False, fiscal_country.id]))

    tax_group = TaxGroup.search(domain, limit=1)
    if tax_group:
        return tax_group

    group_vals = {'name': group_name}
    if 'company_id' in TaxGroup._fields:
        group_vals['company_id'] = company.id
    if fiscal_country and 'country_id' in TaxGroup._fields:
        group_vals['country_id'] = fiscal_country.id

    return TaxGroup.create(group_vals)


def _find_tes_account(env, account_code):
    if not account_code:
        return env['account.account']

    Account = env['account.account'].sudo()
    domain = [('code', '=', account_code)]
    if 'company_ids' in Account._fields:
        domain.append(('company_ids', 'in', [env.company.id]))
    elif 'company_id' in Account._fields:
        domain.append(('company_id', '=', env.company.id))

    accounts = Account.search(domain, limit=2)
    return accounts if len(accounts) == 1 else Account


def _apply_tes_repartition_account(tax, account_code):
    """
    CUENTA no vive directamente en account.tax: Odoo la guarda en las líneas
    de reparto de factura y reembolso. Además se conserva el código original
    en custom_totvs_account_code aunque la cuenta aún no exista en Odoo.
    """
    if not account_code:
        return

    account = _find_tes_account(tax.env, account_code)
    if not account:
        _logger.warning(
            'conn_13_tes_catalog: no se encontró una única account.account '
            'para la cuenta TOTVS %s; el código sí quedó guardado en el impuesto %s',
            account_code,
            tax.display_name,
        )
        return

    repartition_lines = (
        tax.invoice_repartition_line_ids | tax.refund_repartition_line_ids
    ).filtered(lambda line: line.repartition_type == 'tax')
    if repartition_lines:
        repartition_lines.write({'account_id': account.id})


def _pick_tes_tax_name(Tax, tax, plain_name, fallback_name, type_tax_use):
    """
    El impuesto se nombra con IMP_DESCRI tal cual, porque es el nombre que
    TOTVS manda después en los endpoints (ej. `taxes` de la factura de
    proveedor). Odoo exige nombres únicos por compañía y tipo de impuesto:
    si otro impuesto distinto (otro código/porcentaje con la misma
    descripción) ya tiene ese nombre, este conserva el nombre largo con
    "[TOTVS ...]" para que la sincronización no falle.
    """
    plain_name = (plain_name or '').strip()
    if not plain_name:
        return fallback_name
    company = Tax.env.company
    # Igual que la restricción de Odoo, solo cuentan los impuestos activos:
    # uno archivado (ya depurado por TOTVS) no aparta el nombre.
    taken = Tax.with_context(active_test=True).search_count([
        ('company_id', 'child_of', company.root_id.id),
        ('name', '=', plain_name),
        ('type_tax_use', '=', type_tax_use),
        ('id', '!=', tax.id or 0),
    ])
    if taken:
        _logger.warning(
            'conn_13_tes_catalog: ya existe otro impuesto llamado %r; se usa %r',
            plain_name,
            fallback_name,
        )
        return fallback_name
    return plain_name


def _find_or_create_tes_account_tax(
    env,
    movement_type,
    transfer_type,
    tax_code,
    tax_description,
    account_code,
    percentage,
    sat_tax_code,
):
    Tax = env['account.tax'].with_context(active_test=False).sudo()
    type_tax_use = _tes_tax_use(movement_type)
    amount = _tes_native_tax_amount(percentage, transfer_type)
    tax_name = _build_tes_tax_name(
        tax_description,
        tax_code,
        percentage,
        transfer_type,
    )
    tax_group = _find_or_create_tes_tax_group(
        env=env,
        transfer_type=transfer_type,
        tax_code=tax_code,
        tax_description=tax_description,
        percentage=percentage,
        sat_tax_code=sat_tax_code,
    )

    tax = Tax.search([
        ('company_id', '=', env.company.id),
        ('type_tax_use', '=', type_tax_use),
        ('custom_totvs_tax_code', '=', tax_code),
        ('custom_totvs_transfer_type', '=', transfer_type),
        ('amount', '=', amount),
    ], limit=1)

    # Permite adoptar un impuesto creado manualmente con el mismo nombre y
    # valores antes de que existieran los campos de integración.
    if not tax:
        legacy_taxes = Tax.search([
            ('company_id', '=', env.company.id),
            ('type_tax_use', '=', type_tax_use),
            ('amount_type', '=', 'percent'),
            ('amount', '=', amount),
            ('name', '=', tax_name),
        ], limit=2)
        if len(legacy_taxes) == 1:
            tax = legacy_taxes

    if not tax and tax_description:
        legacy_taxes = Tax.search([
            ('company_id', '=', env.company.id),
            ('type_tax_use', '=', type_tax_use),
            ('amount_type', '=', 'percent'),
            ('amount', '=', amount),
            ('name', '=', tax_description),
        ], limit=2)
        if len(legacy_taxes) == 1:
            tax = legacy_taxes

    tax_vals = {
        'name': _pick_tes_tax_name(Tax, tax, tax_description, tax_name, type_tax_use),
        'amount_type': 'percent',
        'amount': amount,
        'type_tax_use': type_tax_use,
        'tax_group_id': tax_group.id,
        'active': True,
        'custom_totvs_tax_code': tax_code,
        'custom_totvs_tax_description': tax_description,
        'custom_totvs_account_code': account_code or False,
        'custom_totvs_transfer_type': transfer_type,
        'custom_totvs_sat_tax_code': sat_tax_code or False,
    }

    if tax:
        # active_test=True al escribir: la búsqueda usa active_test=False
        # para reusar impuestos archivados, pero ese contexto haría que la
        # restricción de nombre único de Odoo contara también los
        # archivados (fuera de este contexto solo cuenta los activos).
        tax.with_context(active_test=True).write(tax_vals)
    else:
        tax = Tax.with_context(active_test=True).create(dict(tax_vals, company_id=env.company.id))

    _apply_tes_repartition_account(tax, account_code)
    return tax


def sync_tes_catalog(env, record=None):
    # El trigger real (custom.tes.group.name_search() al abrir el selector
    # de TES) no tiene una línea de pedido concreta a la mano para colgar el
    # log — sin esto, call_erp() recibía record=None y _post_chatter_log()
    # se salía en silencio (if not record: return), así que Conexión 13
    # nunca aparecía en ningún chatter.
    if record is None:
        record = get_or_create_sync_record(env, 'conn_13_tes_catalog')

    result = erp_client.call_erp('conn_13_tes_catalog', record=record)

    if not result.get('success') or result.get('data') is None:
        save_sync(env, 'conn_13_tes_catalog', 'error', 0, 0)
        return {
            'groups_synced': 0,
            'tax_lines_synced': 0,
            'native_taxes_synced': 0,
            'tax_lines_skipped': 0,
        }

    items, response_error = _extract_tes_rows(result['data'])
    if response_error:
        _logger.warning('conn_13_tes_catalog: %s', response_error)
        save_sync(env, 'conn_13_tes_catalog', 'error', 0, 0)
        return {
            'groups_synced': 0,
            'tax_lines_synced': 0,
            'native_taxes_synced': 0,
            'tax_lines_skipped': 0,
            'error': response_error,
        }

    TesGroup = env['custom.tes.group'].sudo()
    TesTaxLine = env['custom.tes.tax.line'].sudo()

    group_cache = {}
    seen_group_keys = set()
    native_tax_ids = set()
    groups_synced = 0
    tax_lines_synced = 0
    tax_lines_skipped = 0

    for item in items:
        if not isinstance(item, dict):
            tax_lines_skipped += 1
            continue

        movement_type = _normalize_tes_movement_type(item.get('TIPO'))
        code = _clean_tes_value(item.get('F4_COD'))
        description = _clean_tes_value(item.get('F4_DESC')) or code
        transfer_type = _normalize_tes_transfer_type(item.get('TRASRET'))
        tax_code = _clean_tes_value(item.get('IMPUESTO'))
        tax_description = _clean_tes_value(item.get('IMP_DESCRI')) or tax_code
        account_code = _clean_tes_value(item.get('CUENTA'))
        percentage = _parse_tes_percentage(item.get('PORCENTAJE'))
        sat_tax_code = _clean_tes_value(item.get('IMPUESTOSAT'))
        if movement_type and code:
            seen_group_keys.add((movement_type, code))

        if (
            not movement_type
            or not code
            or not transfer_type
            or not tax_code
            or percentage is None
        ):
            tax_lines_skipped += 1
            _logger.warning(
                'conn_13_tes_catalog: línea inválida omitida '
                '(TIPO=%r, F4_COD=%r, TRASRET=%r, IMPUESTO=%r, PORCENTAJE=%r)',
                item.get('TIPO'),
                item.get('F4_COD'),
                item.get('TRASRET'),
                item.get('IMPUESTO'),
                item.get('PORCENTAJE'),
            )
            continue

        group_key = (movement_type, code)
        group = group_cache.get(group_key)
        if not group:
            group_vals = {
                'custom_tes_description': description,
                'custom_active': True,
            }
            group = TesGroup.search([
                ('custom_movement_type', '=', movement_type),
                ('custom_tes_code', '=', code),
            ], limit=1)
            if group:
                group.write(group_vals)
            else:
                group = TesGroup.create(dict(
                    group_vals,
                    custom_movement_type=movement_type,
                    custom_tes_code=code,
                ))
            group_cache[group_key] = group
            groups_synced += 1

        tax = _find_or_create_tes_account_tax(
            env=env,
            movement_type=movement_type,
            transfer_type=transfer_type,
            tax_code=tax_code,
            tax_description=tax_description,
            account_code=account_code,
            percentage=percentage,
            sat_tax_code=sat_tax_code,
        )
        native_tax_ids.add(tax.id)

        line_vals = {
            'custom_account_tax_id': tax.id,
            'custom_transfer_type': transfer_type,
            'custom_totvs_tax_code': tax_code,
            'custom_tax_description': tax_description,
            'custom_account_code': account_code or False,
            'custom_tax_percentage': percentage,
            'custom_sat_tax_code': sat_tax_code or False,
        }

        tax_line_rec = TesTaxLine.search([
            ('custom_tes_group_id', '=', group.id),
            ('custom_totvs_tax_code', '=', tax_code),
            ('custom_transfer_type', '=', transfer_type),
            ('custom_tax_percentage', '=', percentage),
        ], limit=1)
        if not tax_line_rec:
            # Adopta una relación anterior a los nuevos campos TOTVS.
            tax_line_rec = TesTaxLine.search([
                ('custom_tes_group_id', '=', group.id),
                ('custom_account_tax_id', '=', tax.id),
            ], limit=1)

        if tax_line_rec:
            tax_line_rec.write(line_vals)
        else:
            TesTaxLine.create(dict(
                line_vals,
                custom_tes_group_id=group.id,
            ))
        tax_lines_synced += 1

    groups_deactivated, taxes_archived = _deactivate_missing_tes(
        env,
        seen_group_keys,
        native_tax_ids,
        archive_taxes=not tax_lines_skipped,
    )

    save_sync(
        env,
        'conn_13_tes_catalog',
        'success',
        len(items),
        tax_lines_synced,
    )

    return {
        'groups_synced': groups_synced,
        'tax_lines_synced': tax_lines_synced,
        'native_taxes_synced': len(native_tax_ids),
        'tax_lines_skipped': tax_lines_skipped,
        'groups_deactivated': groups_deactivated,
        'taxes_archived': taxes_archived,
    }


def _deactivate_missing_tes(env, seen_group_keys, native_tax_ids, archive_taxes=True):
    """
    Depura lo que TOTVS ya no devuelve en la Conexión 13: desactiva los TES
    (custom_active) y archiva los impuestos TOTVS de la compañía que no
    vinieron en la respuesta. Sin esto, un TES depurado en TOTVS seguía
    apareciendo en el selector con el mismo nombre que el vigente, y al
    elegirlo TOTVS rechazaba el alta del SKU (ej. "B1_TE := 002 < Invalido").

    Si un TES o impuesto vuelve a venir, la siguiente sincronización lo
    reactiva y lo reusa (búsqueda por código y active_test=False).

    No hace nada si no llegó ningún TES (respuesta vacía). Los impuestos
    solo se archivan si no se omitió ninguna línea: una línea omitida podría
    ser de un impuesto vigente.
    """
    if not seen_group_keys:
        return 0, 0

    missing_groups = env['custom.tes.group'].sudo().search([
        ('custom_active', '=', True),
    ]).filtered(
        lambda group: (group.custom_movement_type, group.custom_tes_code) not in seen_group_keys
    )
    if missing_groups:
        missing_groups.write({'custom_active': False})
        _logger.info(
            'conn_13_tes_catalog: TES desactivados (ya no los devuelve TOTVS): %s',
            ', '.join(missing_groups.mapped('custom_tes_code')),
        )

    if not archive_taxes:
        return len(missing_groups), 0

    Tax = env['account.tax'].sudo()
    missing_taxes = Tax.search([
        ('company_id', '=', env.company.id),
        ('custom_totvs_tax_code', '!=', False),
        ('id', 'not in', list(native_tax_ids)),
    ])
    if missing_taxes:
        missing_taxes.write({'active': False})
        _logger.info(
            'conn_13_tes_catalog: impuestos archivados (ya no los devuelve TOTVS): %s',
            ', '.join(missing_taxes.mapped('name')),
        )

    # Con los obsoletos archivados, los vigentes que se quedaron con el
    # nombre largo "[TOTVS ...]" por choque de nombres pueden tomar el
    # nombre limpio (IMP_DESCRI).
    Tax = Tax.with_context(active_test=False)
    for tax in Tax.browse(list(native_tax_ids)):
        plain_name = (tax.custom_totvs_tax_description or '').strip()
        if plain_name and tax.name != plain_name:
            new_name = _pick_tes_tax_name(Tax, tax, plain_name, tax.name, tax.type_tax_use)
            if new_name != tax.name:
                tax.with_context(active_test=True).write({'name': new_name})

    return len(missing_groups), len(missing_taxes)
