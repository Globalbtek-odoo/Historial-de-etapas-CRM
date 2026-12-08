import json
import logging

from odoo import http
from odoo.http import request
from odoo.addons.api.services.partner_code import VENDOR, find_partner_by_code, partner_totvs_code

from odoo.addons.api.services.product_code import find_product_by_code

_logger = logging.getLogger(__name__)


SERIE_FIELD_CANDIDATES = [
    'custom_serie',
]

DEFAULT_VENDOR_ACCOUNT_NAME = 'Otros gastos generales'


# ---------------------------------------------------------------------------
# Helpers base de autenticación
# ---------------------------------------------------------------------------

def _get_api_key():
    auth = request.httprequest.headers.get('Authorization', '')
    if auth.startswith('Bearer '):
        return auth[7:]
    return request.httprequest.headers.get('X-API-Key', '')


def _authenticate():
    api_key = _get_api_key()
    if not api_key:
        _logger.debug('Custom API Vendor Invoice: no API key provided')
        return None

    try:
        uid = request.env['res.users.apikeys']._check_credentials(
            scope='json',
            key=api_key,
        )
        if uid:
            _logger.debug(
                'Custom API Vendor Invoice: user %s authenticated successfully',
                uid,
            )
        return uid
    except Exception as e:
        _logger.error(
            'Custom API Vendor Invoice: auth error - %s',
            str(e),
            exc_info=True,
        )
        return None


def _get_env(user_id):
    """
    En Odoo 19 no se debe llamar request.env(cr=..., uid=...).
    Se actualiza el usuario de la request con request.update_env(user=...).
    """
    request.update_env(user=int(user_id))
    return request.env


# ---------------------------------------------------------------------------
# Helpers base de respuesta
# ---------------------------------------------------------------------------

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


class ExistingInvoiceNotDraftError(ValueError):
    """La referencia ya pertenece a una factura que no puede actualizarse."""


# ---------------------------------------------------------------------------
# Helpers base de log
# ---------------------------------------------------------------------------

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
        _logger.warning(
            'Custom API Vendor Invoice: error creating custom.log - %s',
            str(e),
        )


# ---------------------------------------------------------------------------
# Helpers base de resolución
# ---------------------------------------------------------------------------

def _get_first_value(body, keys):
    for key in keys:
        value = body.get(key)
        if value not in (None, ''):
            return value
    return None


def _field_exists(env, model_name, field_name):
    return field_name in env[model_name]._fields


def _resolve_company(env, company_code):
    Company = env['res.company']
    # TOTVS envía el RFC de la compañía (ej. DCE100226632) como company_code;
    # se busca primero por vat y, si no hay match, por nombre (compatibilidad).
    company = Company.search([('vat', '=', company_code)], limit=1)
    if not company:
        company = Company.search([('name', '=', company_code)], limit=1)
    if not company:
        raise ValueError(f"Compañía no encontrada: {company_code}")
    return company


def _resolve_product(env, product_code):
    if not product_code:
        return None

    return find_product_by_code(env['product.product'], product_code)


def _resolve_currency(env, code):
    currency = env['res.currency'].search(
        [('name', '=', code)],
        limit=1,
    )

    if currency:
        return currency.id

    mxn = env.ref('base.MXN', raise_if_not_found=False)
    if mxn:
        return mxn.id

    return env.company.currency_id.id


def _resolve_payment_method(env, code):
    if not code:
        return False

    if 'l10n_mx_edi.payment.method' not in env:
        return False

    method = env['l10n_mx_edi.payment.method'].search(
        [('code', '=', code)],
        limit=1,
    )
    return method.id if method else False


def _resolve_payment_term(env, payment_term_name, company):
    if payment_term_name in (None, ''):
        return False

    if not isinstance(payment_term_name, str):
        raise ValueError("El campo 'payment_term_name' debe ser texto")

    clean_name = payment_term_name.strip()
    if not clean_name:
        return False

    PaymentTerm = env['account.payment.term'].with_company(company)
    domain = [('name', '=', clean_name)]
    if 'company_id' in PaymentTerm._fields:
        domain.append(('company_id', 'in', [False, company.id]))

    payment_term = PaymentTerm.search(domain, limit=1)
    if not payment_term:
        raise ValueError(
            f"Término de pago no encontrado: '{clean_name}'"
        )

    return payment_term


