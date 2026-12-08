from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    custom_log_enabled = fields.Boolean(
        string='Logs de endpoints',
        config_parameter='custom_crm_totvs.log_enabled',
    )
    custom_external_conn_log_enabled = fields.Boolean(
        string='Logs de conexión',
        config_parameter='custom_crm_totvs.external_conn_log_enabled',
    )
    custom_notification_log_enabled = fields.Boolean(
        string='Logs de notificaciones',
        config_parameter='custom_crm_totvs.notification_log_enabled',
    )
    custom_totvs_filial_code = fields.Char(
        string='Código de filial/sucursal TOTVS',
        config_parameter='custom_crm_totvs.totvs_filial_code',
        help='Código de filial (B1_FILIAL) que TOTVS espera en las conexiones salientes '
             'de productos, proyectos y pedidos de venta.',
    )
    custom_totvs_default_location_code = fields.Char(
        string='Almacén/ubicación por defecto TOTVS',
        config_parameter='custom_crm_totvs.totvs_default_location_code',
        help='Código de almacén (B1_LOCPAD) que se envía como ubicación por defecto '
             'de cada producto en la conexión 40 (alta de catálogo).',
    )
