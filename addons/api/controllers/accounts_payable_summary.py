import json
import logging

from odoo import http
from odoo.http import request
from odoo.addons.api.services.partner_code import VENDOR, find_partner_by_code, partner_totvs_code

_logger = logging.getLogger(__name__)


BILL_UUID_FIELD_CANDIDATES = [
    'l10n_mx_edi_cfdi_uuid',

]

BILL_SERIE_FIELD_CANDIDATES = [
    'custom_serie',

]


# ---------------------------------------------------------------------------
# Helpers base
# ---------------------------------------------------------------------------

def _get_api_key():
    auth = request.httprequest.headers.get('Authorization', '')
    if auth.startswith('Bearer '):
        return auth[7:]
    return request.httprequest.headers.get('X-API-Key', '')


def _authenticate():
    api_key = _get_api_key()
    if not api_key:
        _logger.debug('Custom API INT-032: no API key provided')
        return None

    try:
        uid = request.env['res.users.apikeys']._check_credentials(
            scope='json',
            key=api_key,
        )
        return uid
    except Exception as e:
        _logger.warning('Custom API INT-032: authentication failed - %s', str(e))
        return None


def _json(data, status=200):
    return request.make_response(
        json.dumps(data, ensure_ascii=False, default=str),
        headers=[('Content-Type', 'application/json; charset=utf-8')],
        status=status,
    )


def _ok_payload(data):
    return {
        'success': True,
        'data': data,
        'error': None,
    }


def _err_payload(message):
    return {
        'success': False,
        'data': None,
        'error': message,
    }


class PaymentProcessingError(Exception):
    """Error que debe revertir todo el procesamiento de pagos del request."""


def _get_request_headers():
    try:
        return dict(request.httprequest.headers)
    except Exception:
        return {}


def _create_api_log(payload=None, response_data=None, user_id=False):
    """
    """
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
        _logger.warning('Custom API INT-032: error creating custom.log - %s', str(e))


def _has_value(data, key):
    return key in data and data.get(key) not in (None, '')


def _get_first_value(data, keys):
    for key in keys:
        value = data.get(key)
        if value not in (None, ''):
            return value
    return None


def _to_int(value):
    if value in (None, ''):
        return False
    try:
        return int(value)
    except Exception:
        return False


def _to_float(value, default=0.0):
    if value in (None, ''):
        return default
    try:
        return float(value)
    except Exception:
        return default


def _to_date(value):
    if not value:
        return False
    return str(value)[:10]


def _field_exists(model_or_record, field_name):
    try:
        return field_name in model_or_record._fields
    except Exception:
        return False


def _get_bill_uuid_field(move_model_or_record):
    for field_name in BILL_UUID_FIELD_CANDIDATES:
        if _field_exists(move_model_or_record, field_name):
            return field_name
    return False


def _get_bill_serie_field(move_model_or_record):
    for field_name in BILL_SERIE_FIELD_CANDIDATES:
        if _field_exists(move_model_or_record, field_name):
            return field_name
    return False


def _is_computed_without_inverse(record, field_name):
    field = record._fields.get(field_name)
    if not field:
        return False

    compute = getattr(field, 'compute', None)
    inverse = getattr(field, 'inverse', None)
    return bool(compute and not inverse)


def _safe_write(record, vals, warnings, context_label=''):
    """
    Escribe campo por campo para que un campo inválido no rompa todo el endpoint.
    """
    written = {}

    if not record or not vals:
        return written

    for field_name, value in vals.items():
        if not _field_exists(record, field_name):
            warnings.append(
                f"{context_label}: campo '{field_name}' no existe en modelo '{record._name}', se omitió"
            )
            continue

        if _is_computed_without_inverse(record, field_name):
            warnings.append(
                f"{context_label}: campo '{field_name}' es calculado/no escribible, se omitió"
            )
            continue

        try:
            record.write({field_name: value})
            written[field_name] = value
        except Exception as e:
            warnings.append(
                f"{context_label}: no se pudo escribir '{field_name}' con valor '{value}'. Error: {str(e)}"
            )

    return written


def _read_field(record, field_name):
    if not record or not _field_exists(record, field_name):
        return None

    value = record[field_name]
    if hasattr(value, 'ids'):
        return value.ids
    return value


def _get_field_type(record_or_model, field_name):
    try:
        field = record_or_model._fields.get(field_name)
        return getattr(field, 'type', False) if field else False
    except Exception:
        return False


def _get_field_comodel(record_or_model, field_name):
    try:
        field = record_or_model._fields.get(field_name)
        return getattr(field, 'comodel_name', False) if field else False
    except Exception:
        return False


def _get_project_payload_value(payload):
    """
    El JSON debe mandar `custom_project_code`.

    Para no romper pruebas anteriores, se deja `proyecto` como alias secundario.
    El valor recibido se busca internamente contra project.project.name.
    """
    for key in ['custom_project_code', 'proyecto']:
        if _has_value(payload, key):
            return str(payload.get(key)).strip(), key
    return '', False


def _resolve_project_by_name(env, project_value, warnings):
    """
    Busca el proyecto de Odoo por el campo estándar project.project.name.
    `custom_project_code` en el JSON representa el nombre/código funcional
    que debe coincidir con `project.project.name`.
    """
    if not project_value:
        return False

    Project = env['project.project'].sudo()

    project = Project.search([('name', '=', project_value)], limit=1)
    if project:
        return project

    project = Project.search([('name', '=ilike', project_value)], limit=1)
    if project:
        return project

    warnings.append(
        f"Se recibió custom_project_code='{project_value}', pero no se encontró project.project con name='{project_value}'."
    )
    return False


def _get_payment_project_field(record_or_model):
    """
    Campo destino en account.payment para guardar el proyecto.

    Preferencia:
    - Campos many2one hacia project.project: se escribe project.id.
    - Campos texto/char: se escribe project.name.
    """
    candidates = [
        'project_id',
        'custom_project_id',
        'x_project_id',
        'x_studio_project_id',
        'custom_project_code',
        'x_project_code',
        'x_studio_project_code',
    ]

    for field_name in candidates:
        if _field_exists(record_or_model, field_name):
            return field_name

    return False


