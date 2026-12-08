import re
import logging
from odoo.tools import html2plaintext

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError
from odoo.exceptions import UserError

from .approval_notification import notify_seller_of_approval

_logger = logging.getLogger(__name__)

# Solo dígitos, máximo 5 caracteres (código postal MX)
_ZIP_RE = re.compile(r'^\d{1,5}$')

# Números, espacios, + y paréntesis, máximo 16 caracteres (teléfono)
_PHONE_RE = re.compile(r'^[\d\s+()]{1,16}$')

# Estructura básica: alfanumérico@dominio.tld
_EMAIL_RE = re.compile(r'^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$')


class CrmLeadCustom(models.Model):
    _inherit = 'crm.lead'

    # El proyecto lo da de alta Admin. Comercial/Dirección (Conexión 42) y
    # el vendedor solo lo elige; el código se toma del proyecto (CRM,
    # 25/11/2026). Solo proyectos que ya tienen código TOTVS.
    custom_project_id = fields.Many2one(
        comodel_name='project.project',
        string='Nombre del Proyecto',
        domain="[('custom_project_code', '!=', False)]",
        ondelete='restrict',
        tracking=True,
    )
    custom_project_code = fields.Char(string='Código proyecto TOTVS', readonly=True)

    # Columna "Cotizaciones/Pedidos de venta" de la lista de CRM: solo las
    # ventas que el usuario puede abrir (un vendedor no ve las de otros).
    custom_sale_order_ids = fields.Many2many(
        comodel_name='sale.order',
        string='Cotizaciones/Pedidos de venta',
        compute='_compute_custom_sale_order_ids',
    )

    @api.depends_context('uid')
    @api.depends('order_ids')
    def _compute_custom_sale_order_ids(self):
        for lead in self:
            lead.custom_sale_order_ids = lead.order_ids._filtered_access('read').sorted('name')

    @api.onchange('custom_project_id')
    def _onchange_custom_project_id(self):
        for lead in self:
            lead.custom_project_code = lead.custom_project_id.custom_project_code or False

    @api.model
    def _custom_project_code_vals(self, vals):
        """Código proyecto TOTVS = el del proyecto elegido (el campo es de solo
        lectura en pantalla, así que no llega en vals)."""
        if 'custom_project_id' in vals:
            project = self.env['project.project'].sudo().browse(vals['custom_project_id'])
            vals = dict(vals, custom_project_code=project.custom_project_code or False)
        return vals
    # "Contacto" ofrece empresas y personas físicas sin empresa (clientes
    # directos), pero no contactos hijos de una empresa, en todos los
    # formularios de CRM, incluida la creación rápida del kanban de "Mi flujo".
    partner_id = fields.Many2one(domain="['|', ('is_company', '=', True), ('parent_id', '=', False)]")

    # Odoo trae nativo el modelo res.partner.industry (Contactos ya lo usa
    # para clasificación); no hace falta crear catálogo nuevo, solo el
    # campo en el Lead.
    custom_industry_id = fields.Many2one(
        comodel_name='res.partner.industry',
        string='Industria',
    )
    custom_subindustry_id = fields.Many2one(
        comodel_name='custom.subindustry',
        string='Subgiro',
    )
    custom_lost_reason_for_lost_opportunity = fields.Text(
        string='Motivo de perdida de oportunidad',
    )

    custom_lead_approval_status = fields.Selection([
        ('not_requested', 'Sin solicitar'),
        ('pending', 'Pendiente'),
        ('approved', 'Aprobado'),
        ('rejected', 'Rechazado'),
    ], string='Estatus aprobación (Dirección)', default='not_requested', copy=False, tracking=True)

    is_lead_approver = fields.Boolean(
        string='Es aprobador de prospectos',
        compute='_compute_is_lead_approver',
    )

    custom_partner_blacklist_status = fields.Selection(
        related='partner_id.custom_blacklist_status',
        string='Estatus lista negra (contacto)',
    )

    custom_related_company_id = fields.Many2one(
        comodel_name='res.partner',
        string='Empresa',
        compute='_compute_custom_related_company_id',
        readonly=True,
        help='Si el contacto es un colaborador, la empresa a la que '
             'pertenece (Contacto > Empresa). Si el contacto ya es la '
             'empresa en sí, se muestra a sí mismo.',
    )

    custom_product_interest_id = fields.Many2one(
        comodel_name='product.template',
        string='Producto de Interés',
    )

    custom_ranking = fields.Selection([
        ('a', 'A'),
        ('b', 'B'),
        ('c', 'C'),
    ], string='Ranking')

    custom_service_description = fields.Text(
        string='Descripción particular del servicio',
        help='Texto capturado por el usuario. Cuando se agregue a la '
             'cotización el producto seleccionado en "Producto de Interés" '
             'y ese producto sea de Tipo Servicio, este texto se usará '
             'como descripción de la línea.',
    )

    # Copia propia de "Tipo de cliente" (mismas opciones que
    # res.partner.custom_customer_type). Se inicializa con el valor del
    # contacto al crear la oportunidad (ver create()), pero después es
    # editable de forma independiente: cambiarlo aquí NO debe pisar el
    # valor original a nivel contacto.
    custom_customer_type = fields.Selection([
        ('comercial', 'COMERCIAL'),
        ('proyectos_comercial', 'PROYECTO DE INSTALACIÓN COMERCIAL'),
        ('proyectos_gobierno', 'PROYECTO DE INSTALACIÓN GOBIERNO CON LICITACIÓN'),
        ('proyectos_gobierno_sin_licitacion', 'PROYECTO DE INSTALACIÓN GOBIERNO SIN LICITACIÓN'),
        ('non-commercial', 'NO COMERCIAL'),
        ('intercompany', 'INTERCOMPAÑÍA'),
    ], string='Tipo de cliente')

    # Obsoleto desde el 25/11/2026: licitación / NO licitación ahora es el
    # Tipo de cliente (Gobierno CON / SIN licitación). Se conserva el campo
    # para no perder el histórico; ya no se muestra ni se usa.
    custom_government_project_type = fields.Selection([
        ('bidding', 'Proyecto de licitación'),
        ('direct', 'NO licitación'),
    ], string='Tipo de proyecto de Gobierno')


    @api.onchange('partner_id')
    def _onchange_partner_id_customer_type(self):
        if self.partner_id.custom_customer_type:
            self.custom_customer_type = self.partner_id.custom_customer_type

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('custom_customer_type') and vals.get('partner_id'):
                partner = self.env['res.partner'].browse(vals['partner_id'])
                if partner.custom_customer_type:
                    vals['custom_customer_type'] = partner.custom_customer_type
        vals_list = [self._custom_project_code_vals(vals) for vals in vals_list]
        leads = super().create(vals_list)
        leads.filtered(lambda lead: lead.type == 'opportunity')._copy_name_to_project_fields()
        leads.filtered('custom_industry_id')._sync_industry_to_partner()
        leads.filtered('custom_subindustry_id')._sync_subindustry_to_partner()
        leads.filtered('custom_customer_type')._sync_customer_type_to_partner()
        return leads

    def write(self, vals):
        previous_status = {
            lead.id: lead.won_status
            for lead in self
        }

        vals = self._custom_project_code_vals(vals)
        result = super().write(vals)

        if vals.get('custom_industry_id'):
            self._sync_industry_to_partner()

        if vals.get('custom_subindustry_id'):
            self._sync_subindustry_to_partner()

        if vals.get('custom_customer_type') or vals.get('partner_id'):
            self._sync_customer_type_to_partner()

        newly_lost = self.filtered(
            lambda lead: (
                previous_status[lead.id] != "lost"
                and lead.won_status == "lost"
            )
        )

        for lead in newly_lost:
            lost_wizard = self.env["crm.lead.lost"].search([
                ("lead_ids", "in", lead.id),
            ], order="id desc", limit=1)

            reason_clean = html2plaintext(
                lost_wizard.lost_feedback or ""
            ).strip()
            if (
                not reason_clean
                and lost_wizard
                and 'lost_reason_id' in lost_wizard._fields
            ):
                reason_clean = (
                    lost_wizard.lost_reason_id.name or ""
                ).strip()
            if not reason_clean:
                reason_clean = _("Oportunidad marcada como perdida")

            # Guardar también el motivo limpio en la oportunidad sin volver
            # a ejecutar este mismo override de write().
            super(CrmLeadCustom, lead).write({
                "custom_lost_reason_for_lost_opportunity": reason_clean,
            })

            # Procesar solamente las cotizaciones de esta oportunidad. Los
            # pedidos ya confirmados no deben cancelarse al marcarla perdida.
            orders = lead.order_ids.filtered(
                lambda order: order.state in ('draft', 'sent')
            )

            if orders:
                orders.set_lost_reason(reason_clean)

        return result

            
          
    @api.depends_context('uid')
    def _compute_is_lead_approver(self):
        is_approver = bool(self.env['custom.lead.approver'].sudo().search_count([
            ('user_id', '=', self.env.user.id),
        ]))
        for lead in self:
            lead.is_lead_approver = is_approver

    def action_approve_lead(self):
        for lead in self:
            if not lead.is_lead_approver:
                raise UserError(_(
                    'Solo un aprobador puede aprobar este prospecto. '
                    'Agrega aprobadores desde Configuración > Aprobadores.'
                ))
            lead.custom_lead_approval_status = 'approved'
            # Único campo que decide si se puede convertir a oportunidad:
            # aprobar levanta el bloqueo cambiando el estatus del Contacto
            # de 'Bloqueado' a 'Condicionado' (aprobado por dirección pese
            # a la lista negra). Si un sync posterior de TOTVS (conn_24)
            # vuelve a marcarlo 'Bloqueado', hay que aprobar de nuevo.
            if lead.partner_id and lead.partner_id.custom_blacklist_status == 'blocked':
                lead.partner_id.custom_blacklist_status = 'conditional'
            lead._notify_seller_lead_approval(approved=True)

    def action_reject_lead(self):
        for lead in self:
            if not lead.is_lead_approver:
                raise UserError(_(
                    'Solo un aprobador puede rechazar este prospecto. '
                    'Agrega aprobadores desde Configuración > Aprobadores.'
                ))
            lead.custom_lead_approval_status = 'rejected'
            lead._notify_seller_lead_approval(approved=False)

    def _notify_seller_lead_approval(self, approved):
        """Avisa al Vendedor del prospecto si Aprobadores de Prospectos lo
        aprobó o rechazó; queda en el chatter como registro."""
        for lead in self:
            notify_seller_of_approval(
                lead, lead.user_id.partner_id or lead.custom_seller, approved,
                record_label=_('el prospecto "%s"') % lead.name,
                reasons=_('Aprobadores de Prospectos (cliente en lista negra)'),
            )

    def action_request_lead_approval(self):
        for lead in self:
            lead._trigger_lead_approval_request()
            lead.custom_lead_approval_status = 'pending'

    def _trigger_lead_approval_request(self):
        self.ensure_one()

        approver_emails = self.env['custom.lead.approver'].search([]).mapped('user_id.email')
        approver_emails = [email for email in approver_emails if email]

        template = self.env.ref('custom_crm_totvs.mail_template_lead_approval_request')

        if approver_emails:
            template.send_mail(
                self.id,
                force_send=True,
                email_values={'email_to': ','.join(approver_emails)},
            )

            from odoo.addons.api.services import erp_client
            erp_client.post_email_chatter_log(
                self, template, self.id, ', '.join(approver_emails),
                extra_note=_('🟢 Se solicitó la aprobación del prospecto.'),
            )

    def _sync_industry_to_partner(self):
        """Homologa "Industria" hacia el contacto vinculado, solo si el
        contacto todavía no tiene una capturada — nunca pisa un valor ya
        existente en el contacto. Dirección inversa (contacto -> lead) en
        ResPartnerCustom._sync_industry_to_leads."""
        for lead in self:
            if lead.custom_industry_id and lead.partner_id and not lead.partner_id.industry_id:
                lead.partner_id.industry_id = lead.custom_industry_id

    def _sync_subindustry_to_partner(self):
        """Homologa "Subgiro" igual que _sync_industry_to_partner. Dirección
        inversa en ResPartnerCustom._sync_subindustry_to_leads."""
        for lead in self:
            if lead.custom_subindustry_id and lead.partner_id and not lead.partner_id.custom_subindustry_id:
                lead.partner_id.custom_subindustry_id = lead.custom_subindustry_id

    def _copy_name_to_project_fields(self):
        """Al crear una oportunidad, copia su nombre a "Descripción particular
        del servicio" si viene vacía: los vendedores casi siempre le ponen el
        mismo texto. El código de proyecto ya no: sale del proyecto elegido."""
        for lead in self:
            vals = {
                field_name: lead.name
                for field_name in ('custom_service_description',)
                if not (lead[field_name] or '').strip()
            }
            if vals and lead.name:
                lead.write(vals)

    def _sync_customer_type_to_partner(self):
        """Homologa "Tipo de cliente" hacia el contacto vinculado, solo si el
        contacto todavía no tiene uno — nunca pisa un valor ya existente en
        el contacto. Dirección inversa (contacto -> oportunidad) en
        ResPartnerCustom._sync_customer_type_to_leads."""
        for lead in self:
            if lead.custom_customer_type and lead.partner_id and not lead.partner_id.custom_customer_type:
                lead.partner_id.custom_customer_type = lead.custom_customer_type

    @api.depends('partner_id', 'partner_id.is_company', 'partner_id.parent_id')
    def _compute_custom_related_company_id(self):
        for lead in self:
            partner = lead.partner_id
            if not partner:
                lead.custom_related_company_id = False
            elif partner.is_company:
                lead.custom_related_company_id = partner
            else:
                lead.custom_related_company_id = partner.parent_id or partner


    @api.constrains('zip')
    def _check_custom_zip_format(self):
        for lead in self:
            if lead.zip and not _ZIP_RE.match(lead.zip):
                raise ValidationError(_(
                    'El código postal solo puede contener números, máximo 5 dígitos.'
                ))

    @api.constrains('phone', 'mobile')
    def _check_custom_phone_format(self):
        for lead in self:
            for field_name in ('phone', 'mobile'):
                if field_name not in lead._fields:
                    continue
                value = lead[field_name]
                if value and not _PHONE_RE.match(value):
                    raise ValidationError(_(
                        'El teléfono solo puede contener números, espacios, "+" '
                        'y paréntesis, máximo 16 caracteres.'
                    ))

    @api.constrains('email_from')
    def _check_custom_email_format(self):
        for lead in self:
            if lead.email_from and not _EMAIL_RE.match(lead.email_from):
                raise ValidationError(_(
                    'El correo electrónico no tiene un formato válido.'
                ))

    @api.constrains('expected_revenue', 'type')
    def _check_custom_expected_revenue_positive(self):
        for lead in self:
            if lead.type == 'opportunity' and (not lead.expected_revenue or lead.expected_revenue <= 0):
                raise ValidationError(_(
                    'El campo "Venta esperada" debe ser mayor a 0.'
                ))

    @api.constrains('probability')
    def _check_custom_probability_range(self):
        for lead in self:
            if lead.probability is not None and not (0 <= lead.probability <= 100):
                raise ValidationError(_(
                    'La probabilidad debe tener algún valor entre 0 y 100.'
                ))
            
    def action_sale_quotations_new(self):
        """Exige el código TOTVS y los datos comerciales del prospecto antes
        de abrir una nueva cotización."""
        self.ensure_one()

        missing = []
        if not self.custom_industry_id:
            missing.append(_('Industria'))
        if not self.source_id:
            missing.append(_('Origen'))
        if not self.custom_product_interest_id:
            missing.append(_('Producto de Interés'))
        if not self.custom_ranking:
            missing.append(_('Ranking'))
        if not self.custom_customer_type:
            missing.append(_('Tipo de cliente (pestaña TOTVS)'))

        if missing:
            raise ValidationError(_(
                'Para crear una cotización se requiere llenar antes: '
                '%(fields)s.'
            ) % {'fields': ', '.join(missing)})

        return super().action_sale_quotations_new()


    def _prepare_opportunity_quotation_context(self):
        """Pasa el código de la oportunidad a la nueva cotización."""
        self.ensure_one()

        quotation_context = (
            super()._prepare_opportunity_quotation_context()
        )

        quotation_context['default_custom_project_id'] = self.custom_project_id.id
        quotation_context['default_custom_project_code'] = self.custom_project_code
        quotation_context['default_custom_project_name'] = self.custom_project_id.name

        return quotation_context
