
import base64
import binascii
import json
import logging
import re

from odoo import http, fields
from odoo.http import request
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# Endpoint para agregar pagos a facturas existentes y guardar XML/PDF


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
    """Autenticación por API Key nativa de Odoo."""
    api_key = _get_api_key()

    if not api_key:
        _logger.debug('Custom API pagos factura: no API key provided')
        return None

    try:
        uid = request.env['res.users.apikeys']._check_credentials(
            scope='json',
            key=api_key,
        )

        if uid:
            _logger.debug('Custom API pagos factura: user %s authenticated successfully', uid)

        return uid

    except Exception as e:
        _logger.warning('Custom API pagos factura: authentication failed - %s', str(e))
        return None


def _json(data, status=200):
    return request.make_response(
        json.dumps(data, ensure_ascii=False, default=str),
        headers=[('Content-Type', 'application/json; charset=utf-8')],
        status=status,
    )


def _err_payload(message):
    return {
        'success': False,
        'message': message,
    }


def _simple_payload(success, messages):
    """
    Respuesta mínima del endpoint.

    - Si llega una sola factura, message es string.
    - Si llegan varias facturas, message es lista de strings, una por factura.
    """
    if isinstance(messages, list) and len(messages) == 1:
        messages = messages[0]

    return {
        'success': bool(success),
        'message': messages,
    }


def _invoice_label(inv, idx):
    uuid_value = (
        inv.get('uuid_factura')
        or inv.get('UUIDFactura')
        or inv.get('UUID')
        or inv.get('uuid')
        or ''
    )
    if uuid_value:
        return str(uuid_value).strip()

    invoice_id = (
        inv.get('invoice_id')
        or inv.get('id_move')
        or inv.get('account_move_id')
        or ''
    )
    if invoice_id:
        return str(invoice_id).strip()

    folio = (inv.get('folio_factura') or inv.get('FolioFactura') or inv.get('folio') or '')
    if folio:
        return str(folio).strip()

    return f'índice {idx}'


def _invoice_success_message(invoice_label):
    return f"Información dada de alta correctamente de la factura {invoice_label}"


def _invoice_error_message(invoice_label, error):
    return f"Error dando de alta la información de la factura {invoice_label}: {error}"


def _get_request_headers():
    try:
        return dict(request.httprequest.headers)
    except Exception:
        return {}


def _create_api_log(payload=None, response_data=None, user_id=False):
    """Log custom. Ajustar si el modelo/método de log tiene otro nombre."""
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
        _logger.warning('Custom API pagos factura: error creating custom.log - %s', str(e))


def _model_exists(env, model_name):
    try:
        env[model_name]
        return True
    except Exception:
        return False


def _field_exists(model_or_record, field_name):
    try:
        return field_name in model_or_record._fields
    except Exception:
        return False


def _is_computed_without_inverse(record, field_name):
    try:
        field = record._fields.get(field_name)
    except Exception:
        return False

    if not field:
        return False

    return bool(getattr(field, 'compute', None) and not getattr(field, 'inverse', None))


def _safe_write(record, vals, warnings, context_label=''):
    written = {}

    if not record or not vals:
        return written

    record = record.sudo()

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
            with record.env.cr.savepoint():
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


def _has_value(data, key):
    return key in data and data.get(key) not in (None, '')


def _pick_value(data, *keys):
    if not isinstance(data, dict):
        return None

    for key in keys:
        if key in data:
            return data.get(key)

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


def _truthy(value, default=False):
    if value in (None, ''):
        return default

    if isinstance(value, bool):
        return value

    if isinstance(value, (int, float)):
        return bool(value)

    return str(value).strip().lower() in ('1', 'true', 't', 'yes', 'y', 'si', 'sí')


# ---------------------------------------------------------------------------
# Normalización de payload
# ---------------------------------------------------------------------------

