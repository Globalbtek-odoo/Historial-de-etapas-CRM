import json
import logging
import urllib.parse

from odoo import http
from odoo.http import request

_logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Datos demo temporales
# INT-017 – Remisión / Salida
# ---------------------------------------------------------------------------

_EXAMPLE_DELIVERY_ORDER = {
    'idodoo': 901,
    'delivery_number': 'WH/OUT/00045',
    'origin_reference': 'S000987',
    'sales_order_number': 'S000987',
    'purchase_order_number': 'P000451',
    'customer_code': 'C-WALMART-001',
    'customer_name': 'Walmart México S.A. de C.V.',
    'operation_type_name': 'Entrega',
    'source_location': 'CDN/Stock',
    'destination_location': 'Clientes',
    'scheduled_date': '2026-06-20 10:00:00',
    'done_date': '2026-06-20 16:45:00',
    'delivery_status': 'done',
    'company_code': 'DCE100226632',
    'carrier_name': 'DHL Freight',
    'weight': 850.00,
    'shipping_weight': 875.00,
    'notes': 'Entregar en acceso de proveedores CEDIS Norte',
    'product_code': 'P-REF-COCA-001',
    'product_name': 'Refrigerador exhibidor comercial',
    'done_quantity': 6,
    'uom_name': 'Pieza',
    'lot_number': 'LOT-REF-2026-001',
    'package_name': 'PKG-00041',
    'result_package_name': 'PKG-ENT-00088',
    'cfdi_uuid': '0fcb832c-9d7b-42c1-9c3a-123456789abc',
    'cfdi_status': 'sent',
    'transport_type_code': '01',
    'vehicle_code': 'TRUCK-001',
    'distance_km': 25.5,
    'custom_delivery_number': 'REM-WAL-2026-00321',
    'custom_sales_order_number': 'PV-2026-WAL-001',
    'custom_customer_code': 'C-WALMART-001',
    'custom_project_code': 'PROY-WAL-2026-001',
    'custom_delivery_status': 'partial_delivered',
    'custom_delivery_type': 'customer_site',
    'custom_delivery_site_code': 'SITE-WAL-CDN-01',
    'custom_delivery_site_name': 'CEDIS Walmart Norte',
    'custom_delivery_contact_name': 'Juan Pérez',
    'custom_material_ready': True,
    'custom_partial_delivery': True,
    'custom_delivery_progress_percent': 65.00,
    'custom_departure_datetime': '2026-06-20T10:15:00-06:00',
    'custom_received_datetime': '2026-06-20T16:45:00-06:00',
    'custom_reception_evidence_url': 'https://files.demo.com/remisiones/REM-WAL-2026-00321.pdf',
    'custom_delivery_incident': False,
    'custom_delivery_incident_reason': 'Material recibido incompleto',
    'custom_customer_delivery_status': 'partial_delivered',
    'custom_delivery_lines': [
        {
            'product_code': 'P-REF-COCA-001',
            'product_name': 'Refrigerador exhibidor comercial',
            'quantity_delivered': 6,
            'uom_name': 'Pieza',
            'lot_number': 'LOT-REF-2026-001',
            'serial_numbers': ['SER-REF-001', 'SER-REF-002'],
            'line_status': 'delivered',
        }
    ],
    'create_date': '2026-05-12T09:14:00-06:00',
    'write_date': '2026-05-12T16:00:00-06:00',
}

_EXAMPLE_DELIVERY_ORDER_UPDATED = {
    **_EXAMPLE_DELIVERY_ORDER,
    'delivery_status': 'done',
    'custom_delivery_status': 'delivered',
    'custom_customer_delivery_status': 'delivered',
    'custom_delivery_progress_percent': 100.00,
    'write_date': '2026-06-20T17:10:00-06:00',
}


