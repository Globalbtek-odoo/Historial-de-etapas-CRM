import logging
from urllib.parse import quote

import psycopg2
from lxml import etree

from odoo import api, fields, models, _
from odoo.fields import Command
from odoo.exceptions import UserError

from .approval_notification import notify_seller_of_approval

_logger = logging.getLogger(__name__)

GOVERNMENT_CUSTOMER_TYPES = ('proyectos_gobierno', 'proyectos_gobierno_sin_licitacion')

# Fields that do NOT trigger the approval-cycle reset when written
_APPROVAL_RESET_EXCLUDED = frozenset({
    'custom_approval_state',
    'custom_requote_count',
    'custom_total_margin_percent',
    'custom_margin_requires_approval',
    'custom_total_delivered_price',
    'custom_sync_status',
    'custom_sync_log',
    'custom_vendor_po_sync_status',
    'custom_vendor_po_sync_log',
    'custom_customer_po_number',
    'custom_customer_po_file',
    'custom_customer_po_filename',
    'custom_erp_order_status',
    'custom_autocomplete_order_id',
    'custom_requires_additional_project_docs',
    'custom_installation_file_1',
    'custom_installation_file_1_filename',
    'custom_installation_file_2',
    'custom_installation_file_2_filename',
    'custom_installation_file_3',
    'custom_installation_file_3_filename',
    'custom_additional_project_docs_notified',
    'custom_additional_project_docs_notified_at',
    'custom_additional_project_docs_notified_by_id',
    'custom_invoice_requested',
    'custom_invoice_requested_at',
    'custom_invoice_requested_by_id',
    'custom_invoice_requested_notified_to',
    'custom_portal_invoice_uploaded',
    'custom_portal_invoice_uploaded_at',
    'custom_portal_invoice_uploaded_by_id',
    'custom_cancellation_reason',
    'message_main_attachment_id',
    'write_uid',
    'write_date',
    # Si una cotización ya fue aprobada, cambiar estos campos NO debe pedir
    # aprobación de nuevo: son datos fiscales/comerciales que TOTVS/el
    # vendedor puede ajustar después de aprobada sin que eso implique
    # renegociar margen o condiciones que ya fueron revisadas.
    'l10n_mx_edi_cfdi_to_public',
    'l10n_mx_edi_payment_method_id',
    'l10n_mx_edi_payment_policy',
    'l10n_mx_edi_usage',
    'pricelist_id',
    'payment_term_id',
})

# Any direct change to these sale.order.line fields invalidates a previous
# approval, because it can change the commercial conditions or the margin.
_MARGIN_SENSITIVE_LINE_FIELDS = frozenset({
    'product_id',
    'product_uom_qty',
    'product_uom_id',
    'price_unit',
    'discount',
    'custom_vendor_cost',
    'custom_margin_percent',
    'custom_price_currency_id',
    'custom_cost_currency_id',
    'display_type',
})

# Datos internos de seguimiento de cobranza: no viajan a TOTVS (Conexión 36).
_PORTAL_INVOICE_FIELDS = frozenset({
    'custom_portal_invoice_uploaded',
    'custom_portal_invoice_uploaded_at',
    'custom_portal_invoice_uploaded_by_id',
})

# Capturar el motivo tampoco es una modificación para TOTVS: el campo no viaja
# en el pedido y la cancelación ya se avisa al cambiar el estado.
_NOT_SENT_TO_TOTVS_FIELDS = _PORTAL_INVOICE_FIELDS | {
    'custom_cancellation_reason',
    'custom_customer_po_file',
    'custom_customer_po_filename',
    'custom_vendor_po_sync_status',
    'custom_vendor_po_sync_log',
}

# "Destino de la partida": qué partidas van en el Pedido de Venta (Conexiones
# 35/36) y cuáles en la solicitud de almacén desde pedido de venta (60/61/62).
CUSTOMER_DESTINATIONS = frozenset({'invoice_customer', 'invoice_customer_purchase_vendor'})
VENDOR_DESTINATIONS = frozenset({'purchase_vendor', 'invoice_customer_purchase_vendor'})

# Lo único que se puede escribir en un pedido con factura de cliente
# registrada u orden de compra a proveedor ligada: seguimiento de
# facturación/cobranza (puede seguir facturándose por partes), datos que
# regresa TOTVS y escrituras técnicas de Odoo (token del portal al imprimir
# o enviar, pagos en línea, adjunto principal).
_LOCKED_ORDER_ALLOWED_FIELDS = _PORTAL_INVOICE_FIELDS | {
    'custom_invoice_requested',
    'custom_invoice_requested_at',
    'custom_invoice_requested_by_id',
    'custom_invoice_requested_notified_to',
    'custom_sync_status',
    'custom_sync_log',
    'custom_vendor_po_sync_status',
    'custom_vendor_po_sync_log',
    'custom_erp_order_status',
    'custom_billing_status',
    'custom_collection_status',
    'custom_additional_project_docs_notified',
    'custom_additional_project_docs_notified_at',
    'custom_additional_project_docs_notified_by_id',
    'access_token',
    'transaction_ids',
    'message_main_attachment_id',
    'write_uid',
    'write_date',
}

# Notas por línea: se pueden capturar aunque el pedido ya esté confirmado o
# facturado, porque no cambian condiciones comerciales ni viajan a TOTVS.
_LINE_NOTE_FIELDS = frozenset({'custom_line_note'})
_NOTE_ROW_FIELDS = frozenset({'name', 'sequence', 'display_type'})


class ProjectProjectCustom(models.Model):
    _inherit = 'project.project'

    custom_project_code = fields.Char(
        string='Código proyecto TOTVS',
        index=True,
        copy=False,
    )