def _normalize_invoice(inv):
    """
    Campos de factura soportados:
    - uuid_factura / UUIDFactura / UUID / uuid
    - invoice_id / id_move / account_move_id
    - folio_factura / serie_factura como respaldo
    - xml_base64 y pdf_base64 obligatorios para el complemento de pago
    - payments/cobros/Pagos opcional
    """
    normalized = {
        'uuid_factura': _pick_value(inv, 'uuid_factura', 'UUIDFactura', 'UUID', 'uuid'),
        'invoice_id': _pick_value(inv, 'invoice_id', 'id_move', 'account_move_id'),
        'folio_factura': _pick_value(inv, 'folio_factura', 'FolioFactura', 'folio', 'name'),
        'serie_factura': _pick_value(inv, 'serie_factura', 'SerieFactura', 'serie', 'ref'),
        'xml_base64': _pick_value(inv, 'xml_base64', 'XMLBase64', 'xml', 'XML'),
        'pdf_base64': _pick_value(inv, 'pdf_base64', 'PDFBase64', 'pdf', 'PDF'),
        'payments': _pick_value(inv, 'payments', 'pagos', 'Pagos', 'cobros', 'Cobros'),
    }

    for key, value in inv.items():
        normalized.setdefault(key, value)

    if normalized['payments'] is None:
        normalized['payments'] = []

    return normalized


def _normalize_payment(payment):
    normalized = {
        'uuid_pago': _pick_value(
            payment,
            'uuid_pago',
            'UUIDPago',
            'uuid_cobro',
            'UUIDCobro',
            'uuid_complemento',
            'UUIDComplemento',
            'UUID',
            'uuid',
        ),
        'fecha_pago': _pick_value(
            payment,
            'fecha_pago',
            'FechaPago',
            'fecha_timbrado_pago',
            'FechaTimbradoPago',
            'fecha_timbrado_cobro',
            'FechaTimbradoCobro',
            'fecha_cobro',
            'FechaCobro',
            'date',
        ),
        'folio_pago': _pick_value(
            payment,
            'folio_pago',
            'FolioPago',
            'folio_cobro',
            'FolioCobro',
            'name',
        ),
        'serie_pago': _pick_value(
            payment,
            'serie_pago',
            'SeriePago',
            'serie_cobro',
            'SerieCobro',
            'ref',
        ),
        'monto_pagado': _pick_value(
            payment,
            'monto_pagado',
            'MontoPagado',
            'monto_cobrado',
            'MontoCobrado',
            'TotalCobrado',
            'amount',
            'importe',
            'Importe',
        ),
        'journal_id': _pick_value(payment, 'journal_id', 'JournalID', 'DiarioID'),
        'payment_method_line_id': _pick_value(payment, 'payment_method_line_id', 'PaymentMethodLineID'),
    }

    for key, value in payment.items():
        normalized.setdefault(key, value)

    return normalized


def _get_invoices_from_body(body):
    invoices = body.get('invoices') or body.get('facturas') or body.get('Facturas')

    if invoices is None:
        direct_keys = [
            'uuid_factura', 'UUID', 'UUIDFactura',
            'invoice_id', 'id_move', 'account_move_id',
            'xml_base64', 'XMLBase64',
            'pdf_base64', 'PDFBase64',
            'payments', 'pagos', 'Pagos', 'cobros', 'Cobros',
        ]
        if any(key in body for key in direct_keys):
            invoices = [body]

    return invoices


# ---------------------------------------------------------------------------
# Búsqueda de factura existente
# ---------------------------------------------------------------------------

def _is_customer_invoice(move):
    if not move:
        return False

    if _field_exists(move, 'move_type'):
        return move.move_type in ['out_invoice', 'out_refund']

    return True