# ---------------------------------------------------------------------------
# Helpers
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

    except request.env['res.users.apikeys'].AccessDenied as e:
        _logger.warning('Custom API: authentication failed - %s', str(e))
        return None

    except Exception as e:
        _logger.error(
            'Custom API: unexpected error during authentication - %s',
            str(e),
            exc_info=True,
        )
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


def _ok(data):
    return _json(_ok_payload(data))


def _err(message, status=400):
    return _json(_err_payload(message), status=status)


def _get_request_headers():
    """
    Convierte headers a dict.
    El modelo custom.log se encarga de ocultar api-key / Authorization.
    """
    try:
        return dict(request.httprequest.headers)
    except Exception:
        return {}


def _create_api_log(payload=None, response_data=None, user_id=False):
    """
    Inserta log en custom.log usando el método create_log del modelo.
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
        # No se rompe la API si falla el log
        _logger.warning('Custom API: error creating custom.log - %s', str(e))


# ---------------------------------------------------------------------------
# Controller
# ---------------------------------------------------------------------------

_IDODOO_BODY_KEYS = ('idodoo', 'IDODOO', 'id_odoo', 'IdOdoo')


def _find_idodoo_key(body):
    for key in _IDODOO_BODY_KEYS:
        if key in body:
            return key
    return None


class DeliveryOrderController(http.Controller):

    # -----------------------------------------------------------------------
    # POST /api/v1/custom/delivery-order
    # -----------------------------------------------------------------------

    @http.route(
        '/api/v1/custom/delivery-order',
        type='http',
        auth='none',
        methods=['POST'],
        csrf=False,
        cors='*',
    )
    def upsert_delivery_order(self, **_kwargs):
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
                    'raw_body': request.httprequest.data.decode('utf-8', errors='ignore')
                    if request.httprequest.data else '',
                },
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        if not body.get('delivery_number'):
            response_data = _err_payload("El campo 'delivery_number' es obligatorio")
            _create_api_log(
                payload=body,
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        idodoo_key = _find_idodoo_key(body)
        if idodoo_key is not None:
            response_data = _err_payload(
                "El campo '%s' no debe enviarse al crear una remisión/salida (POST); Odoo "
                "asigna el idodoo internamente. Use PUT con 'idodoo' para actualizar una "
                "remisión existente." % idodoo_key
            )
            _create_api_log(payload=body, response_data=response_data, user_id=user_id)
            return _json(response_data, status=422)

        data = {
            **_EXAMPLE_DELIVERY_ORDER,
            **body,
        }

        response_data = _ok_payload(data)
        _create_api_log(
            payload=body,
            response_data=response_data,
            user_id=user_id,
        )
        return _json(response_data)

    # -----------------------------------------------------------------------
    # GET /api/v1/custom/delivery-order
    # -----------------------------------------------------------------------

    @http.route(
        '/api/v1/custom/delivery-order',
        type='http',
        auth='none',
        methods=['GET'],
        csrf=False,
        cors='*',
    )
    def list_delivery_orders(self, **_kwargs):
        """
        Demo temporal para GET /api/v1/custom/delivery-order.

        Retorna data como array.

        Parámetros opcionales según index:
        - delivery_number
        - origin_reference
        - sales_order_number
        - purchase_order_number
        - customer_code
        - operation_type_name
        - delivery_status
        - company_code
        - product_code
        - cfdi_uuid
        - cfdi_status
        - scheduled_date_from
        - scheduled_date_to

        Nota:
        - No se usan campos custom_ como filtros.
        """

        user_id = _authenticate()

        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(
                payload={
                    'params': dict(request.httprequest.args),
                },
                response_data=response_data,
                user_id=False,
            )
            return _json(response_data, status=401)

        params = request.httprequest.args

        delivery_number = params.get('delivery_number')
        origin_reference = params.get('origin_reference')
        sales_order_number = params.get('sales_order_number')
        purchase_order_number = params.get('purchase_order_number')
        customer_code = params.get('customer_code')
        operation_type_name = params.get('operation_type_name')
        delivery_status = params.get('delivery_status')
        company_code = params.get('company_code')
        product_code = params.get('product_code')
        cfdi_uuid = params.get('cfdi_uuid')
        cfdi_status = params.get('cfdi_status')
        scheduled_date_from = params.get('scheduled_date_from')
        scheduled_date_to = params.get('scheduled_date_to')

        demo_delivery_orders = [
            {
                'idodoo': 901,
                'delivery_number': 'WH/OUT/00045',
                'origin_reference': 'S000987',
                'sales_order_number': 'S000987',
                'purchase_order_number': 'P000451',
                'customer_code': 'C-WALMART-001',
                'customer_name': 'Walmart México S.A. de C.V.',
                'operation_type_name': 'Entrega',
                'source_location': 'CDN/Stock',
                'destination_location': 'Clientes',
                'scheduled_date': '2026-06-20 10:00:00',
                'done_date': '2026-06-20 16:45:00',
                'delivery_status': 'done',
                'company_code': 'DCE100226632',
                'carrier_name': 'DHL Freight',
                'weight': 850.00,
                'shipping_weight': 875.00,
                'notes': 'Entregar en acceso de proveedores CEDIS Norte',
                'product_code': 'P-REF-COCA-001',
                'product_name': 'Refrigerador exhibidor comercial',
                'done_quantity': 6,
                'uom_name': 'Pieza',
                'lot_number': 'LOT-REF-2026-001',
                'package_name': 'PKG-00041',
                'result_package_name': 'PKG-ENT-00088',
                'cfdi_uuid': '0fcb832c-9d7b-42c1-9c3a-123456789abc',
                'cfdi_status': 'sent',
                'transport_type_code': '01',
                'vehicle_code': 'TRUCK-001',
                'distance_km': 25.5,
                'custom_delivery_number': 'REM-WAL-2026-00321',
                'custom_sales_order_number': 'PV-2026-WAL-001',
                'custom_customer_code': 'C-WALMART-001',
                'custom_project_code': 'PROY-WAL-2026-001',
                'custom_delivery_status': 'partial_delivered',
                'custom_delivery_type': 'customer_site',
                'custom_delivery_site_code': 'SITE-WAL-CDN-01',
                'custom_delivery_site_name': 'CEDIS Walmart Norte',
                'custom_delivery_contact_name': 'Juan Pérez',
                'custom_material_ready': True,
                'custom_partial_delivery': True,
                'custom_delivery_progress_percent': 65.00,
                'custom_departure_datetime': '2026-06-20T10:15:00-06:00',
                'custom_received_datetime': '2026-06-20T16:45:00-06:00',
                'custom_reception_evidence_url': 'https://files.demo.com/remisiones/REM-WAL-2026-00321.pdf',
                'custom_delivery_incident': False,
                'custom_delivery_incident_reason': 'Material recibido incompleto',
                'custom_customer_delivery_status': 'partial_delivered',
                'custom_delivery_lines': [
                    {
                        'product_code': 'P-REF-COCA-001',
                        'product_name': 'Refrigerador exhibidor comercial',
                        'quantity_delivered': 6,
                        'uom_name': 'Pieza',
                        'lot_number': 'LOT-REF-2026-001',
                        'serial_numbers': ['SER-REF-001', 'SER-REF-002'],
                        'line_status': 'delivered',
                    }
                ],
                'create_date': '2026-05-12T09:14:00-06:00',
                'write_date': '2026-05-12T16:00:00-06:00',
            },
            {
                'idodoo': 902,
                'delivery_number': 'WH/OUT/00046',
                'origin_reference': 'S000988',
                'sales_order_number': 'S000988',
                'purchase_order_number': 'P000452',
                'customer_code': 'C-COMERCIAL-002',
                'customer_name': 'Comercial Norte S.A. de C.V.',
                'operation_type_name': 'Entrega',
                'source_location': 'CDN/Stock',
                'destination_location': 'Clientes',
                'scheduled_date': '2026-06-25 09:00:00',
                'done_date': None,
                'delivery_status': 'assigned',
                'company_code': 'DCE100226632',
                'carrier_name': 'Transportes Norte',
                'weight': 320.00,
                'shipping_weight': 335.00,
                'notes': 'Entrega programada en tienda principal',
                'product_code': 'P-INST-001',
                'product_name': 'Servicio de instalación',
                'done_quantity': 0,
                'uom_name': 'Servicio',
                'lot_number': None,
                'package_name': None,
                'result_package_name': None,
                'cfdi_uuid': None,
                'cfdi_status': None,
                'transport_type_code': '01',
                'vehicle_code': 'TRUCK-002',
                'distance_km': 18.0,
                'custom_delivery_number': 'REM-COM-2026-00322',
                'custom_sales_order_number': 'PV-2026-COM-002',
                'custom_customer_code': 'C-COMERCIAL-002',
                'custom_project_code': 'PROY-COM-2026-003',
                'custom_delivery_status': 'scheduled',
                'custom_delivery_type': 'customer_site',
                'custom_delivery_site_code': 'SITE-COM-MTY-01',
                'custom_delivery_site_name': 'Sucursal Monterrey',
                'custom_delivery_contact_name': 'María Torres',
                'custom_material_ready': True,
                'custom_partial_delivery': False,
                'custom_delivery_progress_percent': 0.00,
                'custom_departure_datetime': None,
                'custom_received_datetime': None,
                'custom_reception_evidence_url': None,
                'custom_delivery_incident': False,
                'custom_delivery_incident_reason': None,
                'custom_customer_delivery_status': 'scheduled',
                'custom_delivery_lines': [
                    {
                        'product_code': 'P-INST-001',
                        'product_name': 'Servicio de instalación',
                        'quantity_delivered': 0,
                        'uom_name': 'Servicio',
                        'lot_number': None,
                        'serial_numbers': [],
                        'line_status': 'pending_delivery',
                    }
                ],
                'create_date': '2026-05-20T10:00:00-06:00',
                'write_date': '2026-05-20T10:00:00-06:00',
            },
            {
                'idodoo': 903,
                'delivery_number': 'WH/OUT/00047',
                'origin_reference': 'S000989',
                'sales_order_number': 'S000989',
                'purchase_order_number': None,
                'customer_code': 'C-GOB-003',
                'customer_name': 'Gobierno Municipal Demo',
                'operation_type_name': 'Entrega',
                'source_location': 'CDN/Stock',
                'destination_location': 'Clientes',
                'scheduled_date': '2026-07-05 11:00:00',
                'done_date': None,
                'delivery_status': 'waiting',
                'company_code': 'DCE100226632',
                'carrier_name': None,
                'weight': 1200.00,
                'shipping_weight': 1225.00,
                'notes': 'Pendiente autorización de salida',
                'product_code': 'P-REF-COCA-001',
                'product_name': 'Refrigerador exhibidor comercial',
                'done_quantity': 0,
                'uom_name': 'Pieza',
                'lot_number': 'LOT-REF-2026-010',
                'package_name': 'PKG-00050',
                'result_package_name': None,
                'cfdi_uuid': None,
                'cfdi_status': None,
                'transport_type_code': '01',
                'vehicle_code': None,
                'distance_km': 40.5,
                'custom_delivery_number': 'REM-GOB-2026-00323',
                'custom_sales_order_number': 'PV-2026-GOB-003',
                'custom_customer_code': 'C-GOB-003',
                'custom_project_code': 'PROY-GOB-2026-002',
                'custom_delivery_status': 'pending_authorization',
                'custom_delivery_type': 'customer_site',
                'custom_delivery_site_code': 'SITE-GOB-001',
                'custom_delivery_site_name': 'Almacén Municipal',
                'custom_delivery_contact_name': 'Roberto Díaz',
                'custom_material_ready': False,
                'custom_partial_delivery': False,
                'custom_delivery_progress_percent': 0.00,
                'custom_departure_datetime': None,
                'custom_received_datetime': None,
                'custom_reception_evidence_url': None,
                'custom_delivery_incident': False,
                'custom_delivery_incident_reason': None,
                'custom_customer_delivery_status': 'pending',
                'custom_delivery_lines': [
                    {
                        'product_code': 'P-REF-COCA-001',
                        'product_name': 'Refrigerador exhibidor comercial',
                        'quantity_delivered': 0,
                        'uom_name': 'Pieza',
                        'lot_number': 'LOT-REF-2026-010',
                        'serial_numbers': [],
                        'line_status': 'pending_delivery',
                    }
                ],
                'create_date': '2026-06-01T09:30:00-06:00',
                'write_date': '2026-06-01T09:30:00-06:00',
            },
        ]

        def _date_from_datetime(value):
            if not value:
                return None
            return value[:10]

        def _date_in_range(value, date_from=None, date_to=None):
            value_date = _date_from_datetime(value)

            if not value_date:
                return False

            if date_from and value_date < date_from:
                return False

            if date_to and value_date > date_to:
                return False

            return True

        filtered = []

        for delivery in demo_delivery_orders:
            if delivery_number and delivery['delivery_number'] != delivery_number:
                continue

            if origin_reference and delivery['origin_reference'] != origin_reference:
                continue

            if sales_order_number and delivery['sales_order_number'] != sales_order_number:
                continue

            if purchase_order_number and delivery['purchase_order_number'] != purchase_order_number:
                continue

            if customer_code and delivery['customer_code'] != customer_code:
                continue

            if operation_type_name and delivery['operation_type_name'] != operation_type_name:
                continue

            if delivery_status and delivery['delivery_status'] != delivery_status:
                continue

            if company_code and delivery['company_code'] != company_code:
                continue

            if product_code and delivery['product_code'] != product_code:
                continue

            if cfdi_uuid and delivery['cfdi_uuid'] != cfdi_uuid:
                continue

            if cfdi_status and delivery['cfdi_status'] != cfdi_status:
                continue

            if not _date_in_range(
                delivery['scheduled_date'],
                scheduled_date_from,
                scheduled_date_to,
            ):
                continue

            filtered.append(delivery)

        response_data = _ok_payload(filtered)
        _create_api_log(
            payload={
                'params': dict(params),
            },
            response_data=response_data,
            user_id=user_id,
        )
        return _json(response_data)

    # -----------------------------------------------------------------------
    # PUT /api/v1/custom/delivery-order/{delivery_number}
    # -----------------------------------------------------------------------

    @http.route(
        '/api/v1/custom/delivery-order/<path:delivery_number>',
        type='http',
        auth='none',
        methods=['PUT'],
        csrf=False,
        cors='*',
    )
    def update_delivery_order(self, delivery_number, **_kwargs):
        user_id = _authenticate()

        if not user_id:
            response_data = _err_payload('API Key inválida o no proporcionada')
            _create_api_log(
                payload={
                    'delivery_number': delivery_number,
                },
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
                    'delivery_number': delivery_number,
                    'raw_body': request.httprequest.data.decode('utf-8', errors='ignore')
                    if request.httprequest.data else '',
                },
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        number = urllib.parse.unquote(delivery_number)

        if not number:
            response_data = _err_payload("El parámetro 'delivery_number' es obligatorio")
            _create_api_log(
                payload={
                    'delivery_number': delivery_number,
                    'body': body,
                },
                response_data=response_data,
                user_id=user_id,
            )
            return _json(response_data, status=400)

        data = {
            **_EXAMPLE_DELIVERY_ORDER_UPDATED,
            **body,
            'delivery_number': number,
        }

        response_data = _ok_payload(data)
        _create_api_log(
            payload={
                'delivery_number': number,
                'body': body,
            },
            response_data=response_data,
            user_id=user_id,
        )
        return _json(response_data)
