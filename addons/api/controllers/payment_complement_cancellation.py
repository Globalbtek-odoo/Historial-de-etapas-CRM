
import json
import logging

from odoo import http
from odoo.http import request
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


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
        return None

    try:
        uid = request.env['res.users.apikeys']._check_credentials(
            scope='json',
            key=api_key,
        )
        return uid
    except Exception as e:
        _logger.warning(
            'Custom API PAYMENT-COMPLEMENT-CANCEL-LOCAL: authentication failed - %s',
            str(e),
        )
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
            'Custom API PAYMENT-COMPLEMENT-CANCEL-LOCAL: error creating custom.log - %s',
            str(e),
        )


def _field_exists(record, field_name):
    try:
        return field_name in record._fields
    except Exception:
        return False


def _read_field(record, field_name):
    if not record or not _field_exists(record, field_name):
        return None

    value = record[field_name]

    if hasattr(value, 'ids'):
        return value.ids

    return value


def _model_exists(env, model_name):
    try:
        env[model_name]
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Helpers de normalización
# ---------------------------------------------------------------------------

def _pick_value(body, *keys):
    for key in keys:
        if key in body:
            return body.get(key)
    return None


def _normalize_payment_payload(body):
    return {
        'tipo_cfdi': _pick_value(
            body,
            'tipo_cfdi',
            'TipoCFDI',
            'tipoCfdi',
            'cfdi_type',
        ),
        'uuid': _pick_value(
            body,
            'uuid',
            'UUID',
        ),
        'fecha_cancelacion': _pick_value(
            body,
            'fecha_cancelacion',
            'FechaCancelacion',
            'FechaCancelación',
        ),
        'folio_cobro': _pick_value(
            body,
            'folio_cobro',
            'FolioCobro',
            'folio_pago',
            'FolioPago',
            'name',
            'folio',
        ),
        'serie_cobro': _pick_value(
            body,
            'serie_cobro',
            'SerieCobro',
            'serie_pago',
            'SeriePago',
            'serie',
        ),
        'total_cobrado': _pick_value(
            body,
            'total_cobrado',
            'TotalCobrado',
            'amount',
            'monto',
        ),
        'id_odoo': _pick_value(
            body,
            'id_odoo',
            'IdOdoo',
            'IDODOO',
            'id',
        ),
        'motivo': _pick_value(
            body,
            'motivo',
            'Motivo',
            'motivo_cancelacion',
            'MotivoCancelacion',
        ),
        'uuid_sustituto': _pick_value(
            body,
            'uuid_sustituto',
            'UUIDSustituto',
            'uuidSustituto',
        ),
        'external_sat_cancelled': _pick_value(
            body,
            'external_sat_cancelled',
            'ExternalSatCancelled',
            'cancelado_sat_externo',
        ),
    }


def _safe_int(value):
    try:
        if value in (None, ''):
            return False
        return int(value)
    except Exception:
        return False


def _safe_float(value):
    try:
        if value in (None, ''):
            return False
        return float(value)
    except Exception:
        return False


def _normalize_state(value):
    if value is None:
        return ''
    return str(value).strip().lower()


# ---------------------------------------------------------------------------
# Helpers de selección / escritura segura
# ---------------------------------------------------------------------------

def _get_selection_values(record, field_name):
    try:
        field = record._fields.get(field_name)

        if not field or field.type != 'selection':
            return []

        selection = field.selection

        if isinstance(selection, str):
            selection_method = getattr(record, selection, None)
            if selection_method:
                selection = selection_method()

        if callable(selection):
            selection = selection(record)

        if not selection:
            return []

        return [item[0] for item in selection]

    except Exception:
        return []


def _write_first_valid_value(record, field_name, candidates, warnings, label):
    if not record or not _field_exists(record, field_name):
        return False

    selection_values = _get_selection_values(record, field_name)

    if selection_values:
        values_to_try = [v for v in candidates if v in selection_values]
    else:
        values_to_try = list(candidates)

    if not values_to_try:
        warnings.append(
            f"{label}: no hay valores candidatos válidos para {record._name}.{field_name}. "
            f"Candidatos={candidates}, selección={selection_values}."
        )
        return False

    last_error = None

    for value in values_to_try:
        try:
            with record.env.cr.savepoint():
                record.sudo().write({
                    field_name: value,
                })

            warnings.append(
                f"{label}: escrito {record._name}({record.id}).{field_name} = '{value}'."
            )
            return value

        except Exception as e:
            last_error = str(e)

    warnings.append(
        f"{label}: no se pudo escribir {record._name}({record.id}).{field_name}. "
        f"Último error: {last_error}"
    )

    return False