def _get_payment_project_value_for_write(payment_model, project):
    if not project:
        return False

    project_field = _get_payment_project_field(payment_model)
    if not project_field:
        return False

    field_type = _get_field_type(payment_model, project_field)
    comodel = _get_field_comodel(payment_model, project_field)

    if field_type == 'many2one':
        if not comodel or comodel == 'project.project':
            return project.id
        return False

    if field_type in ('char', 'text', 'html', 'selection'):
        return project.name

    return False


def _read_payment_project_value(payment):
    project_field = _get_payment_project_field(payment)
    if not project_field:
        return None

    value = payment[project_field]
    if hasattr(value, 'id'):
        return value.name if value else None

    return value


# ---------------------------------------------------------------------------
# Helpers de catálogo: proveedor, moneda, diario y método de pago
# ---------------------------------------------------------------------------


def _get_payment_reference_field(payment_model_or_record):
    """
    En Odoo 19 account.payment normalmente ya no usa `ref`.
    El campo visible como Memo/Referencia puede variar por versión/localización.
    """
    candidates = [
        'memo',
        'payment_reference',
        'communication',
        'ref',
    ]

    for field_name in candidates:
        if _field_exists(payment_model_or_record, field_name):
            return field_name

    return False

def _resolve_partner(env, payload, warnings):
    """
    INT-032:
    rfc_proveedor -> partner_id.vat (llave principal para buscar y asociar
                     el contacto al proveedor)
    proveedor / supplier_code -> partner_id.custom_vendor_code (respaldo)
    """
    Partner = env['res.partner']

    rfc_proveedor = (payload.get('rfc_proveedor') or '').strip()
    proveedor = _get_first_value(payload, ['proveedor', 'supplier_code']) or ''
    proveedor = proveedor.strip() if isinstance(proveedor, str) else str(proveedor)

    partner = False

    if rfc_proveedor:
        partner = Partner.search([('vat', '=', rfc_proveedor)], limit=1)

    if not partner and proveedor:
        partner = find_partner_by_code(Partner, proveedor, kind=VENDOR)

    if partner:
        vals = {}

        if proveedor and _field_exists(partner, 'custom_vendor_code') and not partner.custom_vendor_code:
            vals['custom_vendor_code'] = proveedor

        if rfc_proveedor and _field_exists(partner, 'vat') and not partner.vat:
            vals['vat'] = rfc_proveedor

        if _field_exists(partner, 'supplier_rank') and partner.supplier_rank <= 0:
            vals['supplier_rank'] = 1

        if vals:
            _safe_write(partner, vals, warnings, context_label=f"Proveedor {partner.id}")

        return partner

    if not proveedor and not rfc_proveedor:
        return False

    vals = {
        'name': proveedor or rfc_proveedor,
    }

    if proveedor and _field_exists(Partner, 'custom_vendor_code'):
        vals['custom_vendor_code'] = proveedor

    if rfc_proveedor and _field_exists(Partner, 'vat'):
        vals['vat'] = rfc_proveedor
        vals['ref'] = rfc_proveedor

    if _field_exists(Partner, 'supplier_rank'):
        vals['supplier_rank'] = 1

    if _field_exists(Partner, 'company_type'):
        vals['company_type'] = 'company'

    try:
        partner = Partner.create(vals)
        warnings.append(
            f"Proveedor no existía; se creó res.partner id={partner.id}, ref='{proveedor}', RFC='{rfc_proveedor}'."
        )
        return partner
    except Exception as e:
        warnings.append(
            f"No se pudo crear proveedor ref='{proveedor}', RFC='{rfc_proveedor}'. Error: {str(e)}"
        )
        return False


def _resolve_currency(env, moneda, company=False):
    Currency = env['res.currency']
    moneda = (moneda or '').strip()

    if moneda:
        currency = Currency.search([('name', '=', moneda)], limit=1)
        if currency:
            return currency

    return company.currency_id if company else env.company.currency_id


def _resolve_company(env, company_code):
    Company = env['res.company']
    # TOTVS envía el RFC de la compañía como company_code; se busca primero
    # por vat y, si no hay match, por nombre (compatibilidad).
    company = Company.search([('vat', '=', company_code)], limit=1)
    if not company:
        company = Company.search([('name', '=', company_code)], limit=1)
    if not company:
        raise ValueError(f"Compañía no encontrada: {company_code}")
    return company


def _resolve_default_journal(env, warnings, company=False):
    Journal = env['account.journal']
    company_id = company.id if company else env.company.id

    journal = Journal.search([
        ('type', 'in', ['bank', 'cash']),
        ('company_id', '=', company_id),
    ], limit=1)

    if not journal:
        journal = Journal.search([('type', 'in', ['bank', 'cash'])], limit=1)

    if not journal:
        warnings.append(
            "No se encontró diario tipo bank/cash. Configura un diario de banco o caja para crear pagos."
        )

    return journal


def _resolve_payment_method_line(env, journal, payment_type='outbound'):
    if not journal:
        return False

    MethodLine = env['account.payment.method.line']

    domain = [('journal_id', '=', journal.id)]

    if _field_exists(MethodLine, 'payment_type'):
        domain.append(('payment_type', '=', payment_type))

    method_line = MethodLine.search(domain, limit=1)

    if not method_line:
        method_line = MethodLine.search([('journal_id', '=', journal.id)], limit=1)

    return method_line


