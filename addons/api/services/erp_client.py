import logging
import os
import random
import time
import urllib.request
import urllib.error
import json as _json_lib
from urllib.parse import urlsplit
from markupsafe import Markup
from odoo.exceptions import UserError


_logger = logging.getLogger(__name__)


def _load_dotenv():
    """
    Carga variables desde el .env en la raíz del repo (si existe) sin pisar
    variables ya presentes en el entorno real del proceso (las configuradas
    directamente en Odoo.sh siempre ganan). No agrega dependencias externas
    (no usa python-dotenv), solo un parser simple de KEY=VALUE.
    """
    env_path = os.path.abspath(
        os.path.join(os.path.dirname(__file__), '..', '..', '..', '.env')
    )

    if not os.path.isfile(env_path):
        return

    try:
        with open(env_path, encoding='utf-8') as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith('#') or '=' not in line:
                    continue
                key, _, value = line.partition('=')
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                os.environ.setdefault(key, value)
    except Exception as exc:
        _logger.warning('erp_client: no se pudo leer .env en %s: %s', env_path, exc)


_load_dotenv()

# Odoo.sh no tiene un panel genérico de "Environment Variables" para código
# custom (a diferencia de Heroku/Vercel). La fuente de verdad para
# credenciales/toggles es System Parameters (Ajustes > Técnico > Parámetros
# del sistema), configurable 100% desde la UI de Odoo sin acceso a infra.
# Como fallback (útil en tests o llamadas sin `env` a mano) se usa .env /
# variables de entorno del proceso.
_ICP_CONFIG = {
    # nombre lógico: (clave ir.config_parameter, env var fallback, default)
    'mock_mode': ('totvs_middleware.mock_mode', 'ERP_MOCK_MODE', 'true'),
    'middleware_user': ('totvs_middleware.user', 'MIDDLEWARE_USER', 'Odoo'),
    'middleware_password': ('totvs_middleware.password', 'MIDDLEWARE_PASSWORD', 'Odoo#123'),
}

# Tenant confirmado por TOTVS para esta instancia ("<grupo>,<sucursal>"). Es
# el mismo valor para el placeholder 02,0101/02,0101 de las URLs del
# middleware (conn 39/40/35/36/42/43) y para el header `tenantid` de Avalanz
# (conn 15) — ya no depende de System Parameters ni de variables de entorno.
TOTVS_TENANT_ID = '02,0101'


def _get_config(name, env=None):
    """
    Resuelve un valor de configuración en este orden: System Parameter
    (si hay `env`, un odoo.api.Environment) → variable de entorno/.env →
    default hardcodeado. `env` normalmente llega como `record.env` desde
    call_erp()/call_conn_15_credit_check().
    """
    icp_key, envvar, default = _ICP_CONFIG[name]

    if env is not None:
        try:
            value = env['ir.config_parameter'].sudo().get_param(icp_key)
        except Exception:
            value = None
        if value not in (None, False, ''):
            return value

    value = os.environ.get(envvar)
    if value not in (None, ''):
        return value

    return default

def get_middleware_tenant_id(env=None):
    return TOTVS_TENANT_ID

def is_mock_mode(env=None):
    return str(_get_config('mock_mode', env)).strip().lower() not in ('false', '0', 'no')


MOCK_SUCCESS_RATE = 0.7

_DEFAULT_TOTVS_BASE_URL = 'https://avalanz-middleware-api-ebb2gkg9d0hmath7.eastus-01.azurewebsites.net'


def _resolve_base_url(env):
    """
    Obtiene la URL base desde el primer registro de middleware.info.

    Cuando no se recibe un Environment de Odoo se conserva la URL por
    defecto para llamadas auxiliares o pruebas que no tienen acceso al ORM.
    """
    

    middleware = env['middleware.info'].sudo().search(
        [],
        order='id asc',
        limit=1,
    )

    if not middleware or not middleware.url_middleware:
        raise UserError(
            "Debe configurar la URL del Middleware."
        )

    raw_url = middleware.url_middleware.strip()
    parsed = urlsplit(raw_url)
    _logger.warning(
    "URL Middleware analizada | raw=%r | caracteres=%s | "
    "scheme=%r | netloc=%r | path=%r",
    raw_url,
    raw_url.encode('unicode_escape'),
    parsed.scheme,
    parsed.netloc,
    parsed.path,
    )
    _logger.info(
        "Configuración encontrada | id=%s | url=%r | usuario=%r | password_configurado=%s",
        middleware.id if middleware else None,
        middleware.url_middleware if middleware else None,
        middleware.user_middleware if middleware else None,
        bool(middleware.password_middleware) if middleware else False,
    )
    if not parsed.scheme or not parsed.netloc:
        raise UserError(
            "La URL configurada para el Middleware no es válida."
        )

    # Si se pegó la liga completa de Scalar, se conserva únicamente el
    # origen: esquema + host.
    return f'{parsed.scheme}://{parsed.netloc}'

