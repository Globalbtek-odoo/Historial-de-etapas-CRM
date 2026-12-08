from odoo import models, fields


class CustomBlacklistRecord(models.Model):
    _name = 'custom.blacklist.record'
    _description = 'Registro de lista negra'

    # INT-006 — Lista Negra
    custom_blacklist_reference = fields.Char(string='Referencia lista negra')
    custom_entity_type = fields.Selection([
        ('customer', 'Cliente'),
        ('vendor', 'Proveedor'),
        ('contact', 'Contacto'),
    ], string='Tipo entidad')
    custom_entity_code = fields.Char(string='Código entidad')
    custom_restriction_status = fields.Selection([
        ('active', 'Activo'),
        ('lifted', 'Levantado'),
        ('under_review', 'En revisión'),
    ], string='Estatus restricción')
    custom_restriction_reason = fields.Text(string='Motivo restricción')
    custom_restriction_date = fields.Date(string='Fecha restricción')
    custom_restricted_by = fields.Char(string='Restringido por')
    custom_override_approval_required = fields.Boolean(string='Aprobación de excepción requerida')
    custom_override_approval_status = fields.Selection([
        ('pending', 'Pendiente'),
        ('approved', 'Aprobado'),
        ('rejected', 'Rechazado'),
    ], string='Estatus aprobación excepción')
    custom_rehabilitation_status = fields.Selection([
        ('pending', 'Pendiente'),
        ('approved', 'Aprobado'),
        ('rejected', 'Rechazado'),
    ], string='Estatus rehabilitación')
    custom_incident_history_summary = fields.Text(string='Resumen historial incidencias')
