from odoo import models, fields, api


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    custom_status = fields.Selection(
        selection=[
            ('exists', 'El producto existe en el catalogo'),
            ('not_exists', 'El producto no existe en el catalogo'),
        ],
        string='Status',
        readonly=True,
        copy=False,
    )
    custom_sku_created = fields.Boolean(
        string='SKU Created',
        default=False,
    )