def _safe_write(record, vals, warnings, label):
    if not record or not vals:
        return False

    try:
        with record.env.cr.savepoint():
            record.sudo().write(vals)

        warnings.append(
            f"{label}: write correcto en {record._name}({record.id}): {vals}"
        )
        return True

    except Exception as e:
        warnings.append(
            f"{label}: no se pudo escribir en {record._name}({record.id}): {str(e)}"
        )
        return False


# ---------------------------------------------------------------------------
# Helpers EDI / CFDI de complemento de pago
# ---------------------------------------------------------------------------

def _get_doc_status(doc):
    result = {
        'id': doc.id,
        'model': doc._name,
        'display_name': getattr(doc, 'display_name', str(doc.id)),
    }

    for fname in [
        'state',
        'sat_state',
        'cfdi_state',
        'l10n_mx_edi_cfdi_state',
        'l10n_mx_edi_sat_state',
        'uuid',
        'cfdi_uuid',
        'l10n_mx_edi_cfdi_uuid',
        'l10n_mx_edi_uuid',
        'message',
        'error',
        'error_message',
    ]:
        if _field_exists(doc, fname):
            try:
                value = doc[fname]

                if hasattr(value, 'ids'):
                    value = value.ids

                if value:
                    result[fname] = str(value)

            except Exception:
                pass

    return result


def _doc_matches_uuid(doc, uuid):
    if not doc or not uuid:
        return False

    uuid = str(uuid).strip().lower()

    for fname in [
        'uuid',
        'cfdi_uuid',
        'l10n_mx_edi_cfdi_uuid',
        'l10n_mx_edi_uuid',
    ]:
        if _field_exists(doc, fname):
            try:
                value = doc[fname]
                if value and str(value).strip().lower() == uuid:
                    return True
            except Exception:
                pass

    try:
        if uuid in str(doc.display_name or '').lower():
            return True
    except Exception:
        pass

    return False


def _is_payment_cfdi_doc_cancelled(doc):
    state = _normalize_state(_read_field(doc, 'state'))
    sat_state = _normalize_state(_read_field(doc, 'sat_state'))
    cfdi_state = _normalize_state(_read_field(doc, 'cfdi_state'))
    l10n_cfdi_state = _normalize_state(_read_field(doc, 'l10n_mx_edi_cfdi_state'))
    l10n_sat_state = _normalize_state(_read_field(doc, 'l10n_mx_edi_sat_state'))

    cancelled_states = {
        'cancel',
        'cancelled',
        'canceled',
        'cancelado',
        'cancelada',
        'payment_cancel',
        'payment_cancelled',
        'invoice_cancel',
        'invoice_cancelled',
    }

    if state in cancelled_states:
        return True

    if cfdi_state in cancelled_states:
        return True

    if l10n_cfdi_state in cancelled_states:
        return True

    if sat_state in {
        'cancelled',
        'canceled',
        'cancelado',
        'cancelada',
    }:
        return True

    if l10n_sat_state in {
        'cancelled',
        'canceled',
        'cancelado',
        'cancelada',
    }:
        return True

    return False


def _find_edi_document_by_uuid(env, uuid):
    """
    Busca el UUID del complemento de pago en documentos EDI/CFDI.

    Se contemplan varios nombres de campo porque pueden cambiar entre
    localización, versión y personalizaciones.
    """
    if not uuid:
        return False

    uuid = str(uuid).strip()

    for model_name in [
        'l10n_mx_edi.document',
        'account.edi.document',
    ]:
        if not _model_exists(env, model_name):
            continue

        Model = env[model_name].sudo()

        for fname in [
            'uuid',
            'cfdi_uuid',
            'l10n_mx_edi_cfdi_uuid',
            'l10n_mx_edi_uuid',
        ]:
            if _field_exists(Model, fname):
                try:
                    doc = Model.search([
                        (fname, '=', uuid),
                    ], limit=1)

                    if doc:
                        return doc
                except Exception:
                    pass

    return False


def _payment_from_move(env, move):
    if not move or not _model_exists(env, 'account.payment'):
        return False

    Payment = env['account.payment'].sudo()

    if _field_exists(Payment, 'move_id'):
        try:
            payment = Payment.search([
                ('move_id', '=', move.id),
            ], limit=1)

            if payment:
                return payment
        except Exception:
            pass

    return False