# Ruta de login inferida del link de Scalar en .env. v1.json no documenta
# seguridad (sin "security" ni "components.securitySchemes"), así que el
# nombre de los campos de body/response de este endpoint es una suposición
# razonable (username/password -> token) que hay que confirmar con TOTVS
# antes de depender de ella en real.
AUTH_LOGIN_PATH = '/api/security/Auth/login'

_auth_token_cache = {'token': None, 'expires_at': 0}


def _get_auth_token(env=None):
    """
    Obtiene (y cachea en memoria del proceso) un token Bearer contra
    AUTH_LOGIN_PATH usando las credenciales de totvs_middleware.user/password
    (System Parameters, con fallback a env vars). Solo se invoca en modo
    real (mock_mode=False).
    """
    now = time.time()
    if _auth_token_cache['token'] and _auth_token_cache['expires_at'] > now:
        return _auth_token_cache['token']
    middleware = env['middleware.info'].sudo().search(
            [],
            order='id asc',
            limit=1,
        )
    middleware_user = middleware.user_middleware
    middleware_password = middleware.password_middleware

    if not middleware_user or not middleware_password:
        raise RuntimeError(
            'faltan las credenciales del middleware: configura '
            '"totvs_middleware.user" / "totvs_middleware.password" en '
            'Ajustes > Técnico > Parámetros del sistema (o MIDDLEWARE_USER/'
            'MIDDLEWARE_PASSWORD como variable de entorno/.env)'
        )

    url = _resolve_base_url(env) + AUTH_LOGIN_PATH
    body = _json_lib.dumps({
        'username': middleware_user,
        'password': middleware_password,
    }).encode('utf-8')
    
    req = urllib.request.Request(
        url,
        data=body,
        method='POST',
        headers={'Content-Type': 'application/json'},
    )

    with urllib.request.urlopen(req, timeout=30) as resp:
        raw_body = resp.read().decode('utf-8')
        data = _json_lib.loads(raw_body) if raw_body else {}

    # Confirmado en requirements/MiddlewareTotvs_Login.pdf: el token viene
    # anidado en result.token, junto con success/userName/fullName. No hay
    # expires_in documentado, así que se cachea con un default conservador.
    result_data = data.get('result') or {}
    token = result_data.get('token') or data.get('token') or data.get('access_token')
    if not token:
        raise RuntimeError(f'login OK pero sin token reconocible en la respuesta: {data}')

    expires_in = data.get('expires_in') or result_data.get('expires_in') or 2700
    _auth_token_cache['token'] = token
    _auth_token_cache['expires_at'] = now + int(expires_in) - 30

    return token

MOCK_SUCCESS_RATE_PER_CONN = {
    'conn_24_blacklist_check': 0.8,
    'conn_13_tes_catalog': 0.8,
    # Conexión 40: mientras el middleware no esté listo, la regla de negocio
    # exige que la simulación siempre sea exitosa (ver requirements/image.png).
    'conn_40_product_alta': 1.0,
    'conn_39_product_update': 0.8,
    'conn_42_project_alta': 0.8,
    'conn_43_project_update': 0.8,
    'conn_35_sale_order_alta': 0.8,
    'conn_36_sale_order_update': 0.8,
    'conn_47_seller_alta': 0.8,
    'conn_47_seller_update': 0.8,
    'conn_60_warehouse_request_alta': 0.8,
    'conn_61_warehouse_request_update': 0.8,
    'conn_62_warehouse_request_cancel': 0.8,
}

