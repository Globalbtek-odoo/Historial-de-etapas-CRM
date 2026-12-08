from odoo import models, fields


class IrAttachmentCustom(models.Model):
    _inherit = 'ir.attachment'

    # INT-022 — Documentos del Expediente
    custom_document_reference = fields.Char(string='Referencia documento TOTVS')
    custom_case_file_reference = fields.Char(string='Referencia expediente')
    custom_project_code = fields.Char(string='Código proyecto TOTVS')
    custom_sales_order_number = fields.Char(string='Número pedido de venta')
    custom_odoo_quote_number = fields.Char(string='Número cotización Odoo')
    custom_customer_code = fields.Char(string='Código cliente TOTVS')
    custom_document_type_id = fields.Many2one('custom.document.type', string='Tipo de documento')
    custom_document_category = fields.Selection([
        ('legal', 'Legal'),
        ('technical', 'Técnico'),
        ('commercial', 'Comercial'),
        ('financial', 'Financiero'),
    ], string='Categoría documento')
    custom_document_status = fields.Selection([
        ('pending', 'Pendiente'),
        ('uploaded', 'Cargado'),
        ('validated', 'Validado'),
        ('rejected', 'Rechazado'),
    ], string='Estatus documento')
    custom_document_validation_required = fields.Boolean(string='Validación requerida')
    custom_document_validation_status = fields.Selection([
        ('pending', 'Pendiente'),
        ('approved', 'Aprobado'),
        ('rejected', 'Rechazado'),
    ], string='Estatus validación documento')
    custom_document_rejection_reason = fields.Text(string='Motivo rechazo documento')
    custom_required_for_order_sync = fields.Boolean(string='Requerido para sincronización pedido')
    custom_required_for_invoicing = fields.Boolean(string='Requerido para facturación')
    custom_uploaded_by = fields.Many2one('res.users', string='Cargado por')
    custom_uploaded_datetime = fields.Datetime(string='Fecha/hora carga')
    custom_validated_by = fields.Many2one('res.users', string='Validado por')
    custom_validated_datetime = fields.Datetime(string='Fecha/hora validación')
    custom_source_system = fields.Char(string='Sistema origen')
    custom_target_system = fields.Char(string='Sistema destino')
