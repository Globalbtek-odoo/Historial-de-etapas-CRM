import json
import logging
from datetime import datetime

from odoo import http, fields
from odoo.http import request

from odoo.addons.api.services.product_code import find_product_by_code
from odoo.addons.api.services.partner_code import VENDOR, find_partner_by_code, partner_totvs_code

_logger = logging.getLogger(__name__)


# =============================================================================
# CONFIGURACIÓN
# =============================================================================

# Campo proyecto dentro de purchase.order.

PROJECT_FIELD_CANDIDATES = [
    "project_id",
    "x_project_id",
    "x_studio_project_id",
    "x_purchase_project_id",
    "x_project_project_id",
]


# =============================================================================
# HELPERS GENERALES
# =============================================================================

def _get_api_key():
    auth = request.httprequest.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return auth[7:].strip()
    return request.httprequest.headers.get("X-API-Key", "").strip()


def _authenticate():
    api_key = _get_api_key()
    if not api_key:
        return None

    try:
        uid = request.env["res.users.apikeys"]._check_credentials(
            scope="json",
            key=api_key,
        )
        return uid
    except Exception as e:
        _logger.warning("Custom API: autenticación fallida - %s", str(e))
        return None


def _json(data, status=200):
    return request.make_response(
        json.dumps(data, ensure_ascii=False, default=str),
        headers=[("Content-Type", "application/json; charset=utf-8")],
        status=status,
    )


def _ok_payload(data):
    return {
        "success": True,
        "data": data,
        "error": None,
    }


def _err_payload(message):
    return {
        "success": False,
        "data": None,
        "error": message,
    }


def _get_request_headers():
    try:
        return dict(request.httprequest.headers)
    except Exception:
        return {}


def _create_api_log(payload=None, response_data=None, user_id=False):
    """
    Crea log si existe el modelo custom.log.
    Si el log falla, no debe romper el endpoint.
    """
    try:
        Log = request.env["custom.log"].sudo()
        if hasattr(Log, "create_log"):
            Log.create_log(
                custom_url=request.httprequest.url,
                custom_request={
                    "headers": _get_request_headers(),
                    "payload": payload or {},
                },
                custom_response=response_data or {},
                custom_user_id=user_id or False,
            )
        else:
            Log.create({
                "custom_url": request.httprequest.url,
                "custom_request": json.dumps({
                    "headers": _get_request_headers(),
                    "payload": payload or {},
                }, ensure_ascii=False, default=str),
                "custom_response": json.dumps(response_data or {}, ensure_ascii=False, default=str),
                "custom_user_id": user_id or False,
            })
    except Exception as e:
        _logger.warning("Custom API: no se pudo crear custom.log - %s", str(e))


def _payload_for_log(payload):
    """El PDF en base64 no se guarda en custom.log, solo su tamaño."""
    if not isinstance(payload, dict):
        return payload

    def strip(node):
        if not isinstance(node, dict) or not node.get("pdf_contenido"):
            return node
        return dict(node, pdf_contenido=f"<base64 omitido: {len(str(node['pdf_contenido']))} caracteres>")

    cleaned = strip(payload)
    if isinstance(cleaned.get("purchase_orders"), list):
        cleaned = dict(cleaned, purchase_orders=[strip(po) for po in cleaned["purchase_orders"]])
    return cleaned


def _attach_file_to_chatter(env, record, b64_content, filename, mimetype):
    """Igual que el endpoint de factura de cliente (invoice.py): adjunta el
    archivo al chatter; si falla, no rompe el endpoint."""
    if not b64_content:
        return
    try:
        attachment = env["ir.attachment"].create({
            "name": filename,
            "type": "binary",
            "datas": b64_content,
            "res_model": record._name,
            "res_id": record.id,
            "mimetype": mimetype,
        })
        record.message_post(
            body=f"Archivo adjunto desde ERP externo: <b>{filename}</b>",
            attachment_ids=[attachment.id],
        )
    except Exception as e:
        _logger.warning(
            "Custom API Purchase Order: error adjuntando %s al chatter - %s",
            filename,
            str(e),
        )


def _parse_date(value):
    """
    Convierte fechas simples YYYY-MM-DD a string usable por Odoo.
    Para Datetime, se usa fields.Datetime si hace falta.
    """
    if not value:
        return False

    if isinstance(value, str):
        value = value.strip()
        if not value:
            return False
        return value

    return value


