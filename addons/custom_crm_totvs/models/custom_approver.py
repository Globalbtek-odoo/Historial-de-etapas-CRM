from odoo import fields, models


class CustomApprover(models.Model):
    _name = 'custom.approver'
    _description = 'Aprobador para confirmar ventas'
    _rec_name = 'user_id'

    user_id = fields.Many2one(
        'res.users',
        string='Usuario',
        required=True,
    )
    # Gobierno: cotizaciones de proyectos de Gobierno (licitación).
    # Comercial: cotizaciones con margen de utilidad menor al mínimo. Los
    # aprobadores que ya existían quedan como Gobierno. Los cambios de
    # ejecutivo (res.partner) los aprueba cualquiera de los dos tipos.
    approval_type = fields.Selection([
        ('government', 'Gobierno'),
        ('margin', 'Comercial'),
    ], string='Tipo de aprobación', required=True, default='government')
    active = fields.Boolean(default=True)

    _user_unique = models.Constraint(
        'unique(user_id, approval_type)',
        'Este usuario ya está registrado como aprobador de este tipo.',
    )