# Conexiones.pdf v2.0 / v1.json (2026-07-02). Todas son llamadas salientes Odoo -> TOTVS.
# URLs basadas en la sección "Totvs Odoo" del spec v1.json.
# Conexión 47 usa dos POST separados: alta y modificación.
_CONNECTIONS = {
    'conn_24_blacklist_check': {
        'method': 'GET',
        'url_template': '/api/OdooCRM/blacklist/{rfc}',
        # 2026-09-07: cambió de POST batch (catálogo completo) a GET por RFC
        # individual. 2026-09-08: el servidor real empezó a devolver un body
        # con status/descripcion (no documentado en v1.json) — se lee en
        # sync_blacklist_catalog(), no asumir 'clear' a ciegas aquí.
        'description': 'Conexión 24: Consultar estatus de lista negra por RFC',
    },
    # conn_15_credit_check NO está aquí: no pasa por el middleware Azure.
    # Es un servicio TOTVS Protheus directo ("Avalanz") con su propio host,
    # su propio login OAuth2 y sus propios headers (tenantid). Ver
    # call_conn_15_credit_check() más abajo.
    'conn_13_tes_catalog': {
        'method': 'GET',
        'url_template': '/api/OdooCRM/tes/02,0101',
        'description': 'Conexión 13: Catálogo de entradas y salidas (TES; agrupador de impuestos)',
    },
    'conn_40_product_alta': {
        'method': 'POST',
        'url_template': '/api/OdooCRM/Product/02,0101',
        'description': 'Conexión 40: Enviar el catálogo de productos (alta vía POST)',
    },
    'conn_39_product_update': {
        'method': 'PUT',
        'url_template': '/api/OdooCRM/Product/02,0101',
        'description': 'Conexión 39: Catálogo de Productos (Modificaciones)',
    },
    # 2026-09-07: confirmado contra el spec en vivo del middleware unificado
    # (Scalar) — ni la ruta de alta ni la de modificación llevan tenant ni
    # código en el path; el identificador va en el body (AF8_IDODO / AF8_PROJET).
    'conn_42_project_alta': {
        'method': 'POST',
        'url_template': '/api/OdooCRM/project',
        'description': 'Conexión 42: Enviar proyecto (alta) — TotvsProjectUpsertDto',
    },
    'conn_43_project_update': {
        'method': 'PUT',
        'url_template': '/api/OdooCRM/project-modification',
        'description': 'Conexión 43: Enviar proyecto (modificación) — TotvsProjectUpdateDto',
    },
    'conn_35_sale_order_alta': {
        'method': 'POST',
        'url_template': '/api/OdooCRM/sales-order/02,0101',
        'description': 'Conexión 35: Enviar Pedido de Venta (Alta)',
    },
    'conn_36_sale_order_update': {
        'method': 'POST',
        'url_template': '/api/OdooCRM/sales-order-modification/02,0101',
        'description': 'Conexión 36: Enviar Pedido de Venta (Modificación)',
    },
    # Solicitud de almacén desde pedido de venta (partidas con Destino "Comprar
    # al proveedor"). El middleware retransmite a la API WSSA105 de Protheus
    # (documento del middleware 2026-11-30; probado en QA 2026-12-01).
    'conn_60_warehouse_request_alta': {
        'method': 'POST',
        'url_template': '/api/OdooCRM/warehouse-request',
        'description': 'Conexión 60: Solicitud de almacén desde pedido de venta (alta)',
    },
    'conn_61_warehouse_request_update': {
        'method': 'PUT',
        'url_template': '/api/OdooCRM/warehouse-request/{numero}',
        'description': 'Conexión 61: Solicitud de almacén desde pedido de venta (modificación)',
    },
    'conn_62_warehouse_request_cancel': {
        'method': 'DELETE',
        'url_template': '/api/OdooCRM/warehouse-request/{numero}',
        'description': 'Conexión 62: Solicitud de almacén desde pedido de venta (cancelación)',
    },
    'conn_47_seller_alta': {
        'method': 'POST',
        'url_template': '/api/OdooCRM/seller/02,0101',
        'description': 'Conexión 47: Catálogo de vendedores (alta)',
    },
    'conn_47_seller_update': {
        'method': 'POST',
        'url_template': '/api/OdooCRM/seller-modification/02,0101',
        'description': 'Conexión 47: Catálogo de vendedores (modificación)',
    },
}