def _payment_from_edi_document(env, doc):
    if not doc:
        return False

    for fname in [
        'payment_id',
        'account_payment_id',
    ]:
        if _field_exists(doc, fname):
            try:
                payment = doc[fname]
                if payment:
                    return payment
            except Exception:
                pass

    if _field_exists(doc, 'move_id'):
        try:
            move = doc['move_id']
            if move:
                payment = _payment_from_move(env, move)
                if payment:
                    return payment
        except Exception:
            pass

    return False


def _move_from_payment(payment):
    if not payment:
        return False

    for fname in [
        'move_id',
        'account_move_id',
    ]:
        if _field_exists(payment, fname):
            try:
                move = payment[fname]
                if move:
                    return move
            except Exception:
                pass

    return False


def _get_payment_cfdi_documents(payment, uuid=False):
    """
    Obtiene documentos EDI/CFDI relacionados al pago.

    Busca en:
    - Campos directos del pago.
    - Campos del asiento contable del pago.
    - Modelos EDI por payment_id.
    - Modelos EDI por move_id.

    Si viene UUID, se prefiere regresar únicamente el documento que coincida.
    """
    documents = []
    seen = set()

    if not payment:
        return documents

    env = payment.env
    payment_move = _move_from_payment(payment)

    def add_doc(doc):
        if not doc:
            return
        key = (doc._name, doc.id)
        if key not in seen:
            documents.append(doc)
            seen.add(key)

    # 1. Campos directos en account.payment
    for fname in [
        'l10n_mx_edi_document_ids',
        'edi_document_ids',
        'cfdi_document_ids',
    ]:
        if _field_exists(payment, fname):
            try:
                for doc in payment[fname]:
                    add_doc(doc)
            except Exception:
                pass

    # 2. Campos del account.move ligado al pago
    if payment_move:
        for fname in [
            'l10n_mx_edi_document_ids',
            'edi_document_ids',
            'cfdi_document_ids',
        ]:
            if _field_exists(payment_move, fname):
                try:
                    for doc in payment_move[fname]:
                        add_doc(doc)
                except Exception:
                    pass

    # 3. Buscar en modelos EDI por payment_id / move_id
    for model_name in [
        'l10n_mx_edi.document',
        'account.edi.document',
    ]:
        if not _model_exists(env, model_name):
            continue

        Model = env[model_name].sudo()

        if _field_exists(Model, 'payment_id'):
            try:
                docs = Model.search([
                    ('payment_id', '=', payment.id),
                ])

                for doc in docs:
                    add_doc(doc)
            except Exception:
                pass

        if payment_move and _field_exists(Model, 'move_id'):
            try:
                docs = Model.search([
                    ('move_id', '=', payment_move.id),
                ])

                for doc in docs:
                    add_doc(doc)
            except Exception:
                pass

    if uuid:
        matched = [doc for doc in documents if _doc_matches_uuid(doc, uuid)]
        if matched:
            return matched

    return documents


def _get_payment_cfdi_documents_status(payment, uuid=False):
    return [
        _get_doc_status(doc)
        for doc in _get_payment_cfdi_documents(payment, uuid=uuid)
    ]


# ---------------------------------------------------------------------------
# Resolver pago / complemento de pago
# ---------------------------------------------------------------------------