def _resolve_purchase_order(env, id_odoo_oc, company, partner):
    if id_odoo_oc in (None, '', False):
        return False

    if isinstance(id_odoo_oc, bool):
        raise ValueError("El campo 'id_odoo_oc' debe ser un ID numérico")

    try:
        purchase_order_id = int(id_odoo_oc)
    except (TypeError, ValueError):
        raise ValueError("El campo 'id_odoo_oc' debe ser un ID numérico")

    if purchase_order_id <= 0:
        raise ValueError("El campo 'id_odoo_oc' debe ser mayor que cero")

    purchase = env['purchase.order'].browse(purchase_order_id).exists()
    if not purchase:
        raise ValueError(
            f"Orden de compra no encontrada con id_odoo_oc: {purchase_order_id}"
        )

    if purchase.company_id != company:
        raise ValueError(
            f"La orden de compra '{purchase.name}' no pertenece a la compañía "
            f"'{company.name}'"
        )

    if (
        purchase.partner_id.commercial_partner_id
        != partner.commercial_partner_id
    ):
        raise ValueError(
            f"La orden de compra '{purchase.name}' no pertenece al proveedor "
            f"'{partner.display_name}'"
        )

    return purchase


def _get_serie_field(env):
    Move = env['account.move']
    for field_name in SERIE_FIELD_CANDIDATES:
        field = Move._fields.get(field_name)
        if field and field.type in ('char', 'text'):
            return field_name
    return False


def _get_record_serie(record):
    for field_name in SERIE_FIELD_CANDIDATES:
        field = record._fields.get(field_name)
        if field and field.type in ('char', 'text'):
            return record[field_name] or None
    return None


def _resolve_vendor_by_rfc(env, rfc_proveedor):
    """
    Busca proveedor por RFC (res.partner.vat). rfc_proveedor es la llave
    principal para localizar y asociar el contacto al proveedor de la
    factura. Prioriza proveedores reales (supplier_rank > 0) y cae a
    cualquier contacto con ese RFC.
    """
    partner_model = env['res.partner']

    domain = [('vat', '=', rfc_proveedor)]
    if 'supplier_rank' in partner_model._fields:
        vendor = partner_model.search(
            domain + [('supplier_rank', '>', 0)],
            limit=1,
        )
        if vendor:
            return vendor

    return partner_model.search(domain, limit=1)


def _resolve_vendor_by_code(env, supplier_code):
    """
    Busca proveedor por Código proveedor TOTVS (y, si no, por Código
    cliente TOTVS). Primero intenta proveedores reales; si no encuentra,
    usa cualquier contacto con ese código. Esto evita fallar en bases donde
    supplier_rank aún no está actualizado.
    """
    partner_model = env['res.partner']

    if 'supplier_rank' in partner_model._fields:
        vendor = find_partner_by_code(partner_model, supplier_code, [('supplier_rank', '>', 0)], kind=VENDOR)
        if vendor:
            return vendor

    return find_partner_by_code(partner_model, supplier_code, kind=VENDOR)


def _resolve_vendor_from_body(env, body):
    """
    rfc_proveedor es la llave principal para buscar y asociar el contacto al
    proveedor de la factura. supplier_code (y sus alias) se usa como
    respaldo cuando no se recibe rfc_proveedor o no hay coincidencia por RFC.
    """
    rfc_proveedor = body.get('rfc_proveedor')
    if isinstance(rfc_proveedor, str):
        rfc_proveedor = rfc_proveedor.strip()

    supplier_code = _get_first_value(body, [
        'supplier_code',
        'vendor_code',
        'provider_code',
        'partner_code',
    ])

    if not rfc_proveedor and not supplier_code:
        raise ValueError(
            "Debe enviarse 'rfc_proveedor' o 'supplier_code' para "
            "identificar al proveedor"
        )

    if rfc_proveedor:
        vendor = _resolve_vendor_by_rfc(env, rfc_proveedor)
        if vendor:
            return vendor

    if supplier_code:
        vendor = _resolve_vendor_by_code(env, supplier_code)
        if vendor:
            return vendor

    raise ValueError(
        "Proveedor no encontrado. "
        f"rfc_proveedor='{rfc_proveedor}', supplier_code='{supplier_code}'"
    )