def _build_mock_data(connection_name, payload):
    if connection_name == 'conn_24_blacklist_check':
        # 200 sin body documentado: el mock no simula contenido, solo el
        # éxito/fallo vía MOCK_SUCCESS_RATE_PER_CONN.
        return None

    if connection_name == 'conn_40_product_alta':
        # serialize_product() ahora envía un objeto único (ProductDto), no lista
        code = payload.get('product_code', 'UNKNOWN')
        found = random.random() < 0.15
        return {
            'product_code': code,
            'found': found,
            'totvs_code': f'TOTVS-{code}',
            'vendor_code': payload.get('custom_vendor_product_code') or payload.get('vendor_code'),
            'brand_name': payload.get('custom_brand_name') or payload.get('brand_name'),
            'CRM_code': payload.get('custom_CRM_product_code') or f'TOTVS-{code}',
            'part_number': payload.get('custom_part_number') or payload.get('part_number'),
            'sales_price': payload.get('sales_price'),
            'purchase_cost': payload.get('cost'),
            'status': 'duplicate' if found else 'created',
        }

    if connection_name == 'conn_39_product_update':
        code = payload.get('product_code', 'UNKNOWN')
        return {
            'product_code': code,
            'totvs_code': f'TOTVS-{code}',
            'status': 'updated',
        }

    if connection_name == 'conn_13_tes_catalog':
        # Conserva exactamente la envoltura y las claves de la respuesta real.
        # Cada elemento de "datos" representa una línea fiscal; por eso un mismo
        # TIPO + F4_COD puede aparecer varias veces.
        return {
            'result': {
                'codigo': '00',
                'mensaje': 'Consulta realizada con exito',
                'datos': [
                    {
                        'TIPO': 'ENTRADA',
                        'F4_COD': '101',
                        'F4_DESC': 'GTOS GRALES NACIONAL IVA GRAL',
                        'TRASRET': 'TRASLADO',
                        'IMPUESTO': 'IVA',
                        'IMP_DESCRI': 'IVA ESTANDAR',
                        'CUENTA': '',
                        'PORCENTAJE': '16',
                        'IMPUESTOSAT': '002',
                    },
                    {
                        'TIPO': 'ENTRADA',
                        'F4_COD': '214',
                        'F4_DESC': 'ARREND FRONTERA IVA FRONT',
                        'TRASRET': 'RETENCION',
                        'IMPUESTO': 'RIV',
                        'IMP_DESCRI': 'RETENCION DE IVA',
                        'CUENTA': '',
                        'PORCENTAJE': '10.67',
                        'IMPUESTOSAT': '002',
                    },
                    {
                        'TIPO': 'ENTRADA',
                        'F4_COD': '004',
                        'F4_DESC': 'COM. NACIONALES IVA FRONTERA',
                        'TRASRET': 'NO APLICA',
                        'IMPUESTO': 'IVF',
                        'IMP_DESCRI': 'IVA - ZONA FRONTERIZA',
                        'CUENTA': '',
                        'PORCENTAJE': '8',
                        'IMPUESTOSAT': '002',
                    },
                    {
                        'TIPO': 'SALIDA',
                        'F4_COD': '515',
                        'F4_DESC': 'VENTA NACIONAL RET 6%',
                        'TRASRET': 'TRASLADO',
                        'IMPUESTO': 'IVA',
                        'IMP_DESCRI': 'IVA ESTANDAR',
                        'CUENTA': '',
                        'PORCENTAJE': '16',
                        'IMPUESTOSAT': '002',
                    },
                    {
                        'TIPO': 'SALIDA',
                        'F4_COD': '515',
                        'F4_DESC': 'VENTA NACIONAL RET 6%',
                        'TRASRET': 'RETENCION',
                        'IMPUESTO': 'R6%',
                        'IMP_DESCRI': 'RETENCION 6%',
                        'CUENTA': '',
                        'PORCENTAJE': '6',
                        'IMPUESTOSAT': '002',
                    },
                    {
                        'TIPO': 'SALIDA',
                        'F4_COD': '501',
                        'F4_DESC': 'VENTAS NACIONALES IVA GRAL',
                        'TRASRET': 'TRASLADO',
                        'IMPUESTO': 'IVA',
                        'IMP_DESCRI': 'IVA ESTANDAR',
                        'CUENTA': '',
                        'PORCENTAJE': '16',
                        'IMPUESTOSAT': '002',
                    },
                ],
            },
            'errorMessage': '',
            'severity': 0,
        }

    if connection_name in ('conn_42_project_alta', 'conn_43_project_update'):
        # Confirmado en producción (2026-09-07): sí hay body, anidado en
        # result.id_totvs (igual que login: token en result.token). Ese es
        # el código real de proyecto que TOTVS asigna.
        return {
            'result': {
                'codigo': '00',
                'id_totvs': str(random.randint(100, 999)),
                'mensaje': 'Operacion realizada con exito',
            },
            'errorMessage': '',
            'severity': 0,
        }

    if connection_name in ('conn_35_sale_order_alta', 'conn_36_sale_order_update'):
        number = payload.get('order_number', f'PV-{random.randint(1000, 9999)}')
        status_verb = 'created' if connection_name == 'conn_35_sale_order_alta' else 'updated'
        return {
            'order_number': number,
            # id_totvs es el nombre real que regresa el middleware al
            # confirmar el alta; C5_NUM en la modificación se llena con esto.
            'id_totvs': payload.get('C5_NUM') or f'TOTVS-PV-{number}',
            'erp_order_status': 'confirmed',
            'status': status_verb,
        }

    if connection_name == 'conn_47_seller_alta':
        odoo_id = str(payload.get('A3_IDODOO') or random.randint(1, 99999))
        seller_code = f'V{odoo_id[-5:].zfill(5)}'
        return {
            'A3_COD': seller_code,
            'A3_NOME': payload.get('A3_NOME', ''),
            'A3_IDODOO': payload.get('A3_IDODOO', ''),
            'A3_EMAIL': payload.get('A3_EMAIL', ''),
            'status': 'created',
        }

    if connection_name in (
        'conn_60_warehouse_request_alta', 'conn_61_warehouse_request_update', 'conn_62_warehouse_request_cancel',
    ):
        # Respuesta de WSSA105 (MIT044); la eliminación no trae partidas.
        messages = {
            'conn_60_warehouse_request_alta': 'Solicitud incluida correctamente.',
            'conn_61_warehouse_request_update': 'Solicitud modificada correctamente.',
            'conn_62_warehouse_request_cancel': 'Solicitud eliminada correctamente.',
        }
        response = {
            'success': True,
            'numero': payload.get('numero') or str(random.randint(100000, 999999)),
            'mensaje': messages[connection_name],
            'idOdoo': payload.get('idOdoo', ''),
        }
        if connection_name != 'conn_62_warehouse_request_cancel':
            response['items'] = payload.get('items') or []
        return response

    if connection_name == 'conn_47_seller_update':
        return {
            'A3_COD': payload.get('A3_COD', ''),
            'A3_NOME': payload.get('A3_NOME', ''),
            'A3_MSBLQL': payload.get('A3_MSBLQL', ''),
            'A3_IDODOO': payload.get('A3_IDODOO', ''),
            'A3_EMAIL': payload.get('A3_EMAIL', ''),
            'status': 'updated',
        }

    return {'mock': True, 'connection': connection_name}


