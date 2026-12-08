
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
            'Custom API INT-034-TES: authentication failed - %s',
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
            'Custom API INT-034-TES: error creating custom.log - %s',
            str(e),
        )


def _field_exists(model_or_record, field_name):
    try:
        return field_name in model_or_record._fields
    except Exception:
        return False


def _model_exists(env, model_name):
    try:
        env[model_name]
        return True
    except Exception:
        return False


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


def _to_bool(value, default=True):
    if value is None:
        return default

    if isinstance(value, bool):
        return value

    if isinstance(value, str):
        return value.strip().lower() in (
            '1',
            'true',
            'yes',
            'si',
            'sí',
        )

    return bool(value)


def _read_field(record, field_name):
    if not record or not _field_exists(record, field_name):
        return None

    value = record[field_name]

    if hasattr(value, 'ids'):
        return value.ids

    return value


def _safe_write(record, vals, internal_warnings=None, context_label=''):
    written = {}

    if not record or not vals:
        return written

    if internal_warnings is None:
        internal_warnings = []

    for field_name, value in vals.items():

        if not _field_exists(record, field_name):
            internal_warnings.append(
                f"{context_label}: campo '{field_name}' no existe en modelo "
                f"'{record._name}', se omitió."
            )
            continue

        try:
            record.write({
                field_name: value,
            })
            written[field_name] = value
        except Exception as e:
            internal_warnings.append(
                f"{context_label}: no se pudo escribir '{field_name}' "
                f"con valor '{value}'. Error: {str(e)}"
            )

    return written


# ---------------------------------------------------------------------------
# Helpers de normalización de body
# ---------------------------------------------------------------------------

def _pick_value(body, *keys):
    for key in keys:
        if key in body:
            return body.get(key)
    return None


def _normalize_header(body):
    return {
        'custom_tes_code': _pick_value(
            body,
            'custom_tes_code',
            'CustomTesCode',
            'TesCode',
            'tes_code',
        ),
        'custom_tes_description': _pick_value(
            body,
            'custom_tes_description',
            'CustomTesDescription',
            'TesDescription',
            'tes_description',
        ),
        'custom_movement_type': _pick_value(
            body,
            'custom_movement_type',
            'CustomMovementType',
            'MovementType',
            'movement_type',
        ),
        'custom_active': _pick_value(
            body,
            'custom_active',
            'CustomActive',
            'Active',
            'active',
        ),
    }


def _normalize_tax_line(item):
    """
    Campos reales de custom_tes_tax_line:
    - custom_account_tax_id
    - custom_transfer_type
    - custom_sat_tax_code

    También permite búsqueda de account.tax por:
    - tax_name / name
    - custom_percentage / percentage / amount
    - custom_sat_tax_code
    """
    return {
        'custom_account_tax_id': _pick_value(
            item,
            'custom_account_tax_id',
            'account_tax_id',
            'tax_id',
            'CustomAccountTaxId',
            'AccountTaxId',
            'TaxId',
        ),
        'tax_name': _pick_value(
            item,
            'tax_name',
            'custom_tax_code',
            'CustomTaxCode',
            'TaxCode',
            'tax_code',
            'name',
            'tax',
        ),
        'custom_transfer_type': _pick_value(
            item,
            'custom_transfer_type',
            'CustomTransferType',
            'TransferType',
            'transfer_type',
        ),
        'custom_percentage': _pick_value(
            item,
            'custom_percentage',
            'CustomPercentage',
            'Percentage',
            'percentage',
            'amount',
        ),
        'custom_sat_tax_code': _pick_value(
            item,
            'custom_sat_tax_code',
            'CustomSatTaxCode',
            'SatTaxCode',
            'sat_tax_code',
        ),
        'custom_totvs_tax_code': _pick_value(
            item,
            'custom_totvs_tax_code',
            'CustomTotvsTaxCode',
            'TotvsTaxCode',
            'totvs_tax_code',
            'IMPUESTO',
            'Impuesto',
        ),
        'custom_totvs_tax_description': _pick_value(
            item,
            'custom_totvs_tax_description',
            'CustomTotvsTaxDescription',
            'TotvsTaxDescription',
            'totvs_tax_description',
            'IMP_DESCRI',
            'ImpDescri',
        ),
        'custom_totvs_account_code': _pick_value(
            item,
            'custom_totvs_account_code',
            'CustomTotvsAccountCode',
            'TotvsAccountCode',
            'totvs_account_code',
            'CUENTA',
            'Cuenta',
        ),
    }


