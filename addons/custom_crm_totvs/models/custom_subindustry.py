from odoo import fields, models


class CustomSubindustry(models.Model):
    """Catálogo de Subgiro: detalle de la Industria (Giro Comercial) del
    contacto y de la oportunidad. Gestionado solo por Administradores de
    Sistema (ver ir.model.access.csv); cualquier usuario puede seleccionarlo."""
    _name = 'custom.subindustry'
    _description = 'Subgiro'
    _order = 'name'

    name = fields.Char(string='Subgiro', required=True)
    active = fields.Boolean(default=True)

    _name_unique = models.Constraint(
        'unique(name)',
        'Ya existe un Subgiro con este nombre.',
    )
