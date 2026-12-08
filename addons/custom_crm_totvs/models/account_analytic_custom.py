from odoo import models, fields


class AccountAnalyticAccountCustom(models.Model):
    _inherit = 'account.analytic.account'

    # INT-014 — Centro de Costos
    custom_cost_center_code = fields.Char(string='Código centro de costos TOTVS')
    custom_budget_period = fields.Char(string='Período presupuestal')
    custom_available_budget_amount = fields.Monetary(string='Presupuesto disponible', currency_field='currency_id')
    custom_committed_budget_amount = fields.Monetary(string='Presupuesto comprometido', currency_field='currency_id')
    custom_budget_exceeded = fields.Boolean(string='Presupuesto excedido')
    custom_extraordinary_approval_required = fields.Boolean(string='Aprobación extraordinaria requerida')
    custom_cost_distribution_required = fields.Boolean(string='Distribución de costos requerida')
    custom_cost_distribution_percent = fields.Float(string='Porcentaje distribución de costos')
    custom_active_for_crm_reporting = fields.Boolean(string='Activo para reportes CRM')


class AccountAnalyticPlanCustom(models.Model):
    _inherit = 'account.analytic.plan'

    # INT-016 — Clase de Valor
    custom_value_class_type = fields.Selection([
        ('cost', 'Costo'),
        ('revenue', 'Ingreso'),
        ('mixed', 'Mixto'),
    ], string='Tipo clase de valor')
    custom_allocation_policy = fields.Selection([
        ('fixed', 'Fijo'),
        ('proportional', 'Proporcional'),
        ('manual', 'Manual'),
    ], string='Política de asignación')
    custom_requires_project_code = fields.Boolean(string='Requiere código proyecto')
    custom_requires_cost_center_code = fields.Boolean(string='Requiere código centro de costos')
    custom_requires_company_code = fields.Boolean(string='Requiere código empresa')
    custom_active_for_purchase_flow = fields.Boolean(string='Activo para flujo de compra')
    custom_active_for_crm_reporting = fields.Boolean(string='Activo para reportes CRM')
