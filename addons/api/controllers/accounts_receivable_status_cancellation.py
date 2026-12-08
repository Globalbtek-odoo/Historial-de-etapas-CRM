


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
        _logger.debug('Custom API cancelación CxC: no API key provided')
        return None

    try:
        uid = request.env['res.users.apikeys']._check_credentials(
            scope='json',
            key=api_key,
        )
        return uid
    except Exception as e:
        _logger.warning('Custom API cancelación CxC: authentication failed - %s', str(e))
        return None


def _json(data, status=200):
    return request.make_response(
        json.dumps(data, ensure_ascii=False, default=str),
        headers=[('Content-Type', 'application/json; charset=utf-8')],
        status=status,
    )


def _payload(success, message):
    return {
        'success': bool(success),
        'message': message,
    }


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
        _logger.warning(
            'Custom API cancelación CxC: error creating custom.log - %s',
            str(e),
        )


def _field_exists(model_or_record, field_name):
    try:
        return field_name in model_or_record._fields
    except Exception:
        return False


def _read_field(record, field_name):
    if not record or not _field_exists(record, field_name):
        return None

    value = record[field_name]

    if hasattr(value, 'ids'):
        return value.ids

    return value


# ---------------------------------------------------------------------------
# Validación estricta de payload
# ---------------------------------------------------------------------------

def _validate_strict_body(body):
    """Valida el formato batch: n facturas y n pagos por factura."""
    if not isinstance(body, dict):
        raise UserError('El body debe ser un objeto JSON')

    allowed_root_keys = {'invoices', 'cancel_payment'}
    required_root_keys = {'invoices', 'cancel_payment'}

    extra_root_keys = set(body.keys()) - allowed_root_keys
    if extra_root_keys:
        raise UserError(
            'Formato inválido. Sólo se aceptan los campos raíz: '
            f"invoices, cancel_payment. Campos no permitidos: {', '.join(sorted(extra_root_keys))}."
        )

    missing_root_keys = required_root_keys - set(body.keys())
    if missing_root_keys:
        raise UserError(
            'Formato inválido. Faltan campos obligatorios: '
            f"{', '.join(sorted(missing_root_keys))}."
        )

    if body.get('cancel_payment') is not True:
        raise UserError("El campo 'cancel_payment' es obligatorio y debe enviarse como true")

    invoices = body.get('invoices')
    if not isinstance(invoices, list) or not invoices:
        raise UserError("El campo 'invoices' es obligatorio y debe ser una lista no vacía")

    normalized_invoices = []
    for inv_idx, invoice in enumerate(invoices):
        if not isinstance(invoice, dict):
            raise UserError(f"El item invoices[{inv_idx}] debe ser un objeto")

        allowed_invoice_keys = {'uuid_factura', 'payments'}
        extra_invoice_keys = set(invoice.keys()) - allowed_invoice_keys
        if extra_invoice_keys:
            raise UserError(
                f"Formato inválido en invoices[{inv_idx}]. Sólo se aceptan los campos uuid_factura y payments. "
                f"Campos no permitidos: {', '.join(sorted(extra_invoice_keys))}."
            )

        missing_invoice_keys = allowed_invoice_keys - set(invoice.keys())
        if missing_invoice_keys:
            raise UserError(
                f"Formato inválido en invoices[{inv_idx}]. Faltan campos obligatorios: "
                f"{', '.join(sorted(missing_invoice_keys))}."
            )

        uuid_factura = invoice.get('uuid_factura')
        if not isinstance(uuid_factura, str) or not uuid_factura.strip():
            raise UserError(f"El campo invoices[{inv_idx}].uuid_factura es obligatorio y debe ser string no vacío")

        payments = invoice.get('payments')
        if not isinstance(payments, list) or not payments:
            raise UserError(f"El campo invoices[{inv_idx}].payments es obligatorio y debe ser una lista no vacía")

        normalized_payments = []
        for pidx, payment in enumerate(payments):
            if not isinstance(payment, dict):
                raise UserError(f"El item invoices[{inv_idx}].payments[{pidx}] debe ser un objeto")

            allowed_payment_keys = {'uuid_pago'}
            extra_payment_keys = set(payment.keys()) - allowed_payment_keys
            if extra_payment_keys:
                raise UserError(
                    f"Formato inválido en invoices[{inv_idx}].payments[{pidx}]. Sólo se acepta el campo uuid_pago. "
                    f"Campos no permitidos: {', '.join(sorted(extra_payment_keys))}."
                )

            if 'uuid_pago' not in payment:
                raise UserError(f"El campo invoices[{inv_idx}].payments[{pidx}].uuid_pago es obligatorio")

            uuid_pago = payment.get('uuid_pago')
            if not isinstance(uuid_pago, str) or not uuid_pago.strip():
                raise UserError(f"El campo invoices[{inv_idx}].payments[{pidx}].uuid_pago debe ser string no vacío")

            normalized_payments.append({'uuid_pago': uuid_pago.strip()})

        normalized_invoices.append({
            'uuid_factura': uuid_factura.strip(),
            'payments': normalized_payments,
        })

    return {
        'invoices': normalized_invoices,
        'cancel_payment': True,
    }