# Pausa temporal de las conexiones de proyectos (42 alta, 43 modificación)
# mientras CRM valida una regla de negocio (25/11/2026). Para reactivarlas,
# sin desplegar: Ajustes > Técnico > Parámetros del sistema >
# custom_crm_totvs.project_connections_enabled = True.
PROJECT_CONNECTIONS = ('conn_42_project_alta', 'conn_43_project_update')
PROJECT_CONNECTIONS_PARAM = 'custom_crm_totvs.project_connections_enabled'
PROJECT_CONNECTIONS_PAUSED_MSG = (
    'Conexión de proyectos pausada temporalmente; no se envió a TOTVS '
    '(parámetro %s).' % PROJECT_CONNECTIONS_PARAM
)


def project_connections_enabled(env):
    if env is None:
        return False
    value = env['ir.config_parameter'].sudo().get_param(PROJECT_CONNECTIONS_PARAM, 'False')
    return str(value).strip().lower() in ('1', 'true', 'yes')


def call_erp(connection_name, payload=None, path_params=None, record=None, env=None):

    payload = payload or {}
    path_params = path_params or {}
    url = None
    env = env if env is not None else (record.env if record is not None else None)
    mock_mode = is_mock_mode(env)

    if connection_name not in _CONNECTIONS:
        result = {
            'success': False,
            'data': None,
            'error': f'Conexión "{connection_name}" no registrada',
        }
        _post_chatter_log(
            record=record,
            connection_name=connection_name,
            conn=None,
            url=url,
            payload=payload,
            path_params=path_params,
            result=result,
        )
        return result

    if connection_name in PROJECT_CONNECTIONS and not project_connections_enabled(env):
        _logger.info('%s: %s Registro: %s', connection_name, PROJECT_CONNECTIONS_PAUSED_MSG, record)
        return {
            'success': False,
            'data': None,
            'error': PROJECT_CONNECTIONS_PAUSED_MSG,
            'detail': PROJECT_CONNECTIONS_PAUSED_MSG,
        }

    conn = _CONNECTIONS[connection_name]

    try:
        base_url = _resolve_base_url(env)
        url_path = conn['url_template'].format(**path_params)
        url = f'{base_url}{url_path}'
    except KeyError as exc:
        result = {
            'success': False,
            'data': None,
            'error': f'Falta parámetro de ruta {exc} para la conexión "{connection_name}"',
        }
        _post_chatter_log(
            record=record,
            connection_name=connection_name,
            conn=conn,
            url=url,
            payload=payload,
            path_params=path_params,
            result=result,
        )
        return result
    except Exception as exc:
        # _resolve_base_url puede levantar UserError (middleware.info sin
        # configurar) u otra excepción antes de construir la URL — sin este
        # except esa excepción salía de call_erp() sin pasar por
        # _post_chatter_log(), dejando la llamada sin ningún rastro (ni
        # chatter ni valor de retorno consistente) para quien la dispara.
        result = {
            'success': False,
            'data': None,
            'error': f'Error al resolver la URL del middleware para "{connection_name}": {exc}',
        }
        _post_chatter_log(
            record=record,
            connection_name=connection_name,
            conn=conn,
            url=url,
            payload=payload,
            path_params=path_params,
            result=result,
        )
        return result

    _logger.info(
        'ERP client: conexión=%s modo=%s url=%s',
        connection_name,
        'mock' if mock_mode else 'real',
        url,
    )

    if mock_mode:
        result = _mock_response(connection_name, conn, payload)
    else:
        result = _real_call(connection_name, conn, url, payload, env=env)

    _post_chatter_log(
        record=record,
        connection_name=connection_name,
        conn=conn,
        url=url,
        payload=payload,
        path_params=path_params,
        result=result,
    )

    return result