def _safe_float(value, default=0.0):
    if value in (None, ""):
        return default
    try:
        return float(value)
    except Exception:
        return default


# =============================================================================
# HELPERS DE RESOLUCIÓN ODOO
# =============================================================================

def _resolve_project(env, project_code=None, project_name=None):
    """
    Busca project.project.

    Lógica:
    1. Busca por project_code en Código proyecto TOTVS (custom_project_code)
       o, si existe, en x_project_code.
    2. Si no encuentra, busca por project_name.
    Ambos son opcionales; sin ninguno la OC queda sin proyecto.
    """
    Project = env["project.project"]

    project_code = (project_code or "").strip()
    project_name = (project_name or "").strip()

    for code_field in ("custom_project_code", "x_project_code"):
        if project_code and code_field in Project._fields:
            project = Project.search([(code_field, "=", project_code)], limit=1)
            if project:
                return project

    if project_name:
        project = Project.search([("name", "=", project_name)], limit=1)
        if project:
            return project

    return Project.browse()


def _resolve_partner(env, partner_code=None, partner_name=None, is_vendor=True):
    """
    Busca proveedor/contacto por código TOTVS. Si no existe y viene nombre,
    lo crea. vendor_code -> res.partner.custom_vendor_code
    """
    Partner = env["res.partner"]

    partner_code = (partner_code or "").strip()
    partner_name = (partner_name or "").strip()

    if partner_code:
        partner = find_partner_by_code(Partner, partner_code, kind=VENDOR)
        if partner:
            return partner

    if partner_name:
        domain = [("name", "=", partner_name)]
        partner = Partner.search(domain, limit=1)
        if partner:
            if partner_code and not partner.custom_vendor_code:
                partner.write({"custom_vendor_code": partner_code})
            return partner

        vals = {
            "name": partner_name,
            "custom_vendor_code": partner_code or False,
        }
        if is_vendor and "supplier_rank" in Partner._fields:
            vals["supplier_rank"] = 1
        return Partner.create(vals)

    return Partner.browse()


def _resolve_user(env, login=None):
    login = (login or "").strip()
    if not login:
        return env["res.users"].browse()

    return env["res.users"].search([("login", "=", login)], limit=1)


def _resolve_company(env, company_code=None):
    company_code = (company_code or "").strip()
    if not company_code:
        return env["res.company"].browse()

    Company = env["res.company"]
    # TOTVS envía el RFC de la compañía (ej. DCE100226632) como company_code;
    # se busca primero por vat y, si no hay match, por nombre (compatibilidad).
    company = Company.search([("vat", "=", company_code)], limit=1)
    return company or Company.search([("name", "=", company_code)], limit=1)


def _resolve_currency(env, currency_code=None):
    currency_code = (currency_code or "").strip()
    if not currency_code:
        return env.company.currency_id

    currency = env["res.currency"].search([("name", "=", currency_code)], limit=1)
    return currency or env.company.currency_id


def _resolve_product(env, product_code=None, product_name=None):
    """
    Busca producto por CRMCode y, si no hay, por SKU (default_code).
    No crea productos automáticamente para evitar duplicados de catálogo.
    """
    Product = env["product.product"]

    product_code = (product_code or "").strip()
    product_name = (product_name or "").strip()

    if product_code:
        product = find_product_by_code(Product, product_code)
        if product:
            return product

    if product_name:
        product = Product.search([("name", "=", product_name)], limit=1)
        if product:
            return product

    return Product.browse()


def _resolve_uom(env, product, uom_name=None):
    """
    Determina unidad de medida.

   
    """
    uom_name = (uom_name or "").strip()

    if uom_name:
        uom = env["uom.uom"].search([("name", "=", uom_name)], limit=1)
        if uom:
            return uom

    if product:
        if "uom_po_id" in product._fields and product.uom_po_id:
            return product.uom_po_id

        tmpl = product.product_tmpl_id if "product_tmpl_id" in product._fields else False
        if tmpl:
            if "uom_po_id" in tmpl._fields and tmpl.uom_po_id:
                return tmpl.uom_po_id
            if "uom_id" in tmpl._fields and tmpl.uom_id:
                return tmpl.uom_id

        if "uom_id" in product._fields and product.uom_id:
            return product.uom_id

    return env["uom.uom"].browse()


def _get_purchase_line_uom_field(PurchaseLine):
    """
   
    """
    for field_name in ["product_uom_id", "product_uom"]:
        if field_name in PurchaseLine._fields:
            return field_name
    return False