def _resolve_payment_complement(env, payload):
    """
    Busca el complemento de pago por prioridad:

    1. UUID del complemento en documentos EDI/CFDI.
    2. UUID directo en account.payment si existe campo custom/localización.
    3. ID Odoo como account.payment.id.
    4. ID Odoo como account.move.id del asiento del pago.
    5. Folio de cobro contra account.payment.
    6. Folio de cobro contra account.move tipo entry.

    Importante:
    No busca facturas out_invoice porque esto es CFDI tipo P.
    """
    if not _model_exists(env, 'account.payment'):
        raise UserError('El modelo account.payment no existe o no está disponible.')

    Payment = env['account.payment'].sudo()
    Move = env['account.move'].sudo()

    uuid = (payload.get('uuid') or '').strip()
    folio_cobro = (payload.get('folio_cobro') or '').strip()
    serie_cobro = (payload.get('serie_cobro') or '').strip()
    id_odoo = _safe_int(payload.get('id_odoo'))

    # 1. UUID en documento EDI/CFDI
    if uuid:
        doc = _find_edi_document_by_uuid(env, uuid)
        if doc:
            payment = _payment_from_edi_document(env, doc)
            if payment:
                return payment, doc, 'uuid/documento_edi_pago'

    # 2. UUID directo en account.payment, si existe campo custom/localización
    if uuid:
        for fname in [
            'l10n_mx_edi_cfdi_uuid',
            'cfdi_uuid',
            'custom_cfdi_uuid',
            'custom_uuid',
            'custom_uuid_complemento_pago',
            'x_cfdi_uuid',
            'x_uuid_complemento_pago',
        ]:
            if _field_exists(Payment, fname):
                try:
                    payment = Payment.search([
                        (fname, '=', uuid),
                    ], limit=1)

                    if payment:
                        return payment, False, f'uuid/account.payment.{fname}'
                except Exception:
                    pass

    # 3. ID Odoo como account.payment.id
    if id_odoo:
        try:
            payment = Payment.browse(id_odoo)
            if payment.exists():
                return payment, False, 'id_odoo/account.payment.id'
        except Exception:
            pass

    # 4. ID Odoo como account.move.id del asiento del pago
    if id_odoo:
        try:
            move = Move.browse(id_odoo)
            if move.exists():
                payment = _payment_from_move(env, move)
                if payment:
                    return payment, False, 'id_odoo/account.move.id_pago'
        except Exception:
            pass

    # 5. Folio de cobro en account.payment
    folio_candidates = []

    if folio_cobro:
        folio_candidates.append(folio_cobro)

    if serie_cobro and folio_cobro:
        folio_candidates.extend([
            f'{serie_cobro}{folio_cobro}',
            f'{serie_cobro}/{folio_cobro}',
            f'{serie_cobro}-{folio_cobro}',
        ])

    for folio in folio_candidates:
        for fname in [
            'name',
            'ref',
            'payment_reference',
            'memo',
        ]:
            if _field_exists(Payment, fname):
                try:
                    payment = Payment.search([
                        (fname, '=', folio),
                    ], limit=1)

                    if payment:
                        return payment, False, f'folio_cobro/account.payment.{fname}'
                except Exception:
                    pass

    # 6. Folio de cobro en account.move del pago
    for folio in folio_candidates:
        for fname in [
            'name',
            'ref',
            'payment_reference',
        ]:
            if _field_exists(Move, fname):
                try:
                    move = Move.search([
                        (fname, '=', folio),
                        ('move_type', '=', 'entry'),
                    ], limit=1)

                    if move:
                        payment = _payment_from_move(env, move)
                        if payment:
                            return payment, False, f'folio_cobro/account.move.{fname}'
                except Exception:
                    pass

    return False, False, False


# ---------------------------------------------------------------------------
# Escritura de datos de cancelación en pago / asiento del pago
# ---------------------------------------------------------------------------

def _write_payment_status(record, warnings, label):
    if not record:
        return False

    for fname in [
        'custom_cancellation_status',
        'custom_cfdi_cancellation_status',
        'custom_cancellation_payment_status',
        'x_cancellation_status',
        'x_cfdi_cancellation_status',
    ]:
        if _field_exists(record, fname):
            value = _write_first_valid_value(
                record,
                fname,
                [
                    'cancelled_locally',
                    'payment_complement_cancelled_locally',
                    'payment_cancelled',
                    'payment_cancel',
                    'cancelled',
                    'canceled',
                    'cancelado',
                ],
                warnings,
                label,
            )

            if value:
                return {
                    fname: value,
                }

            try:
                with record.env.cr.savepoint():
                    record.sudo().write({
                        fname: 'cancelled_locally',
                    })

                warnings.append(
                    f"{label}: escrito {record._name}({record.id}).{fname} = 'cancelled_locally'."
                )
                return {
                    fname: 'cancelled_locally',
                }
            except Exception as e:
                warnings.append(
                    f"{label}: no se pudo escribir {record._name}({record.id}).{fname}: {str(e)}"
                )

    return False


def _write_payment_cancellation_data(payment, motivo, uuid_sustituto, fecha_cancelacion, warnings):
    """
    Guarda motivo, UUID sustituto, fecha y estatus en account.payment
    y, si existe, en el account.move del pago.

    No cancela la factura.
    No cancela el asiento contable del pago.
    """
    payment_move = _move_from_payment(payment)

    targets = [payment]
    if payment_move:
        targets.append(payment_move)

    written = {}

    for record in targets:
        vals = {}

        if motivo:
            for fname in [
                'l10n_mx_edi_payment_cancellation_reason',
                'l10n_mx_edi_cancel_reason',
                'l10n_mx_edi_cancellation_reason',
                'custom_motivo_cancelacion',
                'x_motivo_cancelacion',
            ]:
                if _field_exists(record, fname):
                    vals[fname] = str(motivo).strip()
                    break

        if uuid_sustituto:
            for fname in [
                'l10n_mx_edi_cancel_substitution_uuid',
                'custom_uuid_sustituto',
                'x_uuid_sustituto',
                'custom_uuid_sustituto_pago',
                'x_uuid_sustituto_pago',
            ]:
                if _field_exists(record, fname):
                    vals[fname] = str(uuid_sustituto).strip()
                    break

        if fecha_cancelacion:
            for fname in [
                'custom_fecha_cancelacion',
                'x_fecha_cancelacion',
                'fecha_cancelacion',
                'custom_fecha_cancelacion_pago',
                'x_fecha_cancelacion_pago',
            ]:
                if _field_exists(record, fname):
                    vals[fname] = str(fecha_cancelacion)[:10]
                    break

        if vals:
            ok = _safe_write(
                record,
                vals,
                warnings,
                f'Guardar datos cancelación complemento de pago en {record._name}',
            )
            if ok:
                written[f'{record._name}:{record.id}'] = vals

        status_written = _write_payment_status(
            record,
            warnings,
            f'Guardar estatus cancelación complemento de pago en {record._name}',
        )

        if status_written:
            written.setdefault(f'{record._name}:{record.id}', {}).update(status_written)

    return written