class SaleOrderCustom(models.Model):
    _inherit = 'sale.order'

    @api.model
    def get_view(self, view_id=None, view_type='form', **options):
        """Forma de pago (SAT) obligatoria en el formulario. Se marca aquí y no
        con XML porque el campo lo agrega la localización mexicana
        (l10n_mx_edi), de la que este addon no depende."""
        result = super().get_view(view_id, view_type, **options)
        if view_type != 'form':
            return result
        arch = etree.fromstring(result['arch'])
        for node in arch.xpath("//field[@name='l10n_mx_edi_payment_method_id'][not(ancestor::field)]"):
            node.set('required', 'True')
        # Con factura de cliente registrada u orden de compra a proveedor
        # ligada el pedido no se modifica: todos los campos del formulario
        # quedan de solo lectura (write() lo valida).
        invoice_lock = (
            "(custom_has_posted_invoice or custom_has_purchase_order) "
            "and state in ('sale', 'done')"
        )
        for node in arch.xpath("//field[not(ancestor::field)]"):
            readonly = (node.get('readonly') or '').strip()
            if readonly in ('1', 'True', 'true'):
                continue
            # Campos de solo lectura por definición (calculados sin inverse,
            # ej. project_count/tasks_count de los botones inteligentes): si
            # se les pone un readonly condicional, Odoo los dibuja como input
            # editable y los botones se estiran. Se dejan como están.
            field = self._fields.get(node.get('name'))
            if not readonly and (field is None or field.readonly):
                continue
            node.set('readonly', f'({readonly}) or ({invoice_lock})' if readonly else invoice_lock)
        result['arch'] = etree.tostring(arch, encoding='unicode')
        return result

    custom_vendor_cost = fields.Monetary(
        string='Costo unitario',
        currency_field='currency_id',
    )

    custom_margin_percent = fields.Float(
        string='Margen de utilidad (%)',
        digits=(16, 2),
    )
    custom_total_margin_percent = fields.Float(
        string='Margen de utilidad total',
        compute='_compute_custom_total_margin_percent',
        store=True,
        digits=(16, 2),
    )
    custom_margin_requires_approval = fields.Boolean(
        string='Margen requiere aprobación',
        compute='_compute_custom_total_margin_percent',
        store=True,
    )
    custom_total_delivered_price = fields.Monetary(
        string='Total precio entregado',
        currency_field='currency_id',
        compute='_compute_custom_total_delivered_price',
        store=True,
    )
    custom_seller = fields.Many2one(
        comodel_name='res.partner',
        string='Vendedor lista completa',
        domain=[('custom_is_seller', '=', True)],
        ondelete='set null',
    )

    # INT-003 — Cotizaciones y Pedido de Venta (encabezado)
    # El vendedor elige un proyecto ya dado de alta en TOTVS (CRM,
    # 25/11/2026); código y nombre se toman de él.
    custom_project_id = fields.Many2one(
        comodel_name='project.project',
        string='Nombre del Proyecto',
        domain="[('custom_project_code', '!=', False)]",
        ondelete='restrict',
        copy=True,
        tracking=True,
    )
    custom_project_code = fields.Char(string='Código proyecto TOTVS')
    custom_customer_po_number = fields.Char(string='Orden de compra del cliente')
    custom_customer_po_file = fields.Binary(
        string='(Archivo) Orden de compra del cliente',
        attachment=True,
        copy=False,
    )
    custom_customer_po_filename = fields.Char(copy=False)
    custom_customer_po_status = fields.Selection([
        ('pending', 'Pendiente'),
        ('received', 'Recibida'),
        ('validated', 'Validada'),
    ], string='Estatus OC cliente')
    custom_po_quote_match_status = fields.Selection([
        ('match', 'Coincide'),
        ('partial', 'Parcial'),
        ('no_match', 'No coincide'),
    ], string='Estatus cotización vs OC')
    custom_po_difference_reason = fields.Text(string='Motivo diferencia OC')
    custom_quote_status = fields.Selection([
        ('draft', 'Borrador'),
        ('sent', 'Enviada'),
        ('accepted', 'Aceptada'),
        ('lost', 'Perdida'),
    ], string='Estatus cotización')
    custom_margin_approval_status = fields.Selection([
        ('pending', 'Pendiente'),
        ('approved', 'Aprobado'),
        ('rejected', 'Rechazado'),
    ], string='Estatus aprobación margen')
    custom_approved_margin_percent = fields.Float(string='Margen aprobado (%)')
    custom_government_project = fields.Boolean(string='Proyecto gobierno')
    custom_direct_assignment = fields.Boolean(string='Asignación directa')
    custom_discount_applied = fields.Boolean(string='Descuento aplicado')
    custom_installation_required = fields.Boolean(string='Instalación requerida')
    custom_installation_system = fields.Selection([
        ('client', 'Cliente'),
        ('us', 'Nosotros'),
        ('third_party', 'Tercero'),
    ], string='Sistema de instalación')
    custom_billing_conditions = fields.Text(string='Condiciones de facturación')
    custom_material_reception_date = fields.Date(string='Fecha recepción material')
    custom_special_billing_required = fields.Boolean(string='Facturación especial requerida')
    custom_special_billing_reason = fields.Text(string='Motivo facturación especial')
    custom_erp_order_status = fields.Selection([
        ('pending', 'Pendiente'),
        ('confirmed', 'Confirmado'),
        ('in_process', 'En proceso'),
        ('delivered', 'Entregado'),
        ('invoiced', 'Facturado'),
        ('cancelled', 'Cancelado'),
    ], string='Estatus pedido ERP')
    custom_billing_status = fields.Selection([
        ('pending', 'Pendiente'),
        ('partial', 'Parcial'),
        ('complete', 'Completo'),
    ], string='Estatus facturación')
    custom_collection_status = fields.Selection([
        ('pending', 'Pendiente'),
        ('partial', 'Parcial'),
        ('collected', 'Cobrado'),
        ('overdue', 'Vencido'),
    ], string='Estatus cobranza')
    custom_lost_reason = fields.Text(string='Motivo pérdida')
    custom_cancellation_reason = fields.Text(
        string='Motivo de cancelación',
        copy=False,
        tracking=True,
    )
    custom_lost_competitor_name = fields.Char(string='Nombre competidor')
    custom_requote_reason = fields.Text(string='Motivo recotización')
    custom_sync_status = fields.Selection([
        ('pending', 'Pendiente'),
        ('synced', 'Sincronizado'),
        ('error', 'Error'),
    ], string='Estatus sincronización')
    custom_sync_log = fields.Text(string='Log sincronización')
    # Solicitud de almacén desde pedido de venta (partidas con Destino
    # "Comprar al proveedor"): estatus del alta y referencia que devuelve TOTVS.
    custom_vendor_po_sync_status = fields.Selection([
        ('pending', 'Pendiente'),
        ('synced', 'Sincronizado'),
        ('error', 'Error'),
    ], string='Estatus solicitud de almacén TOTVS', copy=False)
    custom_vendor_po_sync_log = fields.Char(string='Folio solicitud de almacén TOTVS', copy=False)
    # Conexión 35 guarda en custom_sync_log el id_totvs que devuelve TOTVS
    # al dar de alta el pedido (ver outbound_sync.apply_order_result).
    custom_totvs_order_id = fields.Char(
        string='ID TOTVS',
        compute='_compute_custom_totvs_order_id',
    )
    is_sale_approver = fields.Boolean(
        string='Es aprobador de venta',
        compute='_compute_is_sale_approver',
    )

    custom_approval_state = fields.Selection(
        selection=[
            ('not_requested', 'Sin solicitar'),
            ('pending', 'Pendiente de aprobación'),
            ('approved', 'Aprobada'),
            ('rejected', 'Rechazada'),
        ],
        string='Estado de aprobación',
        default='not_requested',
        copy=False,
        tracking=True,
    )

    custom_parent_order_id = fields.Many2one(
        comodel_name='sale.order',
        string='Folio padre',
        readonly=True,
        copy=False,
        index=True,
        ondelete='set null',
        help=(
            'Cotización de Gobierno desde la que se duplicó este registro.'
        ),
    )

    custom_requote_count = fields.Integer(
        string='Ciclos de recotización',
        default=0,
        copy=False,
        tracking=True,
    )

    # INT-005 — Pestaña "TOTVS" en Ventas: datos de proyecto capturados al
    # cotizar. Al confirmar, si la venta generó un project.project (ver
    # _apply_custom_project_details), se copian aquí para ese proyecto.
    custom_project_name = fields.Char(
        string='Nombre del Proyecto (texto)',
        size=255,
    )
    custom_project_estimated_amount = fields.Float(
        string='Monto total de orden de compra del cliente',
    )
    # Documentos y gastos relacionados con el proyecto
    custom_project_file_1 = fields.Binary(
        string='Archivo 1',
        attachment=True,
        copy=False,
    )
    custom_project_file_1_filename = fields.Char(
        string='Nombre del archivo 1',
        copy=False,
    )

    custom_project_file_2 = fields.Binary(
        string='Archivo 2',
        attachment=True,
        copy=False,
    )
    custom_project_file_2_filename = fields.Char(
        string='Nombre del archivo 2',
        copy=False,
    )

    custom_project_file_3 = fields.Binary(
        string='Archivo 3',
        attachment=True,
        copy=False,
    )
    custom_project_file_3_filename = fields.Char(
        string='Nombre del archivo 3',
        copy=False,
    )

    custom_project_file_4 = fields.Binary(
        string='Archivo 4',
        attachment=True,
        copy=False,
    )
    custom_project_file_4_filename = fields.Char(
        string='Nombre del archivo 4',
        copy=False,
    )

    custom_project_file_5 = fields.Binary(
        string='Archivo 5',
        attachment=True,
        copy=False,
    )
    custom_project_file_5_filename = fields.Char(
        string='Nombre del archivo 5',
        copy=False,
    )

    # Archivos complementarios cuando el proyecto requiere instalación.
    # Al activar el check y guardar se notifica al área de proyectos.
    custom_requires_additional_project_docs = fields.Boolean(
        string=(
            '¿Se requiere documentación adicional del área de proyectos?'
        ),
        default=False,
        tracking=True,
    )
    custom_additional_project_docs_notified = fields.Boolean(
        string='Documentación adicional notificada',
        default=False,
        copy=False,
        readonly=True,
    )
    custom_additional_project_docs_notified_at = fields.Datetime(
        string='Fecha de notificación de documentación adicional',
        copy=False,
        readonly=True,
    )
    custom_additional_project_docs_notified_by_id = fields.Many2one(
        comodel_name='res.users',
        string='Notificado por',
        copy=False,
        readonly=True,
    )
    # Ventas: el vendedor solicita la facturación de un pedido ya confirmado.
    # Igual que custom_requires_additional_project_docs, es reenviable: si se
    # desmarca y se vuelve a marcar, se dispara la notificación de nuevo y se
    # actualizan estos campos de solo lectura.
    custom_invoice_requested = fields.Boolean(
        string='Solicitar Factura',
        default=False,
        copy=False,
        tracking=True,
    )
    custom_invoice_requested_at = fields.Datetime(
        string='Fecha de solicitud de factura',
        copy=False,
        readonly=True,
    )
    custom_invoice_requested_by_id = fields.Many2one(
        comodel_name='res.users',
        string='Quien solicitó la factura',
        copy=False,
        readonly=True,
    )
    custom_invoice_requested_notified_to = fields.Char(
        string='Se notificó a',
        copy=False,
        readonly=True,
    )
    custom_portal_invoice_uploaded = fields.Boolean(
        string='Factura en el portal de proveedor del cliente',
        default=False,
        copy=False,
        tracking=True,
    )
    custom_portal_invoice_uploaded_at = fields.Datetime(
        string='Fecha de subida en el portal de proveedor del cliente',
        copy=False,
        readonly=True,
    )
    custom_portal_invoice_uploaded_by_id = fields.Many2one(
        comodel_name='res.users',
        string='Quien realizó la carga de la factura',
        copy=False,
        readonly=True,
    )
    custom_installation_file_1 = fields.Binary(
        string='Archivo instalación 1',
        attachment=True,
        copy=False,
    )
    custom_installation_file_1_filename = fields.Char(
        string='Nombre del archivo de instalación 1',
        copy=False,
    )
    custom_installation_file_2 = fields.Binary(
        string='Archivo instalación 2',
        attachment=True,
        copy=False,
    )
    custom_installation_file_2_filename = fields.Char(
        string='Nombre del archivo de instalación 2',
        copy=False,
    )
    custom_installation_file_3 = fields.Binary(
        string='Archivo instalación 3',
        attachment=True,
        copy=False,
    )
    custom_installation_file_3_filename = fields.Char(
        string='Nombre del archivo de instalación 3',
        copy=False,
    )

    custom_project_estimated_close_date = fields.Date(
        string='Fecha estimada de cierre',
    )
    custom_project_installation_date = fields.Date(
        string='Fecha de instalación de proyecto / suministro',
        copy=False,
    )
    custom_supplier_purchase_date = fields.Date(
        string='Fecha de compra al proveedor',
        copy=False,
    )
    custom_project_type = fields.Selection([
        ('03', '03 - MATERIAL + SERVICIOS'),
        ('11', '11 - OPERACION'),
        ('12', '12 - MANTENIMIENTO'),
        ('13', '13 - OPERACIÓN + MANTENIMIENTO'),
    ], string='Tipo de proyecto', default='03')

    @api.onchange('custom_project_id')
    def _onchange_custom_project_id(self):
        for order in self:
            order.custom_project_code = order.custom_project_id.custom_project_code or False
            order.custom_project_name = order.custom_project_id.name or False

    @api.model
    def _custom_project_code_vals(self, vals):
        """Código y nombre del proyecto = los del proyecto elegido, y ese
        proyecto queda ligado a la venta (botón inteligente "Proyectos"). El
        proyecto es opcional: vaciarlo limpia código, nombre y liga."""
        if 'custom_project_id' not in vals:
            return vals
        project = self.env['project.project'].sudo().browse(vals['custom_project_id'] or [])
        vals = dict(
            vals,
            custom_project_code=project.custom_project_code or False,
            custom_project_name=project.name or False,
        )
        if 'project_id' in self._fields:
            vals['project_id'] = project.id or False
        return vals

    def _compute_project_ids(self):
        """Botón inteligente "Proyectos" (sale_project): si el vendedor eligió
        "Nombre del Proyecto", el botón lleva solo a ese proyecto."""
        super()._compute_project_ids()
        for order in self.filtered('custom_project_id'):
            order.project_ids = order.custom_project_id
            order.project_count = 1

    @api.model
    def default_get(self, fields_list):
        """Ver ProjectProjectCustom.default_get: un ir.default guardado con
        una opción ya eliminada de la selección (ej. 'standard', de antes de
        que este campo se limitara a sus códigos actuales) truena el ORM en cuanto
        se crea un registro nuevo sin el campo explícito en los vals."""
        defaults = super().default_get(fields_list)
        selection = dict(self._fields['custom_project_type'].selection)
        if defaults.get('custom_project_type') not in selection:
            defaults.pop('custom_project_type', None)
        return defaults

    @api.constrains('custom_project_estimated_amount')
    def _check_custom_project_estimated_amount(self):
        for order in self:
            amount = order.custom_project_estimated_amount
            if amount and not (0 <= amount <= 900000000):
                raise UserError(_(
                    'El monto estimado del proyecto debe ser un número entre '
                    '0 y 900,000,000.'
                ))

    # Pestaña "Gobierno": visible solo si el contacto tiene
    # 'Tipo de cliente' = 'Proyectos Gobierno'. Se define aquí (no se reusa
    # el campo homónimo de custom_reportes_gobierno)
    custom_is_government_client = fields.Boolean(
        string='Cliente gobierno',
        compute='_compute_custom_is_government_client',
    )
    # Solo "Gobierno CON licitación" pide la sección "Confirmación de fallo de
    # licitación" (evidencia y los dos archivos); "SIN licitación" sigue las
    # mismas reglas sin esa sección (CRM, 25/11/2026).
    custom_government_bidding = fields.Boolean(
        string='Gobierno con licitación',
        compute='_compute_custom_is_government_client',
    )

    @api.depends('partner_id.custom_customer_type', 'opportunity_id.custom_customer_type')
    def _compute_custom_is_government_client(self):
        for order in self:
            # "Tipo de cliente" puede haberse sobreescrito a nivel
            # oportunidad sin afectar el valor original del contacto (ver
            # crm_lead_custom.py) — si hay oportunidad vinculada, su valor
            # manda; si no, se usa el del contacto (cotizaciones sin
            # oportunidad, o generadas antes de este cambio).
            customer_type = (
                order.opportunity_id.custom_customer_type
                or order.partner_id.custom_customer_type
            )
            order.custom_is_government_client = customer_type in GOVERNMENT_CUSTOMER_TYPES
            order.custom_government_bidding = customer_type == 'proyectos_gobierno'

    # Gobierno (con o sin licitación) siempre pide aprobación (CRM,
    # 25/11/2026). Antes la venta directa (NO licitación) no la pedía.
    custom_government_requires_approval = fields.Boolean(
        string='Gobierno requiere aprobación',
        compute='_compute_custom_government_requires_approval',
    )

    @api.depends('custom_is_government_client')
    def _compute_custom_government_requires_approval(self):
        for order in self:
            order.custom_government_requires_approval = order.custom_is_government_client

    # Solo lectura: refleja "Grupo Empresarial" y "Tipo de cliente" del
    # contacto/oportunidad vinculados, para que el vendedor vea el dato sin
    # poder editarlo desde la cotización.
    custom_business_group_id = fields.Many2one(
        related='partner_id.custom_business_group_id',
        string='Grupo Empresarial',
        readonly=True,
        store=True,
    )
    custom_customer_type = fields.Selection(
        related='opportunity_id.custom_customer_type',
        string='Tipo de cliente',
        readonly=True,
    )
    custom_government_project_type = fields.Selection(
        related='opportunity_id.custom_government_project_type',
        string='Tipo de proyecto de Gobierno',
        readonly=True,
    )

    custom_gov_file_1 = fields.Binary(string='Archivo gobierno 1', attachment=True)
    custom_gov_file_1_filename = fields.Char(string='Nombre de archivo de gobierno 1')
    custom_gov_file_2 = fields.Binary(string='Archivo gobierno 2', attachment=True)
    custom_gov_file_2_filename = fields.Char(string='Nombre de archivo de gobierno 2')
    custom_gov_file_3 = fields.Binary(string='Archivo gobierno 3', attachment=True)
    custom_gov_file_3_filename = fields.Char(string='Nombre de archivo de gobierno 3')
    custom_gov_file_4 = fields.Binary(string='Archivo gobierno 4', attachment=True)
    custom_gov_file_4_filename = fields.Char(string='Nombre de archivo de gobierno 4')
    custom_gov_file_5 = fields.Binary(string='Archivo gobierno 5', attachment=True)
    custom_gov_file_5_filename = fields.Char(string='Nombre de archivo de gobierno 5')
    custom_gov_file_evidence = fields.Binary(string='Evidencia de licitación ganada', attachment=True)
    custom_gov_file_evidence_filename = fields.Char(string='Nombre de archivo de evidencia de licitación ganada')
    custom_gov_award_confirmation_file_1 = fields.Binary(
        string='Archivo 1 - Confirmación de fallo de licitación',
        attachment=True,
        copy=False,
    )
    custom_gov_award_confirmation_file_1_filename = fields.Char(
        string='Nombre del archivo 1 de confirmación de fallo',
        copy=False,
    )
    custom_gov_award_confirmation_file_2 = fields.Binary(
        string='Archivo 2 - Confirmación de fallo de licitación',
        attachment=True,
        copy=False,
    )
    custom_gov_award_confirmation_file_2_filename = fields.Char(
        string='Nombre del archivo 2 de confirmación de fallo',
        copy=False,
    )
    custom_requote_count_display = fields.Char(
        string='Ciclos de recotización #',
        compute='_compute_requote_count_display',
    )

    @api.depends('custom_requote_count')
    def _compute_requote_count_display(self):
        for order in self:
            order.custom_requote_count_display = f"Ciclos de recotización: {order.custom_requote_count}"

    custom_autocomplete_order_id = fields.Many2one(
        comodel_name='sale.order',
        string='Autocompletar',
        copy=False,
        domain="[('partner_id', '=', partner_id), ('id', '!=', id)]",
        help='Selecciona una cotización anterior del mismo cliente para copiar su configuración.',
    )

    @api.depends('custom_sync_log')
    def _compute_custom_totvs_order_id(self):
        for order in self:
            order.custom_totvs_order_id = (order.custom_sync_log or '').strip() or False

    custom_has_posted_invoice = fields.Boolean(
        string='Tiene factura registrada',
        compute='_compute_custom_has_posted_invoice',
    )
    custom_has_purchase_order = fields.Boolean(
        string='Tiene orden de compra a proveedor',
        compute='_compute_custom_has_purchase_order',
    )

    # Órdenes de compra que TOTVS liga a esta venta (endpoint
    # purchase-order-summary, id_odoo_pv / sales_order).
    custom_purchase_order_ids = fields.One2many(
        comodel_name='purchase.order',
        inverse_name='custom_sale_order_id',
        string='Órdenes de compra TOTVS',
        readonly=True,
    )
    custom_purchase_order_count = fields.Integer(
        string='Órdenes de compra',
        compute='_compute_custom_purchase_order_count',
    )

    def _compute_custom_purchase_order_count(self):
        counts = dict(self.env['purchase.order'].sudo()._read_group(
            [('custom_sale_order_id', 'in', self.ids)],
            ['custom_sale_order_id'],
            ['__count'],
        ))
        for order in self:
            order.custom_purchase_order_count = counts.get(order._origin, 0)

    def action_view_custom_purchase_orders(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Órdenes de compra'),
            'res_model': 'purchase.order',
            'view_mode': 'list,form',
            'domain': [('custom_sale_order_id', '=', self.id)],
            'context': {'default_custom_sale_order_id': self.id, 'create': False},
        }

    custom_exchange_rate_ids = fields.One2many(
        comodel_name='custom.sale.order.exchange.rate',
        inverse_name='order_id',
        string='Moneda',
        compute='_compute_custom_exchange_rate_ids',
        store=True,
        readonly=False,
    )

    @api.depends(
        'order_line.custom_price_currency_id',
        'order_line.custom_cost_currency_id',
        'order_line.display_type',
    )
    def _compute_custom_exchange_rate_ids(self):
        """Una fila por moneda extranjera usada en las líneas. Las que ya
        existen conservan el tipo de cambio capturado."""
        mxn = self.env.ref('base.MXN')
        for order in self:
            lines = order.order_line.filtered(lambda line: not line.display_type)
            used = (lines.custom_price_currency_id | lines.custom_cost_currency_id) - mxn
            rates = order.custom_exchange_rate_ids
            commands = [
                Command.delete(rate.id)
                for rate in rates
                if rate.currency_id not in used
            ]
            commands += [
                Command.create({
                    'currency_id': currency.id,
                    'exchange_rate': order._custom_default_exchange_rate(currency),
                })
                for currency in used - rates.currency_id
            ]
            if commands:
                order.custom_exchange_rate_ids = commands

    def _custom_default_exchange_rate(self, currency):
        """Último tipo de cambio configurado en Contabilidad, en pesos por
        unidad de la moneda."""
        self.ensure_one()
        rate = self.env['res.currency']._get_conversion_rate(
            currency,
            self.env.ref('base.MXN'),
            self.company_id or self.env.company,
            fields.Date.context_today(self),
        )
        return round(rate, 6)

    @api.depends('custom_margin_requires_approval', 'custom_government_requires_approval')
    @api.depends_context('uid')
    def _compute_is_sale_approver(self):
        """Aprobador de esta cotización: estar en el grupo del motivo por el
        que requiere aprobación (Gobierno y/o Comercial)."""
        user_types = set(self.env['custom.approver'].search([
            ('user_id', '=', self.env.uid),
        ]).mapped('approval_type'))
        for order in self:
            order.is_sale_approver = bool(user_types & order._get_approval_types())

    def _get_approval_types(self):
        """Grupos de aprobadores que corresponden a esta cotización: Gobierno
        (proyecto de licitación) y/o Comercial (margen menor). Si no se identifica el
        motivo, ambos, para no dejar la solicitud sin destinatario."""
        self.ensure_one()
        types = set()
        if self.custom_government_requires_approval:
            types.add('government')
        if self.custom_margin_requires_approval:
            types.add('margin')
        return types or {'government', 'margin'}

    @api.depends(
        'order_line.custom_vendor_cost',
        'order_line.custom_price_currency_id',
        'order_line.custom_cost_currency_id',
        'order_line.display_type',
        'custom_exchange_rate_ids.exchange_rate',
        'partner_id.custom_blacklist_status',
    )
    def _compute_custom_total_margin_percent(self):
        """Calcula el margen total usando la cantidad y el costo de líneas."""
        for order in self:
            commercial_lines, total_margin = order._get_current_margin_data()
            order.custom_total_margin_percent = total_margin
            order.custom_margin_requires_approval = bool(commercial_lines) and (
                total_margin < 10.0
                or (
                    total_margin > 10.0
                    and order.partner_id.custom_blacklist_status == 'blocked'
                )
            )

    @api.depends('order_line.custom_delivered_price', 'order_line.display_type')
    def _compute_custom_total_delivered_price(self):
        for order in self:
            order.custom_total_delivered_price = sum(
                line.custom_delivered_price or 0.0
                for line in order.order_line
                if not line.display_type
            )

    def _get_current_margin_data(self):
        """Obtiene las líneas y el margen total actuales sin depender del compute store.

        Margen de utilidad total (%) = (Σ por línea de (importe - costo
        unitario * cantidad)) / Σ importes * 100, donde importe = precio de
        venta * cantidad. Es un promedio ponderado por importe, no una suma
        simple de los porcentajes por línea. Precios y costos se convierten
        antes a MXN con el tipo de cambio de la cotización. Se redondea a los
        2 decimales que se muestran para que el límite del 10% no dependa de
        residuos de la conversión (ej. 9.9999999).
        """
        self.ensure_one()
        commercial_lines = self.order_line.filtered(
            lambda line: not line.display_type
        )
        total_amount = sum(
            line._custom_price_mxn() * line.product_uom_qty for line in commercial_lines
        )
        total_profit = sum(
            (line._custom_price_mxn() - line._custom_cost_mxn()) * line.product_uom_qty
            for line in commercial_lines
        )
        total_margin = round(total_profit / total_amount * 100.0, 2) if total_amount else 0.0
        return commercial_lines, total_margin

    def _current_margin_requires_approval(self):
        """Evalúa el margen real al ejecutar la acción solicitada."""
        self.ensure_one()
        commercial_lines, total_margin = self._get_current_margin_data()
        requires_approval = bool(commercial_lines) and (
            total_margin < 10.0
            or (
                total_margin > 10.0
                and self.partner_id.custom_blacklist_status == 'blocked'
            )
        )
        return requires_approval, total_margin

    def _reset_approval_after_margin_line_change(self):
        """Invalida una aprobación si después se modifican las líneas."""
        orders_to_reset = self.filtered(
            lambda order: (
                order.custom_approval_state == 'approved'
                and order.state in ('draft', 'sent')
            )
        )
        if not orders_to_reset:
            return

        orders_to_reset.with_context(skip_approval_reset=True).write({
            'custom_approval_state': 'not_requested',
        })
        opportunities = orders_to_reset.mapped('opportunity_id').filtered(bool)
        if opportunities:
            opportunities._move_to_stage_programmatic('En aprobación')

    def action_request_approval(self):
        self.ensure_one()

        if self.custom_is_government_client and not self.partner_id.commercial_partner_id.vat:
            raise UserError(_(
                "Debe capturar el RFC del cliente antes de mandar la "
                "cotización a aprobar."
            ))

        approval_types = self._get_approval_types()
        approvers = self.env["custom.approver"].sudo().search([
            ("user_id", "!=", False),
            ("user_id.active", "=", True),
            ("approval_type", "in", list(approval_types)),
        ])

        approver_emails = list(dict.fromkeys(
            email.strip()
            for email in approvers.mapped("user_id.email")
            if email and email.strip()
        ))

        type_labels = dict(self.env["custom.approver"]._fields["approval_type"].selection)
        if not approver_emails:
            raise UserError(_(
                "No hay aprobadores activos con correo electrónico configurado "
                "en: %(groups)s."
            ) % {"groups": ", ".join(
                _("Aprobadores de Venta (%s)") % type_labels[t] for t in sorted(approval_types)
            )})

        template = self.env.ref(
            "custom_crm_totvs.mail_template_sale_approval_request",
            raise_if_not_found=False,
        )

        if not template:
            raise UserError(_(
                "No se encontró la plantilla de solicitud de aprobación."
            ))

        
        reasons = []
        if "margin" in approval_types:
            reasons.append(_("Margen de utilidad menor"))
        if "government" in approval_types:
            reasons.append(_("Proyecto de Gobierno"))
        subject = _(
            "CRM - Odoo - Solicitud de aprobación (%(reasons)s) - Cotización %(order)s"
        ) % {"reasons": " / ".join(reasons), "order": self.name}
        template = template.with_context(
            approval_reason_margin="margin" in approval_types,
            approval_reason_government="government" in approval_types,
        )
        template.sudo().send_mail(
            self.id,
            force_send=True,
            email_values={
                "email_to": ",".join(approver_emails),
                "subject": subject,
                "auto_delete": False,
            },
        )

        self.with_context(skip_approval_reset=True).write({
            "custom_approval_state": "pending",
            "custom_requote_count": self.custom_requote_count + 1,
        })

        from odoo.addons.api.services import erp_client
        erp_client.post_email_chatter_log(
            self, template, self.id, ", ".join(approver_emails),
            extra_note=_("Se solicitó la aprobación de la cotización (%s).") % " / ".join(reasons),
            override_subject=subject,
        )

        return True

    def action_quotation_send(self):
        """Valida la autorización antes de abrir el envío por correo."""
        self.ensure_one()

        blocking_reasons = []
        is_not_approved = self.custom_approval_state != 'approved'
        margin_requires_approval, current_margin = (
            self._current_margin_requires_approval()
        )

        # El correo requiere autorización únicamente cuando se cumplen las
        # dos condiciones al mismo tiempo: cliente Gobierno y margen < 10 %.

        if (
            margin_requires_approval
            and self.custom_is_government_client
            and is_not_approved
        ):
            if current_margin < 10.0:
                blocking_reasons.append(_(
                    "La cotización tiene un Margen "
                    "de utilidad total es %(margin).2f%%, menor al mínimo "
                    "permitido de 10%%."
                ) % {
                    'margin': current_margin,
                })
            else:
                blocking_reasons.append(_(
                    "El cliente se encuentra en lista negra y la "
                    "cotización tiene un Margen de utilidad total de "
                    "%(margin).2f%%."
                ) % {
                    'margin': current_margin,
                })

        if blocking_reasons:
            raise UserError(_(
                "No se puede enviar la cotización por correo por los "
                "siguientes motivos:\n\n- %(reasons)s"
            ) % {
                'reasons': '\n- '.join(blocking_reasons),
            })

        return super().action_quotation_send()

    def action_view_custom_opportunity(self):
        """Botón inteligente "Oportunidad" de la cotización/venta."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Oportunidad'),
            'res_model': 'crm.lead',
            'res_id': self.opportunity_id.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'context': {'active_test': False},
        }

    def _message_get_suggested_recipients_batch(self, *args, **kwargs):
        """"Enviar mensaje" en el chatter ya no propone destinatarios (el
        cliente y sus contactos): el vendedor elige a quién se lo manda
        (CRM, 25/11/2026)."""
        return {order.id: [] for order in self}

    def action_approve_request(self):
        self.with_context(skip_approval_reset=True).write({'custom_approval_state': 'approved'})
        self._notify_seller_approval_result(approved=True)

    def action_reject_request(self):
        self.with_context(skip_approval_reset=True).write({'custom_approval_state': 'rejected'})
        self._notify_seller_approval_result(approved=False)

    def _notify_seller_approval_result(self, approved):
        """Avisa al Vendedor de la cotización si el aprobador (Venta Gobierno
        o Venta Comercial) aprobó o rechazó; el mensaje queda en el chatter
        como registro de lo notificado (CRM, 25/11/2026)."""
        labels = dict(self.env['custom.approver']._fields['approval_type'].selection)
        for order in self:
            seller = order.user_id.partner_id or order.custom_seller
            reasons = ' / '.join(
                _('Aprobadores de Venta (%s)') % labels.get(kind, kind)
                for kind in sorted(order._get_approval_types())
            )
            notify_seller_of_approval(
                order, seller, approved,
                record_label=_('la cotización %s') % order.name,
                reasons=reasons,
            )

    def _validate_government_duplicate_requirements(self):
        """Valida los requisitos de una cotización hija de Gobierno.

        Las cotizaciones que no son de Gobierno conservan el comportamiento
        normal de Odoo y pueden duplicarse sin estas validaciones.
        """
        self.ensure_one()

        if not self.custom_is_government_client:
            return False

        validation_errors = []

        if self.custom_approval_state != 'approved':
            validation_errors.append(_(
                'La cotización todavía no ha sido aprobada por un aprobador.'
            ))

        missing_fiscal_fields = self._get_missing_fiscal_confirmation_fields()
        if missing_fiscal_fields:
            validation_errors.append(_(
                'Falta completar la siguiente información fiscal: %(fields)s.'
            ) % {
                'fields': ', '.join(missing_fiscal_fields),
            })

        if validation_errors:
            raise UserError(_(
                'No se puede duplicar la cotización de Gobierno %(order)s.'
                '\n\nCorrige lo siguiente:\n- %(errors)s'
            ) % {
                'order': self.name,
                'errors': '\n- '.join(validation_errors),
            })

        return True

    def copy_data(self, default=None):
        """Valida Gobierno y asigna el folio origen a la cotización hija.

        También limpia custom_project_type si la orden fuente quedó con un
        valor guardado antes de que se limitara la selección (ver
        ProjectProjectCustom.copy_data) — de lo contrario "Duplicar" sobre
        una cotización vieja truena igual que confirmar una con proyecto
        plantilla corrupto."""
        vals_list = super().copy_data(default=default)
        selection = dict(self._fields['custom_project_type'].selection)
        for source_order, vals in zip(self, vals_list):
            if vals.get('custom_project_type') not in selection:
                vals.pop('custom_project_type', None)
            if source_order._validate_government_duplicate_requirements():
                vals['custom_parent_order_id'] = source_order.id
        return vals_list

    @api.onchange('partner_id')
    def _onchange_partner_id_custom_seller(self):
        for order in self:
            order.custom_seller = order.partner_id.custom_seller if order.partner_id else False

    @api.onchange('custom_autocomplete_order_id')
    def _onchange_custom_autocomplete_order_id(self):
        source = self.custom_autocomplete_order_id
        if not source:
            return

        scalar_fields = [
            'payment_term_id',
            'fiscal_position_id',
            'note',
            'pricelist_id',
            'warehouse_id',
            'l10n_mx_edi_payment_method_id',
            'l10n_mx_edi_payment_policy',
            'l10n_mx_edi_usage',
        ]
        for fname in scalar_fields:
            if fname in self._fields and fname in source._fields:
                self[fname] = source[fname]

        if 'order_line' in self._fields:
            new_lines = []
            for line in source.order_line:
                line_vals = {
                    'product_id': line.product_id.id,
                    'name': line.name,
                    'product_uom_qty': line.product_uom_qty,
                    'price_unit': line.price_unit,
                    'discount': line.discount,
                    'tax_ids': [(6, 0, line.tax_ids.ids)],
                    'display_type': line.display_type,
                    'sequence': line.sequence,
                    'custom_invoice_date': line.custom_invoice_date,
                    'custom_item_destination': line.custom_item_destination,
                    'custom_price_currency_id': line.custom_price_currency_id.id,
                    'custom_cost_currency_id': line.custom_cost_currency_id.id,
                }
                if 'custom_tes_group_id' in line._fields:
                    line_vals['custom_tes_group_id'] = line.custom_tes_group_id.id
                    line_vals['custom_tes_group_te_id'] = line.custom_tes_group_te_id.id
                    line_vals['custom_vendor_delivery_date'] = line.custom_vendor_delivery_date
                if 'custom_delivery_time_days' in line._fields:
                    line_vals['custom_delivery_time_days'] = line.custom_delivery_time_days
                new_lines.append((0, 0, line_vals))
            self.order_line = [(5, 0, 0)] + new_lines

    @api.model_create_multi
    def create(self, vals_list):
        vals_list = [dict(vals) for vals in vals_list]

        for vals in vals_list:
            # Obtener la oportunidad relacionada
            contact_id = (
                vals.get('partner_id')
               
            )
            if contact_id:
                contact = self.env['res.partner'].browse(
                    contact_id
                ).exists()

                if contact:
                    custom_customer_type = (
                        contact.custom_customer_type
                    )

                    # Impedir guardar la cotización
                    if not custom_customer_type:
                        raise UserError(_(
                            'No se puede crear la oportunidad porque el '
                            'contacto no tiene un tipo de cliente asignado.\n\n'
                            
                        ))
        for vals in vals_list:
            # Obtener la oportunidad relacionada
            opportunity_id = (
                vals.get('opportunity_id')
                or self.env.context.get('default_opportunity_id')
            )

            if opportunity_id:
                opportunity = self.env['crm.lead'].browse(
                    opportunity_id
                ).exists()

                # Copiar el proyecto de la oportunidad (opcional).
                if opportunity and opportunity.custom_project_id and not vals.get('custom_project_id'):
                    vals['custom_project_id'] = opportunity.custom_project_id.id

            vals.update(self._custom_project_code_vals(vals))

            # Asignar vendedor del cliente
            if vals.get('partner_id') and not vals.get('custom_seller'):
                partner = self.env['res.partner'].browse(
                    vals['partner_id']
                )
                if partner.custom_seller:
                    vals['custom_seller'] = partner.custom_seller.id

        records = super().create(vals_list)

        # Avanzar la oportunidad a "Cotización a cliente"
        for order in records:
            if order.opportunity_id:
                order.opportunity_id._move_to_stage_programmatic(
                    'Cotización a cliente'
                )

        # Si la cotización se crea por primera vez con el check activo,
        # también debe notificarse al área de proyectos.
        new_orders_to_notify = records.filtered(
            lambda order: (
                order.custom_requires_additional_project_docs
                and not order.custom_additional_project_docs_notified
            )
        )
        if new_orders_to_notify:
            new_orders_to_notify._notify_additional_project_docs()

        return records

    def set_lost_reason(self, reason):
        orders_to_cancel = self.filtered(
            lambda order: order.state in ('draft', 'sent')
        )
        if not orders_to_cancel:
            return True

        # Se guarda primero el motivo para satisfacer la validación de
        # action_cancel(). Si la cancelación falla, la transacción completa
        # se revierte y no queda el motivo guardado de forma aislada.
        orders_to_cancel.with_context(skip_approval_reset=True).write({
            "custom_cancellation_reason": reason,
        })

        orders_to_cancel.action_cancel()
        return True

    def write(self, vals):
        vals = self._custom_project_code_vals(vals)
        # También protege cancelaciones realizadas desde API o procesos que
        # escriban el estado directamente sin utilizar action_cancel().
       
        if vals.get('state') == 'cancel':
            cancellation_reason = (
                vals.get('custom_cancellation_reason')
                if 'custom_cancellation_reason' in vals
                else None
            )

            def _is_missing_cancellation_reason(order):
                reason = (
                    cancellation_reason
                    if cancellation_reason is not None
                    else order.custom_cancellation_reason
                )
                return (
                    order.state != 'cancel'
                    and not (reason or '').strip()
                )

            orders_without_reason = self.filtered(
                _is_missing_cancellation_reason
            )
            if orders_without_reason:
                raise UserError(_(
                    "Antes de cancelar la cotización debes capturar el "
                    "campo \"Motivo de cancelación\" en la pestaña TOTVS."
                ))

        # Guardar qué registros están cambiando de False a True antes de
        # ejecutar super().write(). Esto evita repetir el correo en cada
        # guardado posterior mientras el check permanezca activo.
        orders_to_notify_project_docs = self.env['sale.order']
        if (
            not self.env.context.get(
                'skip_additional_project_docs_notification'
            )
            and 'custom_requires_additional_project_docs' in vals
            and bool(vals['custom_requires_additional_project_docs'])
        ):
            orders_to_notify_project_docs = self.filtered(
                lambda order: (
                    not order.custom_requires_additional_project_docs
                    and not order.custom_additional_project_docs_notified
                )
            )

        # Si el usuario desmarca el check, se habilita una futura
        # notificación cuando vuelva a ocurrir una transición False -> True.
        # El historial anterior permanece en el chatter.
        if (
            'custom_requires_additional_project_docs' in vals
            and not bool(vals['custom_requires_additional_project_docs'])
        ):
            vals = dict(vals)
            vals.update({
                'custom_additional_project_docs_notified': False,
                'custom_additional_project_docs_notified_at': False,
                'custom_additional_project_docs_notified_by_id': False,
            })

        # Ventas: "Solicitar Factura". Igual mecánica que el check de
        # documentación adicional del proyecto (reenviable: cada transición
        # False -> True dispara la notificación de nuevo).
        orders_to_notify_invoice_request = self.env['sale.order']
        if (
            not self.env.context.get('skip_invoice_request_notification')
            and 'custom_invoice_requested' in vals
            and bool(vals['custom_invoice_requested'])
        ):
            orders_to_notify_invoice_request = self.filtered(
                lambda order: not order.custom_invoice_requested
            )

        # "Factura en el portal de proveedor del cliente": cada transición
        # False -> True registra quién y cuándo; desmarcar limpia ambos.
        orders_portal_uploaded = self.env['sale.order']
        if 'custom_portal_invoice_uploaded' in vals:
            if vals['custom_portal_invoice_uploaded']:
                orders_portal_uploaded = self.filtered(
                    lambda order: not order.custom_portal_invoice_uploaded
                )
            else:
                vals = dict(vals)
                vals.update({
                    'custom_portal_invoice_uploaded_at': False,
                    'custom_portal_invoice_uploaded_by_id': False,
                })

        # Usar la transición real de estado como disparador de las conexiones
        # de alta. Algunas personalizaciones confirman el pedido escribiendo el
        # estado directamente y pueden omitir nuestro action_confirm().
        orders_entering_confirmed = self.env['sale.order']
        if vals.get('state') in ('sale', 'done'):
            orders_entering_confirmed = self.filtered(
                lambda order: order.state in ('draft', 'sent')
            )

        confirmed_orders_before = self.filtered(
            lambda order: order.state in ('sale', 'done')
        )

        # Con una factura de cliente registrada o una orden de compra a
        # proveedor ligada no se permite ninguna modificación, sin importar
        # el rol (notas incluidas). Quedan fuera
        # las escrituras internas y las de integraciones (sudo, ej. TOTVS por
        # la API); la cancelación se valida aparte en action_cancel(), que
        # corre con sudo.
        internal_write = (
            self.env.context.get('totvs_project_sync_applying')
            or self.env.context.get('skip_order_confirmation_sync')
        )
        if (
            not self.env.su
            and not internal_write
            and set(vals) - _LOCKED_ORDER_ALLOWED_FIELDS
        ):
            confirmed_orders_before._check_custom_edit_lock()

        # Mientras no tenga factura registrada, un pedido confirmado sí se
        # puede modificar, pero se avisa al equipo directivo (misma lista de
        # "Notificar alta de SKU"). Las notas (campo Notas de la línea o filas
        # "Agregar nota") quedan fuera del aviso y de Conexión 36.
        meaningful_edit_fields = set(vals.keys()) - _APPROVAL_RESET_EXCLUDED
        # Escrituras internas de la propia confirmación (ej. sale_project
        # ligando el proyecto con el pedido ya en 'sale') o de la
        # sincronización del proyecto con TOTVS no son modificaciones.
        if internal_write:
            meaningful_edit_fields = set()
        notes_only_edit = (
            'order_line' in vals
            and self._is_notes_only_order_line_change(vals['order_line'])
        )
        if notes_only_edit:
            meaningful_edit_fields.discard('order_line')
        if confirmed_orders_before:
            self._check_custom_role_confirmed_edit(meaningful_edit_fields)
        orders_to_notify_modification = self.env['sale.order']
        if meaningful_edit_fields:
            orders_to_notify_modification = confirmed_orders_before

        should_call_conn_36 = (
            not self.env.context.get('skip_conn_36_sale_order_update')
            and not self.env.context.get('conn_35_applying')
            and bool(confirmed_orders_before)
            and not (notes_only_edit and set(vals) == {'order_line'})
            and not internal_write
            and not set(vals) <= _NOT_SENT_TO_TOTVS_FIELDS
        )

        if vals.get('partner_id') and 'custom_seller' not in vals:
            partner = self.env['res.partner'].browse(vals['partner_id'])
            vals = dict(vals)
            vals['custom_seller'] = partner.custom_seller.id if partner.custom_seller else False

        if not self.env.context.get('skip_approval_reset'):
            meaningful_changes = set(vals.keys()) - _APPROVAL_RESET_EXCLUDED
            if notes_only_edit:
                meaningful_changes.discard('order_line')
            # Enviar la cotización por correo la pasa a "Cotización enviada"
            # (state='sent'): no es una modificación y antes borraba la
            # aprobación, que había que volver a pedir (S00156, 25/11/2026).
            meaningful_changes.discard('state')
            if meaningful_changes and 'custom_approval_state' not in vals:
                orders_to_reset = self.filtered(
                    lambda o: o.custom_approval_state == 'approved' and o.state in ('draft', 'sent')
                )
                if orders_to_reset:
                    vals = dict(vals)
                    vals['custom_approval_state'] = 'not_requested'
                    opportunities = orders_to_reset.mapped('opportunity_id').filtered(bool)
                    if opportunities:
                        opportunities._move_to_stage_programmatic('En aprobación')

        res = super().write(vals)

        # Respaldo para procesos que confirmen escribiendo el estado sin pasar
        # por action_confirm(). El flujo normal se atiende en action_confirm()
        # y usa contexto para no duplicar estas llamadas.
        newly_confirmed_orders = orders_entering_confirmed.filtered(
            lambda order: order.state in ('sale', 'done')
        )
        if (
            newly_confirmed_orders
            and not self.env.context.get('skip_order_confirmation_sync')
            and not self.env.context.get('conn_35_applying')
        ):
            newly_confirmed_orders._process_confirmed_sale_notifications()

        if orders_to_notify_modification:
            try:
                orders_to_notify_modification._notify_sale_order_modified()
            except Exception as exc:
                _logger.exception(
                    'Error notificando modificación de pedido confirmado: %s',
                    exc,
                )

        if should_call_conn_36:
            for order in confirmed_orders_before:
                needs_alta = order.state != 'cancel' and not order._custom_totvs_alta_done()
                missing_tes_lines = order._get_missing_tes_lines()
                if missing_tes_lines:
                    # _validate_sale_confirmation_requirements() solo corre en
                    # action_confirm() (draft/sent -> sale). Una línea agregada
                    # o editada DESPUÉS de confirmar (ej. al modificar un
                    # pedido ya confirmado) no pasa por esa validación, así
                    # que puede quedarse sin TES sin que nada lo bloquee. Si
                    # se dispara conn_36 en ese estado, C6_TES viaja vacío y
                    # TOTVS rechaza el pedido completo (campo requerido). Mejor
                    # no enviar la conexión y dejar constancia en el chatter
                    # que reintentar sin arreglar TES.
                    order.message_post(body=_(
                        "Conexión %(conn)s: no se envió porque falta el TES "
                        "salida (TS) o el TES entrada (TE) en: %(lines)s."
                    ) % {
                        'conn': '35' if needs_alta else '36',
                        'lines': ', '.join(
                            missing_tes_lines.mapped(
                                lambda line: line.product_id.display_name or _('línea sin producto')
                            )
                        ),
                    })
                    # Cancelar no depende del TES: la solicitud de almacén se
                    # elimina en TOTVS aunque falte en alguna línea.
                    if order.state == 'cancel' and order._warehouse_request_number():
                        order._call_warehouse_request('cancelacion')
                    continue
                if needs_alta:
                    # Sin ID TOTVS la venta todavía no existe en TOTVS: cada
                    # guardado vuelve a intentar el alta (Conexión 35) en vez
                    # de mandar una modificación que TOTVS rechazaría (C5_NUM
                    # vacío). Durante action_confirm() no llega aquí: corre
                    # con skip_order_confirmation_sync (internal_write).
                    # Si la solicitud de almacén ya existía, se le manda la
                    # modificación (sin partidas para el proveedor, se elimina).
                    had_warehouse_request = bool(order._warehouse_request_number())
                    order._sync_confirmed_orders_to_totvs(move_opportunity=False)
                    if had_warehouse_request:
                        order._call_warehouse_request('modificacion')
                    continue
                order._call_conn_36_sale_order_update()

        if orders_to_notify_project_docs:
            orders_to_notify_project_docs._notify_additional_project_docs()

        if orders_to_notify_invoice_request:
            orders_to_notify_invoice_request._notify_invoice_requested()

        if orders_portal_uploaded:
            orders_portal_uploaded.write({
                'custom_portal_invoice_uploaded_at': fields.Datetime.now(),
                'custom_portal_invoice_uploaded_by_id': self.env.user.id,
            })

        return res

    def _get_posted_customer_invoices(self):
        return self.invoice_ids.filtered(
            lambda move: move.move_type == 'out_invoice' and move.state == 'posted'
        )

    @api.depends('invoice_ids.state', 'invoice_ids.move_type')
    def _compute_custom_has_posted_invoice(self):
        for order in self:
            order.custom_has_posted_invoice = bool(order._get_posted_customer_invoices())

    def _get_linked_purchase_orders(self):
        # sudo: los roles comerciales no tienen acceso a Compras.
        return self.sudo().custom_purchase_order_ids.filtered(
            lambda purchase: purchase.state != 'cancel'
        )

    def _compute_custom_has_purchase_order(self):
        for order in self:
            order.custom_has_purchase_order = bool(order._origin._get_linked_purchase_orders())

    def _check_custom_edit_lock(self):
        """Un pedido de venta con factura de cliente registrada o con orden
        de compra a proveedor ligada ya no se modifica (sin importar el
        rol)."""
        blocked = []
        for order in self:
            reasons = []
            invoices = order._get_posted_customer_invoices()
            if invoices:
                reasons.append(_('factura de cliente %s') % ', '.join(
                    filter(None, invoices.mapped('name'))
                ))
            purchases = order._get_linked_purchase_orders()
            if purchases:
                reasons.append(_('orden de compra a proveedor %s') % ', '.join(
                    filter(None, purchases.mapped('name'))
                ))
            if reasons:
                blocked.append('%s (%s)' % (order.name, '; '.join(reasons)))
        if blocked:
            raise UserError(_(
                "TOTVS bloquea la modificación de pedidos de venta (PV) que "
                "tengan asociado alguno de estos documentos:\n"
                "1. Orden de compra (OC) a proveedor\n"
                "2. Orden de producción\n"
                "3. Solicitud de almacén\n\n"
                "Documentos asociados: %(orders)s."
            ) % {'orders': ', '.join(blocked)})

    def _is_notes_only_order_line_change(self, commands):
        """True si los comandos de order_line solo tocan notas: el campo
        Notas de una línea de producto, o filas nativas "Agregar nota"
        (display_type = 'line_note')."""
        if not isinstance(commands, (list, tuple)) or not commands:
            return False
        lines = self.env['sale.order.line']
        for command in commands:
            if not isinstance(command, (list, tuple)) or not command:
                return False
            operation = command[0]
            if operation == 0:
                line_vals = command[2] or {}
                if line_vals.get('display_type') != 'line_note':
                    return False
            elif operation == 1:
                line_vals = command[2] or {}
                line = lines.browse(command[1])
                if set(line_vals) <= _LINE_NOTE_FIELDS:
                    continue
                if not (
                    line.display_type == 'line_note'
                    and set(line_vals) <= _NOTE_ROW_FIELDS
                    and line_vals.get('display_type', 'line_note') == 'line_note'
                ):
                    return False
            elif operation == 2:
                if lines.browse(command[1]).display_type != 'line_note':
                    return False
            elif operation != 4:
                return False
        return True

    def action_cancel(self):
        self.filtered(lambda order: order.state in ('sale', 'done'))._check_custom_edit_lock()

        orders_without_reason = self.filtered(
            lambda order: (
                order.state != 'cancel'
                and not (order.custom_cancellation_reason or '').strip()
            )
        )
        if orders_without_reason:
            raise UserError(_(
                "Antes de cancelar la cotización debes capturar el campo "
                "\"Motivo de cancelación\" en la pestaña TOTVS."
            ))

        # sudo: cancelar un pedido confirmado también cancela sus entregas y
        # sale_stock lee las compras relacionadas, a las que los roles
        # comerciales no tienen acceso. El rol ya se validó ('sale_cancel').
        return super(
            SaleOrderCustom,
            self.with_context(skip_approval_reset=True).sudo(),
        ).action_cancel()

    def _sync_missing_skus_before_update(self):
        """Antes de la Conexión 36 (modificación), da de alta en TOTVS los
        productos del pedido que todavía no tienen CRMCode (Conexión 40),
        igual que la alta del pedido: si una línea nueva trae un SKU nuevo,
        TOTVS rechazaría la modificación por un C6_PRODUTO que no conoce. No
        hace nada si todos los productos ya tienen CRMCode."""
        self.ensure_one()
        pending = self.order_line.filtered(
            lambda line: (
                not line.display_type
                and line.product_id
                and not line.product_id.product_tmpl_id.custom_CRM_product_code
            )
        )
        if not pending:
            return
        try:
            result = self._call_conn_40_missing_products()
        except Exception as exc:
            _logger.exception(
                'conn_40_product_alta: error antes de la modificación del pedido %s: %s',
                self.name,
                exc,
            )
            self.message_post(body=_(
                'Conexión 40: ocurrió un error antes de enviar la modificación '
                'del pedido: %(error)s'
            ) % {'error': str(exc)})
            return
        new_skus = result.get('products') if isinstance(result, dict) else None
        if new_skus:
            try:
                self._notify_sku_created(new_skus)
            except Exception as exc:
                _logger.exception(
                    'Error notificando alta de SKU en pedido %s: %s',
                    self.name,
                    exc,
                )

    def _call_conn_36_sale_order_update(self):
        try:
            from odoo.addons.api.services import erp_client, outbound_sync
        except ImportError as exc:
            _logger.warning(
                'conn_36_sale_order_update: no se pudo importar erp_client/outbound_sync: %s',
                exc,
            )
            return {}

        results = {}
        for order in self:
            try:
                # 'cancel': un pedido confirmado que se cancela se avisa a
                # TOTVS como modificación con order_status = cancel.
                if order.state not in ('sale', 'done', 'cancel'):
                    continue

                tenant_id = erp_client.get_middleware_tenant_id(order.env)
                if not tenant_id:
                    detail = _(
                        "Conexión 36: falta configurar \"totvs_middleware.tenant_id\" "
                        "(Ajustes > Técnico > Parámetros del sistema). No se envió la actualización."
                    )
                    order.message_post(body=detail)
                    results[order.id] = {'success': False, 'detail': detail}
                    continue

                order._sync_missing_skus_before_update()

                # Partidas para el cliente: Pedido de Venta (Modificación).
                if order._custom_customer_lines() and order.custom_sync_log:
                    payload = outbound_sync.serialize_order(order)

                    result = erp_client.call_erp(
                        'conn_36_sale_order_update',
                        payload,
                        path_params={
                            'tenant_id': tenant_id,
                        },
                        record=order,
                    )

                    if result.get('success') and result.get('data'):
                        outbound_sync.apply_order_result(
                            order.with_context(skip_conn_36_sale_order_update=True),
                            result['data'],
                        )
                    results[order.id] = {
                        'success': bool(result.get('success')),
                        'detail': result.get('error') or result.get('message') or '',
                    }
                elif order._custom_customer_lines() and order.state != 'cancel':
                    order.message_post(body=_(
                        "Conexión 36: no se envió porque el Pedido de Venta "
                        "todavía no está dado de alta en TOTVS (Conexión 35). "
                        "Usar el engranaje → \"Conexión de alta de pedido de "
                        "venta manualmente\"."
                    ))

                # Partidas para el proveedor: solicitud de almacén
                # (Conexiones 60/61/62).
                operation = None
                if order.state == 'cancel':
                    if order._warehouse_request_number():
                        operation = 'cancelacion'
                elif order._warehouse_request_number():
                    operation = 'modificacion'
                elif order._custom_vendor_lines():
                    operation = 'alta'
                if operation:
                    vendor_result = order._call_warehouse_request(operation) or {}
                    if not vendor_result.get('success'):
                        results[order.id] = {
                            'success': False,
                            'detail': '; '.join(filter(None, [
                                (results.get(order.id) or {}).get('detail'),
                                vendor_result.get('detail'),
                            ])),
                        }
                    else:
                        results.setdefault(order.id, vendor_result)

            except Exception as exc:
                _logger.warning(
                    'conn_36_sale_order_update: error en pedido %s: %s',
                    order.id,
                    exc,
                )
                results[order.id] = {'success': False, 'detail': str(exc)}
        return results

    def action_confirm(self):
        self._validate_sale_confirmation_requirements()
        orders_to_confirm = self.filtered(
            lambda order: order.state in ('draft', 'sent')
        )

        # Activar 'es_MX' ANTES de super(): la confirmación nativa de Odoo
        # (seguidores, actividades, correos automáticos) ya puede necesitar
        # el idioma del partner ahí mismo. Activarlo solo dentro de los
        # _notify_* de más abajo (que corren DESPUÉS del super) llega tarde
        # si el "Invalid language code: es_MX" revienta dentro del propio
        # action_confirm() nativo.
        self._ensure_notification_lang_active()

        # Evitar que nuestro write() de respaldo sincronice durante el super;
        # al regresar ya sabemos que la confirmación terminó correctamente y
        # podemos garantizar el orden conn_40 -> conn_42 -> conn_35. El
        # proyecto que crea sale_project dentro del super no manda su alta
        # (conn_42) todavía: se manda en _ensure_totvs_project().
        result = super(
            SaleOrderCustom,
            self.with_context(
                skip_order_confirmation_sync=True,
                skip_approval_reset=True,
                skip_conn_42_project_alta=True,
                # Al confirmar no se manda ninguna conexión de proyectos (ni
                # alta ni modificación) aunque sale_project toque el proyecto.
                totvs_project_sync_applying=True,
            ),
        ).action_confirm()

        confirmed_orders = orders_to_confirm.filtered(
            lambda order: order.state in ('sale', 'done')
        )

        confirmed_orders._apply_custom_project_details()
        confirmed_orders._process_confirmed_sale_notifications()
        return result

    def _process_confirmed_sale_notifications(self):
        """Sincroniza con middleware y notifica aunque la conexión falle."""
        sync_results = {}

        # Los errores de base de datos no se atrapan: con la transacción ya
        # abortada todo lo siguiente truena con "current transaction is
        # aborted" y se pierde el error real. Propagarlos además deja que Odoo
        # reintente la petición en conflictos de concurrencia.
        try:
            sync_results = self._sync_confirmed_orders_to_totvs()
        except psycopg2.Error:
            raise
        except Exception as exc:
            _logger.exception(
                'Error inesperado al sincronizar ventas confirmadas: %s',
                exc,
            )
            sync_results = {
                order.id: {
                    'success': False,
                    'detail': str(exc),
                }
                for order in self
            }

        # Las notificaciones no deben revertir una venta ya confirmada si
        # existe un problema de correo o de configuración de destinatarios.
        try:
            self._notify_sale_confirmed(sync_results=sync_results)
        except psycopg2.Error:
            raise
        except Exception as exc:
            _logger.exception(
                'Error notificando ventas confirmadas: %s',
                exc,
            )
            for order in self:
                order.message_post(body=_(
                    'La venta fue confirmada, pero ocurrió un error al '
                    'notificar a Dirección / Ventas / Proyectos: %(error)s'
                ) % {'error': str(exc)})

        try:
            self._notify_project_confirmed()
        except psycopg2.Error:
            raise
        except Exception as exc:
            _logger.exception(
                'Error notificando proyectos confirmados: %s',
                exc,
            )

        return sync_results

    def _ensure_notification_lang_active(self):
        """Activa 'es_MX' en res.lang si todavía no lo está.

        Los mail.template de notificación (venta confirmada, proyecto
        confirmado, alta de SKU) renderizan con lang="{{
        object.partner_id.lang }}"; si el partner tiene 'es_MX' guardado
        pero ese idioma nunca se activó en esta base de datos (el
        build-hook de Odoo.sh que lo instala, build-hooks/post-install.sh,
        no corre en todos los entornos), send_mail revienta con "Invalid
        language code: es_MX" y la notificación nunca sale. Idempotente:
        si ya está activo, _activate_lang no hace nada.
        """
        self.env['res.lang']._activate_lang('es_MX')

    def _notify_sale_confirmed(self, sync_results=None):
        """Bloque 4: al confirmar una venta, notifica por correo y deja
        constancia en el chatter de la orden. El grupo depende del tipo de
        cliente: Gobierno ("Proyecto de instalación gobierno") va a "Notificar
        ventas confirmadas (Gobierno)"; el resto (comercial, instalación
        comercial, no comercial, intercompañía o sin tipo) a "Notificar ventas
        confirmadas (Comercial)"."""
        from odoo.addons.api.services import erp_client
        log_enabled = erp_client.notification_log_enabled(self.env)

        sync_results = sync_results or {}
        Recipient = self.env['custom.notification.recipient']
        recipient_labels = dict(Recipient._fields['notification_type'].selection)
        emails_by_type = {}

        template = self.env.ref('custom_crm_totvs.mail_template_sale_confirmed')
        for order in self:
            notification_type = (
                'sale_confirmed_government'
                if order.custom_is_government_client
                else 'sale_confirmed'
            )
            if notification_type not in emails_by_type:
                recipients = Recipient.search([
                    ('notification_type', '=', notification_type),
                ])
                emails_by_type[notification_type] = [
                    email for email in recipients.mapped('user_id.email') if email
                ]
            emails = emails_by_type[notification_type]
            # Comercial: también el vendedor que confirma, aunque no esté en
            # el grupo.
            if notification_type == 'sale_confirmed':
                emails = list(dict.fromkeys(emails + order._get_confirming_user_emails()))
            if not emails:
                if log_enabled:
                    order.message_post(body=_(
                        'La venta fue confirmada, pero no hay usuarios con correo '
                        'configurados en "%(group)s".'
                    ) % {'group': recipient_labels[notification_type]})
                continue

            sync_result = sync_results.get(order.id) or {}
            sync_success = bool(sync_result.get('success'))
            sync_status = _('EXITOSA') if sync_success else _('CON ERROR')
            sync_detail = sync_result.get('detail') or _(
                'Sin detalle adicional.'
            )
            subject = _(
                'Venta confirmada %(order)s - Middleware %(status)s'
            ) % {
                'order': order.name,
                'status': sync_status,
            }

            # Queda constancia de lo que se va a enviar ANTES de llamar a
            # send_mail, para que si éste falla (ej. idioma inválido) el
            # chatter siga mostrando el asunto/destinatarios intentados.
            if log_enabled:
                order.message_post(body=_(
                    'Enviando notificación de venta confirmada a: %(emails)s. '
                    'Asunto: "%(subject)s".'
                ) % {
                    'emails': ', '.join(emails),
                    'subject': subject,
                })

            template_with_ctx = template.with_context(
                middleware_sync_success=sync_success,
                middleware_sync_status=sync_status,
                middleware_sync_detail=sync_detail,
            )
            template_with_ctx.send_mail(
                order.id,
                force_send=True,
                email_values={
                    'email_to': ','.join(emails),
                    'subject': subject,
                },
            )
            erp_client.post_email_chatter_log(
                order, template_with_ctx, order.id, ', '.join(emails),
                extra_note=_(
                    'Venta confirmada. Resultado del middleware: '
                    '%(status)s. Detalle: %(detail)s.'
                ) % {'status': sync_status, 'detail': sync_detail},
                override_subject=subject,
            )

    def _notify_project_confirmed(self):
        """Notifica al equipo de proyectos únicamente para ventas de Gobierno.

        Condiciones:
        - El cliente debe ser de tipo Proyectos Gobierno.
        - La cotización debe estar aprobada.
        - La venta debe haber generado un proyecto.
        """
        orders_to_notify = self.filtered(
            lambda order: (
                order.custom_is_government_client
                and order.custom_approval_state == 'approved'
                and 'project_id' in order._fields
                and order.project_id
            )
        )

        if not orders_to_notify:
            return

        recipients = self.env[
            'custom.notification.recipient'
        ].search([
            ('notification_type', '=', 'project_confirmed'),
        ])

        emails = [
            email
            for email in recipients.mapped('user_id.email')
            if email
        ]

        if not emails:
            return

        
        template = self.env.ref(
            'custom_crm_totvs.mail_template_project_confirmed'
        )

        from odoo.addons.api.services import erp_client

        for order in orders_to_notify:
            template.send_mail(
                order.id,
                force_send=True,
                email_values={
                    'email_to': ','.join(emails),
                },
            )

            erp_client.post_email_chatter_log(
                order, template, order.id, ', '.join(emails),
                extra_note=_('Correo de proyecto de Gobierno enviado.'),
            )

    def _get_confirming_user_emails(self):
        """Correo del usuario que confirma la venta (el vendedor). Vacío si
        la acción corre como superusuario (cron, shell, integraciones)."""
        if self.env.su or not self.env.user.email:
            return []
        return [self.env.user.email]

    def _notify_sku_created(self, products):
        """Notifica a Ventas y Proyectos cuando conn_40 da de alta SKU(s)
        nueva(s) al confirmar esta venta (usuarios configurados en
        'Notificar alta de SKU')."""
        self.ensure_one()

        if not products:
            return

        from odoo.addons.api.services import erp_client
        log_enabled = erp_client.notification_log_enabled(self.env)

        recipients = self.env['custom.notification.recipient'].search([
            ('notification_type', '=', 'sku_created'),
        ])
        # También se avisa a quien dio de alta cada SKU y al vendedor que
        # confirma, aunque no estén en el grupo.
        emails = list(dict.fromkeys(
            email
            for email in (
                recipients.mapped('user_id.email')
                + products.mapped('create_uid.email')
                + self._get_confirming_user_emails()
            )
            if email
        ))
        if not emails:
            if log_enabled:
                self.message_post(body=_(
                    'Se dieron de alta %(count)s SKU(s) nueva(s) (%(skus)s), '
                    'pero no hay usuarios con correo configurados en '
                    '"Notificar alta de SKU".'
                ) % {
                    'count': len(products),
                    'skus': ', '.join(products.mapped('default_code')),
                })
            return


        template = self.env.ref('custom_crm_totvs.mail_template_sku_created')
        template_with_ctx = template.with_context(
            sku_created_product_ids=products.ids,
        )
        template_with_ctx.send_mail(
            self.id,
            force_send=True,
            email_values={'email_to': ','.join(emails)},
        )

        erp_client.post_email_chatter_log(
            self, template_with_ctx, self.id, ', '.join(emails),
            extra_note=_(
                'Conexión 40: se dieron de alta %(count)s SKU(s) nueva(s) (%(skus)s).'
            ) % {
                'count': len(products),
                'skus': ', '.join(products.mapped('default_code')),
            },
        )

        if log_enabled:
            for product in products:
                product.message_post(body=_(
                    'Alta de SKU: notificación enviada a Ventas/Proyectos '
                    '(%(emails)s) por la confirmación del pedido %(order)s.'
                ) % {
                    'emails': ', '.join(emails),
                    'order': self.name,
                })

    def _notify_sale_order_modified(self):
        """Notifica al equipo directivo (misma lista de "Notificar alta de
        SKU") cuando se modifica un pedido de venta ya confirmado que
        todavía no tiene factura asociada."""
        from odoo.addons.api.services import erp_client

        recipients = self.env['custom.notification.recipient'].search([
            ('notification_type', '=', 'sku_created'),
        ])
        emails = [email for email in recipients.mapped('user_id.email') if email]
        if not emails:
            return

        self._ensure_notification_lang_active()
        template = self.env.ref(
            'custom_crm_totvs.mail_template_sale_order_modified'
        )
        for order in self:
            template.send_mail(
                order.id,
                force_send=True,
                email_values={'email_to': ','.join(emails)},
            )
            erp_client.post_email_chatter_log(
                order, template, order.id, ', '.join(emails),
                extra_note=_(
                    'Se modificó el pedido de venta %(order)s, ya '
                    'confirmado.'
                ) % {'order': order.name},
            )

    def _notify_additional_project_docs(self):
        """Notifica cuando una cotización requiere documentación adicional.

        Se reutilizan los destinatarios configurados para el área de proyectos.
        Si existe una plantilla específica se utiliza; mientras se configura,
        se usa como respaldo la plantilla actual de proyectos confirmados.
        """
        recipients = self.env[
            'custom.notification.recipient'
        ].search([
            ('notification_type', '=', 'project_confirmed'),
        ])

        emails = [
            email
            for email in recipients.mapped('user_id.email')
            if email
        ]
        if not emails:
            return

        from odoo.addons.api.services import erp_client

        self._ensure_notification_lang_active()
        template = self.env.ref(
            'custom_crm_totvs.'
            'mail_template_project_additional_documentation',
            raise_if_not_found=False,
        )
        if not template:
            template = self.env.ref(
                'custom_crm_totvs.mail_template_project_confirmed'
            )

        for order in self:
            if order.custom_additional_project_docs_notified:
                continue

            template.send_mail(
                order.id,
                force_send=True,
                email_values={
                    'email_to': ','.join(emails),
                },
            )

            order.with_context(
                skip_additional_project_docs_notification=True,
                skip_approval_reset=True,
                skip_conn_36_sale_order_update=True,
            ).write({
                'custom_additional_project_docs_notified': True,
                'custom_additional_project_docs_notified_at': (
                    fields.Datetime.now()
                ),
                'custom_additional_project_docs_notified_by_id': (
                    self.env.user.id
                ),
            })

            erp_client.post_email_chatter_log(
                order, template, order.id, ', '.join(emails),
                extra_note=_(
                    'Se notificó al área de proyectos que la cotización '
                    'requiere documentación adicional.'
                ),
            )

    def _notify_invoice_requested(self):
        """Ventas: el vendedor solicita la factura de un pedido confirmado.

        Notifica a los usuarios configurados en 'Notificar solicitud de
        factura' y llena los campos de solo lectura de la sección
        "SOLICITAR FACTURA" (pestaña TOTVS) con quién y cuándo la solicitó,
        y a quién se notificó.
        """
        recipients = self.env['custom.notification.recipient'].search([
            ('notification_type', '=', 'invoice_requested'),
        ])
        emails = [email for email in recipients.mapped('user_id.email') if email]

        from odoo.addons.api.services import erp_client
        log_enabled = erp_client.notification_log_enabled(self.env)

        self._ensure_notification_lang_active()
        template = self.env.ref(
            'custom_crm_totvs.mail_template_invoice_requested',
            raise_if_not_found=False,
        )

        for order in self:
            # Se llenan primero los campos de solo lectura (quién y cuándo)
            # para que la plantilla de correo, que los referencia, ya los
            # muestre al momento de enviarse.
            order.with_context(
                skip_invoice_request_notification=True,
                skip_approval_reset=True,
                skip_conn_36_sale_order_update=True,
            ).write({
                'custom_invoice_requested_at': fields.Datetime.now(),
                'custom_invoice_requested_by_id': self.env.user.id,
                'custom_invoice_requested_notified_to': (
                    ', '.join(emails) if emails else False
                ),
            })

            if emails and template:
                template.send_mail(
                    order.id,
                    force_send=True,
                    email_values={'email_to': ','.join(emails)},
                )
                erp_client.post_email_chatter_log(
                    order, template, order.id, ', '.join(emails),
                    extra_note=_(
                        'El vendedor %(user)s solicitó la factura del '
                        'pedido %(order)s.'
                    ) % {'user': self.env.user.name, 'order': order.name},
                )
            elif log_enabled:
                order.message_post(body=_(
                    'El vendedor %(user)s solicitó la factura del pedido, '
                    'pero no hay usuarios con correo configurados en '
                    '"Notificar solicitud de factura".'
                ) % {'user': self.env.user.name})

    def _apply_custom_project_details(self):
        """Copia los datos TOTVS y valida que nombre y código sean únicos.

        Solo se ejecuta para ventas que realmente generaron o vincularon un
        ``project.project`` mediante el flujo estándar de ``sale_project``.
        """
        Project = self.env['project.project']

        for order in self:
            if 'project_id' not in order._fields or not order.project_id:
                continue
            # Proyecto elegido de la lista: lo administran Admin. Comercial y
            # Dirección; la venta no lo renombra ni lo modifica.
            if order.custom_project_id:
                continue

            project = order.project_id
            project_name = (order.custom_project_name or '').strip()
            project_code = (order.custom_project_code or '').strip()

            if project_name:
                duplicate_name = Project.search([
                    ('name', '=', project_name),
                    ('id', '!=', project.id),
                ], limit=1)

                if duplicate_name:
                    raise UserError(_(
                        "Ya existe un proyecto con el nombre \"%(name)s\". "
                        "Cambia el nombre del proyecto en la venta antes "
                        "de confirmar."
                    ) % {
                        'name': project_name,
                    })

            if project_code:
                duplicate_code = Project.search([
                    ('custom_project_code', '=ilike', project_code),
                    ('id', '!=', project.id),
                ], limit=1)

                # Respaldo para proyectos históricos creados antes de que el
                # código TOTVS se almacenara directamente en project.project.
                duplicate_order = self.env['sale.order'].search([
                    ('id', '!=', order.id),
                    ('project_id', '!=', False),
                    ('project_id', '!=', project.id),
                    ('custom_project_code', '=ilike', project_code),
                    ('state', 'in', ('sale', 'done')),
                ], limit=1)

                duplicate_project = (
                    duplicate_code
                    or duplicate_order.project_id
                )

                if duplicate_project:
                    raise UserError(_(
                        "El Código proyecto TOTVS \"%(code)s\" ya está "
                        "asignado al proyecto \"%(project)s\". "
                        "Captura un código diferente antes de confirmar "
                        "la venta."
                    ) % {
                        'code': project_code,
                        'project': duplicate_project.display_name,
                    })

            # custom_project_code NO se copia: el código del proyecto lo
            # asigna TOTVS (id_totvs del alta, o INT-004); ver
            # _ensure_totvs_project().
            project_values = {
                'custom_estimated_amount':
                    order.custom_project_estimated_amount,
                'custom_estimated_close_date':
                    order.custom_project_estimated_close_date,
                'custom_project_type': order.custom_project_type or False,
            }

            if project_name:
                project_values['name'] = project_name

            project.write(project_values)

    def action_custom_conn_35_manual(self):
        """Engranaje > "Conexión de alta de pedido de venta manualmente":
        reintenta el envío a TOTVS (conn_40 -> conn_42 -> conn_35, y la
        solicitud de almacén, Conexión 60, de las partidas para el proveedor) de una
        venta confirmada cuyo alta falló, como si se acabara de confirmar,
        sin volver a mandar los correos de confirmación. Las acciones del
        engranaje no se pueden ocultar por registro en Odoo 19, por eso se
        valida aquí el estado. Solo administradores de Ajustes o Admin.
        Comercial."""
        user = self.env.user
        if not (user.has_group('base.group_system') or user.custom_role == 'admin_comercial'):
            raise UserError(_(
                'Solo un administrador puede reintentar el alta del pedido en TOTVS.'
            ))
        not_confirmed = self.filtered(lambda order: order.state not in ('sale', 'done'))
        if not_confirmed:
            raise UserError(_(
                'Solo se puede reintentar el alta de ventas confirmadas: %(orders)s'
            ) % {'orders': ', '.join(not_confirmed.mapped('name'))})
        synced = self.filtered(lambda order: order._custom_totvs_fully_synced())
        if synced:
            raise UserError(_(
                'Estas ventas ya están sincronizadas con TOTVS, no se vuelven '
                'a dar de alta: %(orders)s'
            ) % {'orders': ', '.join(synced.mapped('name'))})

        sync_results = self._sync_confirmed_orders_to_totvs()
        done, failed = [], []
        for order in self:
            result = sync_results.get(order.id) or {}
            if result.get('success'):
                done.append(order.name)
            else:
                failed.append('%s: %s' % (order.name, result.get('detail') or _('sin detalle')))
        message = '\n'.join(
            ([_('Dadas de alta en TOTVS: %s') % ', '.join(done)] if done else [])
            + ([_('Falló el alta (ver chatter de la venta): %s') % '; '.join(failed)] if failed else [])
        )
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Conexiones 35 y 60: alta de pedido de venta y solicitud de almacén'),
                'message': message,
                'type': 'danger' if failed else 'success',
                'sticky': bool(failed),
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    def _custom_warehouse_request_manual(self, operation):
        """Engranaje > "Conexión de alta/modificación/cancelación de solicitud
        de almacén manualmente" (Conexiones 60/61/62). Mismos permisos que el
        alta manual del pedido de venta."""
        user = self.env.user
        if not (user.has_group('base.group_system') or user.custom_role == 'admin_comercial'):
            raise UserError(_(
                'Solo un administrador puede enviar manualmente la solicitud de almacén a TOTVS.'
            ))
        titles = {
            'alta': _('Conexión 60: alta de solicitud de almacén'),
            'modificacion': _('Conexión 61: modificación de solicitud de almacén'),
            'cancelacion': _('Conexión 62: cancelación de solicitud de almacén'),
        }
        if operation in ('alta', 'modificacion'):
            not_confirmed = self.filtered(lambda order: order.state not in ('sale', 'done'))
            if not_confirmed:
                raise UserError(_(
                    'Solo se puede enviar la solicitud de almacén de ventas confirmadas: %(orders)s'
                ) % {'orders': ', '.join(not_confirmed.mapped('name'))})
        if operation == 'alta':
            already = self.filtered(lambda order: order._warehouse_request_number())
            if already:
                raise UserError(_(
                    'Estas ventas ya tienen solicitud de almacén en TOTVS (usar la modificación): %(orders)s'
                ) % {'orders': ', '.join(already.mapped('name'))})
            without_lines = self.filtered(lambda order: not order._custom_vendor_lines())
            if without_lines:
                raise UserError(_(
                    'Estas ventas no tienen partidas de "Comprar al proveedor": %(orders)s'
                ) % {'orders': ', '.join(without_lines.mapped('name'))})
        elif operation == 'modificacion':
            # Sin código de solicitud de almacén todavía se manda el alta.
            without_anything = self.filtered(
                lambda order: not order._warehouse_request_number() and not order._custom_vendor_lines())
            if without_anything:
                raise UserError(_(
                    'Estas ventas no tienen solicitud de almacén en TOTVS ni partidas de "Comprar al '
                    'proveedor": %(orders)s'
                ) % {'orders': ', '.join(without_anything.mapped('name'))})
        else:
            without_request = self.filtered(lambda order: not order._warehouse_request_number())
            if without_request:
                raise UserError(_(
                    'Estas ventas no tienen solicitud de almacén en TOTVS: %(orders)s'
                ) % {'orders': ', '.join(without_request.mapped('name'))})

        done, failed = [], []
        for order in self:
            order_operation = operation
            if operation == 'modificacion' and not order._warehouse_request_number():
                order_operation = 'alta'
            result = order._call_warehouse_request(order_operation)
            if result.get('success'):
                done.append('%s: %s' % (order.name, result.get('detail') or ''))
            else:
                failed.append('%s: %s' % (order.name, result.get('detail') or _('sin detalle')))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': titles[operation],
                'message': '\n'.join(done + ([_('Falló (ver chatter de la venta): %s') % '; '.join(failed)] if failed else [])),
                'type': 'danger' if failed else 'success',
                'sticky': bool(failed),
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }


    def action_custom_conn_36_manual(self):
        """Engranaje > "Conexión de modificación de pedido de venta
        manualmente": manda la Conexión 36 como si se hubiera modificado el
        pedido (sin correo de modificación, porque no cambió nada). Mismas
        validaciones que una modificación desde el formulario."""
        user = self.env.user
        if not (user.has_group('base.group_system') or user.custom_role == 'admin_comercial'):
            raise UserError(_(
                'Solo un administrador puede reenviar la modificación del pedido a TOTVS.'
            ))
        not_confirmed = self.filtered(lambda order: order.state not in ('sale', 'done'))
        if not_confirmed:
            raise UserError(_(
                'Solo se puede enviar la modificación de ventas confirmadas: %(orders)s'
            ) % {'orders': ', '.join(not_confirmed.mapped('name'))})
        without_id = self.filtered(lambda order: not order._custom_totvs_alta_done())
        if without_id:
            raise UserError(_(
                'Estas ventas todavía no tienen ID TOTVS: usa "Conexión de alta '
                'de pedido de venta manualmente": %(orders)s'
            ) % {'orders': ', '.join(without_id.mapped('name'))})
        self._check_custom_edit_lock()
        missing_tes = self.filtered(lambda order: order._get_missing_tes_lines())
        if missing_tes:
            raise UserError(_(
                'Falta el TES salida (TS) o el TES entrada (TE) en alguna línea de: %(orders)s'
            ) % {'orders': ', '.join(missing_tes.mapped('name'))})

        sync_results = self._call_conn_36_sale_order_update()
        done, failed = [], []
        for order in self:
            result = sync_results.get(order.id)
            if result is None:
                failed.append('%s: %s' % (order.name, _('sin partidas para enviar a TOTVS')))
            elif result.get('success'):
                done.append(order.name)
            else:
                failed.append('%s: %s' % (order.name, result.get('detail') or _('sin detalle')))
        message = '\n'.join(
            ([_('Modificación enviada a TOTVS: %s') % ', '.join(done)] if done else [])
            + ([_('Falló la modificación (ver chatter de la venta): %s') % '; '.join(failed)] if failed else [])
        )
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Conexión 36: modificación de pedido de venta'),
                'message': message,
                'type': 'danger' if failed else 'success',
                'sticky': bool(failed),
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    def action_custom_warehouse_request_alta_manual(self):
        return self._custom_warehouse_request_manual('alta')

    def action_custom_warehouse_request_update_manual(self):
        return self._custom_warehouse_request_manual('modificacion')

    def action_custom_warehouse_request_cancel_manual(self):
        return self._custom_warehouse_request_manual('cancelacion')

    def _sync_confirmed_orders_to_totvs(self, move_opportunity=True):
        """Sincroniza altas respetando siempre conn_40 (SKU) -> conn_42
        (proyecto, si la venta lo creó) -> conn_35 (pedido)."""
        sync_results = {}

        for order in self:
            # La oportunidad pasa a Ganado ANTES de llamar a TOTVS (antes era
            # al final): si otro proceso la modificó a la vez, el conflicto
            # sale aquí y Odoo reintenta la confirmación sin haber enviado
            # nada. Al final, tras ~30 s de esperar a TOTVS, el conflicto
            # abortaba la confirmación ya enviada (S00101, 05/11/2026).
            if move_opportunity and order.opportunity_id:
                order.opportunity_id._move_to_stage_programmatic('Ganado')
                order.opportunity_id.flush_recordset()

            conn_40_result = {}
            try:
                conn_40_result = order._call_conn_40_missing_products()
            except psycopg2.Error:
                raise
            except Exception as exc:
                _logger.exception(
                    'conn_40_product_alta: error en pedido %s: %s',
                    order.name,
                    exc,
                )
                order.message_post(body=_(
                    'Conexión 40: ocurrió un error antes de enviar la venta: '
                    '%(error)s'
                ) % {'error': str(exc)})

            # La notificación de SKU nueva no debe interrumpir conn_35 ni
            # revertir la venta ya confirmada si falla el envío del correo.
            new_skus = conn_40_result.get('products') if isinstance(conn_40_result, dict) else None
            if new_skus:
                try:
                    order._notify_sku_created(new_skus)
                except Exception as exc:
                    _logger.exception(
                        'Error notificando alta de SKU en pedido %s: %s',
                        order.name,
                        exc,
                    )
                    order.message_post(body=_(
                        'Se dieron de alta SKU(s) nueva(s), pero ocurrió un '
                        'error al notificar a Ventas/Proyectos: %(error)s'
                    ) % {'error': str(exc)})

            order._ensure_totvs_project()

            # Destino de la partida: las de "Facturar al cliente" van en el
            # Pedido de Venta (conn_35) y las de "Comprar al proveedor" en la
            # solicitud de almacén; "Facturar al cliente y Comprar al
            # proveedor" va en las dos. Aunque conn_40 falle, se intentan y se
            # conserva el resultado para la notificación posterior. Cada una
            # se omite si ya se dio de alta (reintento manual).
            results = []
            if order._custom_customer_lines() and not order.custom_totvs_order_id:
                conn_35_result = order._call_conn_35_sale_order_alta()
                if not isinstance(conn_35_result, dict):
                    conn_35_result = {
                        'success': False,
                        'detail': _(
                            'La Conexión 35 terminó sin devolver un resultado.'
                        ),
                    }
                results.append(conn_35_result)
            if order._custom_vendor_lines() and not order._warehouse_request_number():
                results.append(order._call_warehouse_request('alta'))
            if not results:
                results.append({'success': True, 'detail': _('Sin partidas pendientes de enviar a TOTVS.')})
            failed = [result for result in results if not result.get('success')]
            sync_results[order.id] = {
                'success': not failed,
                'detail': '; '.join(str(result.get('detail') or '') for result in (failed or results)),
            }

        return sync_results

    def _ensure_totvs_project(self):
        """El proyecto que viaja en C5_PROYEC (conn_35) es el que el vendedor
        eligió en "Nombre del Proyecto": ya está dado de alta en TOTVS (lo da
        de alta Admin. Comercial/Dirección al crearlo, Conexión 42). La venta
        ya no crea proyectos ni manda la Conexión 42 (CRM, 25/11/2026); solo
        liga el proyecto a la venta y toma su código."""
        self.ensure_one()
        project = self.custom_project_id
        if not project:
            # El proyecto es opcional (CRM, 26/11/2026).
            return
        vals = {}
        if project.custom_project_code and self.custom_project_code != project.custom_project_code:
            vals['custom_project_code'] = project.custom_project_code
        if 'project_id' in self._fields and not self.project_id:
            vals['project_id'] = project.id
        if vals:
            self.with_context(
                totvs_project_sync_applying=True,
                skip_approval_reset=True,
            ).write(vals)

    def _get_missing_preload_products(self):
        """Productos únicos del pedido que todavía no tienen código TOTVS."""
        self.ensure_one()
        products = self.order_line.filtered(
            lambda line: not line.display_type and line.product_id
        ).mapped('product_id.product_tmpl_id')
        return products.filtered(
            lambda product: not product.custom_CRM_product_code
        )

    def _call_conn_40_missing_products(self):
        """Ejecuta conn_40 solo para las precargas faltantes del pedido."""
        self.ensure_one()
        candidates = 0
        sent = 0
        updated = 0
        skipped_without_sku = 0
        seen_template_ids = set()
        created_products = self.env['product.template']

        lines = self.order_line.filtered(
            lambda line: not line.display_type and line.product_id
        )
        for line in lines:
            product = line.product_id.product_tmpl_id

            if product.id in seen_template_ids:
                continue
            seen_template_ids.add(product.id)

            if product.custom_CRM_product_code:
                continue

            candidates += 1
            # _call_conn_40_product_alta() envía product.default_code (a nivel
            # plantilla); si falta ahí no hay nada que enviar aunque la
            # variante de la línea tenga su propio código.
            if not product.default_code:
                skipped_without_sku += 1
                _logger.warning(
                    'conn_40_product_alta: producto %s del pedido %s sin SKU en la plantilla; se omite',
                    product.id,
                    self.name,
                )
                continue

            sent += 1
            if product._call_conn_40_product_alta():
                updated += 1
                created_products |= product

        _logger.info(
            'conn_40_product_alta: pedido %s, enviados=%s, actualizados=%s',
            self.name,
            sent,
            updated,
        )

        # Evidencia funcional en el pedido incluso cuando el producto se
        # omita o falle antes de llegar al middleware.
        self.message_post(body=_(
            "Conexión 40 (precarga): %(candidates)s producto(s) pendiente(s), "
            "%(sent)s enviado(s), %(updated)s actualizado(s) y "
            "%(without_sku)s omitido(s) sin SKU."
        ) % {
            'candidates': candidates,
            'sent': sent,
            'updated': updated,
            'without_sku': skipped_without_sku,
        })

        return {
            'candidates': candidates,
            'sent': sent,
            'updated': updated,
            'skipped_without_sku': skipped_without_sku,
            'products': created_products,
        }

    def _validate_sale_confirmation_requirements(self):
        if self.env.context.get('install_demo'):
            return
        for order in self:
            if order.state not in ('draft', 'sent'):
                continue

            if not order.custom_is_government_client and not order.partner_id.commercial_partner_id.vat:
                raise UserError(_(
                    "Debe capturar el RFC del cliente antes de confirmar el "
                    "pedido de venta."
                ))

            if not order.custom_project_type:
                raise UserError(_(
                    "Captura el \"Tipo de proyecto\" en la pestaña TOTVS antes "
                    "de confirmar el pedido de venta."
                ))

            # TOTVS rechaza el alta (Conexión 35) sin C5_PROYEC: "The
            # C5Proyec field is required" (CRM, 02/12/2026).
            if not order.custom_project_id:
                raise UserError(_(
                    "Selecciona el \"Nombre del Proyecto\" en la pestaña TOTVS "
                    "antes de confirmar el pedido de venta."
                ))
            if not (order.currency_id.sudo().custom_totvs_code or '').strip():
                raise UserError(_(
                    "La moneda \"%(currency)s\" no tiene \"Código TOTVS\" "
                    "(Contabilidad > Configuración > Monedas); sin él TOTVS no "
                    "recibe la moneda del pedido (C5_MOEDA)."
                ) % {'currency': order.currency_id.name})
            if not order.custom_project_id.sudo().custom_project_code:
                raise UserError(_(
                    "El proyecto \"%(project)s\" todavía no tiene Código proyecto "
                    "TOTVS; sin él TOTVS rechaza el pedido de venta."
                ) % {'project': order.custom_project_id.sudo().name})

            if not order.partner_id.commercial_partner_id.custom_customer_code:
                raise UserError(_(
                    "Falta dar de alta el cliente \"%(customer)s\" en TOTVS. "
                    "El Código cliente lo asigna TOTVS al darlo de alta; sin "
                    "él no se puede confirmar el pedido de venta."
                ) % {'customer': order.partner_id.commercial_partner_id.display_name})

            margin_requires_approval, current_margin = (
                order._current_margin_requires_approval()
            )
            if (
                margin_requires_approval
                and order.custom_approval_state != 'approved'
            ):
                raise UserError(_(
                    "El Margen de utilidad total es %(margin).2f%%. "
                    "Cuando es menor a 10%%, la cotización debe ser "
                    "aprobada antes de confirmar la venta."
                ) % {
                    'margin': current_margin,
                })

            products_without_unspsc = order._get_products_without_unspsc()
            if products_without_unspsc:
                raise UserError(_(
                    "No se puede confirmar la venta porque los siguientes "
                    "productos no tienen código del SAT (Categoría UNSPSC): "
                    "%(products)s."
                ) % {'products': ', '.join(products_without_unspsc.mapped('display_name'))})

            missing_tes_lines = order._get_missing_tes_lines()
            if missing_tes_lines:
                raise UserError(_(
                    "Para confirmar la venta, cada línea debe tener el TES que "
                    "pide su Destino de la partida: TES salida (TS) si se "
                    "factura al cliente y TES entrada (TE) si se compra al "
                    "proveedor. Falta en: %(lines)s."
                ) % {
                    'lines': ', '.join(
                        missing_tes_lines.mapped(
                            lambda line: line.product_id.display_name or _('línea sin producto')
                        )
                    ),
                })

            missing_date_lines = order._get_missing_vendor_date_lines()
            if missing_date_lines:
                raise UserError(_(
                    "Para confirmar la venta, las líneas que se compran al "
                    "proveedor deben tener la Fecha estimada de entrega "
                    "Proveedor. Falta en: %(lines)s."
                ) % {
                    'lines': ', '.join(
                        missing_date_lines.mapped(
                            lambda line: line.product_id.display_name or _('línea sin producto')
                        )
                    ),
                })

            if (order.custom_project_estimated_amount or 0.0) <= 0:
                raise UserError(_(
                    "No se puede confirmar el pedido de venta, debe capturar el "
                    "campo [Monto total de orden de compra del cliente] en la "
                    "pestaña TOTVS"
                ))

            if not (order.custom_customer_po_number or '').strip():
                raise UserError(_(
                    "No se puede confirmar el pedido de venta, debe capturar el "
                    "campo [Orden de compra del cliente] en la pestaña TOTVS"
                ))

            missing = order._get_missing_fiscal_confirmation_fields()
            if missing:
                raise UserError(_(
                    "Para confirmar la venta se requiere llenar la información fiscal. "
                    "Falta: %(fields)s."
                ) % {
                    'fields': ', '.join(missing),
                })
            # Gobierno (con o sin licitación) se aprueba siempre; la evidencia
            # y la Confirmación de fallo solo aplican con licitación.
            if order.custom_is_government_client:
                if order.custom_approval_state != 'approved':
                    raise UserError(_(
                        "Las cotizaciones de clientes tipo Gobierno deben "
                        "ser aprobadas antes de confirmar la venta."
                    ))

            if order.custom_government_bidding:
                if not order._has_government_evidence():
                    raise UserError(_(
                        "Para confirmar la venta de clientes tipo Gobierno "
                        "se requiere adjuntar la evidencia de licitación "
                        "ganada."
                    ))

                missing_award_files = (
                    order._get_missing_government_award_confirmation_files()
                )
                if missing_award_files:
                    raise UserError(_(
                        "Para confirmar la venta de clientes tipo Gobierno "
                        "debes adjuntar los dos archivos de Confirmación de "
                        "fallo de licitación. Faltan: %(files)s."
                    ) % {
                        'files': ', '.join(missing_award_files),
                    })

    def _get_products_without_unspsc(self):
        """Productos de las líneas del pedido sin Categoría UNSPSC (código
        del SAT que viaja a TOTVS como B1_PRODSAT en la Conexión 40)."""
        self.ensure_one()
        products = self.order_line.filtered(
            lambda line: not line.display_type and line.product_id
        ).product_id
        if 'unspsc_code_id' not in products._fields:
            return products.browse()
        return products.filtered(lambda product: not product.unspsc_code_id)

    def _get_missing_fiscal_confirmation_fields(self):
        self.ensure_one()
        required_groups = [
            (_('Dirección de factura'), ('partner_invoice_id',)),
            # Forma de pago del SAT; preferred_payment_method_line_id (método
            # de pago nativo de Odoo) no la sustituye.
            (_('Forma de pago'), (
                'l10n_mx_edi_payment_method_id',
                'l10n_mx_edi_payment_method',
                'l10n_mx_edi_payment_method_code',
            )),
            (_('Política de pago'), (
                'l10n_mx_edi_payment_policy',
                'l10n_mx_edi_payment_policy_selection',
            )),
            (_('Uso de CFDI'), (
                'l10n_mx_edi_usage',
                'l10n_mx_edi_usage_id',
                'cfdi_usage',
                'cfdi_usage_id',
                'custom_cfdi_usage',
            )),
            (_('Términos de pago'), ('payment_term_id',)),
        ]
        missing = []
        for label, field_names in required_groups:
            if not self._has_any_existing_field_value(field_names):
                missing.append(label)
        return missing

    def _has_any_existing_field_value(self, field_names):
        self.ensure_one()
        existing_fields = [field_name for field_name in field_names if field_name in self._fields]
        if not existing_fields:
            return True
        return any(bool(self[field_name]) for field_name in existing_fields)

    def _has_government_evidence(self):
        
        self.ensure_one()
        return bool(self.custom_gov_file_evidence)

    def _get_missing_government_award_confirmation_files(self):
        self.ensure_one()
        missing = []
        if not self.custom_gov_award_confirmation_file_1:
            missing.append(_('Archivo 1'))
        if not self.custom_gov_award_confirmation_file_2:
            missing.append(_('Archivo 2'))
        return missing

    def _get_invalid_sku_lines(self):
        self.ensure_one()
        return self.order_line.filtered(
            lambda line: not line.display_type and (not line.product_id or not line._has_valid_sku())
        )

    def _get_missing_tes_lines(self):
        """Partidas sin el TES que pide su Destino: TES salida (TS) si se
        factura al cliente, TES entrada (TE) si se compra al proveedor."""
        self.ensure_one()
        return self.order_line.filtered(
            lambda line: not line.display_type and (
                (line._custom_goes_to_customer() and not line.custom_tes_group_id)
                or (line._custom_goes_to_vendor() and not line.custom_tes_group_te_id)
            )
        )

    def _get_missing_vendor_date_lines(self):
        self.ensure_one()
        return self.order_line.filtered(
            lambda line: (
                not line.display_type
                and line._custom_goes_to_vendor()
                and not line.custom_vendor_delivery_date
            )
        )

    def _custom_customer_lines(self):
        self.ensure_one()
        return self.order_line.filtered(
            lambda line: not line.display_type and line._custom_goes_to_customer()
        )

    def _custom_vendor_lines(self):
        self.ensure_one()
        return self.order_line.filtered(
            lambda line: not line.display_type and line._custom_goes_to_vendor()
        )

    def _custom_totvs_alta_done(self):
        """El Pedido de Venta ya existe en TOTVS: tiene ID TOTVS (lo regresa
        la Conexión 35) o no lleva partidas para el cliente."""
        self.ensure_one()
        return not self._custom_customer_lines() or bool(self.custom_totvs_order_id)

    def _custom_totvs_fully_synced(self):
        """Alta completa en TOTVS: Pedido de Venta (si tiene partidas para
        el cliente) y solicitud de almacén (si tiene partidas para el
        proveedor)."""
        self.ensure_one()
        sale_ok = self._custom_totvs_alta_done()
        vendor_ok = not self._custom_vendor_lines() or bool(self._warehouse_request_number())
        return sale_ok and vendor_ok

    def unlink(self):
        """Al eliminar un pedido de venta se elimina también su solicitud de
        almacén en TOTVS (Conexión 62). Si TOTVS la rechaza, el pedido no se
        elimina para no dejar la solicitud viva sin pedido en Odoo."""
        # Odoo solo deja eliminar pedidos en borrador o cancelados (lo valida
        # dentro de super().unlink()); a los demás no se les toca TOTVS.
        deletable = self.filtered(lambda order: order.state in ('draft', 'cancel'))
        for order in deletable.filtered(lambda order: order._warehouse_request_number()):
            result = order._call_warehouse_request('cancelacion')
            if not result.get('success'):
                raise UserError(_(
                    'No se eliminó el pedido %(order)s porque no se pudo eliminar su solicitud de '
                    'almacén en TOTVS: %(detail)s'
                ) % {'order': order.name, 'detail': result.get('detail') or ''})
        return super().unlink()

    def _warehouse_request_number(self):
        """Folio de la solicitud de almacén (CP_NUM) que devolvió TOTVS en el
        alta (Conexión 60); se guarda en "Folio solicitud de almacén"."""
        self.ensure_one()
        return (self.custom_vendor_po_sync_log or '').strip()

    def _call_warehouse_request(self, operation):
        """Conexiones 60/61/62: solicitud de almacén con las partidas de
        Destino "Comprar al proveedor" o "Facturar al cliente y Comprar al
        proveedor"; una solicitud por pedido de venta. operation: alta,
        modificacion o cancelacion."""
        self.ensure_one()
        label = _('Solicitud de almacén')
        try:
            from odoo.addons.api.services import erp_client, outbound_sync
        except ImportError as exc:
            detail = _('No se pudieron cargar los servicios del middleware: %(error)s') % {'error': str(exc)}
            self.message_post(body='%s: %s' % (label, detail))
            return {'success': False, 'detail': detail}

        number = self._warehouse_request_number()
        lines = self._custom_vendor_lines().sorted(lambda line: (line.sequence, line.id))
        Line = self.env['sale.order.line'].with_context(skip_approval_reset=True)

        def call(connection, payload, path_params=None):
            try:
                result = erp_client.call_erp(connection, payload, path_params=path_params, record=self)
            except psycopg2.Error:
                raise
            except Exception as exc:
                _logger.exception('%s: error en pedido %s: %s', connection, self.name, exc)
                return {'success': False, 'numero': None, 'message': str(exc)}
            return outbound_sync.parse_warehouse_request_result(result)

        def finish(success, detail, status):
            self.with_context(conn_35_applying=True).write({'custom_vendor_po_sync_status': status})
            if not success:
                self.message_post(body='%s: %s' % (label, detail))
            return {'success': success, 'detail': '%s: %s' % (label, detail)}

        def numbered_items():
            """Las partidas ya enviadas conservan su número (CP_ITEM); las
            nuevas toman el siguiente."""
            used = [int(line.custom_vendor_po_item) for line in lines
                    if (line.custom_vendor_po_item or '').isdigit() and line.custom_vendor_po_number == number]
            next_item = max(used, default=0) + 1
            items = []
            for line in lines:
                item = line.custom_vendor_po_item if line.custom_vendor_po_number == number and number else None
                if not item:
                    item = str(next_item).zfill(2)
                    next_item += 1
                items.append((line, item))
            return items

        def save(folio, items):
            for line, item in items:
                Line.browse(line.id).write({'custom_vendor_po_number': folio, 'custom_vendor_po_item': item})
            leftovers = self.order_line.filtered(
                lambda line: line.custom_vendor_po_number and line not in lines)
            if leftovers:
                Line.browse(leftovers.ids).write({'custom_vendor_po_number': False, 'custom_vendor_po_item': False})

        if operation == 'cancelacion' or (operation == 'modificacion' and number and not lines):
            if not number:
                return {'success': True, 'detail': '%s: %s' % (label, _('no hay solicitud en TOTVS'))}
            parsed = call('conn_62_warehouse_request_cancel', {'numero': number, 'idOdoo': str(self.id)},
                          path_params={'numero': quote(number)})
            if not parsed['success']:
                return finish(False, _('Conexión 62 (folio %(number)s): %(message)s') % {
                    'number': number, 'message': parsed['message']}, 'error' if operation == 'cancelacion' else 'synced')
            Line.browse(self.order_line.filtered('custom_vendor_po_number').ids).write({
                'custom_vendor_po_number': False, 'custom_vendor_po_item': False,
            })
            self.with_context(conn_35_applying=True).write({'custom_vendor_po_sync_log': False})
            return finish(True, _('solicitud %(number)s eliminada') % {'number': number}, False)

        if not lines:
            return {'success': True, 'detail': '%s: %s' % (label, _('sin partidas para el proveedor'))}
        problems = outbound_sync.validate_warehouse_request_lines(lines)
        connection = 'conn_61_warehouse_request_update' if number else 'conn_60_warehouse_request_alta'
        if problems:
            return finish(False, _('%(connection)s no enviada; %(problems)s') % {
                'connection': _('Conexión 61') if number else _('Conexión 60'),
                'problems': '; '.join(problems),
            }, 'synced' if number else 'error')

        items = numbered_items()
        payload = outbound_sync.serialize_warehouse_request(self, items, alta=not number)
        if number:
            parsed = call(connection, payload, path_params={'numero': quote(number)})
            if not parsed['success']:
                return finish(False, _('Conexión 61 (folio %(number)s): %(message)s') % {
                    'number': number, 'message': parsed['message']}, 'synced')
            save(number, items)
            return finish(True, _('solicitud %(number)s modificada') % {'number': number}, 'synced')

        parsed = call(connection, payload)
        if not parsed['success']:
            return finish(False, _('Conexión 60: %(message)s') % {'message': parsed['message']}, 'error')
        if not parsed['numero']:
            return finish(False, _('Conexión 60: TOTVS confirmó la solicitud pero no devolvió el folio (%(message)s)') % {
                'message': parsed['message']}, 'error')
        save(parsed['numero'], items)
        self.with_context(conn_35_applying=True).write({'custom_vendor_po_sync_log': parsed['numero']})
        return finish(True, _('solicitud %(number)s creada') % {'number': parsed['numero']}, 'synced')

    def _call_conn_35_sale_order_alta(self):
        try:
            from odoo.addons.api.services import erp_client, outbound_sync
        except ImportError as exc:
            detail = _(
                'No se pudieron cargar los servicios del middleware: %(error)s'
            ) % {'error': str(exc)}
            self.message_post(body=_('Conexión 35: %(detail)s') % {
                'detail': detail,
            })
            return {'success': False, 'detail': detail}

        try:
            tenant_id = erp_client.get_middleware_tenant_id(self.env)
            if not tenant_id:
                detail = _(
                    "Conexión 35: falta configurar \"totvs_middleware.tenant_id\" "
                    "(Ajustes > Técnico > Parámetros del sistema). No se envió el pedido."
                )
                self.message_post(body=detail)
                return {'success': False, 'detail': detail}

            payload = outbound_sync.serialize_order(self)
            payload['C5_IDODOO'] = str(self.id)
            payload['id_odoo'] = str(self.id)

            result = erp_client.call_erp(
                'conn_35_sale_order_alta',
                payload,
                path_params={'tenant_id': tenant_id},
                record=self,
            )
            if result.get('success') and result.get('data'):
                outbound_sync.apply_order_result(self.with_context(conn_35_applying=True), result['data'])
                return {
                    'success': True,
                    'detail': _('Conexión 35 procesada correctamente.'),
                }

            self.with_context(conn_35_applying=True).write({
                'custom_sync_status': 'error',
            })
            detail = (
                result.get('error')
                or result.get('message')
                or _('El middleware respondió sin confirmar el alta.')
            )
            return {'success': False, 'detail': str(detail)}

        except psycopg2.Error:
            raise
        except Exception as exc:
            _logger.exception(
                'conn_35_sale_order_alta: error en order %s: %s',
                self.name,
                exc,
            )
            self.with_context(conn_35_applying=True).write({
                'custom_sync_status': 'error',
            })
            return {'success': False, 'detail': str(exc)}


