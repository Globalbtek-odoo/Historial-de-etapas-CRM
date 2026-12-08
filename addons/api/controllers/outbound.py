import json
import logging

from odoo import http
from odoo.http import request

from ..services import erp_client, outbound_sync

_logger = logging.getLogger(__name__)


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
        return request.env['res.users.apikeys']._check_credentials(scope='json', key=api_key)
    except Exception:
        return None


def _json(data, status=200):
    return request.make_response(
        json.dumps(data, ensure_ascii=False, default=str),
        headers=[('Content-Type', 'application/json; charset=utf-8')],
        status=status,
    )


def _ok(data):
    return _json({'success': True, 'data': data, 'error': None})


def _err(msg, status=400):
    return _json({'success': False, 'data': None, 'error': msg}, status=status)


def _auth_or_401():
    uid = _authenticate()
    if not uid:
        return None, _err('API Key inválida o no proporcionada', status=401)
    return uid, None


def _read_body():
    try:
        return json.loads(request.httprequest.data or '{}'), None
    except json.JSONDecodeError:
        return None, _err('Body no es JSON válido')


class OutboundController(http.Controller):

    # ── Utilitarios genéricos ────────────────────────────────────────────────

    @http.route(
        '/api/v1/custom/outbound/connections',
        type='http', auth='none', methods=['GET'], csrf=False, cors='*',
    )
    def list_connections(self, **_kwargs):
        if not _authenticate():
            return _err('API Key inválida o no proporcionada', status=401)
        return _ok(erp_client.list_connections(request.env))

    @http.route(
        '/api/v1/custom/outbound/call',
        type='http', auth='none', methods=['POST'], csrf=False, cors='*',
    )
    def call_connection(self, **_kwargs):
        if not _authenticate():
            return _err('API Key inválida o no proporcionada', status=401)
        body, err = _read_body()
        if err:
            return err
        name = (body.get('connection') or '').strip()
        if not name:
            return _err("El campo 'connection' es obligatorio")
        result = erp_client.call_erp(
            name, payload=body.get('payload', {}), path_params=body.get('path_params'), env=request.env,
        )
        return _json({'success': result['success'], 'data': result['data'], 'error': result['error']},
                     status=200 if result['success'] else 502)

    # ── Conexión 24: Consultar estatus de prospecto (lista negra) ────────────

    @http.route(
        '/api/v1/custom/outbound/conn-24-blacklist-check',
        type='http', auth='none', methods=['POST'], csrf=False, cors='*',
    )
    def trigger_conn_24(self, **_kwargs):
        uid, err = _auth_or_401()
        if err:
            return err
        body, err = _read_body()
        if err:
            return err

        env = request.env(user=uid)
        rfcs = body.get('rfcs') or []
        if rfcs:
            partners = env['res.partner'].sudo().search([('vat', 'in', rfcs)])
        else:
            partners = env['res.partner'].sudo().search([('vat', '!=', False), ('vat', '!=', '')])

        if not partners:
            return _ok({'message': 'No hay contactos con RFC para enviar', 'sent': 0})

        partners._call_conn_24_blacklist_check()
        return _ok({
            'connection': 'conn_24_blacklist_check',
            'mock_mode': erp_client.is_mock_mode(env),
            'partners_sent': len(partners),
        })

    # ── Conexión 13: Catálogo de entradas y salidas (TES) ────────────────────

    @http.route(
        '/api/v1/custom/outbound/conn-13-tes-catalog',
        type='http', auth='none', methods=['POST'], csrf=False, cors='*',
    )
    def trigger_conn_13(self, **_kwargs):
        uid, err = _auth_or_401()
        if err:
            return err
        env = request.env(user=uid)
        result = outbound_sync.sync_tes_catalog(env)
        return _ok({'connection': 'conn_13_tes_catalog', 'mock_mode': erp_client.is_mock_mode(env), **result})

    # ── Conexión 15: Validar estatus de crédito de nuevo lead ────────────────

    @http.route(
        '/api/v1/custom/outbound/conn-15-credit-check',
        type='http', auth='none', methods=['POST'], csrf=False, cors='*',
    )
    def trigger_conn_15(self, **_kwargs):
        uid, err = _auth_or_401()
        if err:
            return err
        body, err = _read_body()
        if err:
            return err

        env = request.env(user=uid)
        lead_id = body.get('lead_id')
        if not lead_id:
            return _err("Se requiere 'lead_id'")

        lead = env['crm.lead'].sudo().browse(int(lead_id))
        if not lead.exists():
            return _err(f'Lead {lead_id} no encontrado', status=404)

        lead._call_conn_15_credit_check()
        return _ok({
            'connection': 'conn_15_credit_check',
            'mock_mode': erp_client.is_mock_mode(env),
            'lead_id': lead_id,
        })

    # ── Conexión 40: Productos (pre-carga alta) ───────────────────────────────

    @http.route(
        '/api/v1/custom/outbound/conn-40-product-alta',
        type='http', auth='none', methods=['POST'], csrf=False, cors='*',
    )
    def trigger_conn_40(self, **_kwargs):
        uid, err = _auth_or_401()
        if err:
            return err
        env = request.env(user=uid)
        result = outbound_sync.sync_products_alta(env)
        return _ok({'connection': 'conn_40_product_alta', 'mock_mode': erp_client.is_mock_mode(env), **result})

    # ── Conexión 39: Productos (modificaciones) ───────────────────────────────

    @http.route(
        '/api/v1/custom/outbound/conn-39-product-update',
        type='http', auth='none', methods=['POST'], csrf=False, cors='*',
    )
    def trigger_conn_39(self, **_kwargs):
        uid, err = _auth_or_401()
        if err:
            return err
        env = request.env(user=uid)
        result = outbound_sync.sync_products_update(env)
        return _ok({'connection': 'conn_39_product_update', 'mock_mode': erp_client.is_mock_mode(env), **result})

    # ── Conexión 42: Proyectos (alta, lote) ───────────────────────────────────

    @http.route(
        '/api/v1/custom/outbound/conn-42-project-alta',
        type='http', auth='none', methods=['POST'], csrf=False, cors='*',
    )
    def trigger_conn_42(self, **_kwargs):
        uid, err = _auth_or_401()
        if err:
            return err
        env = request.env(user=uid)
        result = outbound_sync.sync_projects_alta_batch(env)
        return _ok({'connection': 'conn_42_project_alta', 'mock_mode': erp_client.is_mock_mode(env), **result})

    # ── Conexión 43: Proyectos (modificación) ─────────────────────────────────

    @http.route(
        '/api/v1/custom/outbound/conn-43-project-update',
        type='http', auth='none', methods=['POST'], csrf=False, cors='*',
    )
    def trigger_conn_43(self, **_kwargs):
        uid, err = _auth_or_401()
        if err:
            return err
        env = request.env(user=uid)
        result = outbound_sync.sync_projects_update(env)
        return _ok({'connection': 'conn_43_project_update', 'mock_mode': erp_client.is_mock_mode(env), **result})

    # ── Conexión 35: Pedido de Venta (alta, evento) ───────────────────────────

    @http.route(
        '/api/v1/custom/outbound/conn-35-sale-order-alta',
        type='http', auth='none', methods=['POST'], csrf=False, cors='*',
    )
    def trigger_conn_35(self, **_kwargs):
        uid, err = _auth_or_401()
        if err:
            return err
        body, err = _read_body()
        if err:
            return err

        env = request.env(user=uid)
        order_id = body.get('order_id')
        if not order_id:
            return _err("Se requiere 'order_id'")

        order = env['sale.order'].sudo().browse(int(order_id))
        if not order.exists():
            return _err(f'Pedido {order_id} no encontrado', status=404)

        order._call_conn_35_sale_order_alta()
        return _ok({
            'connection': 'conn_35_sale_order_alta',
            'mock_mode': erp_client.is_mock_mode(env),
            'order_id': order_id,
            'order_number': order.name,
        })

    # ── Conexión 36: Pedidos de Venta (modificación, lote) ────────────────────

    @http.route(
        '/api/v1/custom/outbound/conn-36-sale-order-update',
        type='http', auth='none', methods=['POST'], csrf=False, cors='*',
    )
    def trigger_conn_36(self, **_kwargs):
        uid, err = _auth_or_401()
        if err:
            return err
        env = request.env(user=uid)
        result = outbound_sync.sync_orders_update(env)
        return _ok({'connection': 'conn_36_sale_order_update', 'mock_mode': erp_client.is_mock_mode(env), **result})

    # ── Conexiones 60/61/62: solicitud de almacén desde pedido de venta ─────

    @http.route(
        ['/api/v1/custom/outbound/conn-warehouse-request',
         # Ruta anterior, de cuando era orden de compra a proveedor.
         '/api/v1/custom/outbound/conn-vendor-po-from-sale'],
        type='http', auth='none', methods=['POST'], csrf=False, cors='*',
    )
    def trigger_conn_warehouse_request(self, **_kwargs):
        uid, err = _auth_or_401()
        if err:
            return err
        body, err = _read_body()
        if err:
            return err

        env = request.env(user=uid)
        order_id = body.get('order_id')
        if not order_id:
            return _err("Se requiere 'order_id'")
        operation = (body.get('operation') or 'alta').strip()
        if operation not in ('alta', 'modificacion', 'cancelacion'):
            return _err("'operation' debe ser 'alta', 'modificacion' o 'cancelacion'")

        order = env['sale.order'].sudo().browse(int(order_id))
        if not order.exists():
            return _err(f'Pedido {order_id} no encontrado', status=404)
        if not order._custom_vendor_lines() and not order._warehouse_request_number():
            return _err(
                f'El pedido {order.name} no tiene partidas con Destino "Comprar al proveedor" '
                'o "Facturar al cliente y Comprar al proveedor" ni solicitud de almacén en TOTVS',
                status=422,
            )

        result = order._call_warehouse_request(operation)
        return _ok({
            'connection': {
                'alta': 'conn_60_warehouse_request_alta',
                'modificacion': 'conn_61_warehouse_request_update',
                'cancelacion': 'conn_62_warehouse_request_cancel',
            }[operation],
            'mock_mode': erp_client.is_mock_mode(env),
            'order_id': order.id,
            'order_number': order.name,
            'operation': operation,
            'sent': bool(result.get('success')),
            'detail': result.get('detail'),
            'warehouse_request_status': order.custom_vendor_po_sync_status or None,
            'warehouse_request_number': order.custom_vendor_po_sync_log or None,
        })

    # ── Conexión 47: Vendedores (alta y modificación) ─────────────────────────

    @http.route(
        '/api/v1/custom/outbound/conn-47-seller-sync',
        type='http', auth='none', methods=['POST'], csrf=False, cors='*',
    )
    def trigger_conn_47(self, **_kwargs):
        uid, err = _auth_or_401()
        if err:
            return err
        env = request.env(user=uid)
        result = outbound_sync.sync_sellers(env)
        return _ok({'connection': 'conn_47_seller_sync', 'mock_mode': erp_client.is_mock_mode(env), **result})