def _force_update_payment_cfdi_state_fields(payment, warnings):
    """
    Actualiza campos visibles de estado CFDI/SAT si existen.

    No toca account.payment.state.
    No toca account.move.state.
    """
    payment_move = _move_from_payment(payment)

    targets = [payment]
    if payment_move:
        targets.append(payment_move)

    written = {}

    for record in targets:
        record_written = {}

        for fname in [
            'l10n_mx_edi_cfdi_state',
            'cfdi_state',
            'custom_cfdi_state',
            'x_cfdi_state',
        ]:
            if _field_exists(record, fname):
                value = _write_first_valid_value(
                    record,
                    fname,
                    [
                        'payment_cancelled',
                        'payment_cancel',
                        'cancelled',
                        'cancel',
                        'canceled',
                        'cancelado',
                    ],
                    warnings,
                    f'Actualizar estado CFDI complemento pago en {record._name}',
                )

                if value:
                    record_written[fname] = value
                    break

        for fname in [
            'l10n_mx_edi_sat_state',
            'sat_state',
            'custom_sat_state',
            'x_sat_state',
        ]:
            if _field_exists(record, fname):
                value = _write_first_valid_value(
                    record,
                    fname,
                    [
                        'cancelled',
                        'canceled',
                        'cancel',
                        'cancelado',
                    ],
                    warnings,
                    f'Actualizar estado SAT complemento pago en {record._name}',
                )

                if value:
                    record_written[fname] = value
                    break

        if record_written:
            written[f'{record._name}:{record.id}'] = record_written

    return written


# ---------------------------------------------------------------------------
# Cancelación local del documento CFDI tipo P
# ---------------------------------------------------------------------------

def _sql_force_cancel_cfdi_doc(doc, warnings):
    """
    Fallback SQL sólo para el documento EDI/CFDI.

    Importante:
    No cancela account.move.
    No cancela account.payment.
    No cancela factura.
    """
    if not doc:
        return False

    updates = []
    params = []

    if _field_exists(doc, 'state'):
        state_selection = _get_selection_values(doc, 'state')
        state_value = False

        for candidate in [
            'payment_cancel',
            'payment_cancelled',
            'cancelled',
            'cancel',
            'canceled',
        ]:
            if not state_selection or candidate in state_selection:
                state_value = candidate
                break

        if state_value:
            updates.append('state = %s')
            params.append(state_value)

    if _field_exists(doc, 'sat_state'):
        sat_selection = _get_selection_values(doc, 'sat_state')
        sat_value = False

        for candidate in [
            'cancelled',
            'canceled',
            'cancel',
            'cancelado',
        ]:
            if not sat_selection or candidate in sat_selection:
                sat_value = candidate
                break

        if sat_value:
            updates.append('sat_state = %s')
            params.append(sat_value)

    if not updates:
        return False

    try:
        table_name = doc._table
        params.append(doc.id)
        query = f"UPDATE {table_name} SET {', '.join(updates)} WHERE id = %s"
        doc.env.cr.execute(query, tuple(params))

        warnings.append(
            f"SQL directo aplicado sólo en documento CFDI {doc._name}({doc.id}): {updates}."
        )

        try:
            doc.invalidate_recordset()
        except Exception:
            pass

        return True

    except Exception as e:
        warnings.append(
            f"SQL directo para documento CFDI {doc._name}({doc.id}) falló: {str(e)}"
        )
        return False