def _get_purchase_line_tax_field(PurchaseLine):
    """
    Obtiene el campo many2many de impuestos de purchase.order.line.

    En Odoo estándar se llama taxes_id, pero se conserva compatibilidad con
    instalaciones o personalizaciones que lo expongan como tax_ids.
    """
    for field_name in ["taxes_id", "tax_ids"]:
        if field_name in PurchaseLine._fields:
            return field_name
    return False


def _resolve_sale_order(env, sales_order_number=None):
    """
    Busca sale.order por nombre/folio, para asociar la OC a la venta de
    origen (campo 'sales_order' en el encabezado de cada OC).
    """
    sales_order_number = (sales_order_number or "").strip()
    if not sales_order_number:
        return env["sale.order"].browse()

    return env["sale.order"].search([("name", "=", sales_order_number)], limit=1)


def _parse_sale_order_id(value):
    """id_odoo_pv: id (llave primaria) del pedido de venta en Odoo. Vacío o
    null = no se envió. Devuelve (id, error)."""
    if value in (None, "", 0, "0"):
        return None, None
    try:
        sale_order_id = int(str(value).strip())
    except (TypeError, ValueError):
        return None, f"'id_odoo_pv' debe ser un número entero, se recibió '{value}'"
    if sale_order_id <= 0:
        return None, f"'id_odoo_pv' debe ser un número entero positivo, se recibió '{value}'"
    return sale_order_id, None


def _resolve_payment_term(env, term_name=None):
    """
    Busca account.payment.term por nombre exacto ('payment_term_name').
    No crea el término si no existe.
    """
    term_name = (term_name or "").strip()
    if not term_name:
        return env["account.payment.term"].browse()

    return env["account.payment.term"].search([("name", "=", term_name)], limit=1)


def _resolve_taxes(env, tax_names, company=None):
    """
    Resuelve impuestos de compra por nombre exacto y compañía.

    Devuelve dos listas: IDs encontrados y nombres no encontrados. Un impuesto
    con el mismo nombre, pero configurado para ventas o para otra compañía, se
    considera inexistente para la orden de compra recibida.

    Los impuestos faltantes no se ignoran para evitar que Odoo asigne
    automáticamente los impuestos de compra configurados en el producto.
    """
    if not tax_names:
        return [], []

    company = company or env.company
    Tax = env["account.tax"].with_company(company)
    tax_ids = []
    missing_tax_names = []

    for tax_name in tax_names:
        tax_name = str(tax_name or "").strip()
        if not tax_name:
            missing_tax_names.append(tax_name)
            continue

        domain = [("name", "=", tax_name)]

        if "type_tax_use" in Tax._fields:
            domain.append(("type_tax_use", "=", "purchase"))

        if "company_id" in Tax._fields:
            domain.append(("company_id", "=", company.id))
        elif "company_ids" in Tax._fields:
            domain.append(("company_ids", "in", [company.id]))

        if "active" in Tax._fields:
            domain.append(("active", "=", True))

        tax = Tax.search(domain, limit=1)
        if tax:
            tax_ids.append(tax.id)
        else:
            missing_tax_names.append(tax_name)

    return tax_ids, missing_tax_names