def _resolve_existing_invoice(env, inv):
    """
    Localiza una factura existente.

    Importante: este endpoint NO crea facturas. Si no se encuentra, retorna False.
    """
    Move = env['account.move'].sudo()

    base_domain = []
    if _field_exists(Move, 'move_type'):
        base_domain.append(('move_type', 'in', ['out_invoice', 'out_refund']))

    invoice_id = _to_int(inv.get('invoice_id'))
    uuid_factura = (inv.get('uuid_factura') or '').strip()
    folio_factura = (inv.get('folio_factura') or '').strip()
    serie_factura = (inv.get('serie_factura') or '').strip()

    # 1. ID directo de account.move.
    if invoice_id:
        move = Move.browse(invoice_id)
        if move.exists() and _is_customer_invoice(move):
            return move, 'invoice_id/account.move.id'

    # 2. name = UUID, usado en el flujo documental anterior.
    if uuid_factura and _field_exists(Move, 'name'):
        move = Move.search(base_domain + [('name', '=', uuid_factura)], limit=1)
        if move:
            return move, 'uuid_factura/account.move.name'

    # 3. l10n_mx_edi_cfdi_uuid, si la factura ya fue timbrada en Odoo.
    if uuid_factura and _field_exists(Move, 'l10n_mx_edi_cfdi_uuid'):
        move = Move.search(base_domain + [('l10n_mx_edi_cfdi_uuid', '=', uuid_factura)], limit=1)
        if move:
            return move, 'uuid_factura/l10n_mx_edi_cfdi_uuid'

    # 4. ref = UUID como respaldo.
    if uuid_factura and _field_exists(Move, 'ref'):
        move = Move.search(base_domain + [('ref', '=', uuid_factura)], limit=1)
        if move:
            return move, 'uuid_factura/account.move.ref'

    # 5. Folio/serie como respaldo débil.
    if folio_factura:
        candidates = []
        if serie_factura:
            candidates.append(f'{serie_factura}/{folio_factura}')
            candidates.append(f'{serie_factura}{folio_factura}')
        candidates.append(folio_factura)

        for value in candidates:
            if _field_exists(Move, 'name'):
                move = Move.search(base_domain + [('name', '=', value)], limit=1)
                if move:
                    return move, 'folio_factura/account.move.name'

            if _field_exists(Move, 'ref'):
                move = Move.search(base_domain + [('ref', '=', value)], limit=1)
                if move:
                    return move, 'folio_factura/account.move.ref'

    return False, False


# ---------------------------------------------------------------------------
# Adjuntos XML/PDF en chatter
# ---------------------------------------------------------------------------

def _clean_base64(value, field_name):
    if value in (None, ''):
        return False

    if isinstance(value, bytes):
        value = value.decode('utf-8', errors='ignore')

    value = str(value).strip()

    # Soporta data URI: data:application/pdf;base64,xxxx
    #if ',' in value and value.lower().startswith('data:'):
    #    value = value.split(',', 1)[1]

    #value = re.sub(r'\s+', '', value)

   # try:
    #    base64.b64decode(value, validate=True)
    #except binascii.Error as e:
    #    raise UserError(f"El campo {field_name} no contiene base64 válido: {str(e)}")
#
    return value


def _filename_base(inv):
    # Para complementos de pago, usar primero UUID de pago si existe en el primer pago.
    payments = inv.get('payments') or []
    first_payment_uuid = ''
    if isinstance(payments, list) and payments:
        first_payment = _normalize_payment(payments[0] or {})
        first_payment_uuid = (first_payment.get('uuid_pago') or '').strip()

    uuid_factura = (inv.get('uuid_factura') or '').strip()
    folio = (inv.get('folio_factura') or '').strip()
    serie = (inv.get('serie_factura') or '').strip()

    base = first_payment_uuid or uuid_factura or (f'{serie}_{folio}' if serie and folio else folio) or 'complemento_pago'
    base = re.sub(r'[^A-Za-z0-9_.-]+', '_', base).strip('_')

    return base or 'complemento_pago'