def _get_supplier_invoice_number(body):
    return _get_first_value(body, [
        'supplier_invoice_number',
        'invoice_number',
        'external_reference',
        'ref',
    ])


def _get_cfdi_uuid_from_body(body):
    """
    UUID fiscal recibido desde TOTVS.
    Se aceptan alias para evitar crear facturas sin UUID por diferencia de nombre.
    """
    return _get_first_value(body, [
        'cfdi_uuid',
        'uuid_factura',
        'uuid',
        'l10n_mx_edi_cfdi_uuid',
    ])


def _get_cfdi_uuid_field(env):
    """
    Campo donde se debe guardar el UUID fiscal en account.move.
    En localización MX normalmente es l10n_mx_edi_cfdi_uuid.
    """
    candidates = [
        'l10n_mx_edi_cfdi_uuid',
        'cfdi_uuid',
        'x_cfdi_uuid',
        'x_studio_cfdi_uuid',
    ]
    for field_name in candidates:
        if _field_exists(env, 'account.move', field_name):
            return field_name
    return False


def _get_record_cfdi_uuid(record):
    for field_name in [
        'l10n_mx_edi_cfdi_uuid',
        'cfdi_uuid',
        'x_cfdi_uuid',
        'x_studio_cfdi_uuid',
    ]:
        if field_name in record._fields:
            value = record[field_name]
            if value:
                return value
    return None


def _find_vendor_invoice_by_cfdi_uuid(env, cfdi_uuid, company):
    if not cfdi_uuid:
        return None

    cfdi_field = _get_cfdi_uuid_field(env)
    if not cfdi_field:
        return None

    return env['account.move'].search([
        ('move_type', '=', 'in_invoice'),
        (cfdi_field, '=', cfdi_uuid),
        ('company_id', '=', company.id),
    ], limit=1)


def _find_vendor_invoice_by_serie_and_ref(
    env,
    serie,
    supplier_invoice_number,
    partner,
    company,
):
    """Busca una factura por la combinación exacta serie + referencia."""
    if not supplier_invoice_number:
        raise ValueError(
            "Cuando no se envía UUID, el campo "
            "'supplier_invoice_number' es obligatorio"
        )

    if not isinstance(serie, str) or not serie.strip():
        raise ValueError(
            "Cuando no se envía UUID, el campo 'serie' es obligatorio"
        )

    serie_field = _get_serie_field(env)
    if not serie_field:
        raise ValueError(
            "No existe el campo de texto 'custom_serie' en account.move "
            "para buscar la factura por serie y referencia"
        )

    return env['account.move'].search([
        ('move_type', '=', 'in_invoice'),
        ('partner_id', '=', partner.id),
        ('company_id', '=', company.id),
        ('ref', '=', supplier_invoice_number),
        (serie_field, '=', serie.strip()),
    ], limit=1)


def _ensure_cfdi_uuid_saved(env, record, cfdi_uuid):
    """
    Evita falsos positivos: si TOTVS mandó UUID, el endpoint debe guardarlo
    o regresar error. No debe crear la factura silenciosamente sin CFDI.
    """
    if not cfdi_uuid:
        return

    cfdi_field = _get_cfdi_uuid_field(env)
    if not cfdi_field:
        raise ValueError(
            "Se recibió 'cfdi_uuid', pero no existe un campo de UUID CFDI en account.move. "
            "Instala/activa la localización mexicana o crea un campo técnico para guardar el UUID."
        )

    current_uuid = _get_record_cfdi_uuid(record)
    if current_uuid != cfdi_uuid:
        record.write({cfdi_field: cfdi_uuid})

    saved_uuid = _get_record_cfdi_uuid(record)
    if saved_uuid != cfdi_uuid:
        raise ValueError(
            f"No se pudo guardar el UUID CFDI '{cfdi_uuid}' en account.move.{cfdi_field}"
        )


