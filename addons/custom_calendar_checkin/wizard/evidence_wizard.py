from odoo import models, fields, _  
from odoo.exceptions import UserError


class CustomCalendarEvidenceWizard(models.TransientModel):
    _name = 'custom.calendar.evidence.wizard'
    _description = 'Wizard — Evidencia fotográfica'

    custom_event_id = fields.Many2one('calendar.event', required=True, readonly=True)
    custom_stage = fields.Char(string='Etapa', readonly=True)
    custom_new_evidence_ids = fields.One2many(
        'custom.calendar.evidence.wizard.line', 'custom_wizard_id', string='Nuevas imágenes'
    )

    def action_save_evidence(self):
        self.ensure_one()
        if not self.custom_new_evidence_ids:
            raise UserError(_('Agrega al menos una imagen.'))
        for line in self.custom_new_evidence_ids:
            self.env['custom.calendar.evidence'].create({
                'custom_event_id': self.custom_event_id.id,
                'custom_name': self.custom_stage or 'checkin',
                'custom_image': line.custom_image,
                'custom_image_filename': line.custom_image_filename,
            })
        return {'type': 'ir.actions.act_window_close'}


class CustomCalendarEvidenceWizardLine(models.TransientModel):
    _name = 'custom.calendar.evidence.wizard.line'
    _description = 'Línea de evidencia'

    custom_wizard_id = fields.Many2one(
        'custom.calendar.evidence.wizard', ondelete='cascade'
    )
    custom_name = fields.Char(string='Descripción')
    custom_image = fields.Binary(string='Imagen', required=True)
    custom_image_filename = fields.Char(string='Nombre de archivo')