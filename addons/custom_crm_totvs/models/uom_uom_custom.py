from odoo import models, fields


class UomUomCustom(models.Model):
    _inherit = 'uom.uom'

    # INT-020 — Unidades de Medida
    custom_uom_code = fields.Char(string='Código UoM TOTVS')
    custom_external_uom_code = fields.Char(string='Código UoM externo')
    custom_uom_sync_reference = fields.Char(string='Referencia sincronización UoM')
    custom_uom_source_system = fields.Char(string='Sistema origen UoM')
    custom_active_for_product_sync = fields.Boolean(string='Activo para sincronización producto')
    custom_active_for_sales_orders = fields.Boolean(string='Activo para pedidos de venta')
    custom_active_for_purchase = fields.Boolean(string='Activo para compras')
