from odoo import models, fields


class ResCurrencyCustom(models.Model):
    _inherit = 'res.currency'

    # Contabilidad > Configuración > Monedas: código de la moneda en TOTVS.
    custom_totvs_code = fields.Char(string='Código TOTVS')


class ResCurrencyRateCustom(models.Model):
    _inherit = 'res.currency.rate'

    # INT-019 — Monedas y Tipos de Cambio
    custom_exchange_rate_reference = fields.Char(string='Referencia tipo de cambio TOTVS')
    custom_rate_source_system = fields.Char(string='Sistema origen tasa')
    custom_rate_source_name = fields.Char(string='Nombre fuente tasa')
    custom_rate_type = fields.Selection([
        ('official', 'Oficial'),
        ('commercial', 'Comercial'),
        ('fix', 'Fix'),
    ], string='Tipo tasa')
    custom_rate_date = fields.Date(string='Fecha tasa')
    custom_rate_datetime = fields.Datetime(string='Fecha/hora tasa')
    custom_base_currency_code = fields.Char(string='Código moneda base')
    custom_target_currency_code = fields.Char(string='Código moneda destino')
    custom_exchange_rate_value = fields.Float(string='Valor tipo de cambio', digits=(16, 6))
    custom_inverse_exchange_rate_value = fields.Float(string='Valor tipo de cambio inverso', digits=(16, 6))
    custom_valid_from = fields.Date(string='Válido desde')
    custom_valid_to = fields.Date(string='Válido hasta')
    custom_active_for_quotes = fields.Boolean(string='Activo para cotizaciones')
    custom_active_for_sales_orders = fields.Boolean(string='Activo para pedidos de venta')
    custom_active_for_invoices = fields.Boolean(string='Activo para facturas')