def _ensure_payment_method_has_account(journal, method_line):
    """Valida la configuración que permite a Odoo generar payment.move_id."""
    if not journal:
        raise PaymentProcessingError(
            "Configuración contable incompleta: no se encontró un diario de "
            "banco o caja. No se creó ni actualizó ningún pago."
        )

    if not method_line:
        raise PaymentProcessingError(
            "Configuración contable incompleta: el diario "
            f"'{journal.display_name}' no tiene un método de pago saliente. "
            "No se creó ni actualizó ningún pago."
        )

    if (
        not _field_exists(method_line, 'payment_account_id')
        or not method_line.payment_account_id
    ):
        raise PaymentProcessingError(
            "Configuración contable incompleta: el método de pago saliente "
            f"'{method_line.display_name}' del diario "
            f"'{journal.display_name}' no tiene configurada la cuenta de "
            "pagos pendientes (payment_account_id). Sin esta cuenta Odoo no "
            "genera payment.move_id y el pago no puede ligarse a la factura. "
            "No se creó ni actualizó ningún pago."
        )

    return method_line.payment_account_id


def _resolve_required_payment_configuration(env, company=False):
    """Resuelve y valida la configuración antes de procesar el lote."""
    company_id = company.id if company else env.company.id
    journal = env['account.journal'].search([
        ('type', 'in', ['bank', 'cash']),
        ('company_id', '=', company_id),
    ], limit=1)
    method_line = _resolve_payment_method_line(
        env,
        journal,
        payment_type='outbound',
    )
    if (
        method_line
        and _field_exists(method_line, 'payment_type')
        and method_line.payment_type != 'outbound'
    ):
        method_line = False
    _ensure_payment_method_has_account(journal, method_line)
    return journal, method_line


def _ensure_existing_payment_can_generate_move(payment):
    """Valida un pago existente que todavía no tiene movimiento contable."""
    if _field_exists(payment, 'move_id') and payment.move_id:
        return True

    journal = (
        payment.journal_id
        if _field_exists(payment, 'journal_id')
        else False
    )
    method_line = (
        payment.payment_method_line_id
        if _field_exists(payment, 'payment_method_line_id')
        else False
    )
    _ensure_payment_method_has_account(journal, method_line)
    return True


# ---------------------------------------------------------------------------
# purchase.order / account.move: items / facturas proveedor
# ---------------------------------------------------------------------------


def _get_bills_from_purchase_order(env, purchase_order, item=None):
    """
    En INT-032, id_odoo_oc representa el ID de la orden de compra en Odoo:
    purchase.order.id.

    A partir de esa compra se buscan facturas proveedor relacionadas.
    No crea facturas proveedor; sólo localiza las existentes.
    """
    Move = env['account.move']
    bills = Move.browse()

    if not purchase_order or not purchase_order.exists():
        return bills

    # 1) Relación más fuerte: líneas de factura -> líneas de compra -> compra
    try:
        if _field_exists(Move, 'invoice_line_ids'):
            bills |= Move.search([
                ('move_type', 'in', ['in_invoice', 'in_refund']),
                ('invoice_line_ids.purchase_line_id.order_id', '=', purchase_order.id),
            ])
    except Exception:
        pass

    # 2) Relación estándar por origen de factura
    try:
        if _field_exists(Move, 'invoice_origin'):
            bills |= Move.search([
                ('move_type', 'in', ['in_invoice', 'in_refund']),
                ('invoice_origin', '=', purchase_order.name),
            ])
    except Exception:
        pass

    # 3) Respaldo por referencia
    try:
        if _field_exists(Move, 'ref'):
            bills |= Move.search([
                ('move_type', 'in', ['in_invoice', 'in_refund']),
                ('ref', '=', purchase_order.name),
            ])
    except Exception:
        pass

    # 4) Restringir la asociación a una sola factura de la compra.
    #    Si llega UUID, se usa únicamente UUID. Si está vacío, se usa la
    #    combinación exacta ref + custom_serie.
    if not item or not bills:
        return bills

    uuid = (item.get('uuid') or '').strip()
    folio_factura = (item.get('folio_factura') or '').strip()
    serie_factura = (item.get('serie_factura') or '').strip()

    if uuid:
        uuid_field = _get_bill_uuid_field(Move)
        if not uuid_field:
            return Move.browse()

        uuid_matches = bills.filtered(
            lambda move: (
                (getattr(move, uuid_field, '') or '').lower()
                == uuid.lower()
            )
        )
        return uuid_matches

    serie_field = _get_bill_serie_field(Move)
    if not folio_factura or not serie_factura or not serie_field:
        return Move.browse()

    if not _field_exists(Move, 'ref'):
        return Move.browse()

    folio_matches = bills.filtered(
        lambda move: (getattr(move, 'ref', '') or '') == folio_factura
    )

    return folio_matches.filtered(
        lambda move: (
            (getattr(move, serie_field, '') or '') == serie_factura
        )
    )


def _resolve_bills_direct(env, item, purchase_order=False, partner=False, company=False):
    """
    Busca facturas proveedor directamente (UUID o folio + serie) cuando no se
    envió id_odoo_oc, cuando la OC no existe o cuando la compra no tiene
    facturas ligadas.

    Nota: aquí `id_odoo_oc` NO se usa como account.move.id porque para este
    endpoint se definió como purchase.order.id.
    """
    Move = env['account.move']

    base_domain = []

    if _field_exists(Move, 'move_type'):
        base_domain.append(('move_type', 'in', ['in_invoice', 'in_refund']))

    # Se restringe a la compañía y proveedor de la OC (o, sin OC, a los del
    # pago) para evitar coincidencias con el documento de otro proveedor.
    company = (purchase_order and purchase_order.company_id) or company
    partner = (purchase_order and purchase_order.partner_id) or partner
    if _field_exists(Move, 'company_id') and company:
        base_domain.append(('company_id', '=', company.id))
    if _field_exists(Move, 'partner_id') and partner:
        base_domain.append(('commercial_partner_id', '=', partner.commercial_partner_id.id))

    uuid = (item.get('uuid') or '').strip()
    folio_factura = (item.get('folio_factura') or '').strip()
    serie_factura = (item.get('serie_factura') or '').strip()

    if uuid:
        uuid_field = _get_bill_uuid_field(Move)
        if not uuid_field:
            return Move.browse(), 'uuid/field_not_found'

        moves = Move.search(base_domain + [(uuid_field, '=', uuid)])
        if moves:
            return moves, f'uuid/{uuid_field}'

        return Move.browse(), f'uuid/{uuid_field}/not_found'

    serie_field = _get_bill_serie_field(Move)
    if folio_factura and serie_factura and serie_field:
        if _field_exists(Move, 'ref'):
            moves = Move.search(base_domain + [
                ('ref', '=', folio_factura),
                (serie_field, '=', serie_factura),
            ])
            if moves:
                return moves, f'folio_factura+serie_factura/ref+{serie_field}'

    return Move.browse(), False


