
import base64
import json
import logging

from odoo import http, fields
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


def _err_payload(msg):
    return {'success': False, 'message': msg}


def _get_request_headers():
    try:
        return dict(request.httprequest.headers)
    except Exception:
        return {}


def _safe_payload(payload):
    return {k: v for k, v in (payload or {}).items() if k not in ('pdf_contenido', 'xml_contenido')}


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


def _truthy(value, default=False):
    if value is None or str(value).strip() == '':
        return default
    return str(value).strip().lower() in ('1', 'true', 'yes', 'y', 'si', 'sí')


# ---------------------------------------------------------------------------
# Validación de formato único del request
# ---------------------------------------------------------------------------

_ALLOWED_REQUEST_FIELDS = {
    'uuid_factura',
    'uuid_nota_credito',
    'xml_contenido',
    'xml_nombre',
    'pdf_contenido',
    'pdf_nombre',
    'id_odoo_factura',
}

_REQUIRED_REQUEST_FIELDS = {
    'uuid_factura',
    'uuid_nota_credito',
    'xml_contenido',
    'xml_nombre',
    'id_odoo_factura',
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
            'uuid_factura, uuid_nota_credito, xml_contenido, xml_nombre, '
            'pdf_contenido, pdf_nombre, id_odoo_factura. '
            f"Campos no permitidos: {', '.join(extra_fields)}"
        )

    if missing_fields:
        raise UserError(
            'Formato inválido. Debe enviar el JSON con estos campos: '
            'uuid_factura, uuid_nota_credito, xml_contenido, xml_nombre, '
            'pdf_contenido, pdf_nombre, id_odoo_factura. '
            f"Campos faltantes: {', '.join(missing_fields)}"
        )

    if not _has_value(payload, 'id_odoo_factura'):
        raise UserError(
            "El campo 'id_odoo_factura' es obligatorio para localizar la factura origen. "
            "Los campos UUID/XML/PDF pueden venir vacíos, pero id_odoo_factura no."
        )

    if _has_value(payload, 'xml_contenido') and not _has_value(payload, 'xml_nombre'):
        raise UserError("Si envía 'xml_contenido', también debe enviar 'xml_nombre'")

    if _has_value(payload, 'xml_nombre') and not _has_value(payload, 'xml_contenido'):
        raise UserError("Si envía 'xml_nombre', también debe enviar 'xml_contenido'")

    if _has_value(payload, 'pdf_contenido') and not _has_value(payload, 'pdf_nombre'):
        raise UserError("Si envía 'pdf_contenido', también debe enviar 'pdf_nombre'")

    if _has_value(payload, 'pdf_nombre') and not _has_value(payload, 'pdf_contenido'):
        raise UserError("Si envía 'pdf_nombre', también debe enviar 'pdf_contenido'")



# ---------------------------------------------------------------------------
# Buscar factura origen
# ---------------------------------------------------------------------------

def _resolve_origin_invoice(env, payload):
    """
    Localiza la factura de cliente origen únicamente por id_odoo_factura.

    El JSON siempre conserva el campo uuid_factura, pero puede venir vacío cuando
    la factura no está timbrada. La búsqueda real se hace por el ID interno de
    Odoo para que funcione con facturas timbradas y no timbradas.
    """
    Move = env['account.move'].sudo()
    id_odoo_factura = payload.get('id_odoo_factura')

    try:
        invoice = Move.browse(int(id_odoo_factura))
    except Exception:
        raise UserError("El campo 'id_odoo_factura' debe ser numérico")

    if not invoice.exists():
        raise UserError(f"No se encontró factura con id_odoo_factura='{id_odoo_factura}'")

    if invoice.move_type != 'out_invoice':
        raise UserError(
            f"El registro id_odoo_factura='{id_odoo_factura}' existe, "
            f"pero no es una factura de cliente. move_type='{invoice.move_type}'"
        )

    return invoice, 'id_odoo_factura'


# ---------------------------------------------------------------------------
# Crear nota de crédito usando el flujo nativo de Odoo
# ---------------------------------------------------------------------------

def _get_new_credit_note_from_action(env, action, invoice, before_ids):
    Move = env['account.move'].sudo()

    if isinstance(action, dict):
        res_id = action.get('res_id')
        if res_id:
            move = Move.browse(res_id)
            if move.exists() and move.move_type == 'out_refund':
                return move

        res_ids = action.get('res_ids')
        if res_ids:
            moves = Move.browse(res_ids).exists().filtered(lambda m: m.move_type == 'out_refund')
            if moves:
                return moves[0]

    domain = [('move_type', '=', 'out_refund'), ('id', 'not in', list(before_ids) or [0])]

    if _field_exists(Move, 'reversed_entry_id'):
        domain.append(('reversed_entry_id', '=', invoice.id))

    move = Move.search(domain, order='id desc', limit=1)
    return move


