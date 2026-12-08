from odoo import fields, models


class CustomNotificationRecipient(models.Model):
    _name = 'custom.notification.recipient'
    _description = 'Destinatarios de notificaciones (ventas confirmadas, proyectos confirmados y alta de SKU)'
    _rec_name = 'user_id'

    user_id = fields.Many2one(
        'res.users',
        string='Usuario',
        required=True,
    )
    notification_type = fields.Selection([
        ('sale_confirmed', 'Notificar ventas confirmadas (Comercial)'),
        ('sale_confirmed_government', 'Notificar ventas confirmadas (Gobierno)'),
        ('project_confirmed', 'Notificar proyectos confirmados'),
        ('sku_created', 'Notificar alta de SKU'),
        ('credit_review_rejected', 'Notificar revisión de crédito rechazada'),
        ('credit_review_stale', 'Notificar oportunidades +2 meses sin validar crédito'),
        ('invoice_requested', 'Notificar solicitud de factura'),
        ('purchase_created', 'Notificar compras a proveedor confirmadas'),
        ('vendor_bill_posted', 'Notificar facturas de proveedor'),
        ('customer_invoice_posted', 'Notificar facturas de cliente'),
    ], string='Tipo de notificación', required=True)
    active = fields.Boolean(default=True)

    _user_type_unique = models.Constraint(
        'unique(user_id, notification_type)',
        'Este usuario ya está registrado para este tipo de notificación.',
    )