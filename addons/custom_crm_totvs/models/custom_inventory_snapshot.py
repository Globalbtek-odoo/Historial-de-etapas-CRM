from odoo import models, fields


class CustomInventorySnapshot(models.Model):
    _name = 'custom.inventory.snapshot'
    _description = 'Snapshot de inventario'

    # INT-012 — Inventarios / Stock
    custom_inventory_snapshot_code = fields.Char(string='Código snapshot inventario')
    custom_inventory_type = fields.Selection([
        ('available', 'Disponible'),
        ('reserved', 'Reservado'),
        ('in_transit', 'En tránsito'),
    ], string='Tipo inventario')
    custom_reserved_project_code = fields.Char(string='Código proyecto reservado')
    custom_reserved_sales_order_number = fields.Char(string='Número pedido reservado')
    custom_stock_movement_reason = fields.Text(string='Motivo movimiento de stock')
    custom_material_ready_for_delivery = fields.Boolean(string='Material listo para entrega')
    custom_partial_delivery_status = fields.Selection([
        ('pending', 'Pendiente'),
        ('partial', 'Parcial'),
        ('complete', 'Completo'),
    ], string='Estatus entrega parcial')
    custom_inventory_incidence_reason = fields.Text(string='Motivo incidencia inventario')