def _normalize_payload(raw_body):
    """
    Permite:
    1) Body simple con encabezado + tax_lines
    2) Body lote con groups / grupos
    """
    groups = raw_body.get('groups') or raw_body.get('grupos')

    if groups is None:
        groups = [raw_body]

    normalized_groups = []

    for group_body in groups:
        header = _normalize_header(group_body)

        raw_lines = (
            group_body.get('tax_lines')
            or group_body.get('TaxLines')
            or group_body.get('lines')
            or group_body.get('items')
            or group_body.get('Items')
            or []
        )

        if not isinstance(raw_lines, list):
            raw_lines = []

        lines = [
            _normalize_tax_line(line)
            for line in raw_lines
        ]

        normalized_groups.append({
            'header': header,
            'lines': lines,
        })

    return normalized_groups


# ---------------------------------------------------------------------------
# Helpers de búsqueda
# ---------------------------------------------------------------------------

def _resolve_tes_group(env, custom_tes_code):
    if not custom_tes_code:
        return False

    TesGroup = env['custom.tes.group']

    if not _field_exists(TesGroup, 'custom_tes_code'):
        return False

    return TesGroup.search([
        ('custom_tes_code', '=', custom_tes_code),
    ], limit=1)


def _get_tax_company_domain(env):
    Tax = env['account.tax']

    if _field_exists(Tax, 'company_id'):
        return [
            '|',
            ('company_id', '=', False),
            ('company_id', '=', env.company.id),
        ]

    return []


def _resolve_native_tax(env, tax_line_payload):
    """
    Busca account.tax por prioridad:
    1. custom_account_tax_id / account_tax_id / tax_id
    2. tax_name / name
    3. custom_sat_tax_code si existe campo l10n_mx
    4. custom_percentage / amount
    """
    Tax = env['account.tax']

    account_tax_id = _to_int(tax_line_payload.get('custom_account_tax_id'))
    tax_name = (tax_line_payload.get('tax_name') or '').strip()
    sat_code = (tax_line_payload.get('custom_sat_tax_code') or '').strip()
    percentage = tax_line_payload.get('custom_percentage')

    company_domain = _get_tax_company_domain(env)

    # 1. ID directo
    if account_tax_id:
        tax = Tax.browse(account_tax_id)
        if tax.exists():
            return tax, 'custom_account_tax_id/id'

    # 2. Nombre
    if tax_name:
        tax = Tax.search(
            company_domain + [('name', '=', tax_name)],
            limit=1,
        )
        if tax:
            return tax, 'tax_name/name'

        tax = Tax.search(
            company_domain + [('name', 'ilike', tax_name)],
            limit=1,
        )
        if tax:
            return tax, 'tax_name/name ilike'

    # 3. Código SAT
    if sat_code:
        sat_field_candidates = [
            'l10n_mx_tax_type',
            'l10n_mx_edi_tax_type',
            'l10n_mx_edi_tax_code',
        ]

        for field_name in sat_field_candidates:
            if _field_exists(Tax, field_name):
                tax = Tax.search(
                    company_domain + [(field_name, '=', sat_code)],
                    limit=1,
                )
                if tax:
                    return tax, f'custom_sat_tax_code/{field_name}'

    # 4. Porcentaje
    if percentage not in (None, ''):
        amount = _to_float(percentage)

        tax = Tax.search(
            company_domain + [('amount', '=', amount)],
            limit=1,
        )
        if tax:
            return tax, 'custom_percentage/amount'

    return Tax.browse(), False