def _validate_requested_taxes(env, purchase_orders, root_company_code=None):
    """
    Valida todos los impuestos del lote antes de crear, actualizar o eliminar
    información de las órdenes de compra.

    Si un impuesto no existe, el controlador devuelve HTTP 400 antes de hacer
    cualquier cambio funcional en Odoo. Esto evita que una OC quede creada,
    actualizada o sin líneas por un error detectado después del procesamiento.
    """
    errors = []

    for po_index, po_data in enumerate(purchase_orders, start=1):
        if not isinstance(po_data, dict):
            continue

        po_number = (po_data.get("purchase_order_number") or "").strip()
        products = po_data.get("products")
        company_code = (
            po_data.get("company_code")
            or root_company_code
            or ""
        )
        company = _resolve_company(env, company_code) or env.company

        if not isinstance(products, list):
            continue

        for line_index, line in enumerate(products, start=1):
            if not isinstance(line, dict) or "taxes" not in line:
                continue

            product_code = (line.get("product_code") or "").strip()
            product_name = (line.get("product_name") or "").strip()
            requested_taxes = line.get("taxes")

            if not isinstance(requested_taxes, list):
                errors.append({
                    "index": po_index,
                    "purchase_order_number": po_number,
                    "line_index": line_index,
                    "product_code": product_code,
                    "product_name": product_name,
                    "taxes": requested_taxes,
                    "error": (
                        "El campo 'taxes' debe ser un arreglo de nombres de "
                        "impuestos; no se procesó ninguna orden de compra"
                    ),
                })
                continue

            _tax_ids, missing_tax_names = _resolve_taxes(
                env,
                requested_taxes,
                company=company,
            )

            for missing_tax_name in missing_tax_names:
                displayed_tax_name = missing_tax_name or "(vacío)"
                errors.append({
                    "index": po_index,
                    "purchase_order_number": po_number,
                    "line_index": line_index,
                    "product_code": product_code,
                    "product_name": product_name,
                    "tax_name": missing_tax_name,
                    "company_id": company.id,
                    "company_name": company.name,
                    "error": (
                        "No se encontró el impuesto de compra exacto "
                        f"'{displayed_tax_name}' para la compañía "
                        f"'{company.name}'; no se procesó ninguna orden de compra"
                    ),
                })

    return errors


def _get_project_field(PurchaseOrder):
    for field_name in PROJECT_FIELD_CANDIDATES:
        if field_name in PurchaseOrder._fields:
            return field_name
    return False


def _find_purchase_order(env, po_number):
    po_number = (po_number or "").strip()
    if not po_number:
        return env["purchase.order"].browse()

    return env["purchase.order"].search([("name", "=", po_number)], limit=1)


def _format_purchase_order(po, products_processed=0, status="processed"):
    return {
        "id": po.id,
        "idodoo": po.id,
        "purchase_order_number": po.name,
        "vendor_code": partner_totvs_code(po.partner_id, VENDOR) if po.partner_id else None,
        "vendor_name": po.partner_id.name if po.partner_id else None,
        "purchase_order_total": po.amount_total if "amount_total" in po._fields else None,
        "purchase_order_status": po.state if "state" in po._fields else None,
        "id_odoo_pv": po.custom_sale_order_id.id or None if "custom_sale_order_id" in po._fields else None,
        "sales_order": po.custom_sale_order_id.name or None if "custom_sale_order_id" in po._fields else None,
        "project_id": po.project_id.id or None if "project_id" in po._fields else None,
        "products_processed": products_processed,
        "status": status,
    }


# =============================================================================
# CONTROLLER
# =============================================================================