def _resolve_bills(env, item, partner=False, company=False):
    """
    Localiza facturas proveedor relacionadas al item.

    Prioridad:
    1. id_odoo_oc (opcional) -> purchase.order.id -> facturas ligadas a la compra.
    2. Si uuid tiene valor, buscar únicamente por UUID.
    3. Si uuid está vacío, buscar por ref + custom_serie.
    Si id_odoo_oc no viene (o la OC no existe), se usan 2 y 3 restringidos al
    proveedor y compañía del pago.
    """
    PurchaseOrder = env['purchase.order']
    Move = env['account.move']

    id_odoo_oc = _to_int(item.get('id_odoo_oc'))

    if id_odoo_oc:
        purchase_order = PurchaseOrder.browse(id_odoo_oc)
        if purchase_order.exists():
            bills = _get_bills_from_purchase_order(env, purchase_order, item=item)
            if bills:
                return bills, 'id_odoo_oc/purchase.order.id', purchase_order

            direct_bills, direct_found_by = _resolve_bills_direct(
                env,
                item,
                purchase_order=purchase_order,
            )
            if direct_bills:
                return direct_bills, direct_found_by, purchase_order

            return (
                Move.browse(),
                'id_odoo_oc/purchase.order.id_without_matching_bill',
                purchase_order,
            )

        direct_bills, direct_found_by = _resolve_bills_direct_for_payment(
            env, item, partner, company,
        )
        if direct_bills:
            return direct_bills, direct_found_by, False
        return Move.browse(), 'id_odoo_oc/purchase.order.not_found', False

    direct_bills, direct_found_by = _resolve_bills_direct_for_payment(
        env, item, partner, company,
    )
    return direct_bills, direct_found_by, False


def _resolve_bills_direct_for_payment(env, item, partner, company):
    """Sin OC: primero la factura del proveedor y compañía del pago; si no
    hay, sin esa restricción (como antes), por si el proveedor del pago es
    un contacto duplicado del de la factura."""
    bills, found_by = _resolve_bills_direct(env, item, partner=partner, company=company)
    if bills or not (partner or company):
        return bills, found_by
    return _resolve_bills_direct(env, item)


def _prepare_bill_vals(item, move=False):
    """
    Los datos de `invoices` son localizadores, no valores de actualización.
    El endpoint de pago no debe modificar name, ref, UUID ni serie de la
    factura proveedor encontrada.
    """
    return {}


def _read_bill_payload(move):
    if not move:
        return {}

    purchase_ids = []
    purchase_names = []

    try:
        purchase_orders = move.invoice_line_ids.mapped('purchase_line_id.order_id')
        purchase_ids = purchase_orders.ids
        purchase_names = purchase_orders.mapped('name')
    except Exception:
        pass

    uuid_field = _get_bill_uuid_field(move)
    serie_field = _get_bill_serie_field(move)
    invoice_name = _read_field(move, 'name')
    supplier_reference = _read_field(move, 'ref')

    return {
        'id_odoo_factura': move.id,
        'folio_factura': supplier_reference or invoice_name,
        'numero_factura_odoo': invoice_name,
        'serie_factura': _read_field(move, serie_field) if serie_field else None,
        'uuid': _read_field(move, uuid_field) if uuid_field else None,
        'move_type': _read_field(move, 'move_type'),
        'state': _read_field(move, 'state'),
        'payment_state': _read_field(move, 'payment_state'),
        'purchase_order_ids': purchase_ids,
        'purchase_order_names': purchase_names,
    }


def _validate_invoice_items(items):
    """
    Valida el contrato de cada objeto de `invoices`.

    id_odoo_oc es opcional (puede venir null o no venir): si viene, debe ser
    un ID numérico. UUID es opcional: cuando viene vacío se exige la
    combinación folio_factura + serie_factura.
    """
    if not items:
        return False

    if not isinstance(items, list):
        return "El campo 'invoices' debe ser una lista"

    for index, item in enumerate(items):
        if not isinstance(item, dict):
            return f"invoices[{index}] debe ser un objeto JSON"

        raw_purchase_order_id = item.get('id_odoo_oc')
        purchase_order_id = _to_int(raw_purchase_order_id)
        if raw_purchase_order_id not in (None, '') and (
            isinstance(raw_purchase_order_id, bool)
            or not purchase_order_id
            or purchase_order_id <= 0
        ):
            return (
                f"invoices[{index}].id_odoo_oc debe ser un ID numérico "
                f"mayor que cero"
            )

        for field_name in ['uuid', 'folio_factura', 'serie_factura']:
            value = item.get(field_name)
            if value not in (None, '') and not isinstance(value, str):
                return f"invoices[{index}].{field_name} debe ser texto"

        uuid = (item.get('uuid') or '').strip()
        folio_factura = (item.get('folio_factura') or '').strip()
        serie_factura = (item.get('serie_factura') or '').strip()

        if not uuid:
            missing_fallback = []
            if not folio_factura:
                missing_fallback.append('folio_factura')
            if not serie_factura:
                missing_fallback.append('serie_factura')

            if missing_fallback:
                return (
                    f"invoices[{index}]: cuando 'uuid' está vacío, son "
                    "obligatorios: "
                    f"{', '.join(missing_fallback)}"
                )

    return False


