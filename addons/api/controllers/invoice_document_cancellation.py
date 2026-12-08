
import json
import logging

from odoo import http
from odoo.http import request
from odoo.exceptions import UserError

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


def _ok_payload(message):
    return {'success': True, 'message': message}


def _err_payload(message):
    return {'success': False, 'message': message}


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


def _field_exists(record_or_model, field_name):
    try:
        return field_name in record_or_model._fields
    except Exception:
        return False


def _has_value(payload, key):
    value = (payload or {}).get(key)
    return value is not None and str(value).strip() != ''


def _first_value(payload, *keys):
    for key in keys:
        if _has_value(payload, key):
            return str(payload.get(key)).strip()
    return ''


def _clean_uuid(value):
    """
    Normaliza UUIDs que a veces llegan con espacios copiados desde pantalla.
    Ejemplo:
        20BEB506-DD26-422E-B4C7 88D3A1634FDF
    queda:
        20BEB506-DD26-422E-B4C7-88D3A1634FDF
    """
    value = str(value or '').strip().upper()
    if not value:
        return ''
    return value.replace(' ', '-')


# ---------------------------------------------------------------------------
# Validación de formato único del request
# ---------------------------------------------------------------------------

_ALLOWED_REQUEST_FIELDS = {
    'uuid_factura',
    'uuid_nota_credito',
}

_REQUIRED_REQUEST_FIELDS = {
    'uuid_factura',
    'uuid_nota_credito',
}


def _validate_request_format(payload):
    if not isinstance(payload, dict):
        raise UserError('El cuerpo de la solicitud debe ser un objeto JSON')

    received_fields = set(payload.keys())
    extra_fields = sorted(received_fields - _ALLOWED_REQUEST_FIELDS)
    missing_fields = sorted(_REQUIRED_REQUEST_FIELDS - received_fields)

    if extra_fields:
        raise UserError(
            'Formato inválido. Sólo se aceptan estos campos: '
            'uuid_factura, uuid_nota_credito. '
            f"Campos no permitidos: {', '.join(extra_fields)}"
        )

    if missing_fields:
        raise UserError(
            'Formato inválido. Debe enviar el JSON con estos campos: '
            'uuid_factura, uuid_nota_credito. '
            f"Campos faltantes: {', '.join(missing_fields)}"
        )

    if not _clean_uuid(payload.get('uuid_factura')) and not _clean_uuid(payload.get('uuid_nota_credito')):
        raise UserError(
            "Debe enviar 'uuid_factura' o 'uuid_nota_credito' para localizar la nota de crédito a cancelar"
        )


# ---------------------------------------------------------------------------
# Localización de factura origen y nota de crédito
# ---------------------------------------------------------------------------

def _uuid_fields(model):
    candidates = [
        'l10n_mx_edi_cfdi_uuid',
        'custom_uuid',
        'x_uuid',
        'custom_cfdi_uuid',
        'x_cfdi_uuid',
    ]
    return [field_name for field_name in candidates if _field_exists(model, field_name)]


def _cfdi_origin_fields(model):
    candidates = [
        'l10n_mx_edi_origin',
        'l10n_mx_edi_cfdi_origin',
        'cfdi_origin',
        'custom_cfdi_origin',
        'x_cfdi_origin',
    ]
    return [field_name for field_name in candidates if _field_exists(model, field_name)]


def _get_uuid_value(record):
    for field_name in _uuid_fields(record):
        value = getattr(record, field_name, False)
        if value:
            return _clean_uuid(value)
    # El alta (/invoice) guarda el UUID únicamente en account.move.name.
    return _clean_uuid(record.name) if record.name else ''


def _search_move_by_uuid(Move, move_type, uuid_value):
    # El alta (/invoice) guarda el UUID en `name` sin poblar campos CFDI
    # dedicados, así que `name` se busca siempre, además de los campos CFDI
    # que existan en la instancia.
    for field_name in _uuid_fields(Move) + ['name']:
        move = Move.search([
            ('move_type', '=', move_type),
            (field_name, '=ilike', uuid_value),
        ], limit=1)
        if move:
            return move
    return False