def _create_credit_note_from_invoice(env, invoice, payload, warnings):
    """
    Usa account.move.reversal para generar una nota de crédito real ligada a la factura.
    Esto replica el botón nativo 'Nota de crédito' y evita copiar líneas manualmente.
    """
    if invoice.state != 'posted':
        raise UserError(
            f"La factura origen '{invoice.name}' no está registrada/publicada. "
            "Primero registre la factura o modifique el proceso para manejar facturas en borrador."
        )

    Move = env['account.move'].sudo()
    before_domain = [('move_type', '=', 'out_refund')]
    if _field_exists(Move, 'reversed_entry_id'):
        before_domain.append(('reversed_entry_id', '=', invoice.id))
    before_ids = set(Move.search(before_domain).ids)

    Reversal = env['account.move.reversal'].sudo().with_context(
        active_model='account.move',
        active_ids=invoice.ids,
        active_id=invoice.id,
    )

    vals = {}
    reversal_fields = Reversal._fields

    if 'move_ids' in reversal_fields:
        vals['move_ids'] = [(6, 0, invoice.ids)]

    if 'date' in reversal_fields:
        fecha = _first_value(payload, 'fecha_nota_credito', 'fecha_documento')
        vals['date'] = fecha[:10] if fecha else fields.Date.context_today(invoice)

    if 'journal_id' in reversal_fields and invoice.journal_id:
        vals['journal_id'] = invoice.journal_id.id

    if 'reason' in reversal_fields:
        vals['reason'] = _first_value(payload, 'motivo', 'descripcion') or f"Nota de crédito de {invoice.name}"

    # Siempre se revierte la factura origen.
    # cancel = reversa total: crea la nota de crédito y deja la factura origen revertida
    # cuando Odoo puede publicar/reconciliar la reversa.
    if 'refund_method' in reversal_fields:
        vals['refund_method'] = 'cancel'

    wizard = Reversal.create(vals)
    action = wizard.reverse_moves()

    credit_note = False
    if _field_exists(wizard, 'new_move_ids') and wizard.new_move_ids:
        credit_note = wizard.new_move_ids.filtered(lambda m: m.move_type == 'out_refund')[:1]

    if not credit_note:
        credit_note = _get_new_credit_note_from_action(env, action, invoice, before_ids)

    if not credit_note:
        raise UserError('Odoo no devolvió la nota de crédito generada por el asistente de reversa')

    return credit_note.sudo()


# ---------------------------------------------------------------------------
# Actualizar campos opcionales y adjuntos
# ---------------------------------------------------------------------------

def _write_credit_note_optional_fields(credit_note, invoice, payload, warnings):
    vals = {}

    uuid_nc = _first_value(payload, 'uuid_nota_credito', 'uuid')
    if uuid_nc:
        uuid_fields = [
            'l10n_mx_edi_cfdi_uuid',
            'custom_uuid',
            'x_uuid',
            'custom_cfdi_uuid',
            'x_cfdi_uuid',
        ]
        written_uuid = False
        for field_name in uuid_fields:
            if _field_exists(credit_note, field_name):
                vals[field_name] = uuid_nc
                written_uuid = True
                break
        if not written_uuid:
            warnings.append(
                "Se recibió uuid_nota_credito/uuid, pero no existe un campo UUID disponible "
                "en account.move para guardarlo."
            )

    # Sólo como referencia externa. No cambia el folio interno de Odoo.
    folio_nc = _first_value(payload, 'folio_nota_credito', 'folio_documento')
    if folio_nc and _field_exists(credit_note, 'ref'):
        vals['ref'] = folio_nc
    elif _field_exists(credit_note, 'ref') and not credit_note.ref:
        vals['ref'] = f"NC de {invoice.name}"

    # CFDI Origen de la nota de crédito.
    # Para notas de crédito de documentos relacionados, Odoo espera:
    #   01|UUID_DE_LA_FACTURA_ORIGEN
    # El UUID se toma de uuid_factura; si viene vacío, se intenta leer de la factura origen.
    origin_uuid = _get_invoice_origin_uuid(invoice, payload)
    cfdi_origin = _format_cfdi_origin(origin_uuid)

    if cfdi_origin:
        cfdi_origin_written = False
        for field_name in [
            'l10n_mx_edi_origin',
            'l10n_mx_edi_cfdi_origin',
            'custom_cfdi_origin',
            'x_cfdi_origin',
            'custom_cfdi_origen',
            'x_cfdi_origen',
            'custom_origen_cfdi',
            'x_origen_cfdi',
        ]:
            if _field_exists(credit_note, field_name):
                vals[field_name] = cfdi_origin
                cfdi_origin_written = True
                break

        if not cfdi_origin_written:
            raise UserError(
                "Se obtuvo el UUID de la factura origen, pero no existe un campo CFDI Origen disponible "
                "en account.move para guardar el formato 01|UUID."
            )
    else:
        warnings.append(
            "No se recibió uuid_factura y la factura origen no tiene UUID fiscal; "
            "no se llenó el campo CFDI Origen de la nota de crédito."
        )


    if vals:
        credit_note.write(vals)