def _save_payment_complement_files_in_chatter(move, inv, warnings, context_label=''):
    """
    Guarda XML/PDF del complemento de pago en el chatter de la factura.

    Se ligan a mail.message, no directamente al account.move, para evitar que Odoo
    interprete el XML como documento fiscal importable y modifique la factura.
    """
    if not move:
        return []

    Attachment = move.env['ir.attachment'].sudo()
    base_name = _filename_base(inv)

    file_specs = [
        {
            'payload_field': 'xml_base64',
            'extension': 'xml',
            'mimetype': 'application/xml',
            'label': 'XML',
        },
        {
            'payload_field': 'pdf_base64',
            'extension': 'pdf',
            'mimetype': 'application/pdf',
            'label': 'PDF',
        },
    ]

    prepared_files = []

    for spec in file_specs:
        field_name = spec['payload_field']
        raw_value = inv.get(field_name)

        if raw_value in (None, ''):
            continue

        datas = _clean_base64(raw_value, field_name)
        filename = f"{base_name}_complemento_pago.{spec['extension']}"

        prepared_files.append({
            'name': filename,
            'datas': datas,
            'mimetype': spec['mimetype'],
            'label': spec['label'],
        })

    if not prepared_files:
        return []

    try:
        with move.env.cr.savepoint():
            message = move.sudo().with_context(
                tracking_disable=True,
                mail_post_autofollow=False,
            ).message_post(
                body='',
                message_type='comment',
                subtype_xmlid='mail.mt_note',
            )

            attachment_ids = []

            for item in prepared_files:
                vals = {
                    'name': item['name'],
                    'type': 'binary',
                    'datas': item['datas'],
                    'res_model': 'mail.message',
                    'res_id': message.id,
                    'mimetype': item['mimetype'],
                }

                attachment = Attachment.create(vals)
                attachment_ids.append(attachment.id)
                warnings.append(
                    f"{context_label}: adjunto {item['label']} creado en chatter: {item['name']}"
                )

            message.sudo().write({'attachment_ids': [(6, 0, attachment_ids)]})

        return attachment_ids

    except Exception as e:
        raise UserError(
            f"{context_label}: no se pudo guardar XML/PDF del complemento como adjuntos del chatter. Error: {str(e)}"
        )


# ---------------------------------------------------------------------------
# Pagos ligados/conciliados contra la factura
# ---------------------------------------------------------------------------

def _payment_reference(payment, invoice_move):
    """
    Referencia externa del pago.

    Regla solicitada:
    - Si el complemento/pago trae UUID, usar SIEMPRE ese UUID como referencia.
    - Esto permite que el endpoint de cancelación encuentre el pago por uuid_pago.
    - El folio/serie queda sólo como respaldo cuando no venga UUID.
    """
    uuid_pago = (payment.get('uuid_pago') or '').strip()
    folio = (payment.get('folio_pago') or '').strip()
    serie = (payment.get('serie_pago') or '').strip()

    if uuid_pago:
        return uuid_pago

    if serie and folio:
        return f'{serie}/{folio}'

    if folio:
        return folio

    return _read_field(invoice_move, 'name') or '/'


def _get_default_inbound_journal(env, company=False, journal_id=False):
    Journal = env['account.journal'].sudo()

    explicit_id = _to_int(journal_id)
    if explicit_id:
        journal = Journal.browse(explicit_id)
        if journal.exists():
            return journal

    domain = [('type', 'in', ['bank', 'cash'])]

    if company and _field_exists(Journal, 'company_id'):
        domain.append(('company_id', '=', company.id))

    return Journal.search(domain, limit=1)


def _get_payment_method_line(journal):
    if not journal:
        return False

    if _field_exists(journal, 'inbound_payment_method_line_ids'):
        try:
            return journal.inbound_payment_method_line_ids[:1]
        except Exception:
            return False

    return False


def _get_payment_amount(payment, invoice_move):
    amount = _to_float(payment.get('monto_pagado'), default=0.0)

    if amount > 0:
        return amount

    # Respaldo conservador: si no viene monto, usa el residual.
    residual = _to_float(_read_field(invoice_move, 'amount_residual'), default=0.0)
    if residual > 0:
        return residual

    return 0.0


def _get_payment_move(payment):
    if not payment:
        return False

    for fname in ['move_id', 'account_move_id']:
        if _field_exists(payment, fname):
            try:
                move = payment[fname]
                if move and getattr(move, 'id', False):
                    return move
            except Exception:
                pass

    return False


