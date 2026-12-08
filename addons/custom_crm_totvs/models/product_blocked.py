from odoo import models, fields
 
 
class ProductTemplateCustom(models.Model):
    _inherit = 'product.template'
 
    custom_product_blocked = fields.Boolean(
        string='Producto bloqueado',
        default=False,
    )
 