class SaleOrderLineCustom(models.Model):
    _inherit = 'sale.order.line'

    custom_tes_group_id = fields.Many2one(
        comodel_name='custom.tes.group',
        string='TES salida (TS)',
        domain=[('custom_active', '=', True), ('custom_movement_type', 'in', ['salida', 'ambos'])],
        ondelete='set null',
    )
    # Partidas que se compran al proveedor (solicitud de almacén desde
    # pedido de venta): TES de entrada y fecha que promete el proveedor.
    custom_tes_group_te_id = fields.Many2one(
        comodel_name='custom.tes.group',
        string='TES entrada (TE)',
        domain=[('custom_active', '=', True), ('custom_movement_type', 'in', ['entrada', 'ambos'])],
        ondelete='set null',
    )
    custom_vendor_delivery_date = fields.Date(string='Fecha estimada de entrega Proveedor')
    # Solicitud de almacén en TOTVS (Conexiones 60/61/62): folio (CP_NUM) y
    # número de partida (CP_ITEM) con que se grabó la línea. Los nombres
    # técnicos vienen de cuando era una orden de compra a proveedor.
    custom_vendor_po_number = fields.Char(string='Solicitud de almacén TOTVS', copy=False, readonly=True)
    custom_vendor_po_item = fields.Char(string='Partida solicitud de almacén TOTVS', copy=False, readonly=True)

    # INT-003 — Cotizaciones y Pedido de Venta (ítem)
    custom_vendor_cost = fields.Monetary(string='Costo proveedor', currency_field='currency_id')
    custom_margin_percent = fields.Float(
        string='Margen (%)',
        compute='_compute_custom_margin_percent',
        store=True,
        readonly=False,
        digits=(16, 2),
    )
    custom_line_note = fields.Text(string='Notas')
    custom_invoice_date = fields.Date(string='Fecha de facturación')
    custom_item_destination = fields.Selection([
        ('invoice_customer', 'Facturar al cliente'),
        ('purchase_vendor', 'Comprar al proveedor'),
        ('invoice_customer_purchase_vendor', 'Facturar al cliente y Comprar al proveedor'),
    ], string='Destino de la partida', default='invoice_customer')

    def _custom_goes_to_customer(self):
        """Partida que viaja en el Pedido de Venta (Conexiones 35/36)."""
        self.ensure_one()
        return (self.custom_item_destination or 'invoice_customer') in CUSTOMER_DESTINATIONS

    def _custom_goes_to_vendor(self):
        """Partida que viaja en la solicitud de almacén."""
        self.ensure_one()
        return self.custom_item_destination in VENDOR_DESTINATIONS
    custom_price_currency_id = fields.Many2one(
        comodel_name='res.currency',
        string='Moneda Precio',
        default=lambda self: self.env.ref('base.MXN'),
    )
    custom_cost_currency_id = fields.Many2one(
        comodel_name='res.currency',
        string='Moneda Costo',
        default=lambda self: self.env.ref('base.MXN'),
    )
    custom_margin_amount = fields.Monetary(string='Monto margen', currency_field='currency_id')
    custom_line_currency_id = fields.Many2one('res.currency', string='Moneda línea')
    custom_line_exchange_rate = fields.Float(string='Tipo de cambio línea', digits=(16, 6))
    custom_delivery_time_days = fields.Integer(string='Tiempo entrega (días)')
    custom_sync_status = fields.Selection([
        ('pending', 'Pendiente'),
        ('synced', 'Sincronizado'),
        ('error', 'Error'),
    ], string='Estatus sincronización')
    custom_sync_log = fields.Text(string='Log sincronización')
    custom_delivered_price = fields.Monetary(
        string='Precio entregado',
        currency_field='currency_id',
        compute='_compute_custom_delivered_price',
        store=True,
    )

    @api.depends(
        'display_type',
        'price_unit',
        'qty_delivered',
        'qty_delivered_method',
        'invoice_lines.custom_delivered_amount',
        'invoice_lines.move_id.custom_delivery_type',
        'invoice_lines.move_id.move_type',
        'invoice_lines.move_id.state',
    )
    def _compute_custom_delivered_price(self):
        """Precio entregado = remisiones hechas (cantidad entregada por albarán
        × precio unitario de la orden) + Σ Precio entregado de las líneas de
        facturas con Tipo de entrega = Factura."""
        for line in self:
            if line.display_type:
                line.custom_delivered_price = 0.0
                continue
            remission_amount = 0.0
            if line.qty_delivered_method == 'stock_move':
                remission_amount = (line.qty_delivered or 0.0) * (line._custom_price_in_order_currency() or 0.0)
            invoice_amount = sum(
                inv_line.custom_delivered_amount or 0.0
                for inv_line in line.invoice_lines
                if inv_line.move_id.custom_delivery_type == 'invoice'
                and inv_line.move_id.move_type == 'out_invoice'
                and inv_line.move_id.state != 'cancel'
            )
            line.custom_delivered_price = remission_amount + invoice_amount

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        if (
            not self.env.context.get('skip_approval_reset')
            and any(
                _MARGIN_SENSITIVE_LINE_FIELDS.intersection(vals)
                for vals in vals_list
            )
        ):
            lines.mapped('order_id')._reset_approval_after_margin_line_change()
        return lines

    def write(self, vals):
        
        orders = self.mapped('order_id')
        result = super().write(vals)
        if (
            not self.env.context.get('skip_approval_reset')
            and _MARGIN_SENSITIVE_LINE_FIELDS.intersection(vals)
        ):
            orders._reset_approval_after_margin_line_change()
        return result

    def unlink(self):
        orders = self.mapped('order_id')
        result = super().unlink()
        if not self.env.context.get('skip_approval_reset'):
            orders._reset_approval_after_margin_line_change()
        return result

    def _custom_rate_to_mxn(self, currency):
        """Pesos por unidad de la moneda, con el tipo de cambio de la cotización."""
        self.ensure_one()
        if not currency or currency == self.env.ref('base.MXN'):
            return 1.0
        rates = self.order_id.custom_exchange_rate_ids
        rate = rates.filtered(lambda r: r.currency_id == currency)[:1]
        return rate.exchange_rate or self.order_id._custom_default_exchange_rate(currency)

    def _custom_price_mxn(self):
        self.ensure_one()
        return self.price_unit * self._custom_rate_to_mxn(self.custom_price_currency_id)

    def _custom_cost_mxn(self):
        self.ensure_one()
        return self.custom_vendor_cost * self._custom_rate_to_mxn(self.custom_cost_currency_id)

    def _custom_price_in_order_currency(self):
        """Precio unitario con el que se calculan subtotal, impuestos, totales,
        reportes y TOTVS: el pedido maneja una sola moneda. Se redondea a sus
        decimales para que cantidad × precio cuadre con el subtotal. Los
        pedidos que no están en MXN conservan el precio capturado: el tipo de
        cambio de la cotización solo convierte a pesos."""
        self.ensure_one()
        mxn = self.env.ref('base.MXN')
        currency = self.custom_price_currency_id
        if not currency or currency == mxn or self.order_id.currency_id != mxn:
            return self.price_unit
        return mxn.round(self._custom_price_mxn())

    def _prepare_base_line_for_taxes_computation(self, **kwargs):
        kwargs.setdefault('price_unit', self._custom_price_in_order_currency())
        return super()._prepare_base_line_for_taxes_computation(**kwargs)

    @api.depends(
        'product_uom_qty',
        'discount',
        'price_unit',
        'tax_ids',
        'custom_price_currency_id',
        'order_id.custom_exchange_rate_ids.exchange_rate',
    )
    def _compute_amount(self):
        return super()._compute_amount()

    def _prepare_invoice_line(self, **optional_values):
        values = super()._prepare_invoice_line(**optional_values)
        if 'price_unit' in values and not self.display_type:
            values['price_unit'] = self._custom_price_in_order_currency()
        return values

    @api.depends(
        'price_unit',
        'custom_vendor_cost',
        'custom_price_currency_id',
        'custom_cost_currency_id',
        'order_id.custom_exchange_rate_ids.exchange_rate',
        'display_type',
    )
    def _compute_custom_margin_percent(self):
        """Margen de utilidad (%) = (Precio de venta - Costo unitario) / Precio
        de venta * 100, ambos convertidos a MXN."""
        for line in self:
            if line.display_type or not line.price_unit:
                line.custom_margin_percent = 0.0
                continue
            price = line._custom_price_mxn()
            line.custom_margin_percent = ((price - line._custom_cost_mxn()) / price) * 100.0

    @api.onchange('custom_margin_percent')
    def _onchange_custom_margin_percent(self):
        """Precio de venta = Costo unitario / (1 - Margen / 100), la inversa
        de _compute_custom_margin_percent."""
        for line in self:
            if line.display_type:
                continue
            if not line.custom_vendor_cost or line.custom_margin_percent >= 100.0:
                message = (
                    _("Captura primero el Costo unitario para calcular el "
                      "Precio unitario de venta a partir del margen.")
                    if not line.custom_vendor_cost
                    else _("El Margen de utilidad debe ser menor a 100%.")
                )
                line._compute_custom_margin_percent()
                return {'warning': {
                    'title': _('Margen de utilidad'),
                    'message': message,
                }}
            line.price_unit = round(
                line._custom_cost_mxn() / (
                    1.0 - line.custom_margin_percent / 100.0
                ) / line._custom_rate_to_mxn(line.custom_price_currency_id),
                2
            )

    @api.onchange('product_id')
    def _onchange_product_id_custom_currencies(self):
        """Las monedas parten de las del producto; la de costo ahí es texto."""
        for line in self:
            product_tmpl = line.product_id.product_tmpl_id
            if not product_tmpl:
                continue
            if product_tmpl.custom_customer_price_currency_id:
                line.custom_price_currency_id = product_tmpl.custom_customer_price_currency_id
            cost_currency = self.env['res.currency'].search([
                ('name', '=', (product_tmpl.custom_vendor_cost_currency or '').strip().upper()),
            ], limit=1)
            if cost_currency:
                line.custom_cost_currency_id = cost_currency

    @api.onchange('custom_tes_group_id')
    def _onchange_custom_tes_group_id(self):
        for line in self:
            taxes = line.custom_tes_group_id.custom_tax_line_ids.mapped('custom_account_tax_id')
            line.tax_ids = taxes

    @api.onchange('product_id')
    def _onchange_product_id_custom_service_description(self):
        for line in self:
            opportunity = line.order_id.opportunity_id
            product_tmpl = line.product_id.product_tmpl_id
            if not (opportunity and product_tmpl and opportunity.custom_service_description):
                continue
            if product_tmpl != opportunity.custom_product_interest_id:
                continue
            product_type_field = (
                'detailed_type'
                if 'detailed_type' in product_tmpl._fields
                else 'type'
            )
            if product_tmpl[product_type_field] == 'service':
                line.name = opportunity.custom_service_description

    def _has_valid_sku(self):
        self.ensure_one()
        product = self.product_id
        if not product or not product.default_code:
            return False
        template = product.product_tmpl_id
        if 'custom_sku_status' in template._fields and template.custom_sku_status != 'active':
            return False
        return True