def _save_attachment(record, content_b64, filename, mimetype, folio=False, proyecto=False):
    raw = base64.b64decode(content_b64)
    Attachment = request.env['ir.attachment'].sudo()

    vals = {
        'name': filename,
        'res_model': record._name,
        'res_id': record.id,
        'datas': base64.b64encode(raw).decode('utf-8'),
        'mimetype': mimetype,
    }

    # Estos campos son opcionales: sólo se escriben si existen.
    if _field_exists(Attachment, 'custom_document_reference'):
        vals['custom_document_reference'] = folio
    if _field_exists(Attachment, 'custom_project_code'):
        vals['custom_project_code'] = proyecto

    return Attachment.create(vals)


def _attach_optional_files(credit_note, payload, warnings):
    attachment_ids = []
    folio = credit_note.ref or credit_note.name
    proyecto = False

    if _has_value(payload, 'pdf_contenido'):
        if not _has_value(payload, 'pdf_nombre'):
            warnings.append("Se recibió pdf_contenido, pero falta pdf_nombre. No se adjuntó PDF.")
        else:
            try:
                att = _save_attachment(
                    credit_note,
                    payload['pdf_contenido'],
                    payload['pdf_nombre'],
                    'application/pdf',
                    folio,
                    proyecto,
                )
                attachment_ids.append(att.id)
            except Exception as e:
                warnings.append(f"No se pudo guardar PDF: {str(e)}")

    if _has_value(payload, 'xml_contenido'):
        if not _has_value(payload, 'xml_nombre'):
            warnings.append("Se recibió xml_contenido, pero falta xml_nombre. No se adjuntó XML.")
        else:
            try:
                att = _save_attachment(
                    credit_note,
                    payload['xml_contenido'],
                    payload['xml_nombre'],
                    'application/xml',
                    folio,
                    proyecto,
                )
                attachment_ids.append(att.id)
            except Exception as e:
                warnings.append(f"No se pudo guardar XML: {str(e)}")

    return attachment_ids


def _get_uuid_value(record):
    for field_name in ['l10n_mx_edi_cfdi_uuid', 'custom_uuid', 'x_uuid', 'custom_cfdi_uuid', 'x_cfdi_uuid']:
        if _field_exists(record, field_name):
            value = getattr(record, field_name, False)
            if value:
                return value
    return None


def _get_invoice_origin_uuid(invoice, payload):
    """
    Obtiene el UUID de la factura origen para llenar CFDI Origen en la nota de crédito.
    Prioridad:
      1) uuid_factura recibido en el JSON
      2) UUID fiscal/custom guardado en la factura origen
    """
    uuid_factura = _first_value(payload, 'uuid_factura')
    if uuid_factura:
        return uuid_factura

    return _get_uuid_value(invoice) or ''


def _format_cfdi_origin(origin_uuid):
    """Formato requerido por Odoo/SAT para CFDI Origen: TipoRelacion|UUID."""
    if not origin_uuid:
        return ''
    origin_uuid = str(origin_uuid).strip()
    if not origin_uuid:
        return ''
    if '|' in origin_uuid:
        return origin_uuid
    return f'01|{origin_uuid}'



# ---------------------------------------------------------------------------
# Publicar y reconciliar para que la factura origen quede revertida
# ---------------------------------------------------------------------------

def _get_receivable_lines(move):
    if not move or not _field_exists(move, 'line_ids'):
        return move.env['account.move.line'].sudo().browse()

    return move.line_ids.filtered(
        lambda line: line.account_id
        and getattr(line.account_id, 'account_type', '') == 'asset_receivable'
        and not line.reconciled
    )


