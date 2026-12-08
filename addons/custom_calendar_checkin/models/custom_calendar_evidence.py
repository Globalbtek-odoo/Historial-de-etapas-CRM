from odoo import models, fields


class CustomCalendarEvidence(models.Model):
    _name = 'custom.calendar.evidence'
    _description = 'Evidencia fotográfica de visita'
    _order = 'custom_capture_date desc'

    custom_event_id = fields.Many2one(
        'calendar.event',
        string='Evento',
        required=True,
        ondelete='cascade',
    )
    custom_name = fields.Char(string='Descripción', default='Evidencia')
    custom_image = fields.Binary(string='Imagen', required=True, attachment=True)
    custom_image_filename = fields.Char(string='Nombre de archivo')
    custom_capture_date = fields.Datetime(
        string='Fecha de captura',
        default=fields.Datetime.now,
    )
    custom_uploaded_by = fields.Many2one(
        'res.users',
        string='Subido por',
        default=lambda self: self.env.user,
        readonly=True,
    )