# ---------------------------------------------------------------------------
# Helpers de factura proveedor
# ---------------------------------------------------------------------------

def _get_default_vendor_account(env, company):
    """
    Devuelve la cuenta contable fija utilizada por todas las líneas de
    factura de proveedor recibidas por este endpoint.

    La cuenta no se toma del producto, de su categoría ni del JSON.
    """
    Account = env['account.account'].with_company(company)
    domain = [('name', '=', DEFAULT_VENDOR_ACCOUNT_NAME)]

    # Compatibilidad entre versiones/localizaciones de Odoo donde la cuenta
    # puede estar ligada a una o a varias compañías.
    if 'company_ids' in Account._fields:
        domain.append(('company_ids', 'in', [company.id]))
    elif 'company_id' in Account._fields:
        domain.append(('company_id', '=', company.id))

    if 'deprecated' in Account._fields:
        domain.append(('deprecated', '=', False))

    account = Account.search(domain, limit=1)
    if not account:
        raise ValueError(
            "No se encontró la cuenta contable predeterminada "
            f"'{DEFAULT_VENDOR_ACCOUNT_NAME}' "
            f"para la compañía '{company.name}'"
        )

    return account


def _resolve_vendor_line_taxes(env, tax_names, company, line_number):
    """
    Resuelve exactamente los impuestos de compra enviados por TOTVS.

    No se usa el impuesto predeterminado del producto como reemplazo: si se
    recibió ``taxes``, todos sus nombres deben existir para la compañía de la
    factura. Un arreglo vacío es válido y elimina los impuestos de la línea.
    """
    if not isinstance(tax_names, list):
        raise ValueError(
            f"Línea {line_number}: el campo 'taxes' debe ser un array"
        )

    tax_ids = []

    for tax_index, tax_name in enumerate(tax_names):
        if not isinstance(tax_name, str) or not tax_name.strip():
            raise ValueError(
                f"Línea {line_number}: taxes[{tax_index}] debe contener "
                f"el nombre de un impuesto"
            )

        clean_tax_name = tax_name.strip()
        tax = env['account.tax'].with_company(company).search([
            ('name', '=', clean_tax_name),
            ('company_id', '=', company.id),
            ('type_tax_use', 'in', ['purchase', 'none']),
            ('active', '=', True),
        ], limit=1)

        if not tax:
            tax = _resolve_tes_group_purchase_taxes(
                env, clean_tax_name, company, line_number,
            )

        if not tax:
            raise ValueError(
                f"Línea {line_number}: no se encontró el impuesto de compra "
                f"ni el TES de entrada '{clean_tax_name}' para la compañía "
                f"'{company.name}'"
            )

        for tax_id in tax.ids:
            if tax_id not in tax_ids:
                tax_ids.append(tax_id)

    return tax_ids


def _resolve_tes_group_purchase_taxes(env, tes_name, company, line_number):
    """
    TOTVS suele mandar en ``taxes`` el nombre del TES (F4_DESC, ej.
    "GSTOS GRAL/IVA GRAL") o su código (F4_COD) en vez del nombre del
    impuesto de Odoo. Si no hay impuesto con ese nombre, se busca el TES de
    entrada y se usan todos los impuestos que la Conexión 13 le asoció en
    la compañía de la factura.
    """
    if 'custom.tes.group' not in env:
        return env['account.tax']

    groups = env['custom.tes.group'].search([
        '|',
        ('custom_tes_description', '=', tes_name),
        ('custom_tes_code', '=', tes_name),
        ('custom_movement_type', 'in', ['entrada', 'ambos']),
        ('custom_active', '=', True),
    ])
    if not groups:
        return env['account.tax']
    if len(groups) > 1:
        raise ValueError(
            f"Línea {line_number}: '{tes_name}' coincide con varios TES de "
            f"entrada ({', '.join(groups.mapped('custom_tes_code'))}); "
            f"enviar el código del TES"
        )

    taxes = groups.custom_tax_line_ids.custom_account_tax_id.filtered(
        lambda tax: tax.company_id == company and tax.active
    )
    if not taxes:
        raise ValueError(
            f"Línea {line_number}: el TES '{tes_name}' "
            f"({groups.custom_tes_code}) no tiene impuestos en la compañía "
            f"'{company.name}'; ejecutar la Conexión 13 con esa compañía"
        )
    return taxes


