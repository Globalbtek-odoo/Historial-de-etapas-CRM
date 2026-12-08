from odoo import api, fields, models, _

from .document_notification import SKIP_CONTEXT_KEY, notify_document_recipients


class AccountPaymentTermCustom(models.Model):
    _inherit = 'account.payment.term'

    # INT-007 — Condiciones de Pago
    custom_payment_term_code = fields.Char(string='Código condición pago TOTVS')


class AccountBankStatementCustom(models.Model):
    _inherit = 'account.bank.statement'

    # INT-013 — Conciliación Bancaria
    custom_reconciliation_reference = fields.Char(string='Referencia conciliación TOTVS')
    custom_difference_amount = fields.Float(string='Monto diferencia')
    custom_difference_reason = fields.Text(string='Motivo diferencia')
    custom_manual_review_required = fields.Boolean(string='Revisión manual requerida')
    custom_bank_proof_url = fields.Char(string='URL comprobante bancario')
    custom_reconciliation_notes = fields.Text(string='Notas conciliación')


class AccountAccountCustom(models.Model):
    _inherit = 'account.account'

    # INT-015 — Ítem Contable
    custom_accounting_item_code = fields.Char(string='Código ítem contable TOTVS')
    custom_corporate_catalog_code = fields.Char(string='Código catálogo corporativo')
    custom_expense_type = fields.Selection([
        ('operational', 'Operativo'),
        ('capital', 'Capital'),
        ('administrative', 'Administrativo'),
    ], string='Tipo gasto')
    custom_purchase_category_code = fields.Char(string='Código categoría compra')
    custom_cost_distribution_required = fields.Boolean(string='Distribución de costos requerida')
    custom_bridge_account_required = fields.Boolean(string='Cuenta puente requerida')
    custom_bridge_account_status = fields.Selection([
        ('pending', 'Pendiente'),
        ('active', 'Activo'),
        ('closed', 'Cerrado'),
    ], string='Estatus cuenta puente')
    custom_active_for_purchase_flow = fields.Boolean(string='Activo para flujo de compra')


class AccountMoveCustom(models.Model):
    _inherit = 'account.move'

    custom_cfdi_cancelled = fields.Boolean(string='CFDI cancelado en ERP')
    custom_cfdi_cancellation_date = fields.Date(string='Fecha cancelación CFDI')
    custom_cfdi_cancellation_reason = fields.Char(string='Motivo cancelación CFDI')
    custom_cfdi_uuid_sustituto = fields.Char(string='UUID sustituto CFDI')
    custom_serie = fields.Char(string='Serie')
    # Endpoint de factura de proveedor: "id_odoo_pv" (ID de Odoo del pedido
    # de venta) es opcional y se guarda tal cual llega (o vacío).
    custom_id_odoo_pv = fields.Char(string='ID odoo PV', copy=False)

    custom_delivery_type = fields.Selection([
        ('remision', 'Remisión'),
        ('invoice', 'Factura'),
    ], string='Tipo de entrega')
    custom_total_delivered_amount = fields.Monetary(
        string='Total precio entregado',
        currency_field='currency_id',
        compute='_compute_custom_delivery_totals',
        store=True,
    )
    custom_total_pending_amount = fields.Monetary(
        string='Total precio pendiente por entregar',
        currency_field='currency_id',
        compute='_compute_custom_delivery_totals',
        store=True,
    )

    def action_post(self):
        res = super().action_post()
        # Publicación manual de la factura. Los endpoints de factura publican
        # con SKIP_CONTEXT_KEY y notifican ellos mismos al final de la
        # petición.
        if not self.env.context.get(SKIP_CONTEXT_KEY):
            posted = self.filtered(lambda move: move.state == 'posted')
            posted.filtered(lambda move: move.move_type == 'in_invoice')._notify_vendor_bill_posted(
                source=_('Confirmación manual en Odoo'),
            )
            posted.filtered(lambda move: move.move_type == 'out_invoice')._notify_customer_invoice_posted(
                source=_('Confirmación manual en Odoo'),
            )
        return res

    def _notify_vendor_bill_posted(self, source):
        """Notificación al usuario final: factura de proveedor."""
        notify_document_recipients(
            self,
            notification_type='vendor_bill_posted',
            template_xmlid='custom_crm_totvs.mail_template_vendor_bill_posted',
            source=source,
            group_label=_('Notificar facturas de proveedor'),
        )

    def _notify_customer_invoice_posted(self, source):
        """Notificación al usuario final: factura de cliente."""
        notify_document_recipients(
            self,
            notification_type='customer_invoice_posted',
            template_xmlid='custom_crm_totvs.mail_template_customer_invoice_posted',
            source=source,
            group_label=_('Notificar facturas de cliente'),
        )

    @api.depends(
        'invoice_line_ids.display_type',
        'invoice_line_ids.custom_delivered_amount',
        'invoice_line_ids.custom_pending_amount',
    )
    def _compute_custom_delivery_totals(self):
        for move in self:
            product_lines = move.invoice_line_ids.filtered(lambda line: line.display_type == 'product')
            move.custom_total_delivered_amount = sum(
                line.custom_delivered_amount or 0.0 for line in product_lines
            )
            move.custom_total_pending_amount = sum(
                line.custom_pending_amount or 0.0 for line in product_lines
            )


