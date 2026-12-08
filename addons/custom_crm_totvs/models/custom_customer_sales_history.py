from odoo import models, fields


class CustomCustomerSalesHistory(models.Model):
    _name = 'custom.customer.sales.history'
    _description = 'Historial de ventas por cliente'

    # INT-010 — Historial de Ventas por Cliente (encabezado)
    currency_id = fields.Many2one(
        'res.currency', string='Moneda',
        default=lambda self: self.env.company.currency_id,
    )
    custom_customer_sales_history_reference = fields.Char(string='Referencia historial')
    custom_customer_code = fields.Char(string='Código cliente TOTVS')
    custom_partner_id = fields.Many2one('res.partner', string='Cliente')
    custom_credit_line_amount = fields.Monetary(string='Monto línea de crédito', currency_field='currency_id')
    custom_credit_available_amount = fields.Monetary(string='Crédito disponible', currency_field='currency_id')
    custom_credit_status = fields.Selection([
        ('approved', 'Aprobado'),
        ('suspended', 'Suspendido'),
        ('rejected', 'Rechazado'),
    ], string='Estatus crédito')
    custom_total_sales_amount = fields.Monetary(string='Total ventas', currency_field='currency_id')
    custom_total_sold_projects = fields.Integer(string='Total proyectos vendidos')
    custom_current_projects_count = fields.Integer(string='Proyectos activos')
    custom_last_sale_date = fields.Date(string='Fecha última venta')
    custom_last_sale_amount = fields.Monetary(string='Monto última venta', currency_field='currency_id')
    custom_average_sale_amount = fields.Monetary(string='Monto promedio de venta', currency_field='currency_id')
    custom_top_product_category = fields.Char(string='Categoría producto principal')
    custom_sales_history_period_start = fields.Date(string='Inicio período')
    custom_sales_history_period_end = fields.Date(string='Fin período')
    custom_history_sync_datetime = fields.Datetime(string='Fecha sincronización')
    custom_history_source_system = fields.Char(string='Sistema origen')


class CustomCustomerSalesHistoryLine(models.Model):
    _name = 'custom.customer.sales.history.line'
    _description = 'Línea de historial de ventas por cliente'

    # INT-010 — Historial de Ventas por Cliente (ítem)
    custom_history_id = fields.Many2one(
        'custom.customer.sales.history', string='Historial',
        ondelete='cascade',
    )
    custom_line_type = fields.Selection([
        ('sale', 'Venta'),
        ('return', 'Devolución'),
        ('credit_note', 'Nota de crédito'),
    ], string='Tipo línea')
    custom_project_code = fields.Char(string='Código proyecto TOTVS')
    custom_project_name = fields.Char(string='Nombre proyecto')
    custom_sales_order_number = fields.Char(string='Número pedido de venta')
    custom_invoice_number = fields.Char(string='Número factura')
    custom_sale_date = fields.Date(string='Fecha venta')
    custom_amount_total = fields.Float(string='Monto total')
    custom_currency_code = fields.Char(string='Código moneda')
    custom_status = fields.Selection([
        ('active', 'Activo'),
        ('cancelled', 'Cancelado'),
        ('returned', 'Devuelto'),
    ], string='Estatus')
    custom_product_category = fields.Char(string='Categoría producto')
    custom_quantity = fields.Float(string='Cantidad')