def _resolve_existing_payment(env, invoice_move, payment):
    """
    Evita duplicar pagos cuando manden de nuevo el mismo UUID/folio.

    Nuevo criterio principal:
    - uuid_pago se busca también en account.payment.name, porque ahí se reemplaza PAY/X.
    """
    Payment = env['account.payment'].sudo()

    uuid_pago = (payment.get('uuid_pago') or '').strip()
    folio_pago = (payment.get('folio_pago') or '').strip()
    reference = _payment_reference(payment, invoice_move)

    if uuid_pago:
        # Buscar primero donde visualmente Odoo suele mostrar PAY/X.
        # También buscar en campos de referencia/respaldo por compatibilidad.
        for fname in ['name', 'ref', 'memo', 'payment_reference', 'communication',
                      'l10n_mx_edi_cfdi_uuid', 'custom_uuid_pago', 'x_uuid_pago']:
            if _field_exists(Payment, fname):
                found = Payment.search([(fname, '=', uuid_pago)], limit=1)
                if found:
                    return found, f'uuid_pago/account.payment.{fname}'

    if folio_pago:
        for fname in ['name', 'ref', 'memo', 'payment_reference', 'communication']:
            if _field_exists(Payment, fname):
                found = Payment.search([(fname, '=', folio_pago)], limit=1)
                if found:
                    return found, f'folio_pago/account.payment.{fname}'

    if reference:
        for fname in ['name', 'memo', 'payment_reference', 'communication', 'ref']:
            if _field_exists(Payment, fname):
                found = Payment.search([(fname, '=', reference)], limit=1)
                if found:
                    return found, f'reference/account.payment.{fname}'

    return False, False


def _reconcile_payment_with_invoice(payment, invoice_move, warnings, context_label=''):
    if not payment or not invoice_move:
        return False

    payment_move = _get_payment_move(payment)

    if not payment_move:
        warnings.append(f"{context_label}: el pago no tiene move_id; no se pudo conciliar contra la factura")
        return False

    try:
        if _read_field(invoice_move, 'state') != 'posted':
            raise UserError('la factura no está publicada; no se puede ligar/conciliar un pago contra ella')

        if _read_field(payment_move, 'state') != 'posted':
            warnings.append(f"{context_label}: el asiento del pago no está publicado; no se pudo conciliar")
            return False

        invoice_lines = invoice_move.line_ids.filtered(
            lambda line: line.account_id
            and getattr(line.account_id, 'account_type', '') == 'asset_receivable'
            and not line.reconciled
        )

        payment_lines = payment_move.line_ids.filtered(
            lambda line: line.account_id
            and getattr(line.account_id, 'account_type', '') == 'asset_receivable'
            and not line.reconciled
        )

        lines = invoice_lines + payment_lines

        if len(lines) < 2:
            warnings.append(
                f"{context_label}: no hay líneas CxC abiertas suficientes para conciliar. "
                "Puede que la factura ya esté pagada o el pago ya esté ligado."
            )
            return False

        with invoice_move.env.cr.savepoint():
            lines.sudo().reconcile()

        warnings.append(f"{context_label}: pago conciliado/ligado contra la factura")
        return True

    except UserError:
        raise

    except Exception as e:
        warnings.append(f"{context_label}: error conciliando pago contra factura: {str(e)}")
        return False


def _write_payment_external_values(payment_record, payment, warnings, context_label=''):
    vals = {}

    uuid_pago = (payment.get('uuid_pago') or '').strip()
    reference = _payment_reference(payment, False)

    # No todos estos campos existen en todas las versiones/customizaciones.
    # Si viene uuid_pago, se usa como referencia principal.
    # En particular, se intenta escribir en account.payment.name para reemplazar PAY/X.
    if uuid_pago:
        for fname in ['name', 'custom_uuid_pago', 'x_uuid_pago', 'l10n_mx_edi_cfdi_uuid']:
            if _field_exists(payment_record, fname):
                vals[fname] = uuid_pago

    if reference:
        for fname in ['memo', 'payment_reference', 'communication', 'ref']:
            if _field_exists(payment_record, fname):
                vals[fname] = reference

    if _has_value(payment, 'fecha_pago'):
        vals['date'] = _to_date(payment.get('fecha_pago'))

    written = _safe_write(payment_record, vals, warnings, context_label=context_label)

    # Respaldo: en varias versiones el PAY/X visible viene del account.move ligado al pago.
    # Por eso también intentamos escribir el UUID en el asiento del pago.
    payment_move = _get_payment_move(payment_record)
    if payment_move and reference:
        move_vals = {}
        if uuid_pago and _field_exists(payment_move, 'name'):
            move_vals['name'] = uuid_pago
        for fname in ['ref', 'payment_reference']:
            if _field_exists(payment_move, fname):
                move_vals[fname] = reference
        _safe_write(
            payment_move,
            move_vals,
            warnings,
            context_label=f"{context_label}: asiento contable del pago",
        )

    return written


