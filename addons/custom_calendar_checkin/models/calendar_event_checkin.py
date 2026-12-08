import logging
from odoo import models, fields, api, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class CalendarEventCheckin(models.Model):
    _inherit = 'calendar.event'

    # Campos de Check-in
    custom_checkin_date = fields.Datetime(string='Fecha Check-in', readonly=True)
    custom_checkin_lat = fields.Float(string='Latitud Check-in', digits=(10, 7), readonly=True)
    custom_checkin_lng = fields.Float(string='Longitud Check-in', digits=(10, 7), readonly=True)
    custom_checkin_user_id = fields.Many2one('res.users', string='Check-in por', readonly=True)

    # Campos de Check-out
    custom_checkout_date = fields.Datetime(string='Fecha Check-out', readonly=True)
    custom_checkout_lat = fields.Float(string='Latitud Check-out', digits=(10, 7), readonly=True)
    custom_checkout_lng = fields.Float(string='Longitud Check-out', digits=(10, 7), readonly=True)
    custom_checkout_user_id = fields.Many2one('res.users', string='Check-out por', readonly=True)

    # Relación con las fotos
    custom_evidence_ids = fields.One2many(
        'custom.calendar.evidence', 'custom_event_id', string='Evidencias'
    )

    # Campos calculados para controlar visibilidad de botones
    custom_checkin_done = fields.Boolean(compute='_compute_checkin_done', store=False)
    custom_checkout_done = fields.Boolean(compute='_compute_checkout_done', store=False)
    custom_checkin_evidence_done = fields.Boolean(compute='_compute_evidence_done', store=False)
    custom_checkout_evidence_done = fields.Boolean(compute='_compute_evidence_done', store=False)

    @api.depends('custom_checkin_date')
    def _compute_checkin_done(self):
        for r in self:
            r.custom_checkin_done = bool(r.custom_checkin_date)

    @api.depends('custom_checkout_date')
    def _compute_checkout_done(self):
        for r in self:
            r.custom_checkout_done = bool(r.custom_checkout_date)

    @api.depends('custom_evidence_ids', 'custom_evidence_ids.custom_name')
    def _compute_evidence_done(self):
        for r in self:
            stages = r.custom_evidence_ids.mapped('custom_name')
            r.custom_checkin_evidence_done = 'checkin' in stages
            r.custom_checkout_evidence_done = 'checkout' in stages

    def action_do_checkin(self, latitude=0.0, longitude=0.0):
        self.ensure_one()
        if self.custom_checkin_date:
            raise UserError(_('El check-in ya fue realizado.'))
        self.write({
            'custom_checkin_date': fields.Datetime.now(),
            'custom_checkin_lat': latitude,
            'custom_checkin_lng': longitude,
            'custom_checkin_user_id': self.env.user.id,
        })
        return self._open_evidence_wizard_for('checkin')

    def action_do_checkout(self, latitude=0.0, longitude=0.0):
        self.ensure_one()
        if not self.custom_checkin_date:
            raise UserError(_('Primero realiza el check-in.'))
        if self.custom_checkout_date:
            raise UserError(_('El check-out ya fue realizado.'))
        self.write({
            'custom_checkout_date': fields.Datetime.now(),
            'custom_checkout_lat': latitude,
            'custom_checkout_lng': longitude,
            'custom_checkout_user_id': self.env.user.id,
        })
        return self._open_evidence_wizard_for('checkout')

    def _open_evidence_wizard_for(self, stage):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Evidencia — %s') % stage.capitalize(),
            'res_model': 'custom.calendar.evidence.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_custom_event_id': self.id,
                'default_custom_stage': stage,
            },
        }

    def action_open_evidence_wizard(self):
        self.ensure_one()
        if self.custom_checkin_done and not self.custom_checkout_done:
            stage = 'checkin'
        elif self.custom_checkout_done:
            stage = 'checkout'
        else:
            stage = 'checkin'
        return {
            'type': 'ir.actions.act_window',
            'name': _('Evidencia fotográfica'),
            'res_model': 'custom.calendar.evidence.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_custom_event_id': self.id,
                'default_custom_stage': stage,
            },
        }

    def action_open_checkin_geo(self):
        """Método puente — el JS lo intercepta para capturar la geo antes de llegar aquí."""
        return self.action_do_checkin()

    def action_open_checkout_geo(self):
        """Método puente — el JS lo intercepta para capturar la geo antes de llegar aquí."""
        return self.action_do_checkout()

    def action_ver_evento(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'calendar.event',
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_open_in_maps_checkin(self):
        self.ensure_one()
        if not self.custom_checkin_lat and not self.custom_checkin_lng:
            raise UserError(_('No hay coordenadas de check-in registradas.'))
        return {
            'type': 'ir.actions.act_url',
            'url': f'https://maps.google.com/?q={self.custom_checkin_lat},{self.custom_checkin_lng}',
            'target': 'new',
        }

    def action_open_in_maps_checkout(self):
        self.ensure_one()
        if not self.custom_checkout_lat and not self.custom_checkout_lng:
            raise UserError(_('No hay coordenadas de check-out registradas.'))
        return {
            'type': 'ir.actions.act_url',
            'url': f'https://maps.google.com/?q={self.custom_checkout_lat},{self.custom_checkout_lng}',
            'target': 'new',
        }