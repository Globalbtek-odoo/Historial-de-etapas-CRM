import json
import logging
import urllib.parse

from odoo import http
from odoo.http import request
from odoo.addons.api.services.partner_code import find_partner_by_code, partner_totvs_code

_logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers generales
# ---------------------------------------------------------------------------

def _get_api_key():
    auth = request.httprequest.headers.get('Authorization', '')

    if auth.startswith('Bearer '):
        return auth[7:]

    return request.httprequest.headers.get('X-API-Key', '')


def _authenticate():
    api_key = _get_api_key()

    if not api_key:
        _logger.debug('Custom API: no API key provided')
        return None

    try:
        uid = request.env['res.users.apikeys']._check_credentials(
            scope='json',
            key=api_key,
        )

        if uid:
            _logger.debug('Custom API: user %s authenticated successfully', uid)

        return uid

    except Exception as e:
        _logger.warning('Custom API: authentication failed - %s', str(e))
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
    Inserta log en custom.log si el modelo existe.
    Si falla el log, no rompe la API.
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
        _logger.warning('Custom API: error creating custom.log - %s', str(e))


_IDODOO_BODY_KEYS = ('idodoo', 'IDODOO', 'id_odoo', 'IdOdoo')


def _find_idodoo_key(body):
    for key in _IDODOO_BODY_KEYS:
        if key in body:
            return key
    return None


# ---------------------------------------------------------------------------
# Helpers de resolución
# ---------------------------------------------------------------------------

def _resolve_partner(env, partner_ref):
    """
    Retorna ID de res.partner por ref.
    En este endpoint, customer_code corresponde a res.partner.custom_customer_code.
    """

    if not partner_ref:
        return False

    partner = find_partner_by_code(env['res.partner'], partner_ref)

    return partner.id if partner else False


def _resolve_user(env, login):
    """
    Retorna ID de res.users por login.
    """

    if not login:
        return False

    user = env['res.users'].search([('login', '=', login)], limit=1)

    return user.id if user else False


def _resolve_company(env, company_code):
    """
    Retorna ID de res.company a partir del RFC (vat) o, si no hay match, del nombre.
    """

    if not company_code:
        return False

    Company = env['res.company']
    # TOTVS envía el RFC de la compañía (ej. DCE100226632) como company_code;
    # se busca primero por vat y, si no hay match, por nombre (compatibilidad).
    company = Company.search([('vat', '=', company_code)], limit=1)
    if not company:
        company = Company.search([('name', '=', company_code)], limit=1)

    return company.id if company else False


def _resolve_project_tags(env, tag_names):
    """
    Retorna IDs de project.tags por nombre.
    Crea la etiqueta si no existe.
    """

    if not tag_names or not isinstance(tag_names, list):
        return []

    try:
        Tag = env['project.tags']
    except Exception:
        return []

    ids = []

    for name in tag_names:
        name = (name or '').strip()

        if not name:
            continue

        tag = Tag.search([('name', '=', name)], limit=1)

        if not tag:
            tag = Tag.create({'name': name})

        ids.append(tag.id)

    return ids


def _fmt_dt(dt):
    if not dt:
        return None

    return dt.strftime('%Y-%m-%dT%H:%M:%S') + '-06:00'


def _fmt_date(d):
    if not d:
        return None

    return d.strftime('%Y-%m-%d')


