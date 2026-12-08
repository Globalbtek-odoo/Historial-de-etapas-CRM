from odoo import fields, models


class MiddlewareInfo(models.Model):
    _name = 'middleware.info'
    _description = 'Configuración conexión middleware'
   

    url_middleware = fields.Text(string="Url",required=True,)
    user_middleware = fields.Text(string="Usuario",required=True,)
    password_middleware = fields.Char(string="Contraseña",required=True,)