def _resolve_origin_invoice(env, payload):
    uuid_factura = _clean_uuid(_first_value(payload, 'uuid_factura'))
    if not uuid_factura:
        return False

    invoice = _search_move_by_uuid(env['account.move'].sudo(), 'out_invoice', uuid_factura)
    if invoice:
        return invoice

    raise UserError(f"No se encontró factura de cliente con uuid_factura='{uuid_factura}'")


def _resolve_credit_note_by_uuid(env, uuid_nota_credito):
    return _search_move_by_uuid(
        env['account.move'].sudo(),
        'out_refund',
        _clean_uuid(uuid_nota_credito),
    )


def _resolve_credit_note_by_origin_invoice(env, invoice, uuid_factura):
    Move = env['account.move'].sudo()
    uuid_factura = _clean_uuid(uuid_factura)

    # 1) Relación nativa de Odoo: la NC es reversa de la factura.
    if invoice:
        if _field_exists(Move, 'reversed_entry_id'):
            credit_note = Move.search([
                ('move_type', '=', 'out_refund'),
                ('reversed_entry_id', '=', invoice.id),
                ('state', '!=', 'cancel'),
            ], order='id desc', limit=1)
            if credit_note:
                return credit_note

        if _field_exists(invoice, 'reversal_move_id') and invoice.reversal_move_id:
            notes = invoice.reversal_move_id.filtered(lambda m: m.move_type == 'out_refund' and m.state != 'cancel')
            if notes:
                return notes.sorted('id', reverse=True)[0]

    # 2) Relación fiscal en CFDI Origen: 01|uuid_factura
    if uuid_factura:
        for field_name in _cfdi_origin_fields(Move):
            credit_note = Move.search([
                ('move_type', '=', 'out_refund'),
                (field_name, '=ilike', '01|' + uuid_factura),
                ('state', '!=', 'cancel'),
            ], order='id desc', limit=1)
            if credit_note:
                return credit_note

    return False


def _resolve_credit_note(env, payload, invoice):
    uuid_nota_credito = _clean_uuid(_first_value(payload, 'uuid_nota_credito'))
    uuid_factura = _clean_uuid(_first_value(payload, 'uuid_factura'))

    if uuid_nota_credito:
        credit_note = _resolve_credit_note_by_uuid(env, uuid_nota_credito)
        if credit_note:
            return credit_note

        raise UserError(f"No se encontró nota de crédito de cliente con uuid_nota_credito='{uuid_nota_credito}'")

    credit_note = _resolve_credit_note_by_origin_invoice(env, invoice, uuid_factura)
    if credit_note:
        return credit_note

    raise UserError(
        "No se encontró nota de crédito de cliente relacionada con el uuid_factura enviado. "
        "Si la nota de crédito está timbrada, envía uuid_nota_credito."
    )


def _validate_credit_note_matches_invoice(invoice, credit_note, payload):
    """
    Si se envía factura origen, valida que la nota de crédito corresponda a esa factura.
    La validación usa `reversed_entry_id`, `reversal_move_id` o CFDI Origen.
    """
    if not invoice:
        return

    if _field_exists(credit_note, 'reversed_entry_id') and credit_note.reversed_entry_id:
        if credit_note.reversed_entry_id.id != invoice.id:
            raise UserError(
                f"La nota de crédito '{credit_note.name}' no pertenece a la factura origen '{invoice.name}'"
            )
        return

    if _field_exists(invoice, 'reversal_move_id') and invoice.reversal_move_id:
        if credit_note.id in invoice.reversal_move_id.ids:
            return

    uuid_factura_sent = _clean_uuid(_first_value(payload, 'uuid_factura'))
    if uuid_factura_sent:
        for field_name in _cfdi_origin_fields(credit_note):
            cfdi_origin = str(getattr(credit_note, field_name, '') or '').strip().upper()
            if cfdi_origin == '01|' + uuid_factura_sent:
                return

        uuid_factura_odoo = _get_uuid_value(invoice)
        if uuid_factura_odoo and uuid_factura_odoo.lower() != uuid_factura_sent.lower():
            raise UserError(
                "El uuid_factura enviado no coincide con el UUID fiscal guardado en la factura origen"
            )


