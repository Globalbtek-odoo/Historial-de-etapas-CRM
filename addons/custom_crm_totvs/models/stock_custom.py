from odoo import api, models, fields, _
from odoo.exceptions import UserError


def _warehouse_catalog_blocked(env):
    # Al crear una compañía/sucursal Odoo le crea su almacén y ubicaciones.
    if env.context.get('custom_allow_warehouse_catalog_edit'):
        return False
    value = env['ir.config_parameter'].sudo().get_param(
        'custom_crm_totvs.block_warehouse_catalog_edit', 'True'
    )
    return str(value).lower() in ('true', '1')


# Para reactivar: cambiar el parámetro de sistema
# "custom_crm_totvs.block_warehouse_catalog_edit" a False (Ajustes >
# Técnico > Parámetros del sistema). No se expone esa instrucción en el
# mensaje que ve el usuario.
#
# _BLOCKED_MSG() es una función, no una constante: traducir con _() a nivel
# de módulo/import ocurre antes de que exista idioma de contexto, y Odoo
# loguea "no translation language detected, skipping translation" en cada
# arranque. Envolviéndolo en función, la traducción se resuelve recién al
# llamarla dentro de create()/write()/unlink()/action_archive(), donde sí
# hay un env real.
def _BLOCKED_MSG():
    return _(
        "No está permitido dar de alta, modificar ni archivar almacenes/"
        "ubicaciones desde Odoo. Este catálogo es de solo lectura."
    )


class StockWarehouseCustom(models.Model):
    _inherit = 'stock.warehouse'

    # INT-011 — Almacén / Estructura
    custom_warehouse_erp_code = fields.Char(string='Código almacén TOTVS')
    custom_warehouse_type = fields.Selection([
        ('distribution_center', 'Centro de distribución'),
        ('branch', 'Sucursal'),
        ('transit', 'Tránsito'),
    ], string='Tipo de almacén')
    custom_region = fields.Char(string='Región')
    custom_crm_visibility = fields.Boolean(string='Visible en CRM')

    @api.model_create_multi
    def create(self, vals_list):
        if _warehouse_catalog_blocked(self.env):
            raise UserError(_BLOCKED_MSG())
        return super().create(vals_list)

    def write(self, vals):
        if _warehouse_catalog_blocked(self.env):
            raise UserError(_BLOCKED_MSG())
        return super().write(vals)

    def unlink(self):
        if _warehouse_catalog_blocked(self.env):
            raise UserError(_BLOCKED_MSG())
        return super().unlink()

    def action_archive(self):
        if _warehouse_catalog_blocked(self.env):
            raise UserError(_BLOCKED_MSG())
        return super().action_archive()


class StockLocationCustom(models.Model):
    _inherit = 'stock.location'

    # INT-011 — Almacén / Estructura (ítem)
    custom_location_code = fields.Char(string='Código ubicación TOTVS')

    @api.model_create_multi
    def create(self, vals_list):
        if _warehouse_catalog_blocked(self.env):
            raise UserError(_BLOCKED_MSG())
        return super().create(vals_list)

    def write(self, vals):
        if _warehouse_catalog_blocked(self.env):
            raise UserError(_BLOCKED_MSG())
        return super().write(vals)

    def unlink(self):
        if _warehouse_catalog_blocked(self.env):
            raise UserError(_BLOCKED_MSG())
        return super().unlink()

    def action_archive(self):
        if _warehouse_catalog_blocked(self.env):
            raise UserError(_BLOCKED_MSG())
        return super().action_archive()


class StockPickingCustom(models.Model):
    _inherit = 'stock.picking'

    # INT-017 — Remisión / Salida de Almacén (encabezado)
    custom_delivery_number = fields.Char(string='Número remisión TOTVS')
    custom_serie_remision = fields.Char(string='Serie remisión TOTVS')
    custom_remision_user = fields.Char(string='Usuario remisión TOTVS')
    custom_remision_date = fields.Date(string='Fecha remisión TOTVS')
    custom_sales_order_number = fields.Char(string='Número pedido de venta')
    custom_customer_code = fields.Char(string='Código cliente TOTVS')
    custom_project_code = fields.Char(string='Código proyecto TOTVS')
    custom_delivery_status = fields.Selection([
        ('pending', 'Pendiente'),
        ('in_transit', 'En tránsito'),
        ('delivered', 'Entregado'),
        ('returned', 'Devuelto'),
    ], string='Estatus entrega')
    custom_delivery_type = fields.Selection([
        ('standard', 'Estándar'),
        ('express', 'Express'),
        ('special', 'Especial'),
    ], string='Tipo entrega')
    custom_delivery_site_code = fields.Char(string='Código sitio entrega')
    custom_delivery_site_name = fields.Char(string='Nombre sitio entrega')
    custom_delivery_contact_name = fields.Char(string='Contacto en sitio de entrega')
    custom_material_ready = fields.Boolean(string='Material listo')
    custom_partial_delivery = fields.Boolean(string='Entrega parcial')
    custom_delivery_progress_percent = fields.Float(string='Progreso entrega (%)')
    custom_departure_datetime = fields.Datetime(string='Fecha/hora salida')
    custom_received_datetime = fields.Datetime(string='Fecha/hora recepción')
    custom_reception_evidence_url = fields.Char(string='URL evidencia recepción')
    custom_delivery_incident = fields.Boolean(string='Incidencia en entrega')
    custom_delivery_incident_reason = fields.Text(string='Motivo incidencia entrega')
    custom_customer_delivery_status = fields.Selection([
        ('pending', 'Pendiente'),
        ('acknowledged', 'Confirmado por cliente'),
        ('disputed', 'En disputa'),
    ], string='Estatus entrega por cliente')


class StockMoveLineCustom(models.Model):
    _inherit = 'stock.move.line'

    # INT-017 — Remisión / Salida de Almacén (ítem)
    custom_line_status = fields.Selection([
        ('pending', 'Pendiente'),
        ('done', 'Hecho'),
        ('partial', 'Parcial'),
        ('cancelled', 'Cancelado'),
    ], string='Estatus línea')
    custom_serial_numbers_text = fields.Text(string='Números de serie')