def _resolve_or_upsert_native_tax(env, tax_line_payload, internal_warnings, line_index):
    """
    Resuelve el account.tax de la línea y lo deja actualizado en Odoo.

    Prioridad:
    1. Si trae custom_totvs_tax_code + porcentaje, busca por la clave natural
       de TOTVS (company_id, type_tax_use, custom_totvs_tax_code,
       custom_totvs_transfer_type, amount) — la misma que declara
       _custom_totvs_tax_unique en account.tax. Si hay match, actualiza los
       campos descriptivos custom_totvs_* y lo retorna como 'matched'.
    2. Si no hay match ahí, cae a la búsqueda legacy por id/nombre/código
       SAT/porcentaje (_resolve_native_tax). Si hay match, también actualiza
       los campos descriptivos custom_totvs_* y lo retorna como 'updated'.
    3. Si tampoco hay match en ningún lado, crea un account.tax nuevo con los
       datos recibidos ('created'). Type_tax_use y amount_type se asumen
       'sale'/'percent' por default ya que TOTVS no los manda en este
       endpoint.

    Retorna (tax, found_by, operation).
    """
    Tax = env['account.tax']

    totvs_tax_code = (tax_line_payload.get('custom_totvs_tax_code') or '').strip()
    transfer_type = tax_line_payload.get('custom_transfer_type') or False
    percentage = tax_line_payload.get('custom_percentage')
    amount = _to_float(percentage, default=0.0) if percentage not in (None, '') else False
    type_tax_use = 'sale'
    company_id = env.company.id

    descriptive_vals = {}

    if _field_exists(Tax, 'custom_totvs_tax_code') and totvs_tax_code:
        descriptive_vals['custom_totvs_tax_code'] = totvs_tax_code

    if (
        _field_exists(Tax, 'custom_totvs_tax_description')
        and tax_line_payload.get('custom_totvs_tax_description')
    ):
        descriptive_vals['custom_totvs_tax_description'] = (
            tax_line_payload['custom_totvs_tax_description']
        )

    if (
        _field_exists(Tax, 'custom_totvs_account_code')
        and tax_line_payload.get('custom_totvs_account_code')
    ):
        descriptive_vals['custom_totvs_account_code'] = (
            tax_line_payload['custom_totvs_account_code']
        )

    if _field_exists(Tax, 'custom_totvs_transfer_type') and transfer_type:
        descriptive_vals['custom_totvs_transfer_type'] = transfer_type

    if (
        _field_exists(Tax, 'custom_totvs_sat_tax_code')
        and tax_line_payload.get('custom_sat_tax_code')
    ):
        descriptive_vals['custom_totvs_sat_tax_code'] = (
            tax_line_payload['custom_sat_tax_code']
        )

    if totvs_tax_code and amount is not False and _field_exists(Tax, 'custom_totvs_tax_code'):
        tax = Tax.search([
            ('company_id', '=', company_id),
            ('type_tax_use', '=', type_tax_use),
            ('custom_totvs_tax_code', '=', totvs_tax_code),
            ('custom_totvs_transfer_type', '=', transfer_type),
            ('amount', '=', amount),
        ], limit=1)

        if tax:
            if descriptive_vals:
                _safe_write(
                    tax,
                    descriptive_vals,
                    internal_warnings,
                    context_label=(
                        f"Línea índice {line_index} / account.tax {tax.id}"
                    ),
                )
            return tax, 'custom_totvs_tax_code/natural_key', 'matched'

    legacy_tax, legacy_found_by = _resolve_native_tax(env, tax_line_payload)

    if legacy_tax:
        if descriptive_vals:
            _safe_write(
                legacy_tax,
                descriptive_vals,
                internal_warnings,
                context_label=(
                    f"Línea índice {line_index} / account.tax {legacy_tax.id}"
                ),
            )
            return legacy_tax, legacy_found_by, 'updated'
        return legacy_tax, legacy_found_by, 'matched'

    name = (
        (tax_line_payload.get('tax_name') or '').strip()
        or (tax_line_payload.get('custom_totvs_tax_description') or '').strip()
        or totvs_tax_code
    )

    if not name:
        internal_warnings.append(
            f"Línea índice {line_index}: no se pudo crear account.tax nuevo, "
            f"falta nombre (tax_name / custom_totvs_tax_description / "
            f"custom_totvs_tax_code)."
        )
        return Tax.browse(), False, 'skipped'

    create_vals = {
        'name': name,
        'amount': amount if amount is not False else 0.0,
        'amount_type': 'percent',
        'type_tax_use': type_tax_use,
        'company_id': company_id,
    }
    create_vals.update(descriptive_vals)

    try:
        new_tax = Tax.create(create_vals)
        return new_tax, 'created_from_totvs_payload', 'created'
    except Exception as e:
        internal_warnings.append(
            f"Línea índice {line_index}: no se pudo crear account.tax. "
            f"Vals={create_vals}. Error: {str(e)}"
        )
        return Tax.browse(), False, 'skipped'


# ---------------------------------------------------------------------------
# Helpers de creación/actualización
# ---------------------------------------------------------------------------

def _prepare_header_vals(header_payload):
    vals = {}

    if header_payload.get('custom_tes_code') not in (None, ''):
        vals['custom_tes_code'] = str(
            header_payload['custom_tes_code']
        ).strip()

    if header_payload.get('custom_tes_description') not in (None, ''):
        vals['custom_tes_description'] = header_payload[
            'custom_tes_description'
        ]

    if header_payload.get('custom_movement_type') not in (None, ''):
        vals['custom_movement_type'] = header_payload[
            'custom_movement_type'
        ]

    if (
        'custom_active' in header_payload
        and header_payload['custom_active'] is not None
    ):
        vals['custom_active'] = _to_bool(
            header_payload['custom_active']
        )

    return vals


