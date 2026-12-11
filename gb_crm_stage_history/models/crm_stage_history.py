from collections import defaultdict

from odoo import api, fields, models
from odoo.tools.misc import format_datetime

from ..utils.crm_stage_history import build_stage_history, render_stage_history


class CrmLead(models.Model):
    _inherit = 'crm.lead'

    gb_stage_history = fields.Html(
        string='Logs de etapas',
        compute='_compute_gb_stage_history',
        compute_sudo=False,
        help='Historial de cambios de etapa registrado por Odoo. Solo lectura.',
    )

    @api.depends('stage_id', 'message_ids.tracking_value_ids', 'message_ids.date')
    @api.depends_context('lang', 'tz', 'uid')
    def _compute_gb_stage_history(self):
        # Onchanges can contain NewIds: only query persisted, readable leads.
        leads = self.filtered(lambda lead: lead._origin.id)._origin
        leads.check_access('read')
        changes_by_lead = defaultdict(list)
        if leads:
            # Odoo 20 moved structured tracking to the optional standard
            # mail_tracking module, declared as an explicit dependency.
            # Confirm stage-field access and respect the caller's message
            # visibility before accessing the admin-only tracking records.
            leads.mapped('stage_id')
            messages = self.env['mail.message'].search([
                ('model', '=', 'crm.lead'),
                ('res_id', 'in', leads.ids),
            ])
            tracking = self.env['mail.tracking.value'].sudo().search([
                ('field_id.model', '=', 'crm.lead'),
                ('field_id.name', '=', 'stage_id'),
                ('mail_message_id', 'in', messages.ids),
            ])
            for change in tracking:
                message = change.mail_message_id
                changes_by_lead[message.res_id].append({
                    'date': message.date,
                    'message_id': message.id,
                    'tracking_id': change.id,
                    'old_stage': change.old_value_char,
                    'new_stage': change.new_value_char,
                })

        for lead in self:
            rows = build_stage_history(changes_by_lead[lead._origin.id])
            lead.gb_stage_history = render_stage_history(
                rows,
                format_date=lambda date: format_datetime(
                    self.env, date, tz=self.env.context.get('tz') or False,
                ),
                date_label=self.env._('Fecha'),
                stage_label=self.env._('Etapa'),
                unknown_date=self.env._('Sin fecha registrada'),
                empty_message=self.env._('No hay cambios de etapa registrados.'),
            )