def _format_project(project, fallback_project_code=None):
    """
    Serializa project.project a la estructura esperada por el API.
    """

    data = {
        'idodoo': project.id,
        'project_name': project.name or None,
        'customer_code': partner_totvs_code(project.partner_id) if project.partner_id else None,
        'customer_name': project.partner_id.name if project.partner_id else None,
        'responsible_user_login': project.user_id.login if project.user_id else None,
        'company_code': project.company_id.name if project.company_id else None,
        'start_date': _fmt_date(project.date_start) if 'date_start' in project._fields else None,
        'end_date': _fmt_date(project.date) if 'date' in project._fields else None,
        'tags': [tag.name for tag in project.tag_ids] if 'tag_ids' in project._fields else [],
        'task_names': [task.name for task in project.task_ids] if 'task_ids' in project._fields else [],
        'allocated_hours': project.allocated_hours if 'allocated_hours' in project._fields else None,
        'custom_project_code': project.custom_project_code
        if 'custom_project_code' in project._fields
        else fallback_project_code,
        'create_date': _fmt_dt(project.create_date),
        'write_date': _fmt_dt(project.write_date),
    }

    if 'custom_project_type' in project._fields:
        data['custom_project_type'] = project.custom_project_type or None
    if 'custom_estimated_amount' in project._fields:
        data['custom_estimated_amount'] = project.custom_estimated_amount
    if 'custom_estimated_close_date' in project._fields:
        data['custom_estimated_close_date'] = _fmt_date(project.custom_estimated_close_date)
    if 'custom_sales_probability' in project._fields:
        data['custom_sales_probability'] = project.custom_sales_probability
    if 'custom_project_status_by_quote' in project._fields:
        data['custom_project_status_by_quote'] = project.custom_project_status_by_quote or None
    if 'custom_no_movement_days' in project._fields:
        data['custom_no_movement_days'] = project.custom_no_movement_days
    if 'custom_installation_required' in project._fields:
        data['custom_installation_required'] = project.custom_installation_required
    if 'custom_government_project' in project._fields:
        data['custom_government_project'] = project.custom_government_project
    if 'custom_required_documents_status' in project._fields:
        data['custom_required_documents_status'] = project.custom_required_documents_status or None
    if 'custom_technical_documents_status' in project._fields:
        data['custom_technical_documents_status'] = project.custom_technical_documents_status or None
    if 'custom_forecast_amount' in project._fields:
        data['custom_forecast_amount'] = project.custom_forecast_amount
    if 'custom_weighted_forecast_amount' in project._fields:
        data['custom_weighted_forecast_amount'] = project.custom_weighted_forecast_amount
    if 'custom_customer_satisfaction_status' in project._fields:
        data['custom_customer_satisfaction_status'] = project.custom_customer_satisfaction_status or None
    if 'custom_incident_reported' in project._fields:
        data['custom_incident_reported'] = project.custom_incident_reported

    return data


def _find_project_by_code_or_name(env, project_code=None, project_name=None):
   
    Project = env['project.project']

    if project_code and 'custom_project_code' in Project._fields:
        project = Project.search([('custom_project_code', '=', project_code)], limit=1)
        if project:
            return project

    if project_code:
        project = Project.search([('name', '=', project_code)], limit=1)
        if project:
            return project

    if project_name:
        project = Project.search([('name', '=', project_name)], limit=1)
        if project:
            return project

    return Project.browse()


def _add_custom_project_vals(Project, vals, body):
    for field_name in (
        'custom_project_type',
        'custom_project_status_by_quote',
        'custom_required_documents_status',
        'custom_technical_documents_status',
        'custom_customer_satisfaction_status',
    ):
        if field_name in body and field_name in Project._fields:
            vals[field_name] = body[field_name] or False

    for field_name in (
        'custom_estimated_amount',
        'custom_sales_probability',
        'custom_forecast_amount',
        'custom_weighted_forecast_amount',
    ):
        if field_name in body and field_name in Project._fields:
            vals[field_name] = (
                float(body[field_name])
                if body[field_name] not in (None, '')
                else False
            )

    if 'custom_no_movement_days' in body and 'custom_no_movement_days' in Project._fields:
        vals['custom_no_movement_days'] = (
            int(body['custom_no_movement_days'])
            if body['custom_no_movement_days'] not in (None, '')
            else False
        )

    for field_name in (
        'custom_installation_required',
        'custom_government_project',
        'custom_incident_reported',
    ):
        if field_name in body and field_name in Project._fields:
            vals[field_name] = bool(body[field_name])

    if (
        'custom_estimated_close_date' in body
        and 'custom_estimated_close_date' in Project._fields
    ):
        vals['custom_estimated_close_date'] = body.get('custom_estimated_close_date') or False


# ---------------------------------------------------------------------------
# Controller
# ---------------------------------------------------------------------------