# ---------------------------------------------------------------------------
# Búsqueda de factura existente
# ---------------------------------------------------------------------------

def _is_customer_invoice(move):
    if not move:
        return False

    if _field_exists(move, 'move_type'):
        return move.move_type in ['out_invoice', 'out_refund']

    return True


def _resolve_existing_invoice_by_uuid(env, uuid_factura):
    """
    Localiza una factura de cliente existente por uuid_factura.

    Este endpoint NO crea facturas.
    """
    Move = env['account.move'].sudo()

    base_domain = []
    if _field_exists(Move, 'move_type'):
        base_domain.append(('move_type', 'in', ['out_invoice', 'out_refund']))

    uuid_factura = (uuid_factura or '').strip()

    # 1. l10n_mx_edi_cfdi_uuid, flujo fiscal estándar MX.
    if uuid_factura and _field_exists(Move, 'l10n_mx_edi_cfdi_uuid'):
        move = Move.search(base_domain + [('l10n_mx_edi_cfdi_uuid', '=', uuid_factura)], limit=1)
        if move and _is_customer_invoice(move):
            return move, 'uuid_factura/account.move.l10n_mx_edi_cfdi_uuid'

    # 2. name = UUID, por compatibilidad con cargas donde la factura se guardó así.
    if uuid_factura and _field_exists(Move, 'name'):
        move = Move.search(base_domain + [('name', '=', uuid_factura)], limit=1)
        if move and _is_customer_invoice(move):
            return move, 'uuid_factura/account.move.name'

    # 3. ref = UUID, respaldo.
    if uuid_factura and _field_exists(Move, 'ref'):
        move = Move.search(base_domain + [('ref', '=', uuid_factura)], limit=1)
        if move and _is_customer_invoice(move):
            return move, 'uuid_factura/account.move.ref'

    return False, False


# ---------------------------------------------------------------------------
# Búsqueda de pago existente por uuid_pago
# ---------------------------------------------------------------------------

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


def _get_payment_from_move(move):
    if not move:
        return False

    Payment = move.env['account.payment'].sudo()

    for fname in ['move_id', 'account_move_id']:
        if _field_exists(Payment, fname):
            found = Payment.search([(fname, '=', move.id)], limit=1)
            if found:
                return found

    return False


def _search_payment_by_uuid(env, uuid_pago):
    if not uuid_pago:
        return False, False

    Payment = env['account.payment'].sudo()
    Move = env['account.move'].sudo()

    # Prioridad: Memo, porque ahí debe guardarse el UUID del complemento.
    for fname in [
        'memo',
        'name',
        'ref',
        'payment_reference',
        'communication',
        'l10n_mx_edi_cfdi_uuid',
        'custom_uuid_pago',
        'x_uuid_pago',
    ]:
        if _field_exists(Payment, fname):
            found = Payment.search([(fname, '=', uuid_pago)], limit=2)
            if len(found) > 1:
                raise UserError(
                    f"Se encontró más de un pago con uuid_pago='{uuid_pago}' "
                    f"en account.payment.{fname}; no se puede determinar cuál cancelar."
                )
            if found:
                return found, f'uuid_pago/account.payment.{fname}'

    # Respaldo: asiento contable ligado al pago.
    for fname in [
        'name',
        'ref',
        'payment_reference',
        'l10n_mx_edi_cfdi_uuid',
        'custom_uuid_pago',
        'x_uuid_pago',
    ]:
        if _field_exists(Move, fname):
            moves = Move.search([(fname, '=', uuid_pago)], limit=2)
            if len(moves) > 1:
                raise UserError(
                    f"Se encontró más de un asiento con uuid_pago='{uuid_pago}' "
                    f"en account.move.{fname}; no se puede determinar cuál cancelar."
                )
            move = moves
            if move:
                payment = _get_payment_from_move(move)
                if payment:
                    return payment, f'uuid_pago/account.move.{fname}'

    return False, False


# ---------------------------------------------------------------------------
# Desconciliación opcional si existe relación directa factura-pago
# ---------------------------------------------------------------------------