def _prepare_tax_line_vals(
    env, line_payload, tes_group_id, internal_warnings, line_index, tax_stats,
):
    """
    Prepara valores para custom_tes_tax_line.

    custom_account_tax_id es obligatorio. Si no se encuentra ni se puede
    crear un account.tax, la línea se omite.
    """
    TaxLine = env['custom.tes.tax.line']

    vals = {
        'custom_tes_group_id': tes_group_id,
    }

    if (
        _field_exists(TaxLine, 'custom_transfer_type')
        and line_payload.get('custom_transfer_type') not in (None, '')
    ):
        vals['custom_transfer_type'] = line_payload[
            'custom_transfer_type'
        ]

    if (
        _field_exists(TaxLine, 'custom_sat_tax_code')
        and line_payload.get('custom_sat_tax_code') not in (None, '')
    ):
        vals['custom_sat_tax_code'] = str(
            line_payload['custom_sat_tax_code']
        ).strip()

    native_tax, found_by, operation = _resolve_or_upsert_native_tax(
        env,
        line_payload,
        internal_warnings,
        line_index,
    )

    tax_stats[operation] = tax_stats.get(operation, 0) + 1

    if not native_tax:
        internal_warnings.append(
            f"Línea índice {line_index}: omitida porque no se encontró ni se "
            f"pudo crear account.tax."
        )
        return None

    vals['custom_account_tax_id'] = native_tax.id

    return vals


def _process_tax_lines(env, tes_group, lines_payload, internal_warnings, tax_stats):
    TaxLine = env['custom.tes.tax.line']

    if not _field_exists(TaxLine, 'custom_tes_group_id'):
        internal_warnings.append(
            "custom_tes_tax_line no tiene campo 'custom_tes_group_id'."
        )
        return []

    if not _field_exists(TaxLine, 'custom_account_tax_id'):
        internal_warnings.append(
            "custom_tes_tax_line no tiene campo obligatorio 'custom_account_tax_id'."
        )
        return []

    existing_lines = TaxLine.search([
        ('custom_tes_group_id', '=', tes_group.id),
    ])

    if existing_lines:
        try:
            existing_lines.unlink()
        except Exception as e:
            internal_warnings.append(
                f"No se pudieron eliminar líneas previas del grupo: {str(e)}"
            )

    created_lines = []

    for idx, line_payload in enumerate(lines_payload):
        vals = _prepare_tax_line_vals(
            env,
            line_payload,
            tes_group.id,
            internal_warnings,
            idx,
            tax_stats,
        )

        if vals is None:
            continue

        try:
            new_line = TaxLine.create(vals)
            created_lines.append(new_line)
        except Exception as e:
            internal_warnings.append(
                f"Línea índice {idx}: no se pudo crear custom_tes_tax_line. "
                f"Vals={vals}. Error: {str(e)}"
            )

    return created_lines


def _read_tax_line(line):
    return {
        'id': line.id,
        'custom_tes_group_id': _read_field(
            line,
            'custom_tes_group_id',
        ),
        'custom_account_tax_id': _read_field(
            line,
            'custom_account_tax_id',
        ),
        'custom_transfer_type': _read_field(
            line,
            'custom_transfer_type',
        ),
        'custom_sat_tax_code': _read_field(
            line,
            'custom_sat_tax_code',
        ),
        'custom_tax_name': _read_field(
            line,
            'custom_tax_name',
        ),
        'custom_tax_amount': _read_field(
            line,
            'custom_tax_amount',
        ),
    }


def _read_tes_group(tes_group, lines):
    return {
        'id': tes_group.id,
        'custom_tes_code': _read_field(
            tes_group,
            'custom_tes_code',
        ),
        'custom_tes_description': _read_field(
            tes_group,
            'custom_tes_description',
        ),
        'custom_movement_type': _read_field(
            tes_group,
            'custom_movement_type',
        ),
        'custom_active': _read_field(
            tes_group,
            'custom_active',
        ),
        'tax_lines': [
            _read_tax_line(line)
            for line in lines
        ],
    }


# ---------------------------------------------------------------------------
# Controller — Endpoint (34) Tipos Entrada/Salida TES
# ---------------------------------------------------------------------------