class ProjectController(http.Controller):

    # -----------------------------------------------------------------------
    # POST /api/v1/custom/project — upsert real en project.project
    # -----------------------------------------------------------------------

    @http.route(
        '/api/v1/custom/project',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def upsert_project(self, **_kwargs):
        user_id = _authenticate()

        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(
                payload={},
                response_data=response_data,
                user_id=False,
            )
            return _json(response_data, status=401)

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

        project_name = (body.get('project_name') or '').strip()
        project_code = (body.get('custom_project_code') or '').strip()
        customer_code = (body.get('customer_code') or '').strip()

        if not project_code:
            response_data = _err_payload("El campo 'custom_project_code' es obligatorio")
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=400)

        if not project_name:
            response_data = _err_payload("El campo 'project_name' es obligatorio")
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=400)

        if not customer_code:
            response_data = _err_payload("El campo 'customer_code' es obligatorio")
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=400)

        idodoo_key = _find_idodoo_key(body)
        if idodoo_key is not None:
            response_data = _err_payload(
                "El campo '%s' no debe enviarse al crear un proyecto (POST); Odoo asigna el "
                "idodoo internamente. Use PUT con 'idodoo' para actualizar un proyecto existente."
                % idodoo_key
            )
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=422)

        try:
            env = request.env(user=user_id)
            Project = env['project.project']

            partner_id = _resolve_partner(env, customer_code)

            if not partner_id:
                response_data = _err_payload(
                    f"No se encontró ningún cliente con customer_code '{customer_code}'"
                )
                _create_api_log(payload=body, response_data=response_data, user_id=user_id)
                return _json(response_data, status=422)

            responsible_user_id = _resolve_user(env, body.get('responsible_user_login'))
            company_id = _resolve_company(env, body.get('company_code'))
            tag_ids = _resolve_project_tags(env, body.get('tags'))

            vals = {
                'name': project_name,
                'partner_id': partner_id,
            }

            if 'custom_project_code' in Project._fields:
                vals['custom_project_code'] = project_code

            if responsible_user_id and 'user_id' in Project._fields:
                vals['user_id'] = responsible_user_id

            if company_id and 'company_id' in Project._fields:
                vals['company_id'] = company_id

            if 'start_date' in body and 'date_start' in Project._fields:
                vals['date_start'] = body.get('start_date') or False

            if 'end_date' in body and 'date' in Project._fields:
                vals['date'] = body.get('end_date') or False

            if 'allocated_hours' in body and 'allocated_hours' in Project._fields:
                vals['allocated_hours'] = float(body.get('allocated_hours') or 0.0)

            if 'active' in body and 'active' in Project._fields:
                vals['active'] = bool(body.get('active'))

            if 'tags' in body and 'tag_ids' in Project._fields:
                vals['tag_ids'] = [(6, 0, tag_ids)]

            _add_custom_project_vals(Project, vals, body)

            existing = _find_project_by_code_or_name(
                env,
                project_code=project_code,
                project_name=project_name,
            )

            if existing:
                existing.write(vals)
                project = existing
                _logger.info(
                    'Custom API: proyecto actualizado id=%s code=%s',
                    project.id,
                    project_code,
                )
            else:
                project = Project.create(vals)
                _logger.info(
                    'Custom API: proyecto creado id=%s code=%s',
                    project.id,
                    project_code,
                )

            # Crear tareas si vienen en task_names.
            if 'task_names' in body and isinstance(body.get('task_names'), list):
                Task = env['project.task']

                for task_name in body.get('task_names'):
                    task_name = (task_name or '').strip()

                    if not task_name:
                        continue

                    existing_task = Task.search([
                        ('project_id', '=', project.id),
                        ('name', '=', task_name),
                    ], limit=1)

                    if not existing_task:
                        Task.create({
                            'name': task_name,
                            'project_id': project.id,
                            'partner_id': partner_id,
                        })

            data = _format_project(project, fallback_project_code=project_code)
            response_data = _ok_payload(data)

            _create_api_log(payload=body, response_data=response_data, user_id=user_id)

            return _json(response_data, status=200)

        except Exception as e:
            _logger.exception('Custom API: error en upsert_project - %s', str(e))
            response_data = _err_payload(f'Error interno: {str(e)}')
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=500)

    # -----------------------------------------------------------------------
    # GET /api/v1/custom/project — listado real simple
    # -----------------------------------------------------------------------

    @http.route(
        '/api/v1/custom/project',
        type='http',
        auth='none',
        methods=['GET'],
        csrf=False,
        cors='*',
    )
    def list_projects(self, **_kwargs):
        user_id = _authenticate()

        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(
                payload={'params': dict(request.httprequest.args)},
                response_data=response_data,
                user_id=False,
            )
            return _json(response_data, status=401)

        try:
            env = request.env(user=user_id)
            Project = env['project.project']
            params = request.httprequest.args

            domain = []

            project_code = params.get('custom_project_code')
            project_name = params.get('project_name')
            customer_code = params.get('customer_code')
            responsible_user_login = params.get('responsible_user_login')
            company_code = params.get('company_code')

            if project_code and 'custom_project_code' in Project._fields:
                domain.append(('custom_project_code', '=', project_code))

            if project_name:
                domain.append(('name', 'ilike', project_name))

            if customer_code:
                partner_id = _resolve_partner(env, customer_code)

                if partner_id:
                    domain.append(('partner_id', '=', partner_id))
                else:
                    response_data = _ok_payload([])
                    _create_api_log(
                        payload={'params': dict(params)},
                        response_data=response_data,
                        user_id=user_id,
                    )
                    return _json(response_data, status=200)

            if responsible_user_login:
                responsible_user_id = _resolve_user(env, responsible_user_login)

                if responsible_user_id:
                    domain.append(('user_id', '=', responsible_user_id))
                else:
                    response_data = _ok_payload([])
                    _create_api_log(
                        payload={'params': dict(params)},
                        response_data=response_data,
                        user_id=user_id,
                    )
                    return _json(response_data, status=200)

            if company_code:
                company_id = _resolve_company(env, company_code)

                if company_id:
                    domain.append(('company_id', '=', company_id))
                else:
                    response_data = _ok_payload([])
                    _create_api_log(
                        payload={'params': dict(params)},
                        response_data=response_data,
                        user_id=user_id,
                    )
                    return _json(response_data, status=200)

            projects = Project.search(domain, limit=100)

            data = [
                _format_project(
                    project,
                    fallback_project_code=project_code,
                )
                for project in projects
            ]

            response_data = _ok_payload(data)

            _create_api_log(
                payload={'params': dict(params)},
                response_data=response_data,
                user_id=user_id,
            )

            return _json(response_data, status=200)

        except Exception as e:
            _logger.exception('Custom API: error en list_projects - %s', str(e))
            response_data = _err_payload(f'Error interno: {str(e)}')
            _create_api_log(
                payload={'params': dict(request.httprequest.args)},
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=500)

    # -----------------------------------------------------------------------
    # PUT /api/v1/custom/project/{project_code} — update real en project.project
    # -----------------------------------------------------------------------

    @http.route(
        '/api/v1/custom/project/<string:project_code>',
        type='http',
        auth='none',
        methods=['PUT'],
        csrf=False,
        cors='*',
    )
    def update_project(self, project_code, **_kwargs):
        user_id = _authenticate()

        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(
                payload={'project_code': project_code},
                response_data=response_data,
                user_id=False,
            )
            return _json(response_data, status=401)

        try:
            body = json.loads(request.httprequest.data or '{}')
        except json.JSONDecodeError:
            response_data = _err_payload('El cuerpo de la solicitud no es JSON válido')
            _create_api_log(
                payload={
                    'project_code': project_code,
                    'raw_body': (request.httprequest.data or b'').decode(
                        'utf-8',
                        errors='ignore',
                    ),
                },
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        code = urllib.parse.unquote(project_code or '').strip()

        if not code:
            response_data = _err_payload("El parámetro 'project_code' es obligatorio")
            _create_api_log(
                payload={'project_code': project_code, 'body': body},
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        if (
            'custom_project_code' in body
            and body.get('custom_project_code')
            and body.get('custom_project_code') != code
        ):
            response_data = _err_payload(
                "El campo 'custom_project_code' del body no debe ser diferente al project_code de la URL"
            )
            _create_api_log(
                payload={'project_code': code, 'body': body},
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        try:
            env = request.env(user=user_id)
            Project = env['project.project']

            project = _find_project_by_code_or_name(
                env,
                project_code=code,
                project_name=None,
            )

            if not project:
                response_data = _err_payload(
                    f"No se encontró ningún proyecto con custom_project_code '{code}'"
                )
                _create_api_log(
                    payload={'project_code': code, 'body': body},
                    response_data=response_data,
                    user_id=user_id,
                )
                return _json(response_data, status=404)

            idodoo_key = _find_idodoo_key(body)
            if idodoo_key is not None and body.get(idodoo_key) not in (None, ''):
                try:
                    idodoo_value = int(body.get(idodoo_key))
                except (TypeError, ValueError):
                    response_data = _err_payload("El campo '%s' debe ser numérico" % idodoo_key)
                    _create_api_log(
                        payload={'project_code': code, 'body': body},
                        response_data=response_data,
                        user_id=user_id,
                    )
                    return _json(response_data, status=422)
                if idodoo_value != project.id:
                    response_data = _err_payload(
                        "El '%s' recibido (%s) no corresponde al proyecto localizado por "
                        "project_code '%s' (idodoo real: %s)"
                        % (idodoo_key, idodoo_value, code, project.id)
                    )
                    _create_api_log(
                        payload={'project_code': code, 'body': body},
                        response_data=response_data,
                        user_id=user_id,
                    )
                    return _json(response_data, status=422)

            vals = {}

            if 'project_name' in body:
                project_name = (body.get('project_name') or '').strip()

                if not project_name:
                    response_data = _err_payload("El campo 'project_name' no puede ir vacío")
                    _create_api_log(
                        payload={'project_code': code, 'body': body},
                        response_data=response_data,
                        user_id=user_id,
                    )
                    return _json(response_data, status=400)

                vals['name'] = project_name

            if 'custom_project_code' in body and 'custom_project_code' in Project._fields:
                vals['custom_project_code'] = code

            if 'customer_code' in body:
                customer_code = (body.get('customer_code') or '').strip()
                partner_id = _resolve_partner(env, customer_code)

                if customer_code and not partner_id:
                    response_data = _err_payload(
                        f"No se encontró ningún cliente con customer_code '{customer_code}'"
                    )
                    _create_api_log(
                        payload={'project_code': code, 'body': body},
                        response_data=response_data,
                        user_id=user_id,
                    )
                    return _json(response_data, status=422)

                vals['partner_id'] = partner_id or False

            if 'responsible_user_login' in body and 'user_id' in Project._fields:
                responsible_user_id = _resolve_user(env, body.get('responsible_user_login'))
                vals['user_id'] = responsible_user_id or False

            if 'company_code' in body and 'company_id' in Project._fields:
                company_id = _resolve_company(env, body.get('company_code'))
                vals['company_id'] = company_id or False

            if 'start_date' in body and 'date_start' in Project._fields:
                vals['date_start'] = body.get('start_date') or False

            if 'end_date' in body and 'date' in Project._fields:
                vals['date'] = body.get('end_date') or False

            if 'allocated_hours' in body and 'allocated_hours' in Project._fields:
                vals['allocated_hours'] = float(body.get('allocated_hours') or 0.0)

            if 'active' in body and 'active' in Project._fields:
                vals['active'] = bool(body.get('active'))

            if 'tags' in body and 'tag_ids' in Project._fields:
                tag_ids = _resolve_project_tags(env, body.get('tags'))
                vals['tag_ids'] = [(6, 0, tag_ids)]

            _add_custom_project_vals(Project, vals, body)

            if not vals and 'task_names' not in body:
                response_data = _err_payload('No se recibió ningún campo válido para actualizar')
                _create_api_log(
                    payload={'project_code': code, 'body': body},
                    response_data=response_data,
                    user_id=user_id,
                )
                return _json(response_data, status=400)

            if vals:
                project.write(vals)

            if 'task_names' in body and isinstance(body.get('task_names'), list):
                Task = env['project.task']
                partner_id = project.partner_id.id if project.partner_id else False

                for task_name in body.get('task_names'):
                    task_name = (task_name or '').strip()

                    if not task_name:
                        continue

                    existing_task = Task.search([
                        ('project_id', '=', project.id),
                        ('name', '=', task_name),
                    ], limit=1)

                    if not existing_task:
                        Task.create({
                            'name': task_name,
                            'project_id': project.id,
                            'partner_id': partner_id,
                        })

            _logger.info(
                'Custom API: proyecto actualizado por PUT id=%s code=%s',
                project.id,
                code,
            )

            data = _format_project(project, fallback_project_code=code)
            response_data = _ok_payload(data)

            _create_api_log(
                payload={'project_code': code, 'body': body},
                response_data=response_data,
                user_id=user_id,
            )

            return _json(response_data, status=200)

        except Exception as e:
            _logger.exception('Custom API: error en update_project - %s', str(e))
            response_data = _err_payload(f'Error interno: {str(e)}')
            _create_api_log(
                payload={'project_code': code, 'body': body},
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=500)