def _ensure_origin_reversed(invoice, credit_note, warnings):
    """
    Para que la factura origen salga como Revertida, la NC debe estar registrada
    y las líneas por cobrar deben quedar reconciliadas contra la factura origen.
    El wizard con refund_method='cancel' normalmente lo hace; este helper refuerza
    el proceso si Odoo dejó la NC en borrador o sin reconciliar.
    """
    if not invoice or not credit_note:
        return False

    # 1) Publicar la NC si quedó en borrador.
    if credit_note.state == 'draft':
        try:
            credit_note.action_post()
            warnings.append('La nota de crédito fue registrada automáticamente para revertir la factura origen.')
        except Exception as e:
            raise UserError(
                'La nota de crédito se creó, pero no se pudo registrar/publicar. '
                'Sin registrar la nota de crédito, la factura origen no puede quedar revertida. '
                f'Error: {str(e)}'
            )

    credit_note.invalidate_recordset()
    invoice.invalidate_recordset()

    # 2) Si Odoo ya la marcó como reversed, no hacer más.
    if _field_exists(invoice, 'payment_state') and invoice.payment_state == 'reversed':
        return True

    # 3) Reconciliar líneas de CxC abiertas de la factura y la NC.
    invoice_lines = _get_receivable_lines(invoice)
    credit_lines = _get_receivable_lines(credit_note)
    lines = (invoice_lines | credit_lines).filtered(lambda line: not line.reconciled)

    if lines:
        try:
            lines.sudo().reconcile()
            warnings.append('Se reconciliaron las líneas por cobrar de la factura origen contra la nota de crédito.')
        except Exception as e:
            warnings.append(
                'La nota de crédito fue creada/registrada, pero no se pudo reconciliar automáticamente '
                f'contra la factura origen. Error: {str(e)}'
            )

    invoice.invalidate_recordset()
    credit_note.invalidate_recordset()

    if _field_exists(invoice, 'payment_state') and invoice.payment_state == 'reversed':
        return True

    # Fallback: si quedó residual cero, funcionalmente está compensada aunque la etiqueta no sea reversed.
    if _field_exists(invoice, 'amount_residual') and abs(invoice.amount_residual or 0.0) < 0.01:
        return True

    return False

# ---------------------------------------------------------------------------
# Controller
# ---------------------------------------------------------------------------

class InvoiceDocumentSaleCreditNoteController(http.Controller):

    @http.route(
        '/api/v1/custom/invoice-document-sale',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def receive_invoice_document_sale_credit_note(self, **_kwargs):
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

        safe_body = _safe_payload(body)

        try:
            _validate_request_format(body)
            user_id = int(user_id)
            request.update_env(user=user_id)
            env = request.env

            warnings = []

            # Todo lo que sigue muta datos (crea la nota de crédito, la
            # concilia, adjunta archivos). Sin el savepoint, un fallo a mitad
            # de camino (ej. UUID de origen con formato inválido) deja la
            # nota de crédito huérfana en borrador en la base de datos: el
            # controlador captura la excepción y responde 422/500
            # normalmente, así que Odoo comitea la transacción igual — cada
            # reintento fallido de TOTVS acumularía otra nota huérfana.
            with env.cr.savepoint():
                invoice, found_by = _resolve_origin_invoice(env, body)
                credit_note = _create_credit_note_from_invoice(env, invoice, body, warnings)
                _write_credit_note_optional_fields(credit_note, invoice, body, warnings)
                attachment_ids = _attach_optional_files(credit_note, body, warnings)

                origin_reversed = _ensure_origin_reversed(invoice, credit_note, warnings)

                credit_note.invalidate_recordset()
                invoice.invalidate_recordset()

                if not origin_reversed:
                    raise UserError(
                        'La nota de crédito se generó, pero no se pudo dejar la factura origen como revertida.'
                    )

            success_message = 'Nota de crédito generada correctamente y factura origen revertida correctamente.'

            response_data = _ok_payload(success_message)
            # idodoo = ID interno de la nota de crédito (account.move) recién creada en Odoo.
            response_data['idodoo'] = credit_note.id
            response_data['id'] = credit_note.id
            _create_api_log(payload=safe_body, response_data=response_data, user_id=user_id)
            return _json(response_data)

        except UserError as e:
            response_data = _err_payload(str(e))
            _create_api_log(payload=safe_body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=422)

        except Exception as e:
            _logger.error('POST /invoice-document-sale credit note error: %s', str(e), exc_info=True)
            response_data = _err_payload(f'Error interno: {str(e)}')
            _create_api_log(payload=safe_body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=500)