def _resolve_purchase_line(env, purchase, product, line_number):
    if not purchase:
        return False

    if not _field_exists(env, 'account.move.line', 'purchase_line_id'):
        raise ValueError(
            "No existe account.move.line.purchase_line_id. "
            "Verifica que el módulo de Compras esté instalado."
        )

    purchase_line = purchase.order_line.filtered(
        lambda po_line: (
            not po_line.display_type
            and po_line.product_id == product
        )
    )[:1]

    if not purchase_line:
        raise ValueError(
            f"Línea {line_number}: el producto '{product.default_code}' no "
            f"pertenece a la orden de compra '{purchase.name}'"
        )

    return purchase_line


def _link_existing_invoice_lines_to_purchase(env, record, purchase):
    """
    Vincula también facturas borrador creadas por una llamada anterior.
    purchase.order obtiene sus facturas desde purchase_line_id, por lo que
    esta relación habilita el botón inteligente de Facturas en la compra.
    """
    if not purchase:
        return

    invoice_lines = record.invoice_line_ids.filtered(
        lambda move_line: (
            move_line.display_type in (False, 'product')
            and move_line.product_id
        )
    )

    for index, move_line in enumerate(invoice_lines):
        purchase_line = _resolve_purchase_line(
            env,
            purchase,
            move_line.product_id,
            index + 1,
        )
        if move_line.purchase_line_id != purchase_line:
            move_line.write({'purchase_line_id': purchase_line.id})


def _build_vendor_invoice_lines(env, lines, company, purchase=False):
    result = []

    if not lines:
        raise ValueError("El campo 'invoice_lines' es obligatorio")

    # Todas las líneas usan la misma cuenta fija; no se consulta la cuenta de
    # gasto configurada en el producto o en su categoría.
    account = _get_default_vendor_account(env, company)

    for index, line in enumerate(lines):
        product_code = line.get('product_code')
        if not product_code:
            raise ValueError(
                f"Línea {index + 1}: el campo 'product_code' es obligatorio"
            )

        product = _resolve_product(env, product_code)
        if not product:
            raise ValueError(
                f"Línea {index + 1}: no se encontró el producto "
                f"con product_code '{product_code}'"
            )

        quantity = line.get('quantity')
        if quantity is None:
            quantity = 1

        price_unit = line.get('unit_price')
        if price_unit is None:
            price_unit = line.get('price_unit')
        if price_unit is None:
            price_unit = 0.0

        line_vals = {
            'quantity': quantity,
            'price_unit': price_unit,
            'account_id': account.id,
            'name': line.get('description') or 'Línea de proveedor',
        }

        if product:
            line_vals['product_id'] = product.id
            line_vals['name'] = line.get('description') or product.display_name

        if line.get('discount') is not None:
            line_vals['discount'] = line.get('discount')

        if line.get('analytic_distribution'):
            line_vals['analytic_distribution'] = line['analytic_distribution']

        # Al recibir taxes se asigna explícitamente el arreglo completo para
        # impedir que Odoo conserve el IVA de compra predeterminado del
        # producto. taxes: [] deja la línea sin impuestos.
        if 'taxes' in line:
            tax_ids = _resolve_vendor_line_taxes(
                env,
                line.get('taxes'),
                company,
                index + 1,
            )
            line_vals['tax_ids'] = [(6, 0, tax_ids)]

        if purchase:
            purchase_line = _resolve_purchase_line(
                env,
                purchase,
                product,
                index + 1,
            )
            line_vals['purchase_line_id'] = purchase_line.id

        result.append((0, 0, line_vals))

    return result