def _process_bills(env, items, warnings, partner=False, company=False):
    """
    No crea facturas proveedor porque INT-032 no trae líneas, productos ni cuentas.
    Sólo localiza facturas proveedor existentes.

    IMPORTANTE:
    - id_odoo_oc en cada item representa purchase.order.id.
    - Si la compra existe, se buscan las facturas proveedor ligadas a esa compra.
    - Si uuid tiene valor, la factura se busca únicamente por UUID.
    - Si uuid está vacío, se busca por folio_factura en account.move.ref y
      serie_factura en account.move.custom_serie.
    """
    bill_records = env['account.move']
    results = []
    processed_bill_ids = set()

    if not items:
        return bill_records, results

    if not isinstance(items, list):
        warnings.append("El campo 'facturas'/'invoices' debe ser una lista; se omitieron items.")
        return bill_records, results

    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            warning_msg = f"Factura proveedor índice {idx}: el item debe ser un objeto JSON"
            warnings.append(warning_msg)
            results.append({
                'invoice_index': idx,
                'processed': False,
                'found_by': False,
                'warning': warning_msg,
            })
            continue

        bills, found_by, purchase_order = _resolve_bills(
            env, item, partner=partner, company=company,
        )

        if not bills:
            if (
                found_by
                == 'id_odoo_oc/purchase.order.id_without_matching_bill'
                and purchase_order
            ):
                warning_msg = (
                    f"Se encontró la orden de compra id_odoo_oc='{item.get('id_odoo_oc')}' "
                    f"({purchase_order.name}), pero no se encontró una factura "
                    f"que coincida por UUID o por folio + serie. "
                    f"folio_factura='{item.get('folio_factura')}', "
                    f"serie_factura='{item.get('serie_factura')}', "
                    f"uuid='{item.get('uuid')}'"
                )
            elif found_by == 'id_odoo_oc/purchase.order.not_found':
                warning_msg = (
                    f"No se encontró orden de compra con id_odoo_oc='{item.get('id_odoo_oc')}'. "
                    f"Tampoco se encontró factura proveedor por UUID o folio + serie. "
                    f"folio_factura='{item.get('folio_factura')}', "
                    f"serie_factura='{item.get('serie_factura')}', "
                    f"uuid='{item.get('uuid')}'"
                )
            else:
                warning_msg = (
                    f"No se encontró factura proveedor índice {idx}. "
                    f"id_odoo_oc='{item.get('id_odoo_oc')}', "
                    f"folio_factura='{item.get('folio_factura')}', "
                    f"serie_factura='{item.get('serie_factura')}', "
                    f"uuid='{item.get('uuid')}'"
                )

            warnings.append(warning_msg)
            results.append({
                'invoice_index': idx,
                'processed': False,
                'found_by': found_by or False,
                'purchase_order_id': purchase_order.id if purchase_order else None,
                'purchase_order_name': purchase_order.name if purchase_order else None,
                'warning': warning_msg,
            })
            continue

        bills_payload = []
        written_by_bill = []

        for move in bills:
            if move.id in processed_bill_ids:
                bills_payload.append(_read_bill_payload(move))
                written_by_bill.append({
                    'move_id': move.id,
                    'written_fields': {},
                    'skipped_duplicate': True,
                })
                continue

            bill_vals = _prepare_bill_vals(item, move=move)
            written_fields = _safe_write(
                move,
                bill_vals,
                warnings,
                context_label=f"INT-032 / factura índice {idx} / account.move {move.id}",
            )

            processed_bill_ids.add(move.id)
            bill_records |= move
            bills_payload.append(_read_bill_payload(move))
            written_by_bill.append({
                'move_id': move.id,
                'written_fields': written_fields,
                'skipped_duplicate': False,
            })

        results.append({
            'invoice_index': idx,
            'processed': True,
            'found_by': found_by,
            'id_odoo_oc': item.get('id_odoo_oc'),
            'purchase_order_id': purchase_order.id if purchase_order else None,
            'purchase_order_name': purchase_order.name if purchase_order else None,
            'bills_found': len(bills),
            'written_by_bill': written_by_bill,
            'values_odoo': bills_payload,
        })

    return bill_records, results


# ---------------------------------------------------------------------------
# account.payment: encabezado
# ---------------------------------------------------------------------------

def _resolve_payment(env, payload, partner=False):
    """
    INT-032 encabezado:
    folio_pago -> account.payment.name

    Fallbacks:
    - proveedor + fecha_pago + total_pagado
    - serie_pago -> ref
    """
    Payment = env['account.payment']

    folio_pago = (payload.get('folio_pago') or '').strip()
    serie_pago = (payload.get('serie_pago') or '').strip()
    fecha_pago = _to_date(payload.get('fecha_pago'))
    total_pagado = payload.get('total_pagado')

    if folio_pago and _field_exists(Payment, 'name'):
        payment = Payment.search([('name', '=', folio_pago)], limit=1)
        if payment:
            return payment, 'folio_pago/name'

    domain = []

    if _field_exists(Payment, 'payment_type'):
        domain.append(('payment_type', '=', 'outbound'))

    if _field_exists(Payment, 'partner_type'):
        domain.append(('partner_type', '=', 'supplier'))

    if partner:
        domain.append(('partner_id', '=', partner.id))

    if fecha_pago and _field_exists(Payment, 'date'):
        domain.append(('date', '=', fecha_pago))

    if total_pagado not in (None, '') and _field_exists(Payment, 'amount'):
        domain.append(('amount', '=', _to_float(total_pagado)))

    if len(domain) >= 4:
        payment = Payment.search(domain, limit=1)
        if payment:
            return payment, 'proveedor+fecha_pago+total_pagado'

    reference_field = _get_payment_reference_field(Payment)
    if serie_pago and reference_field:
        payment = Payment.search([(reference_field, '=', serie_pago)], limit=1)
        if payment:
            return payment, f'serie_pago/{reference_field}'

    return False, False


