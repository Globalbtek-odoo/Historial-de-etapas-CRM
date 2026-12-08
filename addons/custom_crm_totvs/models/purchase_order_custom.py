import logging

from odoo import _, fields, models

from .document_notification import SKIP_CONTEXT_KEY, notify_document_recipients

_logger = logging.getLogger(__name__)


class PurchaseOrderCustom(models.Model):
    _inherit = 'purchase.order'

    # INT-0xx — Órdenes de compra (resumen), pestaña "TOTVS" en Compras.
    custom_project_code = fields.Char(string='Código proyecto TOTVS')
    custom_sale_order_id = fields.Many2one(
        comodel_name='sale.order',
        string='Orden de venta asociada',
        ondelete='set null',
        copy=False,
    )

    def button_confirm(self):
        res = super().button_confirm()
        # Confirmación manual en Compras. El endpoint de órdenes de compra
        # confirma con SKIP_CONTEXT_KEY y notifica él mismo al final de la
        # petición (con o sin confirmación).
        if not self.env.context.get(SKIP_CONTEXT_KEY):
            self.filtered(lambda order: order.state in ('purchase', 'done'))._notify_purchase_created(
                source=_('Confirmación manual en Odoo'),
            )
        return res

    def _notify_purchase_created(self, source=None):
        """Notificación al usuario final: orden de compra. Se dispara cuando
        llega una petición al endpoint de órdenes de compra o cuando se
        confirma una OC a mano. Queda en el chatter de la OC y avisa a
        "Notificar compras a proveedor confirmadas". Un error al notificar
        no impide crear ni confirmar la orden."""
        notify_document_recipients(
            self,
            notification_type='purchase_created',
            template_xmlid='custom_crm_totvs.mail_template_purchase_created',
            source=source or _('Registro manual en Odoo'),
            group_label=_('Notificar compras a proveedor confirmadas'),
        )
