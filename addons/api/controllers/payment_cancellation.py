import json
import logging

from odoo import http
from odoo.http import request
from odoo.exceptions import UserError
from odoo.addons.api.services.partner_code import VENDOR, find_partner_by_code, partner_totvs_code

_logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers base
# ---------------------------------------------------------------------------

def _get_api_key():
    """
    Soporta:
    - Authorization: Bearer API_KEY
    - X-API-Key: API_KEY
    """
    auth = request.httprequest.headers.get('Authorization', '')
    if auth.startswith('Bearer '):
        return auth[7:]

    return request.httprequest.headers.get('X-API-Key', '')


def _authenticate():
    """
    Autenticación por API Key nativa de Odoo.
    """
    api_key = _get_api_key()

    if not api_key:
        _logger.debug('Custom API INT-030: no API key provided')
        return None

    try:
        uid = request.env['res.users.apikeys']._check_credentials(
            scope='json',
            key=api_key,
        )

        if uid:
            _logger.debug('Custom API INT-030: user %s authenticated successfully', uid)

        return uid

    except Exception as e:
        _logger.warning('Custom API INT-030: authentication failed - %s', str(e))
        return None


def _json(data, status=200):
    return request.make_response(
        json.dumps(data, ensure_ascii=False),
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


def _get_request_headers():
    try:
        return dict(request.httprequest.headers)
    except Exception:
        return {}


def _create_api_log(payload=None, response_data=None, user_id=False):
    """
    Log custom.
    Si tu modelo/método de log se llama diferente, ajusta esta función.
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
        _logger.warning('Custom API INT-030: error creating custom.log - %s', str(e))


def _has_value(data, key):
    return key in data and data.get(key) not in (None, '')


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
    """
    Odoo acepta fecha YYYY-MM-DD en campos Date.
    Si llega con hora, se toma solo la fecha.
    """
    if not value:
        return False

    return str(value)[:10]


def _field_exists(model_or_record, field_name):
    try:
        return field_name in model_or_record._fields
    except Exception:
        return False



def _get_payment_reference_fields(payment_model_or_record):
    """
    En Odoo 19 la referencia/memo del pago puede estar en distintos campos.
    No se debe asumir `ref` en account.payment.
    """
    candidates = ['memo', 'payment_reference', 'communication', 'ref']
    return [field for field in candidates if _field_exists(payment_model_or_record, field)]


def _get_first_payment_reference_field(payment_model_or_record):
    fields = _get_payment_reference_fields(payment_model_or_record)
    return fields[0] if fields else False


def _clean_text(value):
    return str(value or '').strip()


def _search_payment_text_fields(Payment, value, exact=True, limit=10):
    """
    Busca un texto en campos reales de account.payment.
    Sirve para localizar por UUID/folio/serie aunque Odoo guarde el dato en memo.
    """
    value = _clean_text(value)
    if not value:
        return Payment.browse()

    found = Payment.browse()
    operator = '=' if exact else 'ilike'

    for field_name in ['name', 'memo', 'payment_reference', 'communication', 'ref']:
        if _field_exists(Payment, field_name):
            try:
                found |= Payment.search([(field_name, operator, value)], limit=limit)
            except Exception:
                pass

    return found


def _is_computed_without_inverse(record, field_name):
    field = record._fields.get(field_name)

    if not field:
        return False

    compute = getattr(field, 'compute', None)
    inverse = getattr(field, 'inverse', None)

    return bool(compute and not inverse)


def _safe_write(record, vals, warnings, context_label=''):
    """
    Escribe campo por campo para evitar que falle todo el endpoint
    por un campo inválido, no existente o no escribible.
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


def _read_payment_payload(payment):
    if not payment:
        return {}

    sale_ids = []
    invoice_ids = []

    if _field_exists(payment, 'reconciled_invoice_ids'):
        invoices = payment.reconciled_invoice_ids
        invoice_ids = invoices.ids

        for invoice in invoices:
            if _field_exists(invoice, 'sale_id') and invoice.sale_id:
                sale_ids.append(invoice.sale_id.id)

    partner = payment.partner_id if _field_exists(payment, 'partner_id') else False
    company = payment.company_id if _field_exists(payment, 'company_id') else False

    return {
        'id_payment': payment.id,
        'rfc_proveedor': partner.vat if partner else None,
        'supplier_code': partner_totvs_code(partner, VENDOR) if partner else None,
        'company_code': company.name if company else None,
        'uuid': _read_field(payment, 'l10n_mx_edi_cfdi_uuid'),
        'fecha_cancelacion': str(_read_field(payment, 'date') or ''),
        'folio_cobro': _read_field(payment, 'name'),
        'serie_cobro': _read_field(payment, _get_first_payment_reference_field(payment)) if _get_first_payment_reference_field(payment) else None,
        'total_cobrado': _to_float(_read_field(payment, 'amount')),
        'id_odoo': sale_ids[0] if sale_ids else None,
        'invoice_ids': invoice_ids,
        'state': _read_field(payment, 'state'),
    }


# ---------------------------------------------------------------------------
# Helpers de búsqueda — account.payment
# ---------------------------------------------------------------------------

def _refine_payments(payments, body):
    """
    Si hay varios pagos candidatos, intenta reducir a uno solo con folio,
    serie, UUID y monto.

    Importante: si no logra reducir a un único candidato, NO adivina —
    regresa el conjunto sin reducir (aún ambiguo) para que el llamador lo
    trate como "no resuelto" en vez de cancelar un pago al azar. Antes se
    regresaba `candidates[:1]` como último recurso, lo que causó la
    cancelación de un pago incorrecto cuando ninguno de folio/serie/UUID/monto
    lograba desambiguar.
    """
    if not payments:
        return payments

    if len(payments) == 1:
        return payments

    uuid = (body.get('uuid') or '').strip()
    folio_cobro = (body.get('folio_cobro') or '').strip()
    serie_cobro = (body.get('serie_cobro') or '').strip()
    total_cobrado = body.get('total_cobrado')

    candidates = payments

    if uuid and _field_exists(candidates, 'l10n_mx_edi_cfdi_uuid'):
        filtered = candidates.filtered(lambda p: (p.l10n_mx_edi_cfdi_uuid or '') == uuid)
        if filtered:
            candidates = filtered

    if folio_cobro and _field_exists(candidates, 'name'):
        filtered = candidates.filtered(lambda p: (p.name or '') == folio_cobro)
        if filtered:
            candidates = filtered

    if serie_cobro:
        for ref_field in _get_payment_reference_fields(candidates):
            filtered = candidates.filtered(lambda p: ((p[ref_field] or '') == serie_cobro))
            if filtered:
                candidates = filtered
                break

    if total_cobrado not in (None, '') and _field_exists(candidates, 'amount'):
        target_amount = _to_float(total_cobrado)
        filtered = candidates.filtered(lambda p: abs((p.amount or 0.0) - target_amount) < 0.01)
        if filtered:
            candidates = filtered

    return candidates


def _get_bills_from_purchase_order(env, purchase_order):
    """
    Busca facturas proveedor ligadas a una orden de compra.
    Esto permite usar id_odoo como purchase.order.id para cancelación de orden de pago CxP.
    """
    Move = env['account.move']
    bills = Move.browse()

    if not purchase_order or not purchase_order.exists():
        return bills

    try:
        bills |= Move.search([
            ('move_type', 'in', ['in_invoice', 'in_refund']),
            ('invoice_line_ids.purchase_line_id.order_id', '=', purchase_order.id),
        ])
    except Exception:
        pass

    try:
        if _field_exists(Move, 'invoice_origin'):
            bills |= Move.search([
                ('move_type', 'in', ['in_invoice', 'in_refund']),
                ('invoice_origin', '=', purchase_order.name),
            ])
    except Exception:
        pass

    try:
        if _field_exists(Move, 'ref'):
            bills |= Move.search([
                ('move_type', 'in', ['in_invoice', 'in_refund']),
                ('ref', '=', purchase_order.name),
            ])
    except Exception:
        pass

    return bills


def _resolve_payment_by_purchase_id(env, purchase_id, body):
    """
    id_odoo representa purchase.order.id para este endpoint (Orden de Pago /
    CxP). Si la OC tiene facturas proveedor y éstas están conciliadas con un
    pago, lo localiza.

    Si hay más de un pago candidato y uuid/folio_cobro/serie_cobro/
    total_cobrado no bastan para reducirlo a uno solo, se rechaza el match
    (UserError) en vez de adivinar. Cancelar el pago equivocado es peor que
    responder con un error pidiendo un dato que desambigüe.
    """
    if not purchase_id:
        return False, False

    Payment = env['account.payment']
    PurchaseOrder = env['purchase.order']

    purchase_order = PurchaseOrder.browse(purchase_id)
    if not purchase_order.exists():
        return False, False

    bills = _get_bills_from_purchase_order(env, purchase_order)
    if not bills:
        return False, False

    try:
        if _field_exists(Payment, 'reconciled_invoice_ids'):
            payments = Payment.search([('reconciled_invoice_ids', 'in', bills.ids)], limit=10)
            payments = _refine_payments(payments, body)

            if len(payments) == 1:
                return payments, 'id_odoo/purchase.order.id/reconciled_vendor_bills'

            if len(payments) > 1:
                raise UserError(
                    "id_odoo (purchase.order.id=%s) coincide con %d pagos de proveedor "
                    "y no se pudo determinar cuál cancelar (%s). Envíe uuid o un "
                    "folio_cobro exacto para desambiguar." % (
                        purchase_id,
                        len(payments),
                        ', '.join(payments.mapped('display_name')),
                    )
                )
    except UserError:
        raise
    except Exception as e:
        _logger.warning('Custom API INT-030: error resolving by purchase_id - %s', str(e))

    return False, False


def _resolve_payment(env, body):
    """
    Busca el pago a cancelar por los campos de INT-030/Orden de Pago.

    Prioridad (uuid o id_odoo deciden solos; folio_cobro/serie_cobro sólo se
    usan si NINGUNO de los dos anteriores identificó un pago, y únicamente
    como match exacto, nunca por coincidencia parcial):
    1. uuid en campos CFDI o campos de referencia/memo del pago.
    2. id_odoo como purchase.order.id, buscando pagos conciliados con sus
       facturas proveedor (truena si hay varios candidatos ambiguos).
    3. id_odoo como account.payment.id directo (fallback técnico).
    4. folio_cobro/folio_pago en account.payment.name o referencias (match exacto).
    5. serie_cobro/serie_pago en memo/payment_reference/communication/ref.

    No se busca por sale.order.id: este endpoint es sólo para pagos a
    proveedor (CxP); id_odoo aquí siempre es purchase.order.id.

    Nota (bug real, 2026-09-03): folio_cobro puede venir con un valor
    genérico/no único (ej. "00000F") que matchea un pago sin relación,
    causando la cancelación de un pago equivocado. Por eso id_odoo (pasos 2 y
    3) siempre se intenta antes de folio_cobro/serie_cobro cuando no hay
    uuid, en vez de solo como último recurso.
    """

    Payment = env['account.payment']

    uuid = _clean_text(body.get('uuid'))
    folio_cobro = _clean_text(body.get('folio_cobro') or body.get('folio_pago'))
    serie_cobro = _clean_text(body.get('serie_cobro') or body.get('serie_pago'))
    id_odoo = _to_int(body.get('id_odoo') or body.get('IDODOO'))

    # 1. UUID del pago: campo CFDI si existe
    if uuid and _field_exists(Payment, 'l10n_mx_edi_cfdi_uuid'):
        payment = Payment.search([('l10n_mx_edi_cfdi_uuid', '=', uuid)], limit=1)
        if payment:
            return payment, 'uuid/l10n_mx_edi_cfdi_uuid'

    # 1b. UUID guardado como memo/referencia
    if uuid:
        payments = _search_payment_text_fields(Payment, uuid, exact=True, limit=10)
        payments = _refine_payments(payments, body)
        if len(payments) == 1:
            return payments, 'uuid/payment_reference_fields'

    # 2. Si no hay UUID (o no se encontró), id_odoo (purchase.order.id) es el
    # identificador fuerte para este endpoint. Se prioriza sobre folio_cobro/
    # serie_cobro porque esos son texto libre y no deben decidir solos qué
    # pago cancelar. _resolve_payment_by_purchase_id truena (UserError) si
    # hay más de un pago candidato y no se puede desambiguar, en vez de
    # adivinar uno.
    payment, found_by = _resolve_payment_by_purchase_id(env, id_odoo, body)
    if payment:
        return payment, found_by

    # 3. id_odoo como account.payment.id directo. Se intenta ANTES de
    # folio_cobro/serie_cobro: id_odoo es un identificador numérico fuerte,
    # mientras que folio_cobro/serie_cobro son texto libre que TOTVS puede
    # mandar repetido/genérico entre pagos distintos.
    if id_odoo:
        payment = Payment.browse(id_odoo)
        if payment.exists():
            return payment, 'id_odoo/account.payment.id fallback'

    # 4. Folio del pago/cobro. Solo match exacto: un match parcial (ilike)
    # puede coincidir con un pago no relacionado y cancelarlo por error, que
    # es justo el bug que causó esto. Sólo se llega aquí si uuid e id_odoo
    # no vinieron o no identificaron ningún pago.
    if folio_cobro:
        payments = _search_payment_text_fields(Payment, folio_cobro, exact=True, limit=10)
        payments = _refine_payments(payments, body)
        if len(payments) == 1:
            return payments, 'folio_cobro/payment_reference_fields'

    # 5. Serie en campo memo/referencia
    if serie_cobro:
        payments = Payment.browse()
        for field_name in _get_payment_reference_fields(Payment):
            payments |= Payment.search([(field_name, '=', serie_cobro)], limit=10)
        payments = _refine_payments(payments, body)
        if len(payments) == 1:
            return payments, 'serie_cobro/payment_reference_fields'

    return False, False


def _resolve_vendor(env, body, warnings):
    """
    rfc_proveedor es la llave principal para buscar el contacto y asociarlo
    al proveedor del pago que se está cancelando. supplier_code (Código proveedor TOTVS) se usa
    como respaldo. Solo busca; no crea contactos nuevos durante una
    cancelación.
    """
    Partner = env['res.partner']

    rfc_proveedor = _clean_text(body.get('rfc_proveedor'))
    supplier_code = _clean_text(body.get('supplier_code'))

    partner = False

    if rfc_proveedor:
        partner = Partner.search([('vat', '=', rfc_proveedor)], limit=1)

    if not partner and supplier_code:
        partner = find_partner_by_code(Partner, supplier_code, kind=VENDOR)

    if not partner and (rfc_proveedor or supplier_code):
        warnings.append(
            f"No se encontró proveedor con rfc_proveedor='{rfc_proveedor}', "
            f"supplier_code='{supplier_code}'. No se asoció ningún contacto "
            "al pago."
        )

    return partner


# ---------------------------------------------------------------------------
# Helpers de cancelación
# ---------------------------------------------------------------------------

def _prepare_payment_write_vals(payment, body, warnings):
    """
    Mapeo INT-030:
    - uuid                -> l10n_mx_edi_cfdi_uuid
    - fecha_cancelacion   -> date
    - serie_cobro         -> ref

    - total_cobrado       -> amount

    Notas:
    - 'name' es un campo calculado/no escribible en account.payment (viene
      de la secuencia del diario); folio_cobro solo se usa para localizar el
      pago, nunca para escribirlo.
    - Se dejó de dar soporte a 'tipo_cfdi': no es necesario para TOTVS y
      generaba warnings porque no siempre llegaba un valor válido de
      payment_type (inbound/outbound/transfer).
    """
    vals = {}

    if _has_value(body, 'uuid'):
        vals['l10n_mx_edi_cfdi_uuid'] = str(body.get('uuid')).strip()

    if _has_value(body, 'fecha_cancelacion'):
        vals['date'] = _to_date(body.get('fecha_cancelacion'))

    if 'serie_cobro' in body or 'serie_pago' in body:
        reference_field = _get_first_payment_reference_field(payment)
        if reference_field:
            vals[reference_field] = body.get('serie_cobro') or body.get('serie_pago') or False
        else:
            warnings.append(
                "Se recibió serie_cobro/serie_pago, pero account.payment no tiene campo memo/payment_reference/communication/ref."
            )

    if 'total_cobrado' in body:
        vals['amount'] = _to_float(body.get('total_cobrado'))

    

    
    return vals


def _remove_reconciliation_if_needed(payment, warnings):
    """
    Intenta quitar conciliación antes de cancelar.
    Esto puede ser necesario cuando el pago ya está conciliado contra facturas.
    """
    if not payment:
        return False

    if not _field_exists(payment, 'move_id') or not payment.move_id:
        return False

    try:
        lines = payment.move_id.line_ids.filtered(lambda line: line.reconciled)

        if not lines:
            return False

        lines.remove_move_reconcile()

        warnings.append(
            f"Se removió la conciliación de {len(lines)} línea(s) antes de cancelar el pago."
        )

        return True

    except Exception as e:
        warnings.append(
            f"No se pudo remover conciliación antes de cancelar. Error: {str(e)}"
        )
        return False


def _cancel_payment(payment, warnings, unreconcile_before_cancel=True):
    """
    Cancela el pago en Odoo de forma idempotente.

    Estados esperados:
    - Si ya está cancelado, no vuelve a cancelar.
    - Si está conciliado, puede intentar desconciliar antes.
    - Luego intenta action_cancel() sobre account.payment.
    - Fallback: intenta button_cancel() sobre move_id.
    """
    if not payment:
        raise UserError('No se recibió pago para cancelar')

    current_state = payment.state if _field_exists(payment, 'state') else None

    if current_state in ('cancel', 'cancelled', 'canceled'):
        return 'already_cancelled'

    if unreconcile_before_cancel:
        _remove_reconciliation_if_needed(payment, warnings)

    try:
        if hasattr(payment, 'action_cancel'):
            payment.action_cancel()
            return 'cancelled'

        if _field_exists(payment, 'move_id') and payment.move_id and hasattr(payment.move_id, 'button_cancel'):
            payment.move_id.button_cancel()
            return 'cancelled'

        raise UserError(
            "No se encontró método de cancelación en account.payment ni en account.move relacionado"
        )

    except Exception as e:
        raise UserError(f"No se pudo cancelar el pago {payment.display_name}: {str(e)}")


# ---------------------------------------------------------------------------
# Controller INT-030 — Cancelación Cobro / Orden Pago
# ---------------------------------------------------------------------------

class PaymentCancellationController(http.Controller):

    # -----------------------------------------------------------------------
    # POST /api/v1/custom/payment-cancellation
    # Origen: INT-030 — Cancelación Cobro / Orden Pago
    # Modelo: account.payment
    # -----------------------------------------------------------------------

    @http.route(
        '/api/v1/custom/payment-cancellation',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def payment_cancellation(self, **_kwargs):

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

        # ── 3. Validación de campos requeridos según documentación ──────────
        required_fields = ['fecha_cancelacion', 'folio_cobro', 'id_odoo']
        missing_fields = [
            field for field in required_fields
            if not _has_value(body, field)
        ]

        if missing_fields:
            response_data = _err_payload(
                "Faltan campos obligatorios: " + ', '.join(missing_fields)
            )
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=400)

        motivo = body.get('motivo')
        if motivo not in (None, '', '01', '02', '03', '04'):
            response_data = _err_payload(
                "El campo 'motivo' debe ser uno de: '01', '02', '03', '04'"
            )
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=422)

        try:
            request.update_env(user=int(user_id))
            env = request.env

            warnings = []

            # ── 4. Buscar account.payment ──────────────────────────────────
            payment, found_by = _resolve_payment(env, body)

            if not payment:
                response_data = _err_payload(
                    "No se encontró account.payment para cancelar. Valores recibidos: "
                    f"uuid='{body.get('uuid')}', "
                    f"folio_cobro='{body.get('folio_cobro')}', "
                    f"serie_cobro='{body.get('serie_cobro')}', "
                    f"id_odoo='{body.get('id_odoo')}'"
                )
                _create_api_log(payload=body, response_data=response_data, user_id=user_id)
                return _json(response_data, status=404)

            # ── 5. Preparar/registrar datos recibidos ───────────────────────
            payment_vals = _prepare_payment_write_vals(payment, body, warnings)

            # rfc_proveedor es la llave principal para localizar el contacto
            # y asociarlo al pago; supplier_code se usa como respaldo.
            vendor = _resolve_vendor(env, body, warnings)
            if vendor and _field_exists(payment, 'partner_id'):
                payment_vals['partner_id'] = vendor.id

            written_fields = _safe_write(
                payment,
                payment_vals,
                warnings,
                context_label=f"INT-030 / account.payment {payment.id}",
            )

            # ── 6. Ejecutar cancelación ─────────────────────────────────────
            # Si por alguna razón solo quieres registrar la notificación sin cancelar,
            # manda execute_cancel=false en el body.
            execute_cancel = body.get('execute_cancel', True)
            cancellation_status = 'not_executed'

            if execute_cancel is not False:
                unreconcile_before_cancel = body.get('unreconcile_before_cancel', True)
                cancellation_status = _cancel_payment(
                    payment,
                    warnings,
                    unreconcile_before_cancel=unreconcile_before_cancel,
                )
            else:
                warnings.append(
                    "execute_cancel=false recibido: solo se registraron/actualizaron datos, no se canceló el pago."
                )

            # ── 7. Respuesta exitosa ────────────────────────────────────────
            data = {
                'payment_id': payment.id,
                'idodoo': payment.id,
                'folio_cobro': payment.name,
                'uuid': _read_field(payment, 'l10n_mx_edi_cfdi_uuid'),
                'found_by': found_by,
                'cancellation_status': cancellation_status,
                'state': _read_field(payment, 'state'),
                'written_fields': written_fields,
                'values_odoo': _read_payment_payload(payment),
                'warnings': warnings,
            }

            response_data = _ok_payload(data)
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)

            _logger.info(
                'Custom API INT-030: account.payment procesado id=%s found_by=%s status=%s',
                payment.id,
                found_by,
                cancellation_status,
            )

            return _json(response_data)

        except UserError as e:
            response_data = _err_payload(str(e))
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=422)

        except Exception as e:
            _logger.exception('Custom API INT-030: error en payment_cancellation - %s', str(e))
            response_data = _err_payload(f'Error interno: {str(e)}')
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=500)