def _prepare_payment_vals(
    env,
    payload,
    partner,
    currency,
    warnings,
    create_mode=False,
    journal=False,
    method_line=False,
    company=False,
):
    """
    Mapeo INT-032:
    rfc_proveedor -> partner_id.vat, vía partner_id
    proveedor / supplier_code -> partner_id.ref, vía partner_id
    company_code  -> company_id, vía la compañía de Odoo
    moneda        -> currency_id.name, vía currency_id
    fecha_pago    -> date
    folio_pago    -> name
    serie_pago    -> ref
    total_pagado  -> amount
    custom_project_code -> busca project.project.name y guarda el proyecto en account.payment
    """
    Payment = env['account.payment']

    vals = {}

    if partner:
        vals['partner_id'] = partner.id

    if create_mode and company and _field_exists(Payment, 'company_id'):
        vals['company_id'] = company.id

    if currency:
        vals['currency_id'] = currency.id

    if _has_value(payload, 'fecha_pago'):
        vals['date'] = _to_date(payload.get('fecha_pago'))

    if _has_value(payload, 'folio_pago'):
        if _field_exists(Payment, 'name'):
            vals['name'] = str(payload.get('folio_pago')).strip()
        else:
            warnings.append("Se recibió 'folio_pago', pero account.payment no tiene campo 'name'.")

    if 'serie_pago' in payload:
        reference_field = _get_payment_reference_field(Payment)
        if reference_field:
            vals[reference_field] = payload.get('serie_pago') or False
        else:
            warnings.append(
                "Se recibió 'serie_pago', pero no existe campo de referencia/memo en account.payment "
                "(memo, payment_reference, communication o ref)."
            )

    if 'total_pagado' in payload:
        if _field_exists(Payment, 'amount'):
            vals['amount'] = _to_float(payload.get('total_pagado'))
        else:
            warnings.append("Se recibió 'total_pagado', pero account.payment no tiene campo 'amount'.")

    project_value, project_source_key = _get_project_payload_value(payload)
    if project_value:
        project = _resolve_project_by_name(env, project_value, warnings)
        project_field = _get_payment_project_field(Payment)

        if project and project_field:
            project_write_value = _get_payment_project_value_for_write(Payment, project)
            if project_write_value is not False:
                vals[project_field] = project_write_value
            else:
                warnings.append(
                    f"Se recibió {project_source_key}='{project_value}' y se encontró el proyecto '{project.name}', "
                    f"pero el campo '{project_field}' en account.payment no es compatible para guardar project.project."
                )
        elif project and not project_field:
            warnings.append(
                f"Se recibió {project_source_key}='{project_value}' y se encontró el proyecto '{project.name}', "
                "pero no existe campo de proyecto en account.payment. Crea un campo many2one a project.project "
                "por ejemplo project_id/custom_project_id, o un campo char custom_project_code."
            )

    if create_mode:
        if _field_exists(Payment, 'payment_type'):
            vals['payment_type'] = 'outbound'

        if _field_exists(Payment, 'partner_type'):
            vals['partner_type'] = 'supplier'

        journal = journal or _resolve_default_journal(env, warnings)
        if journal and _field_exists(Payment, 'journal_id'):
            vals['journal_id'] = journal.id

        method_line = method_line or _resolve_payment_method_line(
            env,
            journal,
            payment_type='outbound',
        )
        if method_line and _field_exists(Payment, 'payment_method_line_id'):
            vals['payment_method_line_id'] = method_line.id

    return vals


def _read_payment_payload(payment):
    if not payment:
        return {}

    partner = payment.partner_id if _field_exists(payment, 'partner_id') else False
    currency = payment.currency_id if _field_exists(payment, 'currency_id') else False
    custom_project_code_value = _read_payment_project_value(payment)

    facturas_conciliadas = []

    if _field_exists(payment, 'reconciled_invoice_ids'):
        for move in payment.reconciled_invoice_ids:
            facturas_conciliadas.append(_read_bill_payload(move))

    company = payment.company_id if _field_exists(payment, 'company_id') else False

    return {
        'id_payment': payment.id,
        'rfc_proveedor': partner.vat if partner else None,
        'supplier_code': partner_totvs_code(partner, VENDOR) if partner else None,
        'company_code': company.name if company else None,
        'moneda': currency.name if currency else None,
        'proveedor': partner_totvs_code(partner, VENDOR) if partner else None,
        'fecha_pago': str(_read_field(payment, 'date') or ''),
        'folio_pago': _read_field(payment, 'name'),
        'serie_pago': _read_field(payment, _get_payment_reference_field(payment)) if _get_payment_reference_field(payment) else None,
        'memo': _read_field(payment, 'memo') if _field_exists(payment, 'memo') else None,
        'total_pagado': _to_float(_read_field(payment, 'amount')),
        'custom_project_code': custom_project_code_value,
        'proyecto': custom_project_code_value,
        'state': _read_field(payment, 'state'),
        'facturas_conciliadas': facturas_conciliadas,
    }


def _apply_invoice_folio_to_memo(payment, bill_records, warnings):
    """
    Escribe en el memo del pago el folio Odoo (account.move.name, ej.
    INV/2026/00001) de la(s) factura(s) proveedor asociadas, para poder
    identificar en los reportes de contabilidad a qué factura corresponde
    el pago.
    """
    if not payment or not bill_records:
        return None

    folios = [name for name in bill_records.mapped('name') if name]
    if not folios:
        return None

    memo_value = ', '.join(folios)
    memo_field = 'memo' if _field_exists(payment, 'memo') else _get_payment_reference_field(payment)

    if not memo_field:
        warnings.append(
            "No se encontró campo 'memo' en account.payment para registrar "
            "el folio de la factura asociada."
        )
        return None

    try:
        payment.write({memo_field: memo_value})
        return memo_value
    except Exception as e:
        warnings.append(
            f"No se pudo escribir el folio de la factura en '{memo_field}'. "
            f"Error: {str(e)}"
        )
        return None


# ---------------------------------------------------------------------------
# Opcional: publicar y conciliar
# ---------------------------------------------------------------------------