def _force_cancel_payment_cfdi_document_locally(doc, warnings):
    """
    Marca localmente como cancelado el documento EDI/CFDI del complemento de pago.

    No se llama action_cancel() para evitar que Odoo intente cancelar ante SAT/PAC.
    Este endpoint asume que la cancelación fiscal ya ocurrió en otro sistema.
    """
    result = {
        'doc_id': doc.id,
        'model': doc._name,
        'before': _get_doc_status(doc),
        'forced_state': False,
        'forced_sat_state': False,
        'forced_cfdi_state': False,
        'sql_forced': False,
        'after': None,
    }

    if _is_payment_cfdi_doc_cancelled(doc):
        result['after'] = _get_doc_status(doc)
        warnings.append(
            f"CFDI complemento pago {doc._name}({doc.id}) ya estaba cancelado localmente."
        )
        return result

    # Estado general del documento
    for fname in [
        'state',
        'cfdi_state',
        'l10n_mx_edi_cfdi_state',
    ]:
        if _field_exists(doc, fname):
            value = _write_first_valid_value(
                doc,
                fname,
                [
                    'payment_cancel',
                    'payment_cancelled',
                    'cancelled',
                    'cancel',
                    'canceled',
                    'cancelado',
                    'invoice_cancel',
                    'invoice_cancelled',
                ],
                warnings,
                'Forzar cancelación local CFDI complemento de pago',
            )

            if value:
                if fname == 'state':
                    result['forced_state'] = value
                else:
                    result['forced_cfdi_state'] = {
                        fname: value,
                    }
                break

    # Estado SAT
    for fname in [
        'sat_state',
        'l10n_mx_edi_sat_state',
    ]:
        if _field_exists(doc, fname):
            value = _write_first_valid_value(
                doc,
                fname,
                [
                    'cancelled',
                    'canceled',
                    'cancel',
                    'cancelado',
                ],
                warnings,
                'Forzar estado SAT local CFDI complemento de pago',
            )

            if value:
                result['forced_sat_state'] = {
                    fname: value,
                }
                break

    try:
        doc.invalidate_recordset()
    except Exception:
        pass

    if not _is_payment_cfdi_doc_cancelled(doc):
        sql_ok = _sql_force_cancel_cfdi_doc(doc, warnings)
        if sql_ok:
            result['sql_forced'] = True

    try:
        doc.invalidate_recordset()
    except Exception:
        pass

    result['after'] = _get_doc_status(doc)

    return result


def _cancel_payment_cfdi_documents_locally(payment, uuid, warnings):
    docs = _get_payment_cfdi_documents(payment, uuid=uuid)

    result = {
        'count': len(docs),
        'documents_before': [
            _get_doc_status(doc)
            for doc in docs
        ],
        'operations': [],
        'documents_after': [],
    }

    if not docs:
        warnings.append(
            "El pago fue localizado, pero no se encontraron documentos EDI/CFDI ligados "
            "al complemento de pago. No se canceló ningún documento CFDI local."
        )
        return result

    for doc in docs:
        op = _force_cancel_payment_cfdi_document_locally(doc, warnings)
        result['operations'].append(op)

    try:
        payment.invalidate_recordset()
    except Exception:
        pass

    result['documents_after'] = [
        _get_doc_status(doc)
        for doc in docs
    ]

    return result


# ---------------------------------------------------------------------------
# Helpers de facturas relacionadas y validación de monto
# ---------------------------------------------------------------------------

def _get_related_invoices_from_payment(payment):
    """
    Devuelve facturas relacionadas sólo como referencia de respuesta.

    No cancela ni modifica facturas.
    """
    invoices = []

    if not payment:
        return invoices

    for fname in [
        'reconciled_invoice_ids',
        'invoice_ids',
    ]:
        if _field_exists(payment, fname):
            try:
                for inv in payment[fname]:
                    invoices.append({
                        'id': inv.id,
                        'name': _read_field(inv, 'name'),
                        'move_type': _read_field(inv, 'move_type'),
                        'state': _read_field(inv, 'state'),
                        'payment_state': _read_field(inv, 'payment_state'),
                        'uuid': _read_field(inv, 'l10n_mx_edi_cfdi_uuid'),
                    })
                return invoices
            except Exception:
                pass

    return invoices


def _validate_payment_amount(payment, total_cobrado, warnings):
    if total_cobrado in (None, ''):
        return True

    expected_amount = _safe_float(total_cobrado)

    if expected_amount is False:
        warnings.append(
            f"total_cobrado='{total_cobrado}' no es numérico. No se validó monto."
        )
        return True

    payment_amount = _read_field(payment, 'amount')

    try:
        payment_amount = float(payment_amount or 0.0)
    except Exception:
        warnings.append(
            "No se pudo leer account.payment.amount. No se validó monto."
        )
        return True

    if round(payment_amount, 2) != round(expected_amount, 2):
        warnings.append(
            f"Advertencia de monto: el pago en Odoo tiene amount={payment_amount}, "
            f"pero el payload trae total_cobrado={expected_amount}."
        )

    return True