def list_connections(env=None):
    mock_mode = is_mock_mode(env)
    return {
        name: {
            'method': conn['method'],
            'description': conn.get('description', ''),
            'mock_mode': mock_mode,
        }
        for name, conn in _CONNECTIONS.items()
    }


def _mock_response(connection_name, conn, payload):
    rate = MOCK_SUCCESS_RATE_PER_CONN.get(connection_name, MOCK_SUCCESS_RATE)
    success = random.random() < rate

    if success:
        _logger.debug('ERP client mock: %s → éxito simulado', connection_name)
        return {
            'success': True,
            'data': _build_mock_data(connection_name, payload),
            'error': None,
        }

    _logger.debug('ERP client mock: %s → fallo simulado', connection_name)
    return {
        'success': False,
        'data': None,
        'error': f'[MOCK] Error simulado en "{connection_name}"',
    }


def _real_call(connection_name, conn, url, payload, env=None):
    method = conn['method'].upper()

    try:
        token = _get_auth_token(env)
    except Exception as exc:
        _logger.warning('ERP client real: %s → error de autenticación: %s', connection_name, exc)
        return {
            'success': False,
            'data': None,
            'error': f'Error de autenticación con el middleware: {exc}',
        }

    try:
        headers = {'Authorization': f'Bearer {token}'}

        if method in ('POST', 'PUT', 'PATCH'):
            data = _json_lib.dumps(payload).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        else:
            data = None  # GET/DELETE: no request body

        req = urllib.request.Request(
            url,
            data=data,
            method=method,
            headers=headers,
        )

        with urllib.request.urlopen(req, timeout=30) as resp:
            raw_body = resp.read().decode('utf-8')

            try:
                body = _json_lib.loads(raw_body) if raw_body else {}
            except Exception:
                body = {
                    'raw_response': raw_body,
                }

            _logger.info('ERP client real: %s → HTTP %s', connection_name, resp.status)

            return {
                'success': True,
                'data': body,
                'error': None,
            }

    except urllib.error.HTTPError as exc:
        _logger.warning('ERP client real: %s → HTTP %s', connection_name, exc.code)

        error_body = None
        try:
            error_body = exc.read().decode('utf-8')
        except Exception:
            error_body = None

        error_message = f'HTTP {exc.code}: {exc.reason}'
        if error_body:
            error_message = f'{error_message} | Body: {error_body}'

        return {
            'success': False,
            'data': None,
            'error': error_message,
        }

    except Exception as exc:
        _logger.exception('ERP client real: %s → error inesperado', connection_name)

        return {
            'success': False,
            'data': None,
            'error': str(exc),
        }


# ---------------------------------------------------------------------------
# Conexión 15: TOTVS unificó este servicio detrás del mismo middleware Azure
# que las demás conexiones (antes era "Avalanz", un backend Protheus directo
# con host/login/headers propios). Ahora usa la misma base URL
# (_resolve_base_url, vía middleware.info) y el mismo login Bearer
# (_get_auth_token) que _CONNECTIONS — ya no hay OAuth2 password-grant ni
# header `tenantid`. Sigue fuera de _CONNECTIONS/call_erp() porque el request
# no es JSON body simple sino {MONTO, RFC} con un formato de respuesta propio.
# Ver:
#   requirements/Especificación Estatus de Crédito.pdf
#   requirements/Servicio de Autenticación y obtención de Token.pdf
# ---------------------------------------------------------------------------

AVALANZ_CREDIT_CHECK_PATH = '/api/OdooCRM/credit-status/02,0101'