class PurchaseOrderSummaryController(http.Controller):

    @http.route(
        "/api/v1/custom/purchase-order-summary",
        type="http",
        auth="none",
        methods=["POST"],
        csrf=False,
        cors="*",
    )
    def receive_purchase_order_summary(self, **_kwargs):
        user_id = _authenticate()

        if not user_id:
            response_data = _err_payload("API Key inválida o no proporcionada")
            _create_api_log(payload={}, response_data=response_data, user_id=False)
            return _json(response_data, status=401)

        try:
            body = json.loads(request.httprequest.data or "{}")
        except json.JSONDecodeError:
            response_data = _err_payload("El cuerpo de la solicitud no es JSON válido")
            _create_api_log(
                payload={
                    "raw_body": (request.httprequest.data or b"").decode(
                        "utf-8",
                        errors="ignore",
                    )
                },
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        root_project_code = (body.get("project_code") or "").strip()
        root_project_name = (body.get("project_name") or "").strip()
        root_sale_order_id, root_sale_order_id_error = _parse_sale_order_id(body.get("id_odoo_pv"))
        purchase_orders = body.get("purchase_orders")

        if root_sale_order_id_error:
            response_data = _err_payload(root_sale_order_id_error)
            _create_api_log(payload=_payload_for_log(body), response_data=response_data, user_id=user_id)
            return _json(response_data, status=400)

        if not isinstance(purchase_orders, list) or not purchase_orders:
            response_data = _err_payload("El campo 'purchase_orders' es obligatorio y debe ser un arreglo con al menos una OC")
            _create_api_log(payload=_payload_for_log(body), response_data=response_data, user_id=user_id)
            return _json(response_data, status=400)

        try:
            env = request.env(user=user_id)
            PurchaseOrder = env["purchase.order"]
            PurchaseLine = env["purchase.order.line"]

            # Validación atómica previa: ningún proveedor, encabezado o línea
            # se crea/modifica hasta comprobar que todos los impuestos enviados
            # existen en Odoo.
            tax_validation_errors = _validate_requested_taxes(
                env,
                purchase_orders,
                root_company_code=body.get("company_code"),
            )

            if tax_validation_errors:
                missing_tax_names = sorted({
                    error.get("tax_name") or "(vacío)"
                    for error in tax_validation_errors
                    if "tax_name" in error
                })

                if missing_tax_names:
                    error_message = (
                        "No se encontraron los siguientes impuestos en Odoo: "
                        f"{', '.join(missing_tax_names)}. "
                        "No se procesó ninguna orden de compra"
                    )
                else:
                    error_message = (
                        "El campo 'taxes' tiene un formato inválido. "
                        "No se procesó ninguna orden de compra"
                    )

                response_data = _err_payload(error_message)
                response_data["data"] = {
                    "project_code": root_project_code,
                    "project_name": root_project_name,
                    "orders_processed": 0,
                    "orders": [],
                    "errors": tax_validation_errors,
                }
                _create_api_log(
                    payload=_payload_for_log(body),
                    response_data=response_data,
                    user_id=user_id,
                )
                return _json(response_data, status=400)

            root_project = _resolve_project(
                env,
                project_code=root_project_code,
                project_name=root_project_name,
            )

            project_field = _get_project_field(PurchaseOrder)
            uom_field = _get_purchase_line_uom_field(PurchaseLine)
            tax_field = _get_purchase_line_tax_field(PurchaseLine)

            processed_orders = []
            errors = []
            # Avisos que no impiden procesar las OC (ej. proyecto enviado que
            # no existe en Odoo: la OC se guarda sin proyecto).
            warnings = []

            for po_index, po_data in enumerate(purchase_orders, start=1):
                if not isinstance(po_data, dict):
                    errors.append({
                        "index": po_index,
                        "error": "Cada elemento de purchase_orders debe ser un objeto",
                    })
                    continue

                po_number = (po_data.get("purchase_order_number") or "").strip()
                vendor_code = (po_data.get("vendor_code") or "").strip()
                vendor_name = (po_data.get("vendor_name") or "").strip()
                products = po_data.get("products")

                if not po_number:
                    errors.append({
                        "index": po_index,
                        "error": "El campo 'purchase_order_number' es obligatorio",
                    })
                    continue

                if not vendor_code and not vendor_name:
                    errors.append({
                        "purchase_order_number": po_number,
                        "error": "El proveedor es obligatorio: enviar vendor_code o vendor_name",
                    })
                    continue

                if not isinstance(products, list) or not products:
                    errors.append({
                        "purchase_order_number": po_number,
                        "error": "El campo 'products' es obligatorio y debe ser un arreglo con al menos un producto",
                    })
                    continue

                vendor = _resolve_partner(
                    env,
                    partner_code=vendor_code,
                    partner_name=vendor_name,
                    is_vendor=True,
                )

                if not vendor:
                    errors.append({
                        "purchase_order_number": po_number,
                        "vendor_code": vendor_code,
                        "vendor_name": vendor_name,
                        "error": "No se pudo resolver o crear el proveedor",
                    })
                    continue

                order_project_code = (po_data.get("project_code") or root_project_code or "").strip()
                order_project_name = (po_data.get("project_name") or root_project_name or "").strip()
                project = _resolve_project(
                    env,
                    project_code=order_project_code,
                    project_name=order_project_name,
                ) or root_project
                if (order_project_code or order_project_name) and not project:
                    warnings.append({
                        "purchase_order_number": po_number,
                        "project_code": order_project_code,
                        "project_name": order_project_name,
                        "warning": "No se encontró el proyecto en Odoo; la OC se guarda sin proyecto",
                    })

                # id_odoo_pv (id del pedido de venta en Odoo) en la OC o en la
                # raíz; si no viene, se usa el folio 'sales_order'.
                sale_order_id, sale_order_id_error = _parse_sale_order_id(po_data.get("id_odoo_pv"))
                if sale_order_id_error:
                    errors.append({
                        "purchase_order_number": po_number,
                        "id_odoo_pv": po_data.get("id_odoo_pv"),
                        "error": sale_order_id_error,
                    })
                    continue
                sale_order_id = sale_order_id or root_sale_order_id
                sales_order_number = (po_data.get("sales_order") or "").strip()
                if sale_order_id:
                    sale_order = env["sale.order"].browse(sale_order_id).exists()
                    if not sale_order:
                        errors.append({
                            "purchase_order_number": po_number,
                            "id_odoo_pv": sale_order_id,
                            "error": f"No existe un pedido de venta con id_odoo_pv {sale_order_id} en Odoo",
                        })
                        continue
                else:
                    sale_order = _resolve_sale_order(env, sales_order_number)
                    if sales_order_number and not sale_order:
                        warnings.append({
                            "purchase_order_number": po_number,
                            "sales_order": sales_order_number,
                            "warning": "No se encontró la orden de venta 'sales_order'; la OC se guarda sin ligar a venta",
                        })

                payment_term_name = (po_data.get("payment_term_name") or "").strip()
                payment_term = _resolve_payment_term(env, payment_term_name)
                if payment_term_name and not payment_term:
                    warnings.append({
                        "purchase_order_number": po_number,
                        "payment_term_name": payment_term_name,
                        "warning": "No se encontró 'payment_term_name' en Términos de pago; la OC se guarda sin ese dato",
                    })

                currency = _resolve_currency(env, po_data.get("currency_code"))
                buyer = _resolve_user(env, po_data.get("salesperson_login"))
                company = _resolve_company(env, po_data.get("company_code") or body.get("company_code"))

                expected_arrival_date = _parse_date(po_data.get("expected_arrival_date"))
                order_date = _parse_date(po_data.get("order_date"))

                po_vals = {
                    "partner_id": vendor.id,
                }

                # Fecha de orden.
                if order_date and "date_order" in PurchaseOrder._fields:
                    po_vals["date_order"] = order_date

                # Fecha esperada/planificada.
                if expected_arrival_date:
                    if "date_planned" in PurchaseOrder._fields:
                        po_vals["date_planned"] = expected_arrival_date
                    elif "effective_date" in PurchaseOrder._fields:
                        po_vals["effective_date"] = expected_arrival_date

                if currency and "currency_id" in PurchaseOrder._fields:
                    po_vals["currency_id"] = currency.id

                if buyer and "user_id" in PurchaseOrder._fields:
                    po_vals["user_id"] = buyer.id

                if company and "company_id" in PurchaseOrder._fields:
                    po_vals["company_id"] = company.id

                if project and project_field:
                    po_vals[project_field] = project.id

                # project_code es opcional: sin él no se toca el código de
                # proyecto ni el origen de una OC existente.
                if order_project_code and "custom_project_code" in PurchaseOrder._fields:
                    po_vals["custom_project_code"] = order_project_code

                if sale_order and "custom_sale_order_id" in PurchaseOrder._fields:
                    po_vals["custom_sale_order_id"] = sale_order.id

                if payment_term and "payment_term_id" in PurchaseOrder._fields:
                    po_vals["payment_term_id"] = payment_term.id

                # Referencia del proveedor / origen funcional.
                if "partner_ref" in PurchaseOrder._fields:
                    po_vals["partner_ref"] = po_number

                if order_project_code and "origin" in PurchaseOrder._fields:
                    po_vals["origin"] = order_project_code

                # Nota: amount_total/state son calculados/controlados por Odoo.
                # purchase_order_total se recibe como referencia, no se escribe directamente.
                # purchase_order_status se procesa al final si aplica.

                existing_po = _find_purchase_order(env, po_number)

                if existing_po:
                    # Si ya existe, actualiza encabezado y reemplaza líneas.
                    existing_po.write(po_vals)
                    po = existing_po

                    if "order_line" in PurchaseOrder._fields:
                        po.order_line.unlink()

                    order_status = "updated"
                else:
                    # Para crear con nombre externo, solo si el campo name está permitido.
                    # En Odoo normalmente name se puede asignar; si viene '/', la secuencia lo reemplaza.
                    po_vals["name"] = po_number
                    # La notificación de OC agregada se manda al final, ya con
                    # las líneas (ver más abajo).
                    po = PurchaseOrder.with_context(
                        skip_purchase_created_notification=True,
                    ).create(po_vals)
                    order_status = "created"

                products_processed = 0

                for line_index, line in enumerate(products, start=1):
                    if not isinstance(line, dict):
                        errors.append({
                            "purchase_order_number": po_number,
                            "line_index": line_index,
                            "error": "Cada producto debe ser un objeto",
                        })
                        continue

                    product_code = (line.get("product_code") or "").strip()
                    product_name = (line.get("product_name") or "").strip()
                    quantity = _safe_float(line.get("quantity"), default=0.0)
                    unit_price = _safe_float(line.get("unit_price"), default=0.0)

                    if not product_code and not product_name:
                        errors.append({
                            "purchase_order_number": po_number,
                            "line_index": line_index,
                            "error": "El producto es obligatorio: enviar product_code o product_name",
                        })
                        continue

                    if quantity <= 0:
                        errors.append({
                            "purchase_order_number": po_number,
                            "line_index": line_index,
                            "product_code": product_code,
                            "error": "La cantidad debe ser mayor a 0",
                        })
                        continue

                    product = _resolve_product(
                        env,
                        product_code=product_code,
                        product_name=product_name,
                    )

                    if not product:
                        errors.append({
                            "purchase_order_number": po_number,
                            "line_index": line_index,
                            "product_code": product_code,
                            "product_name": product_name,
                            "error": f"No se encontró ningún producto con product_code '{product_code}'",
                        })
                        continue

                    uom = _resolve_uom(env, product, line.get("uom_name"))
                    requested_taxes = line.get("taxes")

                    if requested_taxes is not None and not isinstance(requested_taxes, list):
                        errors.append({
                            "purchase_order_number": po_number,
                            "line_index": line_index,
                            "product_code": product_code,
                            "taxes": requested_taxes,
                            "error": "El campo 'taxes' debe ser un arreglo de nombres de impuestos",
                        })
                        continue

                    tax_ids, missing_tax_names = _resolve_taxes(
                        env,
                        requested_taxes,
                        company=company or env.company,
                    )

                    if missing_tax_names:
                        for missing_tax_name in missing_tax_names:
                            errors.append({
                                "purchase_order_number": po_number,
                                "line_index": line_index,
                                "product_code": product_code,
                                "product_name": product_name,
                                "tax_name": missing_tax_name,
                                "error": (
                                    "No se encontró el impuesto "
                                    f"'{missing_tax_name}' en Odoo"
                                ),
                            })
                        continue

                    line_vals = {
                        "order_id": po.id,
                        "product_id": product.id,
                        "name": product_name or product.display_name,
                        "product_qty": quantity,
                        "price_unit": unit_price,
                    }

                
                    if uom and uom_field:
                        line_vals[uom_field] = uom.id

                    if expected_arrival_date and "date_planned" in PurchaseLine._fields:
                        line_vals["date_planned"] = expected_arrival_date

                    # Si se envió taxes=[], se limpia cualquier impuesto
                    # automático del producto. Si se enviaron nombres, todos
                    # fueron validados antes de llegar a este punto.
                    if requested_taxes is not None:
                        if not tax_field:
                            errors.append({
                                "purchase_order_number": po_number,
                                "line_index": line_index,
                                "product_code": product_code,
                                "taxes": requested_taxes,
                                "error": (
                                    "No se encontró el campo de impuestos en "
                                    "purchase.order.line"
                                ),
                            })
                            continue

                        line_vals[tax_field] = [(6, 0, tax_ids)]

                    purchase_line = PurchaseLine.create(line_vals)

                    if requested_taxes is not None:
                        # taxes_id es un campo calculado en Odoo. Al crear una
                        # línea con producto, Odoo puede recalcularlo y volver a
                        # colocar el impuesto predeterminado del producto. Se
                        # escribe nuevamente después de create y se comprueba
                        # que el resultado sea exactamente el solicitado.
                        try:
                            purchase_line.write({
                                tax_field: [(6, 0, tax_ids)],
                            })
                        except Exception as tax_write_error:
                            errors.append({
                                "purchase_order_number": po_number,
                                "line_index": line_index,
                                "product_code": product_code,
                                "taxes_requested": requested_taxes,
                                "tax_ids_requested": tax_ids,
                                "error": (
                                    "No se pudieron asignar los impuestos "
                                    f"solicitados: {str(tax_write_error)}"
                                ),
                            })
                            continue

                        assigned_taxes = purchase_line[tax_field]
                        expected_tax_ids = set(tax_ids)
                        assigned_tax_ids = set(assigned_taxes.ids)

                        if assigned_tax_ids != expected_tax_ids:
                            errors.append({
                                "purchase_order_number": po_number,
                                "line_index": line_index,
                                "product_code": product_code,
                                "taxes_requested": requested_taxes,
                                "tax_ids_requested": sorted(expected_tax_ids),
                                "taxes_assigned": assigned_taxes.mapped("name"),
                                "tax_ids_assigned": sorted(assigned_tax_ids),
                                "error": (
                                    "Odoo no conservó exactamente los impuestos "
                                    "solicitados en la línea; no se procesó "
                                    "ninguna orden de compra"
                                ),
                            })
                            continue

                        _logger.info(
                            "Custom API: impuestos asignados a OC %s, línea %s: %s",
                            po_number,
                            line_index,
                            assigned_taxes.mapped("name"),
                        )

                    products_processed += 1

                # Cambiar estado de la OC solo si se solicitó y si tiene sentido.
                requested_status = (po_data.get("purchase_order_status") or "").strip()

                try:
                    if requested_status in ("sent", "rfq_sent") and po.state == "draft":
                        if hasattr(po, "button_confirm"):
                            # No confirmamos para sent; Odoo no siempre tiene action para RFQ sent.
                            pass
                    elif requested_status in ("purchase", "done") and po.state in ("draft", "sent"):
                        if hasattr(po, "button_confirm") and products_processed > 0:
                            # La notificación de OC se manda una sola vez al
                            # final de la petición (ver más abajo).
                            po.with_context(
                                custom_skip_document_notification=True,
                            ).button_confirm()
                    elif requested_status == "cancel" and po.state != "cancel":
                        if hasattr(po, "button_cancel"):
                            po.button_cancel()
                except Exception as state_error:
                    errors.append({
                        "purchase_order_number": po_number,
                        "error": f"La OC se creó/actualizó, pero no se pudo cambiar estado: {str(state_error)}",
                    })

                # PDF de la OC: dentro de cada orden de purchase_orders o, si la
                # petición trae una sola orden, también a nivel raíz.
                pdf_source = po_data if po_data.get("pdf_contenido") else (
                    body if len(purchase_orders) == 1 else {}
                )
                if pdf_source.get("pdf_contenido") and pdf_source.get("pdf_nombre"):
                    _attach_file_to_chatter(
                        env,
                        po,
                        b64_content=pdf_source["pdf_contenido"],
                        filename=pdf_source["pdf_nombre"],
                        mimetype="application/pdf",
                    )

                # Notificación al usuario final: cada petición recibida en el
                # endpoint (OC creada o actualizada) queda en el chatter y
                # avisa a "Notificar compras a proveedor confirmadas".
                if hasattr(po, "_notify_purchase_created"):
                    po._notify_purchase_created(
                        source=(
                            "Endpoint de TOTVS (OC creada)"
                            if order_status == "created"
                            else "Endpoint de TOTVS (OC actualizada)"
                        ),
                    )

                processed_orders.append(_format_purchase_order(
                    po,
                    products_processed=products_processed,
                    status=order_status,
                ))

            data = {
                "id_odoo_pv": root_sale_order_id,
                "project_code": root_project_code,
                "project_name": root_project_name,
                "orders_processed": len(processed_orders),
                "orders": processed_orders,
                "errors": errors,
                "warnings": warnings,
            }

            # Si ocurrió al menos un error, la operación completa se reporta
            # como fallida y se revierte para evitar procesamiento parcial.
            if errors:
                env.cr.rollback()
                data["orders_processed"] = 0
                data["orders"] = []
                response_data = _err_payload(
                    "Se encontraron errores; no se procesó ninguna orden de compra"
                )
                response_data["data"] = data
                _create_api_log(
                    payload=_payload_for_log(body),
                    response_data=response_data,
                    user_id=user_id,
                )
                return _json(response_data, status=400)

            # Si no se procesó ninguna OC, considerar 422.
            if not processed_orders:
                response_data = _err_payload("No se pudo procesar ninguna orden de compra")
                response_data["data"] = data
                _create_api_log(payload=_payload_for_log(body), response_data=response_data, user_id=user_id)
                return _json(response_data, status=422)

            response_data = _ok_payload(data)
            _create_api_log(payload=_payload_for_log(body), response_data=response_data, user_id=user_id)
            return _json(response_data, status=200)

        except Exception as e:
            _logger.exception("Custom API: error en receive_purchase_order_summary - %s", str(e))
            request.env.cr.rollback()
            response_data = _err_payload(f"Error interno: {str(e)}")
            _create_api_log(payload=_payload_for_log(body), response_data=response_data, user_id=user_id)
            return _json(response_data, status=500)