class EntryExitTaxGroupController(http.Controller):

    @http.route(
        '/api/v1/custom/entry-exit-tax-group',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def entry_exit_tax_group(self, **_kwargs):

        # ── 1. Autenticación ────────────────────────────────────────────────
        user_id = _authenticate()

        if not user_id:
            response_data = _err_payload(
                'API Key inválida o no proporcionada'
            )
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
            response_data = _err_payload(
                'El cuerpo de la solicitud no es JSON válido'
            )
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

        groups_payload = _normalize_payload(raw_body)

        if not groups_payload:
            response_data = _err_payload(
                "El body debe contener al menos un grupo TES"
            )
            _create_api_log(
                payload=raw_body,
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        try:
            env = request.env(user=user_id)

            if not _model_exists(env, 'custom.tes.group'):
                response_data = _err_payload(
                    "El modelo 'custom_tes_group' no existe en esta base de datos."
                )
                _create_api_log(
                    payload=raw_body,
                    response_data=response_data,
                    user_id=user_id,
                )
                return _json(response_data, status=400)

            if not _model_exists(env, 'custom.tes.tax.line'):
                response_data = _err_payload(
                    "El modelo 'custom_tes_tax_line' no existe en esta base de datos."
                )
                _create_api_log(
                    payload=raw_body,
                    response_data=response_data,
                    user_id=user_id,
                )
                return _json(response_data, status=400)

            results = []
            internal_warnings = []
            groups_created = 0
            groups_updated = 0
            tax_lines_created = 0
            tax_stats = {}

            for idx, group_payload in enumerate(groups_payload):
                header = group_payload['header']
                lines_payload = group_payload['lines']

                if not header.get('custom_tes_code'):
                    response_data = _err_payload(
                        f"Grupo índice {idx}: el campo custom_tes_code es obligatorio"
                    )
                    _create_api_log(
                        payload=raw_body,
                        response_data=response_data,
                        user_id=user_id,
                    )
                    return _json(response_data, status=400)

                tes_group = _resolve_tes_group(
                    env,
                    header.get('custom_tes_code'),
                )

                header_vals = _prepare_header_vals(header)

                if tes_group:
                    written_fields = _safe_write(
                        tes_group,
                        header_vals,
                        internal_warnings,
                        context_label=(
                            f"Grupo índice {idx} / custom_tes_group {tes_group.id}"
                        ),
                    )
                    operation = 'updated'
                    groups_updated += 1
                else:
                    try:
                        tes_group = env['custom.tes.group'].create(
                            header_vals
                        )
                        written_fields = header_vals
                        operation = 'created'
                        groups_created += 1
                    except Exception as e:
                        response_data = _err_payload(
                            f"Grupo índice {idx}: no se pudo crear custom_tes_group. "
                            f"Error: {str(e)}"
                        )
                        _create_api_log(
                            payload=raw_body,
                            response_data=response_data,
                            user_id=user_id,
                        )
                        return _json(response_data, status=500)

                created_lines = _process_tax_lines(
                    env,
                    tes_group,
                    lines_payload,
                    internal_warnings,
                    tax_stats,
                )

                tax_lines_created += len(created_lines)

                result = {
                    'group_index': idx,
                    'operation': operation,
                    'written_fields': written_fields,
                    'tes_group': _read_tes_group(
                        tes_group,
                        created_lines,
                    ),
                    'tax_lines_received': len(lines_payload),
                    'tax_lines_created': len(created_lines),
                }

                results.append(result)

                _logger.info(
                    'Custom API INT-034-TES: custom_tes_group id=%s operation=%s lines=%s',
                    tes_group.id,
                    operation,
                    len(created_lines),
                )

            # Log interno de warnings, pero no se regresan en el response.
            if internal_warnings:
                _logger.warning(
                    'Custom API INT-034-TES: warnings internos: %s',
                    internal_warnings,
                )

            response_data = _ok_payload({
                'groups_processed': len(results),
                'groups_created': groups_created,
                'groups_updated': groups_updated,
                'tax_lines_created': tax_lines_created,
                'native_taxes_created': tax_stats.get('created', 0),
                'native_taxes_updated': tax_stats.get('updated', 0),
                'native_taxes_matched': tax_stats.get('matched', 0),
                'results': results,
            })

            _create_api_log(
                payload=raw_body,
                response_data=response_data,
                user_id=user_id,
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
                'Custom API INT-034-TES: error en entry_exit_tax_group - %s',
                str(e),
            )
            response_data = _err_payload(f'Error interno: {str(e)}')
            _create_api_log(
                payload=raw_body,
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=500)