def _get_receivable_lines(move):
    if not move or not _field_exists(move, 'line_ids'):
        return move.env['account.move.line'].sudo().browse()

    return move.line_ids.filtered(
        lambda line: line.account_id
        and getattr(line.account_id, 'account_type', '') == 'asset_receivable'
    )


def _get_partials_between_invoice_and_payment(invoice_move, payment_record):
    Partial = invoice_move.env['account.partial.reconcile'].sudo()
    partials = Partial.browse()

    payment_move = _get_payment_move(payment_record)
    if not payment_move:
        return partials

    invoice_lines = _get_receivable_lines(invoice_move)
    payment_lines = _get_receivable_lines(payment_move)

    if not invoice_lines or not payment_lines:
        return partials

    related_partials = Partial.browse()
    for line in invoice_lines + payment_lines:
        if _field_exists(line, 'matched_debit_ids'):
            related_partials |= line.matched_debit_ids
        if _field_exists(line, 'matched_credit_ids'):
            related_partials |= line.matched_credit_ids

    invoice_line_ids = set(invoice_lines.ids)
    payment_line_ids = set(payment_lines.ids)

    return related_partials.filtered(
        lambda partial: (
            partial.debit_move_id.id in invoice_line_ids
            and partial.credit_move_id.id in payment_line_ids
        ) or (
            partial.credit_move_id.id in invoice_line_ids
            and partial.debit_move_id.id in payment_line_ids
        )
    )


def _unreconcile_if_directly_linked(invoice_move, payment_record, warnings, context_label=''):
    partials = _get_partials_between_invoice_and_payment(invoice_move, payment_record)

    if not partials:
        warnings.append(
            f'{context_label}: no se encontró conciliación directa contra la factura; '
            'se continúa con la cancelación del pago localizado por UUID.'
        )
        return False

    try:
        with invoice_move.env.cr.savepoint():
            partials.sudo().unlink()

        warnings.append(
            f'{context_label}: se retiró conciliación directa account.partial.reconcile ids={partials.ids}'
        )
        return True

    except Exception as e:
        raise UserError(f'No se pudo retirar la conciliación directa antes de cancelar el pago. Error: {str(e)}')


# ---------------------------------------------------------------------------
# Cancelación real de account.payment
# ---------------------------------------------------------------------------

def _state_is_cancelled(record):
    return _read_field(record, 'state') in ('cancel', 'cancelled', 'canceled')


def _call_if_exists(record, method_names):
    for method_name in method_names:
        method = getattr(record, method_name, None)
        if callable(method):
            method()
            return method_name
    return False


def _cancel_payment_record(payment_record, warnings, context_label=''):
    if not payment_record:
        return False

    payment_record = payment_record.sudo()

    if _state_is_cancelled(payment_record):
        warnings.append(f'{context_label}: el pago ya estaba cancelado')
        return True

    errors = []

    # 1. Intento normal sobre account.payment.
    try:
        with payment_record.env.cr.savepoint():
            method_used = _call_if_exists(payment_record, ['action_cancel', 'button_cancel'])

        if method_used and _state_is_cancelled(payment_record):
            warnings.append(f'{context_label}: pago cancelado con account.payment.{method_used}()')
            return True
    except Exception as e:
        errors.append(str(e))

    # 2. Reset a borrador y cancelar.
    try:
        with payment_record.env.cr.savepoint():
            _call_if_exists(payment_record, ['action_draft', 'button_draft'])
            method_used = _call_if_exists(payment_record, ['action_cancel', 'button_cancel'])

        if method_used and _state_is_cancelled(payment_record):
            warnings.append(f'{context_label}: pago cancelado después de reset a borrador')
            return True
    except Exception as e:
        errors.append(str(e))

    # 3. Respaldo sobre el asiento contable del pago.
    payment_move = _get_payment_move(payment_record)
    if payment_move:
        try:
            with payment_move.env.cr.savepoint():
                if _read_field(payment_move, 'state') == 'posted':
                    _call_if_exists(payment_move.sudo(), ['button_draft', 'action_draft'])
                method_used = _call_if_exists(payment_move.sudo(), ['button_cancel', 'action_cancel'])

            if method_used and _state_is_cancelled(payment_move):
                warnings.append(f'{context_label}: asiento del pago cancelado con account.move.{method_used}()')
                return True
        except Exception as e:
            errors.append(str(e))

    raise UserError(
        'No se pudo cancelar el account.payment/asiento en Odoo. '
        'Revise si el diario permite cancelar asientos, si el periodo está bloqueado '
        'o si el pago ya fue conciliado con banco. '
        f"Detalle: {' | '.join(errors) or 'sin método de cancelación disponible'}"
    )