def _create_payment_with_register_wizard(env, invoice_move, payment, warnings, context_label=''):
    if not _model_exists(env, 'account.payment.register'):
        return False

    if _read_field(invoice_move, 'state') != 'posted':
        raise UserError('la factura existe pero no está publicada; no se puede registrar pago contra una factura en borrador')

    journal = _get_default_inbound_journal(
        env,
        company=invoice_move.company_id if _field_exists(invoice_move, 'company_id') else False,
        journal_id=payment.get('journal_id'),
    )

    if not journal:
        raise UserError('no se encontró diario banco/caja para crear el pago')

    amount = _get_payment_amount(payment, invoice_move)
    if not amount or amount <= 0:
        raise UserError('monto_pagado/monto_cobrado es obligatorio y debe ser mayor a 0 para crear el pago')

    payment_date = _to_date(payment.get('fecha_pago')) or fields.Date.context_today(env['account.payment'])
    reference = _payment_reference(payment, invoice_move)

    Wizard = env['account.payment.register'].with_context(
        active_model='account.move',
        active_ids=invoice_move.ids,
    ).sudo()

    vals = {
        'amount': amount,
        'payment_date': payment_date,
        'journal_id': journal.id,
    }

    for fname in ['communication', 'memo', 'payment_reference']:
        if _field_exists(Wizard, fname):
            vals[fname] = reference

    explicit_method_line_id = _to_int(payment.get('payment_method_line_id'))
    if _field_exists(Wizard, 'payment_method_line_id'):
        if explicit_method_line_id:
            vals['payment_method_line_id'] = explicit_method_line_id
        else:
            method_line = _get_payment_method_line(journal)
            if method_line:
                vals['payment_method_line_id'] = method_line.id

    try:
        with env.cr.savepoint():
            wizard = Wizard.create(vals)
            created_payment = wizard._create_payments()

        if created_payment:
            payment_record = created_payment[:1]
            warnings.append(
                f"{context_label}: pago account.payment({payment_record.id}) creado con account.payment.register"
            )
            return payment_record

    except Exception as e:
        warnings.append(f"{context_label}: no se pudo crear pago con account.payment.register: {str(e)}")

    return False


def _create_payment_direct(env, invoice_move, payment, warnings, context_label=''):
    Payment = env['account.payment'].sudo()

    if _read_field(invoice_move, 'state') != 'posted':
        raise UserError('la factura existe pero no está publicada; no se puede registrar pago contra una factura en borrador')

    journal = _get_default_inbound_journal(
        env,
        company=invoice_move.company_id if _field_exists(invoice_move, 'company_id') else False,
        journal_id=payment.get('journal_id'),
    )

    if not journal:
        raise UserError('no se encontró diario banco/caja para crear el pago')

    amount = _get_payment_amount(payment, invoice_move)
    if not amount or amount <= 0:
        raise UserError('monto_pagado/monto_cobrado es obligatorio y debe ser mayor a 0 para crear el pago')

    reference = _payment_reference(payment, invoice_move)

    vals = {
        'payment_type': 'inbound',
        'partner_type': 'customer',
        'partner_id': invoice_move.partner_id.id,
        'amount': amount,
        'date': _to_date(payment.get('fecha_pago')) or fields.Date.context_today(Payment),
        'journal_id': journal.id,
    }

    # Crear el pago con el UUID en la referencia visible desde el inicio,
    # para evitar que Odoo deje PAY/X cuando sea posible.
    if reference and _field_exists(Payment, 'name'):
        vals['name'] = reference

    for fname in ['memo', 'payment_reference', 'communication', 'ref']:
        if _field_exists(Payment, fname):
            vals[fname] = reference

    if _field_exists(Payment, 'currency_id') and _field_exists(invoice_move, 'currency_id') and invoice_move.currency_id:
        vals['currency_id'] = invoice_move.currency_id.id

    if _field_exists(Payment, 'payment_method_line_id'):
        explicit_method_line_id = _to_int(payment.get('payment_method_line_id'))
        if explicit_method_line_id:
            vals['payment_method_line_id'] = explicit_method_line_id
        else:
            method_line = _get_payment_method_line(journal)
            if method_line:
                vals['payment_method_line_id'] = method_line.id

    if _field_exists(Payment, 'destination_account_id'):
        try:
            vals['destination_account_id'] = invoice_move.partner_id.property_account_receivable_id.id
        except Exception:
            pass

    with env.cr.savepoint():
        payment_record = Payment.create(vals)

        if hasattr(payment_record, 'action_post'):
            payment_record.action_post()

    warnings.append(f"{context_label}: pago account.payment({payment_record.id}) creado directamente")

    _reconcile_payment_with_invoice(
        payment_record,
        invoice_move,
        warnings,
        context_label=context_label,
    )

    return payment_record