def _parse_id_odoo_pv(value):
    """'id_odoo_pv' (ID de Odoo del pedido de venta) es opcional: null o
    vacío se guarda vacío; si llega, debe ser un ID numérico."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return False
    if isinstance(value, bool):
        raise ValueError("El campo 'id_odoo_pv' debe ser un ID numérico")
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value).strip()
    if not text.isdigit():
        raise ValueError("El campo 'id_odoo_pv' debe ser un ID numérico")
    return text


def _build_vendor_invoice_vals(env, body, partner, company, purchase=False):
    supplier_invoice_number = _get_supplier_invoice_number(body)

    vals = {
        # Factura de proveedor:
        # Contabilidad > Proveedores > Facturas
        'move_type': 'in_invoice',
        'partner_id': partner.id,
        'company_id': company.id,
        'invoice_date': body.get('invoice_date') or False,
        'invoice_date_due': body.get('due_date') or False,
        # Folio externo del proveedor.
        'ref': supplier_invoice_number or False,
        'invoice_origin': (
            purchase.name
            if purchase
            else body.get('origin_reference') or False
        ),
        'currency_id': _resolve_currency(
            env,
            body.get('currency_code') or 'MXN',
        ),
        'invoice_line_ids': _build_vendor_invoice_lines(
            env,
            body.get('invoice_lines'),
            company,
            purchase,
        ),
    }

    cfdi_uuid = _get_cfdi_uuid_from_body(body)
    cfdi_field = _get_cfdi_uuid_field(env)
    if cfdi_uuid and cfdi_field:
        vals[cfdi_field] = cfdi_uuid

    # Opcional: solo se escribe si viene en el JSON (aunque sea null/vacío).
    if 'id_odoo_pv' in body and _field_exists(env, 'account.move', 'custom_id_odoo_pv'):
        vals['custom_id_odoo_pv'] = _parse_id_odoo_pv(body.get('id_odoo_pv'))

    payment_method_id = _resolve_payment_method(env, body.get('payment_method_code'))
    if payment_method_id and _field_exists(env, 'account.move', 'l10n_mx_edi_payment_method_id'):
        vals['l10n_mx_edi_payment_method_id'] = payment_method_id

    if 'payment_term_name' in body:
        payment_term = _resolve_payment_term(
            env,
            body.get('payment_term_name'),
            company,
        )
        vals['invoice_payment_term_id'] = (
            payment_term.id if payment_term else False
        )

    if 'serie' in body:
        serie = body.get('serie')
        if serie is not None and not isinstance(serie, str):
            raise ValueError("El campo 'serie' debe ser texto")

        serie_field = _get_serie_field(env)
        if not serie_field:
            raise ValueError(
                "No existe un campo de texto para guardar 'serie' en "
                "account.move. Crea el campo técnico 'custom_serie', "
                "'x_serie' o 'x_studio_serie'."
            )

        vals[serie_field] = serie.strip() if serie else False

    return vals


def _attach_file_to_chatter(env, record, b64_content, filename, mimetype):
    if not b64_content:
        return

    try:
        attachment = env['ir.attachment'].create({
            'name': filename,
            'type': 'binary',
            'datas': b64_content,
            'res_model': 'account.move',
            'res_id': record.id,
            'mimetype': mimetype,
        })
        record.message_post(
            body=f'Archivo adjunto desde ERP externo: <b>{filename}</b>',
            attachment_ids=[attachment.id],
        )
    except Exception as e:
        _logger.warning(
            'Custom API Vendor Invoice: error adjuntando %s al chatter - %s',
            filename,
            str(e),
        )


# ---------------------------------------------------------------------------
# Serialización
# ---------------------------------------------------------------------------

def _get_record_purchase_order(record):
    if 'purchase_line_id' not in record.env['account.move.line']._fields:
        return False

    purchase_orders = record.invoice_line_ids.mapped(
        'purchase_line_id.order_id'
    )
    return purchase_orders[:1]


def _serialize_vendor_invoice(record):
    purchase = _get_record_purchase_order(record)

    return {
        # En este endpoint idodoo = ID interno de la factura proveedor creada.
        'idodoo': record.id,
        'id': record.id,
        'invoice_number': record.name,
        'document_type': record.move_type,
        'supplier_code': partner_totvs_code(record.partner_id, VENDOR),
        'rfc_proveedor': record.partner_id.commercial_partner_id.vat or None,
        'supplier_name': record.partner_id.name or '',
        'supplier_invoice_number': record.ref or None,
        'invoice_date': str(record.invoice_date) if record.invoice_date else None,
        'due_date': str(record.invoice_date_due) if record.invoice_date_due else None,
        'origin_reference': record.invoice_origin or None,
        'id_odoo_oc': purchase.id if purchase else None,
        'id_odoo_pv': (
            int(record.custom_id_odoo_pv)
            if getattr(record, 'custom_id_odoo_pv', False)
            and str(record.custom_id_odoo_pv).isdigit()
            else None
        ),
        'purchase_order_number': purchase.name if purchase else None,
        'currency_code': record.currency_id.name if record.currency_id else None,
        'company_code': record.company_id.name if record.company_id else None,
        'payment_term_name': (
            record.invoice_payment_term_id.name
            if record.invoice_payment_term_id
            else None
        ),
        'serie': _get_record_serie(record),
        'payment_status': record.payment_state,
        'subtotal_amount': record.amount_untaxed,
        'tax_amount': record.amount_tax,
        'total_amount': record.amount_total,
        'residual_amount': record.amount_residual,
        'cfdi_uuid': _get_record_cfdi_uuid(record),
        'payment_method_code': (
            record.l10n_mx_edi_payment_method_id.code
            if getattr(record, 'l10n_mx_edi_payment_method_id', False)
            else None
        ),
        'create_date': record.create_date.isoformat() if record.create_date else None,
        'write_date': record.write_date.isoformat() if record.write_date else None,
    }


# ---------------------------------------------------------------------------
# Controller - Factura proveedor
# ---------------------------------------------------------------------------

class InvoiceDocumentVendorSummaryController(http.Controller):

    @http.route(
        '/api/v1/custom/invoice-document-vendor-summary',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def upsert_invoice_document_vendor_summary(self, **_kwargs):
        user_id = _authenticate()

        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(payload={}, response_data=response_data, user_id=False)
            return _json(response_data, status=401)

        try:
            body = json.loads(request.httprequest.data or '{}')
        except json.JSONDecodeError:
            response_data = _err_payload('El cuerpo de la solicitud no es JSON válido')
            _create_api_log(
                payload={
                    'raw_body': request.httprequest.data.decode(
                        'utf-8',
                        errors='ignore',
                    ) if request.httprequest.data else '',
                },
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        try:
            env = _get_env(user_id)

            # La creación/actualización y la publicación son atómicas. Si
            # action_post() falla, el savepoint evita conservar una factura
            # nueva en borrador o una actualización parcial.
            with env.cr.savepoint():
                partner = _resolve_vendor_from_body(env, body)

                if not body.get('company_code'):
                    raise ValueError("El campo 'company_code' es obligatorio")
                company = _resolve_company(env, body['company_code'])
                purchase = _resolve_purchase_order(
                    env,
                    body.get('id_odoo_oc'),
                    company,
                    partner,
                )

                cfdi_uuid = _get_cfdi_uuid_from_body(body)
                supplier_invoice_number = _get_supplier_invoice_number(body)

                # Prioridad de identificación solicitada por TOTVS:
                # 1. Si llega UUID, se busca únicamente por UUID.
                # 2. Si el UUID está vacío, se busca por la combinación exacta
                #    custom_serie + ref.
                # 3. Si no existe coincidencia, se crea una factura nueva.
                if cfdi_uuid:
                    existing = _find_vendor_invoice_by_cfdi_uuid(
                        env,
                        cfdi_uuid,
                        company,
                    )
                else:
                    existing = _find_vendor_invoice_by_serie_and_ref(
                        env,
                        body.get('serie'),
                        supplier_invoice_number,
                        partner,
                        company,
                    )

                if existing:
                    # Este endpoint publica automáticamente las facturas. En
                    # Odoo no es válido sobrescribir los datos contables de un
                    # movimiento publicado. Si TOTVS reenvía una referencia ya
                    # registrada, se responde un conflicto claro y no se toca
                    # la factura existente.
                    if existing.state != 'draft':
                        raise ExistingInvoiceNotDraftError(
                            "La factura de proveedor ya existe y no está en "
                            "borrador. "
                            f"ID Odoo: {existing.id}; "
                            f"número: {existing.name}; "
                            "referencia: "
                            f"{existing.ref or supplier_invoice_number}; "
                            f"estado: {existing.state}. "
                            "No se modificó ningún dato. Para crear otra "
                            "factura utiliza un supplier_invoice_number "
                            "diferente."
                        )

                    vals = _build_vendor_invoice_vals(
                        env,
                        body,
                        partner,
                        company,
                        purchase,
                    )

                    # La factura existente está en borrador. Se reemplazan sus
                    # líneas en vez de agregarlas y después se publica.
                    new_lines = vals.get('invoice_line_ids', [])
                    vals['invoice_line_ids'] = [
                        (5, 0, 0),
                        *new_lines,
                    ]
                    vals.pop('move_type', None)

                    existing.write(vals)
                    record = existing
                    action = 'updated'
                else:
                    vals = _build_vendor_invoice_vals(
                        env,
                        body,
                        partner,
                        company,
                        purchase,
                    )
                    record = env['account.move'].create(vals)
                    action = 'created'

                # Si la factura ya existía en borrador, se ligan sus líneas a
                # la OC antes de publicarla. Para facturas nuevas la relación
                # ya fue incluida desde los valores de creación.
                if purchase and record.state == 'draft':
                    _link_existing_invoice_lines_to_purchase(
                        env,
                        record,
                        purchase,
                    )

                # Todas las facturas de proveedor creadas o actualizadas por
                # este endpoint deben quedar publicadas. El estado ya no
                # depende de ningún campo recibido en el JSON.
                if record.state == 'draft':
                    try:
                        # La notificación se manda al final de la petición.
                        record.with_company(company).with_context(
                            custom_skip_document_notification=True,
                        ).action_post()
                    except Exception as post_error:
                        raise ValueError(
                            "No se pudo publicar la factura de proveedor: "
                            f"{str(post_error)}"
                        ) from post_error

                # Se descarta cualquier valor almacenado en caché y se vuelve
                # a consultar la factura. Nunca se responde success mientras
                # el movimiento continúe en borrador.
                record.invalidate_recordset(['state', 'name'])
                record = env['account.move'].browse(record.id).exists()

                if not record or record.state != 'posted':
                    raise ValueError(
                        f"No se pudo publicar la factura de proveedor. "
                        f"Estado actual: {record.state if record else 'no encontrado'}"
                    )

                # Si TOTVS mandó UUID, se comprueba antes de confirmar éxito.
                _ensure_cfdi_uuid_saved(env, record, cfdi_uuid)

            if body.get('pdf_contenido') and body.get('pdf_nombre'):
                _attach_file_to_chatter(
                    env,
                    record,
                    b64_content=body['pdf_contenido'],
                    filename=body['pdf_nombre'],
                    mimetype='application/pdf',
                )

            if body.get('xml_contenido') and body.get('xml_nombre'):
                _attach_file_to_chatter(
                    env,
                    record,
                    b64_content=body['xml_contenido'],
                    filename=body['xml_nombre'],
                    mimetype='application/xml',
                )

            # Notificación al usuario final: factura de proveedor recibida
            # por el endpoint (queda en el chatter). Nunca rompe la respuesta.
            if hasattr(record, '_notify_vendor_bill_posted'):
                record._notify_vendor_bill_posted(
                    source=(
                        'Endpoint de TOTVS (factura creada)'
                        if action == 'created'
                        else 'Endpoint de TOTVS (factura actualizada)'
                    ),
                )

            response_data = _ok_payload({
                **_serialize_vendor_invoice(record),
                '_action': action,
            })
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data)

        except ExistingInvoiceNotDraftError as e:
            response_data = _err_payload(str(e))
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=409)

        except ValueError as e:
            response_data = _err_payload(str(e))
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=400)

        except Exception as e:
            _logger.error(
                'Custom API Vendor Invoice: error en invoice-document-vendor-summary - %s',
                str(e),
                exc_info=True,
            )
            response_data = _err_payload(f'Error interno: {str(e)}')
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=500)
