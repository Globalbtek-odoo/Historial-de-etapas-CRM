from odoo import fields, models, _
from odoo.exceptions import UserError
from odoo.tools.mail import is_html_empty


class CrmLeadLostCustom(models.TransientModel):
    _inherit = 'crm.lead.lost'

    lost_feedback = fields.Html(required=True)

    def action_lost_reason_apply(self):
        if is_html_empty(self.lost_feedback):
            raise UserError(_(
                'Debes indicar la nota de cierre para marcar la oportunidad '
                'como Perdido.'
            ))
        return super().action_lost_reason_apply()
