from odoo import fields, models


class CustomBusinessGroup(models.Model):
    """Catálogo de Grupo Empresarial (ej. Lala, ICA) para agrupar distintas
    razones sociales de un mismo grupo. Gestionado solo por Administradores
    de Sistema (ver ir.model.access.csv); cualquier usuario puede
    seleccionarlo (solo lectura del catálogo) desde el contacto."""
    _name = 'custom.business.group'
    _description = 'Grupo Empresarial'
    _order = 'name'

    name = fields.Char(string='Grupo Empresarial', required=True)
    active = fields.Boolean(default=True)

    _name_unique = models.Constraint(
        'unique(name)',
        'Ya existe un Grupo Empresarial con este nombre.',
    )
