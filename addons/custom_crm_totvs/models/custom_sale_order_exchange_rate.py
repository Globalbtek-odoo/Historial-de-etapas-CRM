from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class CustomSaleOrderExchangeRate(models.Model):
    """Tipo de cambio de una moneda extranjera capturado en una cotización.
    Las filas las administra sale.order._compute_custom_exchange_rate_ids."""
    _name = 'custom.sale.order.exchange.rate'
    _description = 'Tipo de cambio de la cotización'
    _order = 'order_id, currency_id'

    order_id = fields.Many2one(
        comodel_name='sale.order',
        string='Pedido',
        required=True,
        ondelete='cascade',
        index=True,
    )
    currency_id = fields.Many2one(
        comodel_name='res.currency',
        string='Moneda',
        required=True,
        ondelete='restrict',
    )
    exchange_rate = fields.Float(string='Tipo de cambio', digits=(16, 6), required=True)

    _order_currency_unique = models.Constraint(
        'unique(order_id, currency_id)',
        'Solo puede haber un tipo de cambio por moneda en cada cotización.',
    )

    @api.constrains('exchange_rate')
    def _check_exchange_rate(self):
        for rate in self:
            if rate.exchange_rate <= 0:
                raise ValidationError(_(
                    'El tipo de cambio de %(currency)s debe ser mayor a 0.'
                ) % {'currency': rate.currency_id.name})