def _cancel_payment_complement_locally_after_external_sat(payment, payload, warnings):
    """
    Flujo para CFDI tipo P:

    1. Guardar motivo, UUID sustituto y fecha.
    2. Marcar documentos EDI/CFDI del pago como cancelados localmente.
    3. Actualizar campos CFDI/SAT visibles si existen.
    4. No cancelar factura.
    5. No cancelar pago contable.
    """
    motivo = payload.get('motivo')
    uuid_sustituto = payload.get('uuid_sustituto')
    fecha_cancelacion = payload.get('fecha_cancelacion')
    uuid = payload.get('uuid')

    _validate_payment_amount(
        payment,
        payload.get('total_cobrado'),
        warnings,
    )

    cancellation_vals = _write_payment_cancellation_data(
        payment,
        motivo,
        uuid_sustituto,
        fecha_cancelacion,
        warnings,
    )

    cfdi_result = _cancel_payment_cfdi_documents_locally(
        payment,
        uuid,
        warnings,
    )

    cfdi_state_written = _force_update_payment_cfdi_state_fields(
        payment,
        warnings,
    )

    return {
        'cancellation_vals': cancellation_vals,
        'cfdi_result': cfdi_result,
        'cfdi_state_written': cfdi_state_written,
    }


# ---------------------------------------------------------------------------
# Controller — Cancelación local complemento de pago CFDI tipo P
# ---------------------------------------------------------------------------