class SaleReportCustom(models.Model):
    _inherit = 'sale.report'

    custom_seller = fields.Many2one(
        comodel_name='res.partner',
        string='Vendedor lista completa',
        readonly=True,
    )

    custom_requote_count = fields.Integer(
        string='Ciclos de recotización',
        readonly=True,
    )

    custom_business_group_id = fields.Many2one(
        comodel_name='custom.business.group',
        string='Grupo Empresarial',
        readonly=True,
    )

    custom_project_installation_date = fields.Date(
        string='Fecha de instalación de proyecto / suministro',
        readonly=True,
    )

    # Misma precedencia que SaleOrderCustom._compute_custom_is_government_client:
    # el valor de la oportunidad manda; sin oportunidad, el del contacto.
    custom_customer_type = fields.Selection([
        ('comercial', 'COMERCIAL'),
        ('proyectos_comercial', 'PROYECTO DE INSTALACIÓN COMERCIAL'),
        ('proyectos_gobierno', 'PROYECTO DE INSTALACIÓN GOBIERNO CON LICITACIÓN'),
        ('proyectos_gobierno_sin_licitacion', 'PROYECTO DE INSTALACIÓN GOBIERNO SIN LICITACIÓN'),
        ('non-commercial', 'NO COMERCIAL'),
        ('intercompany', 'INTERCOMPAÑÍA'),
    ], string='Tipo de cliente', readonly=True)

    custom_delivered_price = fields.Monetary(
        string='Precio entregado',
        readonly=True,
    )

    def _select_additional_fields(self):
        fields_map = super()._select_additional_fields()
        # Misma conversión de moneda que price_subtotal en sale.report estándar.
        fields_map['custom_delivered_price'] = f"""
            CASE WHEN l.product_id IS NOT NULL THEN SUM(COALESCE(l.custom_delivered_price, 0)
                / {self._case_value_or_one('s.currency_rate')}
                * {self._case_value_or_one('account_currency_table.rate')}
                ) ELSE 0
            END"""
        fields_map['custom_seller'] = 's.custom_seller'
        fields_map['custom_requote_count'] = 's.custom_requote_count'
        fields_map['custom_business_group_id'] = 's.custom_business_group_id'
        fields_map['custom_project_installation_date'] = 's.custom_project_installation_date'
        fields_map['custom_customer_type'] = (
            'COALESCE(custom_lead.custom_customer_type, partner.custom_customer_type)'
        )
        return fields_map

    def _from_sale(self):
        return super()._from_sale() + """
            LEFT JOIN crm_lead custom_lead ON custom_lead.id = s.opportunity_id"""

    def _group_by_sale(self):
        return super()._group_by_sale() + """,
            s.custom_seller,
            s.custom_requote_count,
            s.custom_business_group_id,
            s.custom_project_installation_date,
            custom_lead.custom_customer_type,
            partner.custom_customer_type"""
