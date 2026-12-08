from odoo import models, fields


class CustomDocumentType(models.Model):
    _name = 'custom.document.type'
    _description = 'Tipo de documento de expediente'

    name = fields.Char(string='Nombre')
    code = fields.Char(string='Código')
    description = fields.Text(string='Descripción')
    active = fields.Boolean(string='Activo', default=True)
