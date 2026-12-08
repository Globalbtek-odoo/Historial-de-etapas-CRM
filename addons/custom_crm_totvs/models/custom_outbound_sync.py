from odoo import models, fields, api


class CustomOutboundSync(models.Model):
    _name = 'custom.outbound.sync'
    _inherit = ['mail.thread']
    _description = 'Registro de última sincronización outbound por conexión'
    _rec_name = 'connection_name'

    connection_name = fields.Char(
        string='Conexión',
        required=True,
        index=True,
    )
    last_sync_date = fields.Datetime(string='Última sincronización')
    last_status = fields.Selection([
        ('success', 'Éxito'),
        ('error', 'Error'),
    ], string='Último estatus')
    records_sent = fields.Integer(string='Registros enviados', default=0)
    records_processed = fields.Integer(string='Registros procesados', default=0)

    _connection_name_unique = models.Constraint(
        'unique(connection_name)',
        'Ya existe un registro para esta conexión.',
    )

    @api.model
    def cron_sync_conn_13_tes_catalog(self):
        from odoo.addons.api.services import outbound_sync
        outbound_sync.sync_tes_catalog(self.env)

    @api.model
    def cron_sync_conn_40_product_alta(self):
        from odoo.addons.api.services import outbound_sync
        outbound_sync.sync_products_alta(self.env)

    @api.model
    def cron_sync_conn_39_product_update(self):
        from odoo.addons.api.services import outbound_sync
        outbound_sync.sync_products_update(self.env)

    @api.model
    def cron_sync_conn_42_project_alta_batch(self):
        from odoo.addons.api.services import outbound_sync
        outbound_sync.sync_projects_alta_batch(self.env)

    @api.model
    def cron_sync_conn_43_project_update(self):
        from odoo.addons.api.services import outbound_sync
        outbound_sync.sync_projects_update(self.env)

    @api.model
    def cron_sync_conn_36_sale_order_update(self):
        from odoo.addons.api.services import outbound_sync
        outbound_sync.sync_orders_update(self.env)

    @api.model
    def cron_sync_conn_47_seller_sync(self):
        from odoo.addons.api.services import outbound_sync
        outbound_sync.sync_sellers(self.env)