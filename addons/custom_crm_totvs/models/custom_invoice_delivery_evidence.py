from odoo import api, fields, models, _
from odoo.exceptions import ValidationError
from odoo.tools import float_compare


class CustomInvoiceDeliveryEvidence(models.Model):
    _name = 'custom.invoice.delivery.evidence'
    _description = 'Evidencia de entrega por línea de factura'
    _order = 'id'

    custom_move_line_id = fields.Many2one(
        comodel_name='account.move.line',
        string='Línea de factura',
        required=True,
        index=True,
        ondelete='cascade',
    )
    custom_move_id = fields.Many2one(
        related='custom_move_line_id.move_id',
        string='Factura',
        store=True,
        index=True,
    )
    custom_product_id = fields.Many2one(
        related='custom_move_line_id.product_id',
        string='Producto',
    )
    custom_invoiced_qty = fields.Float(
        related='custom_move_line_id.quantity',
        string='Cantidad facturada',
    )
    custom_line_pending_qty = fields.Float(
        related='custom_move_line_id.custom_pending_qty',
        string='Cantidad pendiente por entregar',
    )
    custom_delivered_qty = fields.Float(
        string='Cantidad entregada',
        digits='Product Unit',
    )
    custom_evidence_file = fields.Binary(
        string='Evidencia',
        attachment=True,
    )
    custom_evidence_filename = fields.Char(string='Nombre de archivo de evidencia')

    @api.constrains('custom_evidence_file')
    def _check_custom_evidence_file(self):
        missing = self.filtered(lambda evidence: not evidence.custom_evidence_file)
        if missing:
            raise ValidationError(_(
                "Falta subir la Evidencia en: %(products)s.",
                products=', '.join(
                    missing.mapped(lambda evidence: evidence.custom_product_id.display_name or '')
                ),
            ))

    @api.constrains('custom_delivered_qty', 'custom_move_line_id')
    def _check_custom_delivered_qty(self):
        for evidence in self:
            if (evidence.custom_delivered_qty or 0.0) <= 0.0:
                raise ValidationError(_("La cantidad entregada debe ser mayor a cero."))
        precision = self.env['decimal.precision'].precision_get('Product Unit')
        for line in self.mapped('custom_move_line_id'):
            delivered = sum(
                qty or 0.0 for qty in line.custom_delivery_evidence_ids.mapped('custom_delivered_qty')
            )
            invoiced = line.quantity or 0.0
            if float_compare(delivered, invoiced, precision_digits=precision) > 0:
                raise ValidationError(_(
                    "La cantidad entregada total (%(delivered)s) de «%(product)s» supera "
                    "la cantidad facturada (%(invoiced)s).",
                    delivered=delivered,
                    product=line.product_id.display_name or line.name or '',
                    invoiced=invoiced,
                ))
