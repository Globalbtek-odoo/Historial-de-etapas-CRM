import logging

from lxml import etree

from odoo import models, fields, api, _
from odoo.exceptions import ValidationError, UserError


_logger = logging.getLogger(__name__)


class ProductTemplateCustom(models.Model):
    # mail.thread/mail.activity.mixin explícitos: sin esto, message_post()
    # en erp_client._post_chatter_log() falla en silencio (hasattr check) y
    # el log de las conexiones 39/40 nunca aparecía en ningún lado.
    # _name explícito es obligatorio junto con un _inherit en lista: sin él,
    # Odoo interpreta esto como un modelo nuevo ("product.template.custom")
    # en vez de una extensión de product.template, y eso choca con los
    # campos Many2many nativos (ej. taxes_id) que comparten tabla/columnas.
    _name = 'product.template'
    _inherit = ['product.template', 'mail.thread', 'mail.activity.mixin']

    @api.model
    def get_view(self, view_id=None, view_type='form', **options):
        """Categoría UNSPSC (código del SAT) obligatoria en el formulario del
        producto, nuevo o existente. Se marca aquí y no con XML porque el
        campo lo agrega el módulo product_unspsc, del que este addon no
        depende. Al confirmar una venta también se valida (ver
        sale_order_custom._validate_sale_confirmation_requirements)."""
        result = super().get_view(view_id, view_type, **options)
        if view_type == 'form' and 'unspsc_code_id' in self._fields:
            arch = etree.fromstring(result['arch'])
            nodes = arch.xpath("//field[@name='unspsc_code_id'][not(ancestor::field)]")
            for node in nodes:
                node.set('required', 'True')
            if nodes:
                result['arch'] = etree.tostring(arch, encoding='unicode')
        return result

    # "Referencia interna" se relabelea a "SKU" solo a nivel vista
    # (product_views.xml) — NO redeclarar default_code aquí: default_code es
    # un campo computado+store del product.template nativo (compute
    # '_compute_default_code', inverse '_set_default_code', sincroniza con
    # product_variant_ids.default_code), y redeclararlo como fields.Char()
    # plano sin compute/inverse rompe esa sincronización con la variante. Al
    # crear un producto nuevo, la variante única se crea después del insert
    # del template, y sin el inverse el SKU tecleado nunca llega a
    # product.product.default_code — _check_default_code_required abajo
    # revienta con "SKU obligatorio" aunque el usuario sí lo haya llenado.

    # Campo nativo "Descripción" (Html, notas internas) — no aparece en el
    # formulario estándar de producto, se agrega en custom_product_fields.xml.
    description = fields.Html(required=True)

    # INT-002 — Productos / SKUs
    # custom_CRM_product_code NO lleva required=True: TOTVS lo devuelve
    # recién cuando Conexión 40 responde (ver _call_conn_40_product_alta más
    # abajo), y esa conexión ya no se dispara al crear/guardar el producto,
    # sino hasta que el producto se usa en una venta confirmada (ver
    # sale.order._call_conn_40_missing_products). Puede quedar vacío por
    # tiempo indefinido; readonly en vista (custom_product_fields.xml), lo
    # llena únicamente el flujo de Conexión 40.
    custom_CRM_product_code = fields.Char(string='Código producto TOTVS')
    # Se elige el proveedor (custom_vendor_id) y el código sale de su contacto.
    # Se conserva como texto editable porque es lo que viaja a TOTVS y lo que
    # TOTVS manda en INT-002; los productos que no se pudieron ligar a un
    # contacto siguen con el texto que ya tenían.
    custom_vendor_id = fields.Many2one(
        comodel_name='res.partner',
        string='Código proveedor',
        domain=[('custom_vendor_code', '!=', False)],
        ondelete='set null',
        index='btree_not_null',
    )
    custom_vendor_code = fields.Char(
        string='Código proveedor TOTVS',
        compute='_compute_custom_vendor_code',
        store=True,
        readonly=False,
        precompute=True,
        required=True,
    )
    # required solo en la vista: INT-002 (TOTVS) y los productos ya existentes
    # no traen este dato.
    custom_vendor_type = fields.Selection([
        ('final', 'FINAL'),
        ('intermediary', 'INTERMEDIARIO'),
    ], string='Tipo de proveedor')
    custom_intermediary_vendor = fields.Char(string='Proveedor intermediario')
    custom_vendor_product_code = fields.Char(string='Código producto proveedor')
    custom_brand_code = fields.Char(string='Código marca')
    custom_brand_name = fields.Char(string='Marca', required=True)
    custom_part_number = fields.Char(string='Número de parte', required=True)
    custom_vendor_cost_currency = fields.Char(
        string='Moneda costo proveedor', required=True, default='MXN')
    custom_customer_price_currency_id = fields.Many2one(
        comodel_name='res.currency',
        string='Moneda precio cliente',
        default=lambda self: self.env.ref('base.MXN'),
    )
    custom_vendor_unit_cost = fields.Float(string='Costo unitario proveedor', required=True)
    custom_vendor_lead_time_days = fields.Integer(string='Tiempo entrega proveedor (días)')
    custom_sku_status = fields.Selection([
        ('active', 'Activo'),
        ('inactive', 'Inactivo'),
        ('discontinued', 'Descontinuado'),
    ], string='Estatus SKU')
    custom_duplicate_validation_key = fields.Char(string='Clave validación duplicados')
    custom_technical_sheet_status = fields.Selection([
        ('pending', 'Pendiente'),
        ('received', 'Recibida'),
        ('uploaded', 'Cargada'),
        ('validated', 'Validada'),
        ('rejected', 'Rechazada'),
    ], string='Estatus ficha técnica')
    custom_technical_sheet_url = fields.Char(string='URL ficha técnica')
    # TES de entrada (compra) — TOTVS lo manda como B1_TE. Protheus exige un
    # TES de entrada y uno de salida por producto; pueden tener códigos
    # distintos, por eso son dos campos separados y no uno solo.
    custom_tes_group_id = fields.Many2one(
        comodel_name='custom.tes.group',
        string='TES (obsoleto)',
        ondelete='set null',
        help='OBSOLETO: reemplazado por custom_tes_group_te_id/'
             'custom_tes_group_ts_id (TOTVS exige el agrupador de entrada y '
             'el de salida por separado, no un único TES). Se conserva solo '
             'para no perder datos ya capturados; no se envía a TOTVS.',
    )
    custom_tes_group_te_id = fields.Many2one(
        comodel_name='custom.tes.group',
        string='TES entrada (TE)',
        domain=[('custom_active', '=', True), ('custom_movement_type', 'in', ['entrada', 'ambos'])],
        ondelete='restrict',
        required=True,
        help='Agrupador TES de entrada (compras). Se envía a TOTVS como B1_TE.',
    )
    custom_tes_group_ts_id = fields.Many2one(
        comodel_name='custom.tes.group',
        string='TES salida (TS)',
        domain=[('custom_active', '=', True), ('custom_movement_type', 'in', ['salida', 'ambos'])],
        ondelete='restrict',
        required=True,
        help='Agrupador TES de salida (ventas). Se envía a TOTVS como B1_TS.',
    )
    custom_warehouse_id = fields.Many2one(
            comodel_name='stock.warehouse',
            string='Almacén',
            default=lambda self: self._default_custom_warehouse(),
            ondelete='set null',
            help='Almacén',
        )
    custom_product_group = fields.Selection([
        ('ADM', 'ADM - ADMINISTRACION'),
        ('COM', 'COM - COMERCIAL'),
        ('FLE', 'FLE - FLEJADORA'),
        ('INV', 'INV - INVENTARIO FÍSICO'),
    ], string='Grupo TOTVS', default='COM', help='Se envía a TOTVS como B1_XGRP.')

    @api.depends('custom_vendor_id.custom_vendor_code')
    def _compute_custom_vendor_code(self):
        for product in self:
            product.custom_vendor_code = (
                product.custom_vendor_id.custom_vendor_code
                or product.custom_vendor_code
            )

    @api.onchange('custom_vendor_id')
    def _onchange_custom_vendor_id(self):
        """Un contacto creado desde el select puede quedar sin Código
        proveedor: sin él no hay qué enviar a TOTVS."""
        for product in self:
            vendor = product.custom_vendor_id
            if vendor and not vendor.custom_vendor_code:
                product.custom_vendor_id = False
                return {'warning': {
                    'title': _('Código proveedor'),
                    'message': _(
                        'El contacto "%(vendor)s" no tiene Código proveedor '
                        '(pestaña TOTVS). Captúralo y vuelve a seleccionarlo.'
                    ) % {'vendor': vendor.display_name},
                }}

    @api.model
    def _default_custom_warehouse(self):
        # 02 - MATERIA PRIMA: B1_LOCPAD no puede ir vacío en el alta de SKU.
        return self.env['stock.warehouse'].search([
            ('code', '=', '02'),
            ('company_id', 'in', [self.env.company.id, False]),
        ], limit=1)

    @api.constrains('default_code')
    def _check_default_code_required(self):
        # Odoo (product.template.create(), core) sincroniza el SKU tecleado
        # hacia la variante recién creada en un paso POSTERIOR al insert
        # (ver _get_related_fields_variant_template): primero inserta el
        # template, luego crea la variante, y solo entonces copia
        # default_code hacia ella. La validación de constrains de Odoo se
        # dispara en un punto intermedio de ese mismo create() donde el
        # default_code aún no quedó sincronizado — este constrain revienta
        # ahí con "SKU obligatorio" aunque el usuario sí lo haya llenado. Por
        # eso se suprime durante create() (ver skip_default_code_required_check
        # abajo) y se re-ejecuta a mano una sola vez, ya con el create()
        # completo.
        if self.env.context.get('skip_default_code_required_check'):
            return
        for product in self:
            if not product.default_code:
                raise ValidationError(_(
                    'No se puede guardar el producto "%(name)s" sin un SKU. '
                    'El SKU (Referencia interna) es obligatorio.'
                ) % {'name': product.display_name})

    @api.constrains('default_code')
    def _check_default_code_unique(self):
        # TOTVS crea el producto del otro lado usando el SKU (default_code)
        # como llave (Conexión 40); un SKU duplicado en Odoo produciría
        # colisiones o sobrescrituras silenciosas del lado de TOTVS.
        # active_test=False para no dejar pasar un duplicado contra un
        # producto archivado.
        for product in self:
            if not product.default_code:
                continue
            duplicate = self.with_context(active_test=False).search([
                ('default_code', '=', product.default_code),
                ('id', '!=', product.id),
            ], limit=1)
            if duplicate:
                raise ValidationError(_(
                    'Ya existe otro producto con el SKU "%(sku)s" '
                    '(%(name)s). El SKU debe ser único porque TOTVS crea el '
                    'producto del otro lado usando este código como llave.'
                ) % {'sku': product.default_code, 'name': duplicate.display_name})


    list_price = fields.Float(default=0.0)

    @api.constrains('list_price')
    def _check_custom_list_price_required(self):
        for product in self:
            if not product.list_price:
                raise ValidationError(_(
                    'No se puede guardar el producto "%(name)s" sin un '
                    'precio de venta mayor a 0.'
                ) % {'name': product.display_name})

    # Catálogo de CRM (03/11/2026): solo PZ, MT, SV y MTL, que es lo que se
    # imprime en la factura. Bienes van en PZ y servicios en SV por default.
    uom_id = fields.Many2one(default=lambda self: self._get_default_uom_id())

    # Cuentas contables por defecto del producto nuevo: sin cuenta de
    # ingresos el endpoint de facturas de cliente no podía crear la factura
    # (CRM, 18/11/2026). Los códigos se pueden cambiar en Parámetros del
    # sistema sin tocar código.
    _DEFAULT_ACCOUNT_PARAMS = {
        'property_account_income_id': ('custom_crm_totvs.default_income_account_code', '401.01.01'),
        'property_account_expense_id': ('custom_crm_totvs.default_expense_account_code', '601.84.01'),
    }

    @api.model
    def default_get(self, fields_list):
        defaults = super().default_get(fields_list)
        params = self.env['ir.config_parameter'].sudo()
        Account = self.env['account.account'].sudo().with_company(self.env.company)
        for field_name, (param, default_code) in self._DEFAULT_ACCOUNT_PARAMS.items():
            if field_name not in fields_list or field_name not in self._fields or defaults.get(field_name):
                continue
            code = (params.get_param(param) or default_code).strip()
            account = Account.search([
                ('code', '=', code),
                ('company_ids', 'in', self.env.company.id),
                ('active', '=', True),
            ], limit=1)
            if account:
                defaults[field_name] = account.id
        return defaults

    @api.model
    def _get_default_uom_id(self):
        return self.env['uom.uom'].search([('name', '=', 'PZ')], limit=1) or super()._get_default_uom_id()

    @api.onchange('type')
    def _onchange_type_set_uom_pc(self):
        for product in self:
            name = {'consu': 'PZ', 'service': 'SV'}.get(product.type)
            uom = name and self.env['uom.uom'].search([('name', '=', name)], limit=1)
            if not uom:
                continue
            product.uom_id = uom
            if 'uom_po_id' in product._fields:
                product.uom_po_id = uom

    @api.onchange('custom_tes_group_te_id')
    def _onchange_custom_tes_group_te_id(self):
        for product in self:
            tes = product.custom_tes_group_te_id
            if not tes:
                continue
            purchase_taxes = tes.custom_tax_line_ids.filtered(
                lambda l: l.custom_account_tax_id.type_tax_use == 'purchase'
            ).mapped('custom_account_tax_id')
            if purchase_taxes:
                product.supplier_taxes_id = purchase_taxes

    @api.onchange('custom_tes_group_ts_id')
    def _onchange_custom_tes_group_ts_id(self):
        for product in self:
            tes = product.custom_tes_group_ts_id
            if not tes:
                continue
            sale_taxes = tes.custom_tax_line_ids.filtered(
                lambda l: l.custom_account_tax_id.type_tax_use == 'sale'
            ).mapped('custom_account_tax_id')
            if sale_taxes:
                product.taxes_id = sale_taxes

    @api.model_create_multi
    def create(self, vals_list):
        # Odoo internamente hace su propio product.write() durante la
        # creación (ej. para propagar default_code/barcode/standard_price a
        # la variante recién creada, ver _get_related_fields_variant_template
        # en addons/product/models/product_template.py). Sin este contexto,
        # ese write() interno dispara conn_39 antes de que el loop de abajo
        # siquiera corra, duplicando llamadas al middleware.
        self = self.with_context(
            skip_conn_39_product_update=True,
            skip_default_code_required_check=True,
        )
        products = super().create(vals_list)

        # Re-habilitar el constrain de SKU obligatorio ahora que create() ya
        # terminó (variante creada y default_code sincronizado) y validarlo
        # a mano — ver el comentario en _check_default_code_required.
        products.with_context(
            skip_default_code_required_check=False
        )._check_default_code_required()

        # Conexión 40 (alta de SKU) ya no se dispara aquí: se dispara al
        # confirmar una venta que use el producto, vía
        # sale.order._call_conn_40_missing_products().

        return products

    def write(self, vals):
        res = super().write(vals)

        if self.env.context.get('skip_conn_39_product_update'):
            return res

        for product in self:
            # Conexión 40 (alta de SKU) ya no se dispara aquí: se dispara al
            # confirmar una venta que use el producto, vía
            # sale.order._call_conn_40_missing_products(). Conexión 39
            # (actualización) sí sigue disparándose desde write() para
            # productos que ya tienen código TOTVS.
            if product.custom_CRM_product_code:
                product._call_conn_39_product_update()
            else:
                _logger.info(
                    'conn_39_product_update: producto %s sin '
                    'custom_CRM_product_code (Conexión 40/alta aún no '
                    'corrió, ver sale.order._call_conn_40_missing_products); '
                    'no se envía la modificación a TOTVS',
                    product.id,
                )
                product.message_post(body=_(
                    "Conexión 39: OMITIDA. El producto todavía no tiene "
                    "código TOTVS (Conexión 40/alta no se ha ejecutado — "
                    "se dispara al confirmar una venta con este producto), "
                    "así que la modificación no se envía."
                ))

        return res

    def action_archive(self):
        # Para reactivar el archivado: cambiar el parámetro de sistema
        # "custom_crm_totvs.block_product_archive" a False (Ajustes >
        # Técnico > Parámetros del sistema). No se muestra esa instrucción
        # en el mensaje de error para no exponerlo
        blocked = self.env['ir.config_parameter'].sudo().get_param(
            'custom_crm_totvs.block_product_archive', 'True'
        )
        if str(blocked).lower() in ('true', '1'):
            raise UserError(_(
                "No está permitido archivar productos desde Odoo"
            ))
        return super().action_archive()
    
    def action_custom_conn_40_manual(self):
        """Engranaje > "Conexión de alta de SKU manualmente": dispara solo el
        alta del producto en TOTVS (Conexión 40), sin confirmar un pedido de
        venta, para soporte o casos especiales. Las acciones del engranaje no
        se pueden ocultar por registro en Odoo 19, por eso se valida aquí que
        el producto todavía no tenga CRMCode. Solo administradores de
        Ajustes o Admin. Comercial. No manda la notificación de alta de SKU
        (esa va ligada al pedido de venta)."""
        user = self.env.user
        if not (user.has_group('base.group_system') or user.custom_role == 'admin_comercial'):
            raise UserError(_('Solo un administrador puede dar de alta el SKU en TOTVS manualmente.'))
        with_code = self.filtered('custom_CRM_product_code')
        if with_code:
            raise UserError(_(
                'Estos productos ya tienen CRMCode, no se vuelven a dar de alta: %(products)s'
            ) % {'products': ', '.join(
                '%s (%s)' % (product.display_name, product.custom_CRM_product_code) for product in with_code
            )})

        done, failed = [], []
        for product in self:
            product._call_conn_40_product_alta()
            if product.custom_CRM_product_code:
                done.append('%s → %s' % (product.display_name, product.custom_CRM_product_code))
            else:
                failed.append(product.display_name)
        message = '\n'.join(
            ([_('Dados de alta en TOTVS: %s') % ', '.join(done)] if done else [])
            + ([_('Falló el alta (ver chatter del producto): %s') % ', '.join(failed)] if failed else [])
        )
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Conexión 40: alta de SKU'),
                'message': message,
                'type': 'danger' if failed else 'success',
                'sticky': bool(failed),
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    def action_custom_conn_39_manual(self):
        """Engranaje > "Conexión de modificación de SKU manualmente": manda
        la Conexión 39 como si se hubiera modificado el producto. Solo
        productos que ya tienen código TOTVS (CRMCode). Solo administradores
        de Ajustes o Admin. Comercial."""
        user = self.env.user
        if not (user.has_group('base.group_system') or user.custom_role == 'admin_comercial'):
            raise UserError(_('Solo un administrador puede reenviar la modificación del SKU a TOTVS.'))
        without_code = self.filtered(lambda product: not product.custom_CRM_product_code)
        if without_code:
            raise UserError(_(
                'Estos productos todavía no tienen CRMCode: usa "Conexión de alta '
                'de SKU manualmente": %(products)s'
            ) % {'products': ', '.join(without_code.mapped('display_name'))})

        results = self._call_conn_39_product_update() or {}
        done, failed = [], []
        for product in self:
            result = results.get(product.id) or {'success': False}
            if result.get('success'):
                done.append(product.display_name)
            else:
                failed.append('%s: %s' % (product.display_name, result.get('detail') or _('sin detalle')))
        message = '\n'.join(
            ([_('Modificación enviada a TOTVS: %s') % ', '.join(done)] if done else [])
            + ([_('Falló la modificación (ver chatter del producto): %s') % '; '.join(failed)] if failed else [])
        )
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Conexión 39: modificación de SKU'),
                'message': message,
                'type': 'danger' if failed else 'success',
                'sticky': bool(failed),
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    def _call_conn_40_product_alta(self):
        try:
            from odoo.addons.api.services import erp_client, outbound_sync
        except ImportError as exc:
            _logger.warning(
                'conn_40_product_alta: no se pudo importar erp_client/outbound_sync: %s',
                exc,
            )
            self.message_post(body=_(
                "Conexión 40: ERROR LOCAL. No se pudo cargar el servicio de "
                "sincronización: %(error)s"
            ) % {'error': str(exc)})
            return False

        tenant_id = erp_client.get_middleware_tenant_id(self.env)
        if not tenant_id:
            _logger.warning(
                'conn_40_product_alta: falta configurar "totvs_middleware.tenant_id" '
                '(Ajustes > Técnico > Parámetros del sistema); no se envía el producto %s',
                self.id,
            )
            self.message_post(body=_(
                "Conexión 40: OMITIDA. Falta configurar "
                "\"totvs_middleware.tenant_id\" (Ajustes > Técnico > Parámetros "
                "del sistema)."
            ))
            return False

        self.ensure_one()

        # Evita volver a dar de alta un producto que ya fue enviado.
        if self.custom_CRM_product_code:
            return True

        if not self.default_code:
            _logger.warning(
                'conn_40_product_alta: producto %s sin SKU/default_code; no se envía a TOTVS',
                self.id,
            )
            self.message_post(body=_(
                "Conexión 40: OMITIDA. El producto no tiene SKU (default_code) "
                "todavía, no se envía a TOTVS."
            ))
            return False

        tenant_id = erp_client.get_middleware_tenant_id(self.env)
        if not tenant_id:
            _logger.warning(
                'conn_40_product_alta: falta configurar "totvs_middleware.tenant_id" '
                '(Ajustes > Técnico > Parámetros del sistema); no se envía el producto %s',
                self.id,
            )
            self.message_post(body=_(
                "Conexión 40: OMITIDA. Falta configurar "
                "\"totvs_middleware.tenant_id\" (Ajustes > Técnico > Parámetros "
                "del sistema)."
            ))
            return False

        try:
            payload = outbound_sync.serialize_product(self)

            result = erp_client.call_erp(
                'conn_40_product_alta',
                payload,
                path_params={'tenant_id': tenant_id},
                record=self,
            )

            if not result.get('success') or not result.get('data'):
                _logger.warning(
                    'conn_40_product_alta: error en producto %s: %s',
                    self.id,
                    result.get('error'),
                )
                return False

            self.with_context(skip_conn_39_product_update=True).write({
                'custom_CRM_product_code': (
                    (
                        ((result.get('data') or {}).get('result') or {}).get('id_totvs')
                        if isinstance(result, dict)
                        else None
                    )
                    or False
                ),
            })

            self.message_post(body=_(
                "Conexión 40: se dio de alta el SKU (Producto) %(sku)s."
            ) % {'sku': self.default_code})

            return True
        except Exception as exc:
            _logger.exception(
                'conn_40_product_alta: error inesperado en producto %s: %s',
                self.id,
                exc,
            )
            self.message_post(body=_(
                "Conexión 40: ERROR LOCAL antes de llamar al middleware: "
                "%(error)s"
            ) % {'error': str(exc)})
            return False

    def _call_conn_39_product_update(self):
        try:
            from odoo.addons.api.services import erp_client, outbound_sync
        except ImportError as exc:
            _logger.warning(
                'conn_39_product_update: no se pudo importar erp_client/outbound_sync: %s',
                exc,
            )
            return {}

        results = {}
        for product in self:
            try:
                product_code = product.default_code

                if not product_code:
                    _logger.warning(
                        'conn_39_product_update: producto %s sin SKU/default_code; no se envía a TOTVS',
                        product.id,
                    )
                    product.message_post(body=_(
                        "Conexión 39: OMITIDA. El producto no tiene SKU "
                        "(default_code), no se envía a TOTVS."
                    ))
                    results[product.id] = {'success': False, 'detail': _('sin SKU')}
                    continue

                tenant_id = erp_client.get_middleware_tenant_id(product.env)
                if not tenant_id:
                    _logger.warning(
                        'conn_39_product_update: falta configurar "totvs_middleware.tenant_id" '
                        '(Ajustes > Técnico > Parámetros del sistema); no se envía el producto %s',
                        product.id,
                    )
                    product.message_post(body=_(
                        "Conexión 39: OMITIDA. Falta configurar "
                        "\"totvs_middleware.tenant_id\" (Ajustes > Técnico > "
                        "Parámetros del sistema)."
                    ))
                    results[product.id] = {
                        'success': False,
                        'detail': _('falta configurar "totvs_middleware.tenant_id"'),
                    }
                    continue

                payload = outbound_sync.serialize_product(product)

                result = erp_client.call_erp(
                    'conn_39_product_update',
                    payload,
                    path_params={'tenant_id': tenant_id},
                    record=product,
                )

                if result.get('success') and result.get('data'):
                    outbound_sync.apply_product_result(
                        product.with_context(skip_conn_39_product_update=True),
                        result['data'],
                    )
                results[product.id] = {
                    'success': bool(result.get('success')),
                    'detail': result.get('error') or result.get('message') or '',
                }

            except Exception as exc:
                _logger.warning(
                    'conn_39_product_update: error en producto %s: %s',
                    product.id,
                    exc,
                )
                # Sin esto, un error aquí (ej. UserError de
                # _resolve_base_url, que no pasa por _post_chatter_log)
                # queda solo en el log del servidor, invisible en Odoo.sh
                # para quien reporta "no se disparó la conexión".
                product.message_post(body=_(
                    "Conexión 39: ERROR LOCAL antes de/al llamar al "
                    "middleware: %(error)s"
                ) % {'error': str(exc)})
                results[product.id] = {'success': False, 'detail': str(exc)}
        return results


class ProductProductSkuLength(models.Model):
    _inherit = 'product.product'

    # La constraint va en product.product (donde default_code se guarda):
    # en product.template el SKU es un campo calculado.
    @api.constrains('default_code')
    def _check_default_code_length(self):
        for product in self:
            if product.default_code and len(product.default_code) > 60:
                raise ValidationError(_(
                    'El SKU "%(sku)s" tiene %(length)s caracteres; el máximo '
                    'permitido es 60.'
                ) % {'sku': product.default_code, 'length': len(product.default_code)})