class AccountMoveLineCustom(models.Model):
    _inherit = 'account.move.line'

    custom_delivery_evidence_ids = fields.One2many(
        comodel_name='custom.invoice.delivery.evidence',
        inverse_name='custom_move_line_id',
        string='Evidencias de entrega',
    )
    custom_delivered_qty = fields.Float(
        string='Cantidad entregada',
        digits='Product Unit',
        compute='_compute_custom_delivery_amounts',
        store=True,
    )
    custom_pending_qty = fields.Float(
        string='Cantidad pendiente por entregar',
        digits='Product Unit',
        compute='_compute_custom_delivery_amounts',
        store=True,
    )
    custom_delivered_amount = fields.Monetary(
        string='Precio entregado',
        currency_field='currency_id',
        compute='_compute_custom_delivery_amounts',
        store=True,
    )
    custom_pending_amount = fields.Monetary(
        string='Precio pendiente por entregar',
        currency_field='currency_id',
        compute='_compute_custom_delivery_amounts',
        store=True,
    )

    @api.depends(
        'display_type',
        'quantity',
        'price_unit',
        'price_subtotal',
        'custom_delivery_evidence_ids.custom_delivered_qty',
    )
    def _compute_custom_delivery_amounts(self):
        """Precio entregado = Precio unitario × Cantidad entregada;
        Precio pendiente = Importe (subtotal) − Precio entregado."""
        for line in self:
            if line.display_type != 'product':
                line.custom_delivered_qty = 0.0
                line.custom_pending_qty = 0.0
                line.custom_delivered_amount = 0.0
                line.custom_pending_amount = 0.0
                continue
            delivered_qty = sum(
                qty or 0.0 for qty in line.custom_delivery_evidence_ids.mapped('custom_delivered_qty')
            )
            delivered_amount = (line.price_unit or 0.0) * delivered_qty
            line.custom_delivered_qty = delivered_qty
            line.custom_pending_qty = (line.quantity or 0.0) - delivered_qty
            line.custom_delivered_amount = delivered_amount
            line.custom_pending_amount = (line.price_subtotal or 0.0) - delivered_amount

    def action_open_delivery_evidence(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Registrar entrega'),
            'res_model': 'account.move.line',
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(self.env.ref('custom_crm_totvs.view_move_line_form_custom_delivery_evidence').id, 'form')],
            'target': 'new',
            'context': {'default_custom_move_line_id': self.id},
        }