# ---------------------------------------------------------------------------
# Controller - Endpoint 11
# ---------------------------------------------------------------------------

class AccountsReceivablePaymentComplementCancellationController(http.Controller):

    @http.route(
        '/api/v1/custom/accounts-receivable-payment-complement-cancellation',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def cancel_ar_payment_complement(self, **_kwargs):

        # 1. Autenticación
        user_id = _authenticate()

        if not user_id:
            response_data = _payload(False, 'API Key inválida o no proporcionada')
            _create_api_log(payload={}, response_data=response_data, user_id=False)
            return _json(response_data, status=401)

        # 2. Parse JSON
        try:
            body = json.loads(request.httprequest.data or '{}')
        except json.JSONDecodeError:
            response_data = _payload(False, 'El cuerpo de la solicitud no es JSON válido')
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

        try:
            body = _validate_strict_body(body)
        except UserError as e:
            response_data = _payload(False, str(e))
            _create_api_log(payload=body if isinstance(body, dict) else {}, response_data=response_data, user_id=user_id)
            return _json(response_data, status=400)

        try:
            try:
                user_id = int(user_id)
            except Exception:
                raise UserError(f'API Key válida, pero el user_id recibido no es válido: {user_id}')

            request.update_env(user=user_id)
            env = request.env

            if not env.user or not env.user.exists():
                raise UserError(f'No se pudo inicializar env.user para user_id={user_id}')

            invoices = body['invoices']
            response_messages = []
            has_errors = False
            total_payments_cancelled = 0

            # Procesa cada factura en su propio savepoint para que un error no detenga todo el lote.
            for inv_idx, invoice_payload in enumerate(invoices):
                uuid_factura = invoice_payload['uuid_factura']
                payments = invoice_payload['payments']
                warnings = []

                try:
                    with env.cr.savepoint():
                        # 3. Validar existencia de factura
                        invoice_move, invoice_found_by = _resolve_existing_invoice_by_uuid(env, uuid_factura)

                        if not invoice_move:
                            raise UserError(
                                'No se encontró la factura existente. Este endpoint no crea facturas; '
                                'sólo cancela pagos cuando la factura existe.'
                            )

                        payments_cancelled = 0

                        # 4. Buscar y cancelar cada pago por uuid_pago
                        for pidx, payment_payload in enumerate(payments):
                            uuid_pago = payment_payload['uuid_pago']

                            payment_record, payment_found_by = _search_payment_by_uuid(env, uuid_pago)
                            if not payment_record:
                                raise UserError(
                                    f"No se encontró account.payment con uuid_pago='{uuid_pago}' en Memo/referencia."
                                )

                            context_label = (
                                f'Factura índice {inv_idx} / UUID factura {uuid_factura} / '
                                f'Pago índice {pidx} / uuid_pago {uuid_pago} / account.payment {payment_record.id}'
                            )

                            _unreconcile_if_directly_linked(
                                invoice_move,
                                payment_record,
                                warnings,
                                context_label=context_label,
                            )

                            _cancel_payment_record(
                                payment_record,
                                warnings,
                                context_label=context_label,
                            )

                            payments_cancelled += 1
                            total_payments_cancelled += 1

                        _logger.info(
                            'Custom API cancelación CxC: factura id=%s found_by=%s pagos_cancelados=%s warnings=%s',
                            invoice_move.id,
                            invoice_found_by,
                            payments_cancelled,
                            warnings,
                        )

                    response_messages.append(
                        f'Pago(s) cancelado(s) en Odoo correctamente para la factura {uuid_factura}. '
                        f'Pagos cancelados: {payments_cancelled}'
                    )

                except UserError as e:
                    has_errors = True
                    response_messages.append(
                        f'Error cancelando pago(s) de la factura {uuid_factura}: {str(e)}'
                    )

                except Exception as e:
                    has_errors = True
                    _logger.exception(
                        'Custom API cancelación CxC: error procesando factura índice %s - %s',
                        inv_idx,
                        str(e),
                    )
                    response_messages.append(
                        f'Error cancelando pago(s) de la factura {uuid_factura}: Error interno: {str(e)}'
                    )

            response_data = _payload(
                not has_errors,
                response_messages,
            )
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=422 if has_errors else 200)

        except UserError as e:
            response_data = _payload(False, str(e))
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=422)

        except Exception as e:
            _logger.exception(
                'Custom API cancelación CxC: error en cancel_ar_payment_complement - %s',
                str(e),
            )
            response_data = _payload(False, f'Error interno: {str(e)}')
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=500)