def _create_or_update_payment_for_invoice(env, invoice_move, raw_payment, warnings, context_label=''):
    payment = _normalize_payment(raw_payment or {})

    existing_payment, found_by = _resolve_existing_payment(env, invoice_move, payment)
    if existing_payment:
        warnings.append(
            f"{context_label}: pago account.payment({existing_payment.id}) ya existía, encontrado por {found_by}"
        )
        _write_payment_external_values(existing_payment, payment, warnings, context_label=context_label)
        _reconcile_payment_with_invoice(existing_payment, invoice_move, warnings, context_label=context_label)
        return existing_payment, False

    payment_record = _create_payment_with_register_wizard(
        env,
        invoice_move,
        payment,
        warnings,
        context_label=context_label,
    )

    if not payment_record:
        payment_record = _create_payment_direct(
            env,
            invoice_move,
            payment,
            warnings,
            context_label=context_label,
        )

    _write_payment_external_values(payment_record, payment, warnings, context_label=context_label)

    # Refuerzo: si el wizard no ligó por alguna razón, intentar conciliación.
    _reconcile_payment_with_invoice(payment_record, invoice_move, warnings, context_label=context_label)

    return payment_record, True


# ---------------------------------------------------------------------------
# Controller — Pagos / complementos contra factura existente
# ---------------------------------------------------------------------------

