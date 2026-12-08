from odoo import models, fields


class CustomQuotationEvent(models.Model):
    _name = 'custom.quotation.event'
    _description = 'Estado intermedio de cotización'

    # INT-023 — Cotizaciones Estados Intermedios
    custom_quotation_event_reference = fields.Char(string='Referencia evento cotización')
    custom_quotation_status = fields.Selection([
        ('draft', 'Borrador'),
        ('sent', 'Enviada'),
        ('accepted', 'Aceptada'),
        ('lost', 'Perdida'),
        ('cancelled', 'Cancelada'),
    ], string='Estatus cotización')
    custom_previous_quotation_status = fields.Selection([
        ('draft', 'Borrador'),
        ('sent', 'Enviada'),
        ('accepted', 'Aceptada'),
        ('lost', 'Perdida'),
        ('cancelled', 'Cancelada'),
    ], string='Estatus anterior cotización')
    custom_status_change_datetime = fields.Datetime(string='Fecha/hora cambio de estatus')
    custom_status_changed_by = fields.Many2one('res.users', string='Cambiado por')
    custom_status_change_reason = fields.Text(string='Motivo cambio de estatus')
    custom_project_code = fields.Char(string='Código proyecto TOTVS')
    custom_quote_version = fields.Integer(string='Versión cotización')
    custom_requote_required = fields.Boolean(string='Recotización requerida')
    custom_requote_reason = fields.Text(string='Motivo recotización')
    custom_margin_percent = fields.Float(string='Margen (%)')
    custom_margin_approval_required = fields.Boolean(string='Aprobación de margen requerida')
    custom_margin_approval_status = fields.Selection([
        ('pending', 'Pendiente'),
        ('approved', 'Aprobado'),
        ('rejected', 'Rechazado'),
    ], string='Estatus aprobación margen')
    custom_margin_approved_by = fields.Many2one('res.users', string='Margen aprobado por')
    custom_margin_approved_datetime = fields.Datetime(string='Fecha/hora aprobación margen')
    custom_government_project = fields.Boolean(string='Proyecto gobierno')
    custom_direct_assignment = fields.Boolean(string='Asignación directa')
    custom_discount_applied = fields.Boolean(string='Descuento aplicado')
    custom_customer_po_received = fields.Boolean(string='OC cliente recibida')
    custom_customer_po_number = fields.Char(string='Número OC cliente')
    custom_customer_po_url = fields.Char(string='URL OC cliente')
    custom_ready_to_create_sales_order = fields.Boolean(string='Listo para crear pedido de venta')
    custom_totvs_sync_status = fields.Selection([
        ('pending', 'Pendiente'),
        ('synced', 'Sincronizado'),
        ('error', 'Error'),
    ], string='Estatus sincronización TOTVS')
    custom_totvs_sync_message = fields.Text(string='Mensaje sincronización TOTVS')