class PaymentComplementCancellationController(http.Controller):

    @http.route(
        [
            '/api/v1/custom/payment-cancellation',
            '/api/v1/custom/payment-complement-cancellation',
            '/api/v1/custom/accounts-receivable-payment-cancellation',
        ],
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def cancel_payment_complement_cfdi(self, **_kwargs):

        # ── 1. Autenticación ────────────────────────────────────────────────
        user_id = _authenticate()

        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(
                payload={},
                response_data=response_data,
                user_id=False,
            )
            return _json(response_data, status=401)

        # ── 2. Parse JSON ───────────────────────────────────────────────────
        try:
            raw_body = json.loads(request.httprequest.data or '{}')
        except json.JSONDecodeError:
            response_data = _err_payload('El cuerpo de la solicitud no es JSON válido')
            _create_api_log(
                payload={
                    'raw_body': (
                        request.httprequest.data or b''
                    ).decode('utf-8', errors='ignore')
                },
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        payload = _normalize_payment_payload(raw_body)
        warnings = []

        try:
            env = request.env(user=user_id)

            # ── 3. Validar tipo CFDI ────────────────────────────────────────
            tipo_cfdi = payload.get('tipo_cfdi')

            if tipo_cfdi and str(tipo_cfdi).strip().upper() not in (
                'P',
                'PAYMENT',
                'COMPLEMENTO_PAGO',
                'COMPLEMENTO DE PAGO',
            ):
                response_data = _err_payload(
                    "Este endpoint es sólo para CFDI tipo 'P' / complemento de pago."
                )
                _create_api_log(
                    payload=raw_body,
                    response_data=response_data,
                    user_id=user_id,
                )
                return _json(response_data, status=422)

            # ── 4. Validar localizador ──────────────────────────────────────
            has_locator = any([
                payload.get('uuid'),
                payload.get('folio_cobro'),
                payload.get('id_odoo'),
            ])

            if not has_locator:
                response_data = _err_payload(
                    "Debe enviar al menos uno de: uuid, folio_cobro o id_odoo "
                    "para localizar el complemento de pago."
                )
                _create_api_log(
                    payload=raw_body,
                    response_data=response_data,
                    user_id=user_id,
                )
                return _json(response_data, status=400)

            motivo = payload.get('motivo')

            if motivo not in (None, '', '01', '02', '03', '04'):
                response_data = _err_payload(
                    "El campo 'motivo' debe ser uno de: '01', '02', '03', '04'."
                )
                _create_api_log(
                    payload=raw_body,
                    response_data=response_data,
                    user_id=user_id,
                )
                return _json(response_data, status=422)

            if motivo == '01' and not payload.get('uuid_sustituto'):
                response_data = _err_payload(
                    "Para motivo '01' debe enviar uuid_sustituto."
                )
                _create_api_log(
                    payload=raw_body,
                    response_data=response_data,
                    user_id=user_id,
                )
                return _json(response_data, status=422)

            # ── 5. Localizar pago / complemento ─────────────────────────────
            payment, found_doc, found_by = _resolve_payment_complement(env, payload)

            if not payment:
                response_data = _err_payload(
                    "No se encontró el pago/complemento CFDI. Valores recibidos: "
                    f"uuid='{payload.get('uuid')}', "
                    f"folio_cobro='{payload.get('folio_cobro')}', "
                    f"id_odoo='{payload.get('id_odoo')}'."
                )
                _create_api_log(
                    payload=raw_body,
                    response_data=response_data,
                    user_id=user_id,
                )
                return _json(response_data, status=404)

            payment_move = _move_from_payment(payment)

            before_payment_state = _read_field(payment, 'state')
            before_payment_move_state = _read_field(payment_move, 'state') if payment_move else None

            before_cfdi_docs = _get_payment_cfdi_documents_status(
                payment,
                uuid=payload.get('uuid'),
            )

            warnings.append(
                "Modo cancelación local de complemento de pago: no se intenta cancelar ante SAT/PAC desde Odoo. "
                "Se asume que otro sistema realizará o ya realizó la cancelación fiscal."
            )

            warnings.append(
                "Este endpoint no cancela la factura relacionada ni cancela el asiento contable del pago; "
                "sólo actualiza el CFDI tipo P / complemento de pago en Odoo."
            )

            # ── 6. Cancelar localmente CFDI tipo P ──────────────────────────
            cancel_result = _cancel_payment_complement_locally_after_external_sat(
                payment,
                payload,
                warnings,
            )

            try:
                payment.invalidate_recordset()
            except Exception:
                pass

            if payment_move:
                try:
                    payment_move.invalidate_recordset()
                except Exception:
                    pass

            after_payment_state = _read_field(payment, 'state')
            after_payment_move_state = _read_field(payment_move, 'state') if payment_move else None

            after_cfdi_docs = _get_payment_cfdi_documents_status(
                payment,
                uuid=payload.get('uuid'),
            )

            cfdi_docs = _get_payment_cfdi_documents(
                payment,
                uuid=payload.get('uuid'),
            )

            cancelled_locally = bool(cfdi_docs) and all(
                _is_payment_cfdi_doc_cancelled(doc)
                for doc in cfdi_docs
            )

            cancellation_status = (
                'payment_complement_cancelled_locally'
                if cancelled_locally
                else 'payment_complement_not_fully_cancelled_locally'
            )

            # ── 7. Respuesta ────────────────────────────────────────────────
            response_data = _ok_payload({
                'cancelled': cancelled_locally,
                'cancelled_locally': cancelled_locally,
                'sat_cancelled_by_odoo': False,
                'external_sat_cancel_expected': True,

                'cfdi_type': 'P',
                'cancellation_status': cancellation_status,

                'payment_id': payment.id,
                'payment_name': _read_field(payment, 'name'),
                'payment_ref': _read_field(payment, 'ref'),
                'payment_amount': _read_field(payment, 'amount'),
                'payment_state_before': before_payment_state,
                'payment_state_after': after_payment_state,

                'payment_move_id': payment_move.id if payment_move else None,
                'payment_move_name': _read_field(payment_move, 'name') if payment_move else None,
                'payment_move_state_before': before_payment_move_state,
                'payment_move_state_after': after_payment_move_state,

                'uuid': payload.get('uuid'),
                'folio_cobro': payload.get('folio_cobro'),
                'serie_cobro': payload.get('serie_cobro'),
                'total_cobrado': payload.get('total_cobrado'),

                'found_by': found_by,
                'found_doc': _get_doc_status(found_doc) if found_doc else None,

                'related_invoices': _get_related_invoices_from_payment(payment),

                'cfdi_documents_before': before_cfdi_docs,
                'cfdi_documents_after': after_cfdi_docs,
                'cancel_result': cancel_result,

                'warnings': warnings,
            })

            _create_api_log(
                payload=raw_body,
                response_data=response_data,
                user_id=user_id,
            )

            _logger.info(
                'Custom API PAYMENT-COMPLEMENT-CANCEL-LOCAL: payment id=%s found_by=%s status=%s',
                payment.id,
                found_by,
                cancellation_status,
            )

            return _json(response_data)

        except UserError as e:
            response_data = _err_payload(str(e))
            _create_api_log(
                payload=raw_body,
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=422)

        except Exception as e:
            _logger.exception(
                'Custom API PAYMENT-COMPLEMENT-CANCEL-LOCAL: error inesperado - %s',
                str(e),
            )
            response_data = _err_payload(f'Error interno: {str(e)}')
            _create_api_log(
                payload=raw_body,
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=500)