def _mock_avalanz_credit_check(rfc, monto):
    """Simula los 4 escenarios documentados en Especificación Estatus de Crédito.pdf."""
    scenario = random.choices(
        ['approved', 'insufficient', 'risk', 'not_found'],
        weights=[0.5, 0.2, 0.15, 0.15],
    )[0]

    if scenario == 'not_found':
        return {
            'codigo': '01', 'id_totvs': '',
            'mensaje': f'Cliente con RFC {rfc} no localizado',
            'ok': False, 'aprobado': False, 'disponible': 0, 'condicionpago': '',
        }
    if scenario == 'insufficient':
        return {
            'codigo': '00', 'id_totvs': 'C-MOCK-0001',
            'mensaje': 'Linea de credito insuficiente para el monto solicitado',
            'ok': True, 'aprobado': False,
            'disponible': round((monto or 0) * 0.4, 2), 'condicionpago': '001',
        }
    if scenario == 'risk':
        return {
            'codigo': '00', 'id_totvs': 'C-MOCK-0002',
            'mensaje': 'Credito no aprobado por exceso de atraso en cartera',
            'ok': True, 'aprobado': False,
            'disponible': round((monto or 0) * 1.5, 2), 'condicionpago': '015',
        }
    return {
        'codigo': '00', 'id_totvs': 'C-MOCK-0003',
        'mensaje': 'Consulta de credito procesada correctamente',
        'ok': True, 'aprobado': True,
        'disponible': round((monto or 1000) * 3, 2), 'condicionpago': '001',
    }


def call_conn_15_credit_check(rfc, monto, record=None):
    """
    Conexión 15 real: POST {base_url}/api/OdooCRM/credit-status/02,0101, donde
    base_url es la misma resuelta vía middleware.info que usan las demás
    conexiones (_resolve_base_url). Devuelve el mismo formato uniforme
    {success, data, error} que call_erp(), y publica el mismo log en el
    chatter, pero no pasa por _CONNECTIONS porque el payload/respuesta tienen
    forma propia ({MONTO, RFC} / {codigo, ok, aprobado, ...}).
    """
    env = record.env if record is not None else None
    mock_mode = is_mock_mode(env)

    url = _resolve_base_url(env) + AVALANZ_CREDIT_CHECK_PATH
    payload = {'MONTO': monto, 'RFC': rfc}
    conn_meta = {
        'method': 'POST',
        'description': 'Conexión 15: Validar estatus de crédito de nuevo lead',
    }

    if mock_mode:
        result = {
            'success': True,
            'data': _mock_avalanz_credit_check(rfc, monto),
            'error': None,
        }
    else:
        try:
            token = _get_auth_token(env)
            data_bytes = _json_lib.dumps(payload).encode('utf-8')

            req = urllib.request.Request(
                url,
                data=data_bytes,
                method='POST',
                headers={
                    'Content-Type': 'application/json',
                    'Authorization': f'Bearer {token}',
                },
            )

            with urllib.request.urlopen(req, timeout=30) as resp:
                raw_body = resp.read().decode('utf-8')
                body = _json_lib.loads(raw_body) if raw_body else {}

            result = {'success': True, 'data': body, 'error': None}

        except urllib.error.HTTPError as exc:
            error_body = None
            try:
                error_body = exc.read().decode('utf-8')
            except Exception:
                error_body = None

            error_message = f'HTTP {exc.code}: {exc.reason}'
            if error_body:
                error_message = f'{error_message} | Body: {error_body}'

            result = {'success': False, 'data': None, 'error': error_message}

        except Exception as exc:
            _logger.warning('conn_15_credit_check (avalanz): error inesperado: %s', exc)
            result = {'success': False, 'data': None, 'error': str(exc)}

    _post_chatter_log(
        record=record,
        connection_name='conn_15_credit_check',
        conn=conn_meta,
        url=url,
        payload=payload,
        path_params={},
        result=result,
    )

    return result


def _json_to_html(value):
    """
    Convierte dict/list/string a texto JSON seguro para mostrar en HTML del chatter.
    """
    try:
        text = _json_lib.dumps(value, ensure_ascii=False, indent=2, default=str)
    except Exception:
        text = str(value)

    return _html_escape(text)


def _html_escape(value):
    """
    Escape básico para evitar romper el HTML del chatter.
    """
    if value is None:
        return ''

    text = str(value)

    return (
        text.replace('&', '&amp;')
            .replace('<', '&lt;')
            .replace('>', '&gt;')
            .replace('"', '&quot;')
            .replace("'", '&#x27;')
    )