def _post_payment_if_requested(payment, warnings):
    if not payment:
        raise PaymentProcessingError(
            "No se pudo publicar el pago porque el registro no existe."
        )

    state = _read_field(payment, 'state')

    if state in ('posted', 'in_process', 'paid'):
        if _field_exists(payment, 'move_id') and payment.move_id:
            return True

        raise PaymentProcessingError(
            f"El pago {payment.id} está en estado '{state}', pero no tiene "
            "payment.move_id. Verifica la cuenta de pagos pendientes del "
            "método de pago. No se procesó ningún pago."
        )

    try:
        if not hasattr(payment, 'action_post'):
            raise PaymentProcessingError(
                "account.payment no tiene action_post; no se pudo publicar "
                "el pago."
            )

        payment.action_post()
        payment.invalidate_recordset(['state', 'move_id'])

        if not _field_exists(payment, 'move_id') or not payment.move_id:
            raise PaymentProcessingError(
                f"Odoo publicó el pago {payment.id}, pero no generó "
                "payment.move_id. Verifica la cuenta de pagos pendientes "
                "del método de pago. No se procesó ningún pago."
            )

        warnings.append(
            f"Pago {payment.id} validado automáticamente por "
            "post_payment=true."
        )
        return True

    except PaymentProcessingError:
        raise
    except Exception as e:
        raise PaymentProcessingError(
            f"No se pudo validar/publicar el pago {payment.id}. "
            f"Error: {str(e)}. No se procesó ningún pago."
        ) from e


def _reconcile_payment_with_bills(payment, bills, warnings):
    if not payment:
        raise PaymentProcessingError(
            "No se pudo conciliar porque el pago no existe."
        )

    if not bills:
        raise PaymentProcessingError(
            "No se pudo conciliar porque no se localizó ninguna factura "
            "proveedor. No se procesó ningún pago."
        )

    if not _field_exists(payment, 'move_id') or not payment.move_id:
        raise PaymentProcessingError(
            f"No se pudo conciliar el pago {payment.id}: no tiene "
            "payment.move_id. Verifica la cuenta de pagos pendientes del "
            "método de pago. No se procesó ningún pago."
        )

    try:
        env = payment.env
        lines = env['account.move.line']

        payment_lines = payment.move_id.line_ids.filtered(
            lambda line:
                not line.reconciled
                and line.account_id
                and getattr(line.account_id, 'account_type', False) in ('liability_payable', 'asset_receivable')
        )

        bill_lines = env['account.move.line']

        for bill in bills:
            bill_lines |= bill.line_ids.filtered(
                lambda line:
                    not line.reconciled
                    and line.account_id
                    and getattr(line.account_id, 'account_type', False) in ('liability_payable', 'asset_receivable')
            )

        lines = payment_lines | bill_lines

        if len(lines) < 2:
            raise PaymentProcessingError(
                "No se encontraron líneas contables suficientes para "
                "conciliar el pago y las facturas. No se procesó ningún pago."
            )

        lines.reconcile()
        warnings.append(f"Se conciliaron {len(lines)} línea(s) entre pago y facturas proveedor.")
        return True

    except PaymentProcessingError:
        raise
    except Exception as e:
        raise PaymentProcessingError(
            "No se pudo conciliar el pago con las facturas proveedor. "
            f"Error: {str(e)}. No se procesó ningún pago."
        ) from e


# ---------------------------------------------------------------------------
# Controller INT-032 — Resumen CxP / Orden de Pago
# ---------------------------------------------------------------------------