# ---------------------------------------------------------------------------
# Cancelación local/forzada de la nota de crédito en Odoo
# ---------------------------------------------------------------------------

def _remove_reconciliation(invoice, credit_note):
    """
    La nota de crédito que revirtió una factura normalmente queda conciliada
    contra la factura origen. Antes de cancelar localmente la NC se elimina esa
    conciliación para que la factura origen vuelva a quedar abierta en Odoo.
    """
    moves = credit_note
    if invoice:
        moves = invoice | credit_note

    lines = moves.mapped('line_ids').filtered(
        lambda line: line.account_id
        and getattr(line.account_id, 'account_type', '') == 'asset_receivable'
        and line.reconciled
    )

    if not lines:
        return

    try:
        lines.sudo().remove_move_reconcile()
    except Exception:
        partials = lines.mapped('matched_debit_ids') | lines.mapped('matched_credit_ids')
        if partials:
            partials.sudo().unlink()


def _selection_has_value(record_or_model, field_name, value):
    try:
        field = record_or_model._fields.get(field_name)
        if not field or getattr(field, 'type', '') != 'selection':
            return True

        selection = field.selection
        if callable(selection):
            try:
                selection = selection(record_or_model.env)
            except Exception:
                # Si no se puede evaluar la selección, se intenta escribir y Odoo validará.
                return True

        keys = [item[0] for item in (selection or [])]
        return value in keys
    except Exception:
        return True


def _try_write_field(record, field_name, value):
    if not record or not _field_exists(record, field_name):
        return False

    if not _selection_has_value(record, field_name, value):
        return False

    try:
        record.sudo().write({field_name: value})
        return True
    except Exception as e:
        _logger.warning(
            "No se pudo escribir %s=%s en %s(%s): %s",
            field_name,
            value,
            record._name,
            record.id,
            str(e),
        )
        return False


def _mark_cfdi_as_cancelled_externally(move):
    """
    Marca datos EDI/CFDI como cancelados localmente cuando existen los campos.
    Esto NO cancela ante SAT; sólo deja rastro en Odoo de que la cancelación fiscal
    la realizó un servicio externo.
    """
    # Campos usuales/custom en account.move. Se intentan sólo si existen.
    move_cancel_fields = [
        'l10n_mx_edi_sat_status',
        'l10n_mx_edi_cfdi_sat_status',
        'l10n_mx_edi_cfdi_status',
        'l10n_mx_edi_cfdi_state',
        'custom_cancellation_status',
        'x_cancellation_status',
        'custom_cfdi_status',
        'x_cfdi_status',
    ]
    for field_name in move_cancel_fields:
        _try_write_field(move, field_name, 'cancelled')

    # Fecha/mensaje custom si existen.
    _try_write_field(move, 'custom_cancellation_source', 'external')
    _try_write_field(move, 'x_cancellation_source', 'external')
    _try_write_field(move, 'custom_cancellation_message', 'Cancelación SAT realizada por servidor externo')
    _try_write_field(move, 'x_cancellation_message', 'Cancelación SAT realizada por servidor externo')

    # Documentos EDI relacionados.
    if _field_exists(move, 'edi_document_ids') and move.edi_document_ids:
        for edi_doc in move.edi_document_ids.sudo():
            _try_write_field(edi_doc, 'state', 'cancelled')
            _try_write_field(edi_doc, 'error', False)
            _try_write_field(edi_doc, 'blocking_level', False)
            _try_write_field(edi_doc, 'cancel_error', False)


def _try_standard_cancel(move):
    """
    Intenta el flujo normal cuando Odoo lo permite. Si la NC está timbrada,
    normalmente fallará con 'You need to request a cancellation instead'.
    """
    try:
        if move.state == 'posted':
            if hasattr(move, 'button_draft'):
                move.sudo().button_draft()
            elif hasattr(move, 'action_reset_to_draft'):
                move.sudo().action_reset_to_draft()

        move.invalidate_recordset()

        if move.state == 'draft':
            if hasattr(move, 'button_cancel'):
                move.sudo().button_cancel()
            elif hasattr(move, 'action_cancel'):
                move.sudo().action_cancel()

        move.invalidate_recordset()
        return move.state == 'cancel'

    except Exception as e:
        _logger.warning(
            "Cancelación estándar no disponible para %s(%s), se usará cancelación local forzada. Error: %s",
            move._name,
            move.id,
            str(e),
        )
        return False