def notification_log_enabled(env):
    """
    True si la constancia de notificaciones (ventas confirmadas, proyectos
    confirmados, alta de SKU, revisión de crédito rechazada) debe publicarse
    en el chatter. Activo por defecto; se apaga desde Ajustes > Configuración
    general para no llenar la base de datos, y solo se prende para depurar.
    No afecta el envío del correo en sí, solo la constancia en el chatter.
    """
    value = env['ir.config_parameter'].sudo().get_param(
        'custom_crm_totvs.notification_log_enabled', 'True'
    )
    return str(value).lower() in ('true', '1')


def post_email_chatter_log(record, template, res_id, emails, extra_note=None, override_subject=None):
    """
    Publica en el chatter de `record` el asunto y el contenido completo
    (tal cual llega) del correo que se acaba de enviar con `template` para
    `res_id`, igual de detallado que _post_chatter_log para las conexiones
    TOTVS. Gateado por notification_log_enabled, no afecta el envío del
    correo en sí.

    `override_subject`: si el envío real usó un `email_values={'subject':
    ...}` distinto al `subject` propio de la plantilla (ej. _notify_sale_confirmed
    arma un subject dinámico con el resultado del middleware), pasar ese
    mismo valor aquí para que el chatter refleje el asunto realmente
    enviado, no el que la plantilla calcularía por default.
    """
    if not record:
        return

    try:
        if not hasattr(record, 'message_post'):
            return
        if not notification_log_enabled(record.env):
            return

        # Odoo 19 ya no tiene mail.template.generate_email().
        rendered = template.sudo()._generate_template(
            [res_id], ('subject', 'body_html')
        ).get(res_id) or {}
        subject = override_subject or rendered.get('subject') or ''
        body_html = rendered.get('body_html') or ''

        note_html = f'<p>{_html_escape(extra_note)}</p>' if extra_note else ''
        body = f"""
            <p><b>Notificación por correo enviada</b></p>
            {note_html}
            <ul>
                <li><b>Para:</b> {_html_escape(emails)}</li>
                <li><b>Asunto:</b> {_html_escape(subject)}</li>
            </ul>
            <p><b>Contenido:</b></p>
            <blockquote>{body_html}</blockquote>
        """

        for rec in record.sudo():
            rec.message_post(
                body=Markup(body),
                message_type='comment',
                subtype_xmlid='mail.mt_note',
            )
    except Exception as exc:
        _logger.warning('No se pudo publicar el detalle del correo en el chatter: %s', exc)


def _post_chatter_log(record, connection_name, conn, url, payload, path_params, result):
    """
    Publica el log de la conexión en el chatter del registro de Odoo.
    """
    if not record:
        return

    try:
        if not hasattr(record, 'message_post'):
            return

        # Validar si el log de conexiones exteriores está activo
        # Activo por defecto: la utilidad principal de este log es poder
        # debuggear las conexiones (incluyendo las de producto/proyecto que
        # antes eran difíciles de verificar). Se puede apagar desde Ajustes
        # > Configuración general si el volumen de mensajes molesta.
        log_enabled = record.env['ir.config_parameter'].sudo().get_param(
            'custom_crm_totvs.external_conn_log_enabled', 'True'
        )
        if str(log_enabled).lower() not in ('true', '1'):
            return

        success = bool(result.get('success'))
        status = 'EXITOSA' if success else 'ERROR'
        mode = 'MOCK' if is_mock_mode(record.env) else 'REAL'

        method = conn.get('method') if conn else 'N/A'
        description = conn.get('description') if conn else 'N/A'

        body = f"""
            <p><b>Log integración TOTVS</b></p>

            <ul>
                <li><b>Conexión:</b> {_html_escape(connection_name)}</li>
                <li><b>Descripción:</b> {_html_escape(description)}</li>
                <li><b>Estado:</b> {_html_escape(status)}</li>
                <li><b>Modo:</b> {_html_escape(mode)}</li>
                <li><b>Método:</b> {_html_escape(method)}</li>
                <li><b>URL:</b> {_html_escape(url or 'N/A')}</li>
            </ul>

          

            <p><b>Payload enviado:</b></p>
            <pre>{_json_to_html(payload)}</pre>

            <p><b>Respuesta recibida:</b></p>
            <pre>{_json_to_html(result)}</pre>
        """

        for rec in record.sudo():
            rec.message_post(
                body=Markup(body),
                message_type='comment',
                subtype_xmlid='mail.mt_note',
            )

    except Exception as exc:
        _logger.warning(
            'No se pudo publicar log de integración en chatter. conexión=%s error=%s',
            connection_name,
            exc,
        )