class AccountsPayableSummaryController(http.Controller):

    @http.route(
        '/api/v1/custom/accounts-payable-summary',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def accounts_payable_summary(self, **_kwargs):

        # ── 1. Autenticación ────────────────────────────────────────────────
        user_id = _authenticate()

        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(payload={}, response_data=response_data, user_id=False)
            return _json(response_data, status=401)

        # ── 2. Parse JSON ──────────────────────────────────────────────────
        try:
            body = json.loads(request.httprequest.data or '{}')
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
            return _json(response_data, status=400)

        # ── 3. Permitir body simple o lote ─────────────────────────────────
        payments = body.get('payments') or body.get('pagos')

        if payments is None:
            payments = [body]

        if not isinstance(payments, list) or not payments:
            response_data = _err_payload(
                "El body debe ser un objeto de pago o contener 'payments'/'pagos' como lista no vacía"
            )
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=400)

        # Validación completa del contrato antes de resolver/crear proveedores
        # o pagos. Así un error en un elemento posterior no deja procesados los
        # elementos anteriores del mismo lote.
        for idx, payload in enumerate(payments):
            if not isinstance(payload, dict):
                response_data = _err_payload(
                    f"Pago índice {idx}: debe ser un objeto JSON"
                )
                _create_api_log(
                    payload=body,
                    response_data=response_data,
                    user_id=user_id,
                )
                return _json(response_data, status=400)

            missing = [
                field
                for field in ['folio_pago', 'fecha_pago', 'total_pagado', 'company_code']
                if not _has_value(payload, field)
            ]
            if missing:
                response_data = _err_payload(
                    f"Pago índice {idx}: faltan campos obligatorios: "
                    f"{', '.join(missing)}"
                )
                _create_api_log(
                    payload=body,
                    response_data=response_data,
                    user_id=user_id,
                )
                return _json(response_data, status=400)

            if (
                not _has_value(payload, 'proveedor')
                and not _has_value(payload, 'rfc_proveedor')
                and not _has_value(payload, 'supplier_code')
            ):
                response_data = _err_payload(
                    f"Pago índice {idx}: debe enviar 'proveedor', "
                    "'supplier_code' o 'rfc_proveedor'"
                )
                _create_api_log(
                    payload=body,
                    response_data=response_data,
                    user_id=user_id,
                )
                return _json(response_data, status=400)

            if payload.get('post_payment') is not True:
                response_data = _err_payload(
                    f"Pago índice {idx}: 'post_payment' es obligatorio y "
                    "debe enviarse en true"
                )
                _create_api_log(
                    payload=body,
                    response_data=response_data,
                    user_id=user_id,
                )
                return _json(response_data, status=400)

            if payload.get('reconcile_invoices') is not True:
                response_data = _err_payload(
                    f"Pago índice {idx}: 'reconcile_invoices' es obligatorio "
                    "y debe enviarse en true"
                )
                _create_api_log(
                    payload=body,
                    response_data=response_data,
                    user_id=user_id,
                )
                return _json(response_data, status=400)

            items = (
                payload.get('facturas')
                or payload.get('invoices')
                or payload.get('bills')
                or []
            )
            invoice_validation_error = _validate_invoice_items(items)
            if invoice_validation_error:
                response_data = _err_payload(
                    f"Pago índice {idx}: {invoice_validation_error}"
                )
                _create_api_log(
                    payload=body,
                    response_data=response_data,
                    user_id=user_id,
                )
                return _json(response_data, status=400)

        try:
            request.update_env(user=int(user_id))
            env = request.env

            payments_processed = 0
            payments_created = 0
            payments_updated = 0
            invoices_processed = 0
            results = []
            global_warnings = []

            for idx, payload in enumerate(payments):
                warnings = []

                # ── 4. Resolver proveedor y moneda ─────────────────────────
                items = (
                    payload.get('facturas')
                    or payload.get('invoices')
                    or payload.get('bills')
                    or []
                )

                try:
                    company = _resolve_company(env, payload.get('company_code'))
                except ValueError as e:
                    raise PaymentProcessingError(
                        f"Pago índice {idx}: {str(e)}"
                    ) from e

                # Preflight contable de la compañía de este pago. Se ejecuta
                # antes de cualquier alta/update.
                required_journal, required_method_line = (
                    _resolve_required_payment_configuration(env, company=company)
                )

                partner = _resolve_partner(env, payload, warnings)

                if not partner:
                    raise PaymentProcessingError(
                        f"Pago índice {idx}: no se pudo localizar ni crear "
                        "el proveedor. No se procesó ningún pago."
                    )

                currency = _resolve_currency(env, payload.get('moneda'), company=company)

                # ── 5. Upsert account.payment ──────────────────────────────
                payment, found_by = _resolve_payment(env, payload, partner=partner)
                created = False

                if payment:
                    _ensure_existing_payment_can_generate_move(payment)

                    payment_vals = _prepare_payment_vals(
                        env,
                        payload,
                        partner,
                        currency,
                        warnings,
                        create_mode=False,
                        company=company,
                    )

                    written_fields = _safe_write(
                        payment,
                        payment_vals,
                        warnings,
                        context_label=f"INT-032 / pago índice {idx} / account.payment {payment.id}",
                    )

                    payments_updated += 1

                else:
                    payment_vals = _prepare_payment_vals(
                        env,
                        payload,
                        partner,
                        currency,
                        warnings,
                        create_mode=True,
                        journal=required_journal,
                        method_line=required_method_line,
                        company=company,
                    )

                    try:
                        payment = env['account.payment'].with_company(company).create(payment_vals)
                        created = True
                        found_by = 'created'
                        written_fields = payment_vals
                        payments_created += 1

                    except Exception as e:
                        raise PaymentProcessingError(
                            f"Pago índice {idx}: no se pudo crear "
                            f"account.payment. Error: {str(e)}. No se "
                            "procesó ningún pago."
                        ) from e

                # ── 6. Procesar facturas/items ─────────────────────────────
                bill_records, invoice_results = _process_bills(
                    env, items, warnings, partner=partner, company=company,
                )

                processed_invoice_count = len([
                    item for item in invoice_results
                    if item.get('processed')
                ])

                invoices_processed += processed_invoice_count

                # El memo del pago debe mostrar el folio Odoo de la factura
                # proveedor asociada (ej. INV/2026/0000X) para que los
                # reportes de contabilidad muestren a qué factura corresponde.
                memo_value = _apply_invoice_folio_to_memo(payment, bill_records, warnings)
                if memo_value is not None:
                    written_fields['memo'] = memo_value

                # ── 7. Publicar y conciliar ─────────────────────────────────
                if payload.get('post_payment') is True:
                    _post_payment_if_requested(payment, warnings)

                if payload.get('reconcile_invoices') is True:
                    _reconcile_payment_with_bills(payment, bill_records, warnings)

                payments_processed += 1

                result = {
                    'payment_index': idx,
                    'processed': True,
                    'created': created,
                    'payment_id': payment.id,
                    'idodoo': payment.id,
                    'found_by': found_by,
                    'written_fields': written_fields,
                    'values_odoo': _read_payment_payload(payment),
                    'invoices_processed': processed_invoice_count,
                    'facturas': invoice_results,
                    'warnings': warnings,
                }

                results.append(result)
                global_warnings.extend(warnings)

                _logger.info(
                    'Custom API INT-032: account.payment procesado id=%s found_by=%s created=%s invoices=%s',
                    payment.id,
                    found_by,
                    created,
                    processed_invoice_count,
                )

            # ── 8. Respuesta exitosa ───────────────────────────────────────
            response_data = _ok_payload({
                'payments_processed': payments_processed,
                'payments_created': payments_created,
                'payments_updated': payments_updated,
                'invoices_processed': invoices_processed,
                'results': results,
                'warnings': global_warnings,
            })

            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data)

        except PaymentProcessingError as e:
            # Revierte pagos, proveedores, escrituras y conciliaciones de todo
            # el request. Después del rollback se registra el error.
            request.env.cr.rollback()
            response_data = _err_payload(str(e))
            _create_api_log(
                payload=body,
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=422)

        except Exception as e:
            # Nunca conservar un lote parcialmente procesado ante un error no
            # controlado.
            request.env.cr.rollback()
            _logger.exception('Custom API INT-032: error en accounts_payable_summary - %s', str(e))
            response_data = _err_payload(f'Error interno: {str(e)}')
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=500)