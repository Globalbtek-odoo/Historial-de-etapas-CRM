from odoo import models, fields


class CustomSalesBudget(models.Model):
    _name = 'custom.sales.budget'
    _description = 'Presupuesto de ventas'

    # INT-024 — Presupuesto de Ventas (encabezado)
    currency_id = fields.Many2one(
        'res.currency', string='Moneda',
        default=lambda self: self.env.company.currency_id,
    )
    custom_sales_budget_reference = fields.Char(string='Referencia presupuesto')
    custom_budget_version = fields.Char(string='Versión presupuesto')
    custom_budget_year = fields.Integer(string='Año presupuestal')
    custom_budget_period = fields.Char(string='Período presupuestal')
    custom_budget_scope = fields.Selection([
        ('global', 'Global'),
        ('team', 'Equipo de ventas'),
        ('salesperson', 'Vendedor'),
        ('customer', 'Cliente'),
        ('category', 'Categoría'),
    ], string='Alcance presupuesto')
    custom_sales_team_name = fields.Char(string='Nombre equipo de ventas')
    custom_salesperson_code = fields.Char(string='Código vendedor TOTVS')
    custom_customer_code = fields.Char(string='Código cliente TOTVS')
    custom_product_category = fields.Char(string='Categoría producto')
    custom_budget_amount = fields.Monetary(string='Monto presupuesto', currency_field='currency_id')
    custom_forecast_amount = fields.Monetary(string='Monto pronóstico', currency_field='currency_id')
    custom_actual_sales_amount = fields.Monetary(string='Ventas reales', currency_field='currency_id')
    custom_variance_amount = fields.Monetary(string='Varianza', currency_field='currency_id')
    custom_variance_percent = fields.Float(string='Varianza (%)')
    custom_budget_status = fields.Selection([
        ('draft', 'Borrador'),
        ('submitted', 'Enviado'),
        ('approved', 'Aprobado'),
        ('rejected', 'Rechazado'),
        ('closed', 'Cerrado'),
    ], string='Estatus presupuesto')
    custom_approved_by = fields.Many2one('res.users', string='Aprobado por')
    custom_approved_datetime = fields.Datetime(string='Fecha/hora aprobación')
    custom_source_system = fields.Char(string='Sistema origen')
    custom_sync_datetime = fields.Datetime(string='Fecha sincronización')


class CustomSalesBudgetLine(models.Model):
    _name = 'custom.sales.budget.line'
    _description = 'Línea de presupuesto de ventas'

    # INT-024 — Presupuesto de Ventas (ítem)
    currency_id = fields.Many2one(
        related='custom_budget_id.currency_id', store=True,
    )
    custom_budget_id = fields.Many2one(
        'custom.sales.budget', string='Presupuesto',
        ondelete='cascade',
    )
    custom_budget_period = fields.Char(string='Período presupuestal')
    custom_sales_team_id = fields.Many2one('crm.team', string='Equipo de ventas')
    custom_salesperson_id = fields.Many2one('res.users', string='Vendedor')
    custom_customer_id = fields.Many2one('res.partner', string='Cliente')
    custom_product_category_id = fields.Many2one('product.category', string='Categoría producto')
    custom_analytic_account_id = fields.Many2one('account.analytic.account', string='Cuenta analítica')
    custom_budget_amount = fields.Monetary(string='Monto presupuesto', currency_field='currency_id')
    custom_forecast_amount = fields.Monetary(string='Monto pronóstico', currency_field='currency_id')
    custom_actual_sales_amount = fields.Monetary(string='Ventas reales', currency_field='currency_id')
    custom_variance_amount = fields.Monetary(string='Varianza', currency_field='currency_id')
    custom_variance_percent = fields.Float(string='Varianza (%)')
    custom_budget_status = fields.Selection([
        ('draft', 'Borrador'),
        ('submitted', 'Enviado'),
        ('approved', 'Aprobado'),
        ('rejected', 'Rechazado'),
        ('closed', 'Cerrado'),
    ], string='Estatus presupuesto')