def _force_local_odoo_cancel(move):
    """
    Cancela localmente el account.move aunque esté timbrado.

    IMPORTANTE:
    - No solicita cancelación SAT/PAC.
    - Se usa porque la cancelación fiscal la realiza un servidor externo.
    - Primero intenta write con context de bypass; si Odoo lo bloquea, usa SQL directo.
    """
    if move.state == 'cancel':
        return

    _mark_cfdi_as_cancelled_externally(move)

    bypass_context = {
        'check_move_validity': False,
        'skip_account_move_synchronization': True,
        'skip_invoice_sync': True,
        'skip_invoice_line_sync': True,
        'skip_edi_document_update': True,
        'tracking_disable': True,
        'mail_notrack': True,
    }

    # 1) Intento ORM. Puede fallar si Odoo bloquea documentos firmados.
    try:
        move.sudo().with_context(**bypass_context).write({'state': 'cancel'})
        move.invalidate_recordset()
        if move.state == 'cancel':
            return
    except Exception as e:
        _logger.warning("No se pudo cancelar por ORM, se usará SQL directo. Error: %s", str(e))

    # 2) Fallback SQL local: cambia sólo el estado contable en Odoo.
    try:
        move.env.cr.execute(
            "UPDATE account_move SET state = %s WHERE id = %s",
            ('cancel', move.id),
        )
        move.invalidate_recordset()
        try:
            move.env.invalidate_all()
        except Exception:
            pass
    except Exception as e:
        raise UserError(
            'No se pudo forzar la cancelación local de la nota de crédito en Odoo. '
            f'Error: {str(e)}'
        )

    move.invalidate_recordset()
    if move.state != 'cancel':
        raise UserError(
            f"Se intentó cancelar localmente la nota de crédito, pero quedó en estado '{move.state}'"
        )


def _cancel_credit_note_locally(invoice, credit_note):
    if credit_note.state == 'cancel':
        return

    _remove_reconciliation(invoice, credit_note)
    credit_note.invalidate_recordset()

    # Si Odoo permite cancelar normal, úsalo. Si no, fuerza sólo la cancelación local.
    if not _try_standard_cancel(credit_note):
        _force_local_odoo_cancel(credit_note)

    credit_note.invalidate_recordset()
    if credit_note.state != 'cancel':
        raise UserError(
            f"Odoo ejecutó el proceso, pero la nota de crédito quedó en estado '{credit_note.state}'"
        )


# ---------------------------------------------------------------------------
# Controller
# ---------------------------------------------------------------------------

class InvoiceDocumentSaleCreditNoteCancellationController(http.Controller):

    @http.route(
        '/api/v1/custom/invoice-document-sale-cancellation',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def cancel_invoice_document_sale_credit_note(self, **_kwargs):
        user_id = _authenticate()

        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(payload={}, response_data=response_data)
            return _json(response_data, status=401)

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
            user_id = int(user_id)
            request.update_env(user=user_id)
            env = request.env

            _validate_request_format(body)

            invoice = _resolve_origin_invoice(env, body)
            credit_note = _resolve_credit_note(env, body, invoice)
            _validate_credit_note_matches_invoice(invoice, credit_note, body)

            # Savepoint: _cancel_credit_note_locally hace varios pasos
            # mutables (retirar conciliación, cancelar estándar o forzar
            # cancelación). Si alguno falla a medio camino, el controlador
            # igual responde 422/500 y Odoo comitearía el trabajo parcial
            # (ej. conciliación retirada pero nota sin cancelar) sin esto.
            with env.cr.savepoint():
                _cancel_credit_note_locally(invoice, credit_note)

            response_data = _ok_payload(
                'Nota de crédito cancelada localmente en Odoo correctamente.'
            )
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data)

        except UserError as e:
            response_data = _err_payload(str(e))
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=422)

        except Exception as e:
            _logger.error('POST /invoice-document-sale-credit-note-cancellation error: %s', str(e), exc_info=True)
            response_data = _err_payload(f'Error interno: {str(e)}')
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=500)
