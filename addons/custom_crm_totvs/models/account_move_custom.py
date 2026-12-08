from odoo import models, fields


class AccountMoveCustom(models.Model):
    _inherit = 'account.move'

    # INT-029 — Cancelación de factura/nota CFDI
    custom_cfdi_cancelled = fields.Boolean(string='CFDI Cancelado', default=False)
    custom_cfdi_cancellation_date = fields.Date(string='Fecha cancelación CFDI')
    custom_cfdi_cancellation_reason = fields.Char(string='Motivo cancelación CFDI')
    custom_cfdi_uuid_sustituto = fields.Char(string='UUID sustituto CFDI')
