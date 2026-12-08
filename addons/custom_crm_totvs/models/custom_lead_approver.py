from odoo import fields, models


class CustomLeadApprover(models.Model):
    _name = 'custom.lead.approver'
    _description = 'Aprobador de prospectos (Leads) - dirección'
    _rec_name = 'user_id'

    user_id = fields.Many2one(
        'res.users',
        string='Usuario',
        required=True,
    )
    active = fields.Boolean(default=True)

    _user_unique = models.Constraint(
        'unique(user_id)',
        'Este usuario ya está registrado como aprobador de prospectos.',
    )