class AccountsReceivablePaymentComplementController(http.Controller):

    @http.route(
        '/api/v1/custom/accounts-receivable-payment-complement',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def update_ar_status(self, **_kwargs):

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

        raw_invoices = _get_invoices_from_body(body)

        if not isinstance(raw_invoices, list) or not raw_invoices:
            response_data = _err_payload(
                "El campo 'invoices'/'facturas' es obligatorio y debe ser una lista no vacía, "
                "o debe enviar un objeto directo con datos de factura"
            )
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=400)

        try:
            try:
                user_id = int(user_id)
            except Exception:
                raise UserError(f"API Key válida, pero el user_id recibido no es válido: {user_id}")

            request.update_env(user=user_id)
            env = request.env

            if not env.user or not env.user.exists():
                raise UserError(f"No se pudo inicializar env.user para user_id={user_id}")

            response_messages = []
            invoice_results = []
            has_invoice_errors = False

            for idx, raw_inv in enumerate(raw_invoices):
                invoice_label = _invoice_label(raw_inv or {}, idx)
                warnings = []

                try:
                    with env.cr.savepoint():
                        inv = _normalize_invoice(raw_inv or {})
                        invoice_label = _invoice_label(inv, idx)

                        has_locator = any([
                            _has_value(inv, 'uuid_factura'),
                            _has_value(inv, 'invoice_id'),
                            _has_value(inv, 'folio_factura'),
                        ])

                        if not has_locator:
                            raise UserError(
                                "Debe enviar al menos uno de estos campos para localizar la factura existente: "
                                "'uuid_factura'/'UUID', 'invoice_id'/'id_move'/'account_move_id', "
                                f"o 'folio_factura'/'FolioFactura' (factura índice {idx})."
                            )

                        # Para complemento de pago, ambos documentos son obligatorios.
                       #  if not _has_value(inv, 'xml_base64') or not _has_value(inv, 'pdf_base64'):
                         #    missing = []
                          #   if not _has_value(inv, 'xml_base64'):
                          #       missing.append('xml_base64')
                          #   if not _has_value(inv, 'pdf_base64'):
                          #       missing.append('pdf_base64')
                           #  raise UserError(
                            #     f"Faltan archivos obligatorios para factura índice {idx}: {', '.join(missing)}. "
                           #      "Debe enviar XML y PDF del complemento de pago en campos separados: xml_base64 y pdf_base64."
                           #  )

                        # ── Buscar factura existente ───────────────────────────────
                        move, found_by = _resolve_existing_invoice(env, inv)

                        if not move:
                            raise UserError(
                                "No se encontró la factura existente. Este endpoint no crea facturas; "
                                "sólo agrega pagos y/o guarda XML/PDF de complementos sobre una factura ya existente."
                            )

                        # ── Guardar XML/PDF en chatter ──────────────────────────────
                        attachment_ids = _save_payment_complement_files_in_chatter(
                            move,
                            inv,
                            warnings,
                            context_label=f"Factura índice {idx} / account.move {move.id}",
                        )

                        # ── Crear pagos sólo si vienen en la petición ───────────────
                        raw_payments = inv.get('payments') or []

                        if raw_payments and not isinstance(raw_payments, list):
                            raise UserError(
                                f"El campo payments/pagos/cobros debe ser una lista para factura índice {idx}."
                            )

                        payments_created = 0
                        payments_processed = 0
                        payment_idodoo_ids = []

                        for pidx, raw_payment in enumerate(raw_payments):
                            payment_record, created = _create_or_update_payment_for_invoice(
                                env,
                                move,
                                raw_payment or {},
                                warnings,
                                context_label=f"Factura índice {idx} / Pago índice {pidx} / account.move {move.id}",
                            )
                            if payment_record:
                                payments_processed += 1
                                payment_idodoo_ids.append(payment_record.id)
                            if created:
                                payments_created += 1

                        _logger.info(
                            'Custom API pagos factura: factura procesada id=%s found_by=%s attachments=%s pagos_procesados=%s pagos_creados=%s',
                            move.id,
                            found_by,
                            attachment_ids,
                            payments_processed,
                            payments_created,
                        )

                    response_messages.append(_invoice_success_message(invoice_label))
                    # idodoo = ID interno de la factura (account.move) en Odoo; payments_idodoo =
                    # IDs de los account.payment creados/actualizados para el recibo de cobro.
                    invoice_results.append({
                        'invoice_label': invoice_label,
                        'idodoo': move.id,
                        'id': move.id,
                        'payments_idodoo': payment_idodoo_ids,
                        'payments_created': payments_created,
                        'payments_processed': payments_processed,
                        'warnings': warnings,
                    })

                except UserError as e:
                    has_invoice_errors = True
                    error_message = _invoice_error_message(invoice_label, str(e))
                    response_messages.append(error_message)
                    invoice_results.append({
                        'invoice_label': invoice_label,
                        'error': str(e),
                        'warnings': warnings,
                    })
                    _logger.warning('Custom API pagos factura: %s', error_message)

                except Exception as e:
                    has_invoice_errors = True
                    _logger.exception(
                        'Custom API pagos factura: error procesando factura índice %s - %s',
                        idx,
                        str(e),
                    )
                    response_messages.append(
                        _invoice_error_message(invoice_label, f'Error interno: {str(e)}')
                    )
                    invoice_results.append({
                        'invoice_label': invoice_label,
                        'error': f'Error interno: {str(e)}',
                        'warnings': warnings,
                    })

            response_data = _simple_payload(
                success=not has_invoice_errors,
                messages=response_messages,
            )
            response_data['results'] = invoice_results
            if len(invoice_results) == 1 and 'idodoo' in invoice_results[0]:
                response_data['idodoo'] = invoice_results[0]['idodoo']

            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=422 if has_invoice_errors else 200)

        except UserError as e:
            response_data = _err_payload(str(e))
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=422)

        except Exception as e:
            _logger.exception('Custom API pagos factura: error en update_ar_status - %s', str(e))
            response_data = _err_payload(f'Error interno: {str(e)}')
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=500)
