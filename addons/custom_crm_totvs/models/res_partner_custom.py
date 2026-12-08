import re
import logging

from odoo import models, fields, api, _
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Domain
from odoo.tools.sql import column_exists

_logger = logging.getLogger(__name__)

# Dígitos, espacios, "+" y paréntesis, máximo 16 caracteres.
_PHONE_RE = re.compile(r'^[\d\s+()]{1,16}$')

# RFC SAT: persona moral 12 caracteres (3 letras + 6 dígitos + 3 alfanum),
# persona física 13 caracteres (4 letras + 6 dígitos + 3 alfanum).
_RFC_RE = re.compile(
    r'^([A-ZÑ&]{3}[0-9]{6}[A-Z0-9]{3}|[A-ZÑ&]{4}[0-9]{6}[A-Z0-9]{3})$'
)

# Mismo patrón que crm_lead_custom._EMAIL_RE (email_from de crm.lead).
_EMAIL_RE = re.compile(r'^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$')


class ResPartnerCustom(models.Model):
    _inherit = 'res.partner'
    vat = fields.Char(string='RFC de la empresa')

    # Select de "Código proveedor" del producto (contexto show_vendor_code)
    # y de "Cliente" del proyecto (contexto show_customer_code): muestra el
    # código y permite buscar por él.
    @api.depends_context('show_vendor_code', 'show_customer_code')
    def _compute_display_name(self):
        super()._compute_display_name()
        if self.env.context.get('show_vendor_code'):
            for partner in self.filtered('custom_vendor_code'):
                partner.display_name = f'[{partner.custom_vendor_code}] {partner.display_name}'
        elif self.env.context.get('show_customer_code'):
            for partner in self.filtered('custom_customer_code'):
                partner.display_name = f'[{partner.custom_customer_code}] {partner.display_name}'

    @api.model
    def _search_display_name(self, operator, value):
        domain = super()._search_display_name(operator, value)
        if self.env.context.get('show_vendor_code') and value:
            domain = Domain.OR([domain, [('custom_vendor_code', operator, value)]])
        elif self.env.context.get('show_customer_code') and value:
            domain = Domain.OR([domain, [('custom_customer_code', operator, value)]])
        return domain

    # INT-001 — Clientes
    custom_customer_code = fields.Char(string='Código cliente TOTVS')
    # Sucursal de CRM a la que pertenece el cliente (TOTVS: A1_LOJA). El
    # mismo cliente/RFC puede existir una vez por sucursal.
    custom_branch_id = fields.Many2one(
        'res.company',
        string='Sucursal',
        domain=[('custom_branch_code', '!=', False)],
        default=lambda self: self._default_custom_branch(),
        ondelete='restrict',
    )
    custom_purchase_tax_id = fields.Char(
        string='Impuesto(s) para compras',
        help='Uno o varios nombres/códigos de impuestos separados por coma.',
    )
    custom_sale_tax_id = fields.Char(
        string='Impuesto(s) para ventas',
        help='Uno o varios nombres/códigos de impuestos separados por coma.',
    )
    custom_customer_account_status = fields.Selection([
        ('active', 'Cliente Activo'),
        ('inactive', 'Cliente Inactivo'),
        ('new', 'Cliente Nuevo'),
        ('prospect', 'Prospecto'),
    ], string='Estatus cuenta cliente')
    custom_customer_type = fields.Selection([
        ('comercial', 'COMERCIAL'),
        ('proyectos_comercial', 'PROYECTO DE INSTALACIÓN COMERCIAL'),
        ('proyectos_gobierno', 'PROYECTO DE INSTALACIÓN GOBIERNO CON LICITACIÓN'),
        ('proyectos_gobierno_sin_licitacion', 'PROYECTO DE INSTALACIÓN GOBIERNO SIN LICITACIÓN'),
        ('non-commercial', 'NO COMERCIAL'),
        ('intercompany', 'INTERCOMPAÑÍA'),
    ], string='Tipo de cliente')
   
    custom_customer_ranking = fields.Selection([
        ('1', '1'),
        ('2', '2'),
        ('3', '3'),
    ], string='Clasificación cliente')
    custom_company_size = fields.Selection([
        ('micro', 'MICRO'),
        ('pequena', 'PEQUEÑA'),
        ('mediana', 'MEDIANA'),
        ('grande', 'GRANDE'),
    ], string='Tamaño de la empresa')
    custom_market = fields.Char(string='Mercado')
    custom_business_group_id = fields.Many2one(
        comodel_name='custom.business.group',
        string='Grupo Empresarial',
        help='Agrupa distintas razones sociales de un mismo grupo '
             'empresarial (ej. Lala, ICA). Puede quedar vacío: no todos '
             'los clientes pertenecen a un grupo empresarial.',
    )
    custom_blacklist_status = fields.Selection([
        ('clear', 'Sin bloqueo'),
        ('conditional', 'Condicionado'),
        ('blocked', 'Bloqueado'),
        ('active', 'Activo'),
    ], string='Estatus lista negra')
    custom_blacklist_reason = fields.Text(string='Motivo lista negra')
    custom_credit_line_amount = fields.Float(string='Monto línea de crédito')
    custom_credit_status = fields.Selection([
        ('approved', 'Aprobado'),
        ('suspended', 'Suspendido'),
        ('blocked', 'Bloqueado'),
        ('rejected', 'Rechazado'),
    ], string='Estatus crédito')
    custom_corporate_group_code = fields.Char(string='Código grupo corporativo')
    custom_customer_relation_type = fields.Selection([
        ('intermediary', 'INTERMEDIARIO'),
        ('no_comercial', 'NO COMERCIAL'),
        ('final', 'USUARIO FINAL'),
        ('constructor', 'CONSTRUCTORA'),
        ('electrical_contractor', 'CONTRATISTA ELECTRICO'),
        ('government', 'GOBIERNO'),
        ('intercompany', 'INTERCOMPAÑIA'),
        ('industrial_park', 'PARQUES INDUSTRIALES'),
        ('vendor_competitor', 'PROVEEDOR / COMPETIDOR'),
    ], string='Tipo de relación')
    custom_subindustry_id = fields.Many2one(
        comodel_name='custom.subindustry',
        string='Subgiro',
    )
    custom_final_customer_code = fields.Char(string='Código cliente final')
    custom_sales_history_summary = fields.Text(string='Resumen historial de ventas')
    custom_requires_salesperson_reassignment = fields.Boolean(string='Requiere reasignación de vendedor')
    custom_last_quote_date = fields.Date(string='Fecha última cotización')

    # INT-00X — Proveedores
    custom_vendor_code = fields.Char(string='Código proveedor TOTVS')
    custom_vendor_classification = fields.Selection([
        ('strategic', 'Estratégico'),
        ('preferred', 'Preferido'),
        ('standard', 'Estándar'),
    ], string='Clasificación proveedor')
    custom_vendor_status = fields.Selection([
        ('active', 'Activo'),
        ('inactive', 'Inactivo'),
        ('suspended', 'Suspendido'),
    ], string='Estatus proveedor')
    custom_terms_accepted = fields.Boolean(string='Términos aceptados')
    custom_terms_accepted_at = fields.Datetime(string='Fecha aceptación términos')
    custom_csf_document_status = fields.Selection([
        ('pending', 'Pendiente'),
        ('received', 'Recibido'),
        ('validated', 'Validado'),
    ], string='Estatus CSF')
    custom_bank_letter_status = fields.Selection([
        ('pending', 'Pendiente'),
        ('received', 'Recibido'),
        ('validated', 'Validado'),
    ], string='Estatus carta bancaria')
    custom_compliance_status = fields.Selection([
        ('compliant', 'Cumple'),
        ('non_compliant', 'No cumple'),
        ('under_review', 'En revisión'),
    ], string='Estatus compliance')
    custom_tax_compliance_status = fields.Selection([
        ('compliant', 'Cumple'),
        ('non_compliant', 'No cumple'),
        ('under_review', 'En revisión'),
    ], string='Estatus compliance fiscal')
    custom_bank_account_validation_status = fields.Selection([
        ('pending', 'Pendiente'),
        ('validated', 'Validada'),
        ('rejected', 'Rechazada'),
    ], string='Estatus validación cuenta bancaria')
    custom_enabled_for_quoting = fields.Boolean(string='Habilitado para cotizar')
    custom_enabled_for_purchase_orders = fields.Boolean(string='Habilitado para órdenes de compra')
    custom_vendor_blacklist_status = fields.Selection([
        ('clean', 'Sin restricciones'),
        ('blacklisted', 'Lista negra'),
        ('under_review', 'En revisión'),
    ], string='Estatus lista negra proveedor')
    custom_vendor_blacklist_reason = fields.Text(string='Motivo lista negra proveedor')

    # INT-006 — Lista negra (campos adicionales en res.partner)
    custom_blacklist_reference = fields.Char(string='Referencia lista negra')
    custom_blacklist_last_update = fields.Datetime(string='Última actualización lista negra')

    # INT-021 — Contactos por cuenta
    custom_contact_code = fields.Char(string='Código contacto TOTVS')
    custom_contact_role = fields.Selection([
        ('commercial', 'Comercial'),
        ('technical', 'Técnico'),
        ('billing', 'Facturación'),
        ('administrative', 'Administrativo'),
    ], string='Rol contacto')
    custom_contact_area = fields.Char(string='Área contacto')
    custom_is_primary_contact = fields.Boolean(string='Es contacto principal')
    custom_is_billing_contact = fields.Boolean(string='Es contacto de facturación')
    custom_is_shipping_contact = fields.Boolean(string='Es contacto de envío')
    custom_is_technical_contact = fields.Boolean(string='Es contacto técnico')
    custom_contact_status = fields.Selection([
        ('active', 'Activo'),
        ('inactive', 'Inactivo'),
    ], string='Estatus contacto')
    custom_preferred_contact_method = fields.Selection([
        ('email', 'Correo electrónico'),
        ('phone', 'Teléfono'),
        ('whatsapp', 'WhatsApp'),
    ], string='Medio de contacto preferido')
    custom_contact_source_system = fields.Char(string='Sistema origen contacto')
    custom_last_sync_datetime = fields.Datetime(string='Última sincronización')
    
    custom_request_executive_change = fields.Boolean(
        string='Solicitar cambio de ejecutivo',
    )

    custom_executive_change_status = fields.Selection(
        selection=[
            ('pending', 'Pendiente'),
            ('approved', 'Aprobado'),
            ('rejected', 'Rechazado'),
        ],
        string='Estatus cambio de ejecutivo',
        copy=False,
        tracking=True,
    )

    custom_proposed_executive_id = fields.Many2one(
        'res.users',
        string='Nuevo ejecutivo propuesto',
        copy=False,
        tracking=True,
        help='Ejecutivo (campo estándar "Vendedor", user_id) que se asignará '
             'a este contacto si el aprobador aprueba la solicitud de cambio.',
    )

    is_executive_change_approver = fields.Boolean(
        string='Es aprobador de cambio de ejecutivo',
        compute='_compute_is_executive_change_approver',
    )
    custom_seller_code = fields.Char(
        string='Código de vendedor',
        size=6,
        help='Código de vendedor TOTVS. Debe tener exactamente 6 dígitos numéricos.',
    )

    # Máximo 5 caracteres a nivel de campo 
    zip = fields.Char(size=5)

    @api.constrains('zip')
    def _check_custom_zip_format(self):
        for partner in self:
            if not partner.zip:
                continue
            if not partner.zip.isdigit() or len(partner.zip) > 5:
                raise ValidationError(_(
                    'El código postal solo puede contener números, '
                    'máximo 5 dígitos.'
                ))

    # Odoo 19 eliminó res.partner.mobile; el loop de abajo ya lo omite si no existe.
    @api.constrains('phone')
    def _check_custom_phone_format(self):
        for partner in self:
            for field_name in ('phone', 'mobile'):
                if field_name not in partner._fields:
                    continue
                value = partner[field_name]
                if value and not _PHONE_RE.match(value):
                    raise ValidationError(_(
                        'El teléfono solo puede contener números, espacios, '
                        '"+" y paréntesis, con un máximo de 16 caracteres.'
                    ))

    @api.constrains('custom_credit_line_amount')
    def _check_custom_credit_line_amount_non_negative(self):
        for partner in self:
            if partner.custom_credit_line_amount < 0:
                raise ValidationError(_(
                    'El campo "Línea de crédito" no puede ser negativo.'
                ))

    @api.constrains('custom_seller_code')
    def _check_custom_seller_code(self):
        for partner in self:
            code = partner.custom_seller_code
            if not code:
                continue
            if not (code.isdigit() and len(code) == 6):
                raise ValidationError(
                    "El campo 'Código de vendedor' debe contener exactamente "
                    "6 dígitos numéricos (ej. '000123')."
                )

    @api.constrains('vat')
    def _check_custom_vat_format(self):
        for partner in self:
            if not partner.vat:
                continue
            rfc = partner.vat.strip().upper()
            if not _RFC_RE.match(rfc):
                raise ValidationError(_(
                    'El RFC "%(vat)s" no tiene un formato válido según el SAT. '
                    'Debe tener 12 caracteres (persona moral) o 13 caracteres '
                    '(persona física): letras seguidas de fecha (AAMMDD) y '
                    'homoclave.'
                ) % {'vat': partner.vat})

    @api.model
    def _commercial_fields(self):
        # El RFC no se hereda de la empresa a sus contactos (ni se propaga al
        # cambiarlo en la empresa): el contacto queda sin RFC salvo que se le
        # capture uno propio. Donde se necesite el RFC de la empresa de un
        # contacto, leer commercial_partner_id.vat.
        return [name for name in super()._commercial_fields() if name != 'vat']

    def _synced_commercial_fields(self):
        return [name for name in super()._synced_commercial_fields() if name != 'vat']

    @api.model
    def _default_custom_branch(self):
        # Al actualizar el módulo, Odoo llena este campo en los contactos
        # existentes ANTES de crear la columna res_company.custom_branch_code;
        # consultarla ahí rompe la carga ("column ... does not exist").
        if not column_exists(self.env.cr, 'res_company', 'custom_branch_code'):
            return False
        return self.env['res.company']._custom_get_branch('01')

    @api.constrains('vat', 'custom_branch_id')
    def _check_custom_vat_no_duplicates(self):
        # La combinación RFC + Sucursal es única entre todos los contactos
        # (empresas, personas y archivados, sin distinguir mayúsculas): el
        # mismo cliente puede existir una vez por sucursal. El RFC no es
        # obligatorio (prospección en frío), así que solo se valida si viene.
        # Se omiten los contactos de las compañías/sucursales propias (Odoo
        # le crea uno a cada una y las sucursales comparten el RFC de CRM).
        company_partner_ids = self.env['res.company'].sudo().with_context(
            active_test=False,
        ).search([]).partner_id.ids
        for partner in self:
            if not partner.vat or partner.id in company_partner_ids:
                continue
            duplicate = self.sudo().with_context(active_test=False).search([
                ('id', 'not in', [partner.id] + company_partner_ids),
                ('vat', '=ilike', partner.vat),
                ('custom_branch_id', '=', partner.custom_branch_id.id),
            ], limit=1)
            if duplicate:
                raise ValidationError(_(
                    'Ya existe un contacto con el RFC "%(vat)s" en la sucursal '
                    '"%(branch)s": "%(name)s". No se permite repetir RFC + Sucursal.'
                ) % {
                    'vat': partner.vat,
                    'branch': partner.custom_branch_id.custom_branch_code or _('sin sucursal'),
                    'name': duplicate.name,
                })

    @api.constrains('email')
    def _check_custom_email_format(self):
        for partner in self:
            if partner.email and not _EMAIL_RE.match(partner.email):
                raise ValidationError(_(
                    'El correo electrónico "%(email)s" no tiene un formato '
                    'válido.'
                ) % {'email': partner.email})

    @api.constrains('email')
    def _check_custom_email_no_duplicates(self):
        for partner in self:
            if not partner.email:
                continue
            duplicate = self.search([
                ('id', '!=', partner.id),
                ('email', '=', partner.email),
            ], limit=1)
            if duplicate:
                raise ValidationError(_(
                    'Ya existe un contacto con el correo "%(email)s": '
                    '"%(name)s". No se permiten correos duplicados.'
                ) % {'email': partner.email, 'name': duplicate.name})

    @api.depends_context('uid')
    def _compute_is_executive_change_approver(self):
        Approver = self.env['custom.approver'].sudo()

        is_approver = bool(Approver.search_count([
            ('user_id', '=', self.env.user.id),
        ]))

     


        for partner in self:
            partner.is_executive_change_approver = is_approver
    def _is_conn_47_seller_candidate_(self):
            """
            Conexión 47 (Catálogo de vendedores) solo debe dispararse para
            contactos que son vendedores. Un res.partner puede ser cliente,
            proveedor, usuario, empleado o vendedor a la vez; sin este filtro
            se mandaba TODO contacto creado/editado en Odoo al catálogo de
            vendedores de TOTVS.
            """
            self.ensure_one()
            try:
                from odoo.addons.api.services import outbound_sync
            except ImportError:
                return False
            return outbound_sync.is_seller_partner(self)
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('vat'):
                vals['vat'] = vals['vat'].strip().upper()
        partners = super().create(vals_list)
        for partner, vals in zip(partners, vals_list):
            if vals.get('custom_request_executive_change'):
                partner._trigger_executive_change_request()
            if vals.get('vat') and not self.env.context.get('conn_24_applying') and not partner._is_conn_47_seller_candidate_():
                partner._call_conn_24_blacklist_check()
        partners.filtered('industry_id')._sync_industry_to_leads()
        partners.filtered('custom_subindustry_id')._sync_subindustry_to_leads()
        return partners

    def write(self, vals):
        if vals.get('vat'):
            vals = dict(vals, vat=vals['vat'].strip().upper())
        res = super().write(vals)
        if vals.get('custom_request_executive_change') and not self.env.context.get('skip_executive_change_trigger'):
            for partner in self:
                partner._trigger_executive_change_request()
        if 'vat' in vals and vals.get('vat') and not self.env.context.get('conn_24_applying'):
            partners = self.filtered(lambda p: not p._is_conn_47_seller_candidate_())
            if partners:
                partners._call_conn_24_blacklist_check()
        if vals.get('industry_id'):
            self._sync_industry_to_leads()
        if vals.get('custom_subindustry_id'):
            self._sync_subindustry_to_leads()
        if vals.get('custom_customer_type'):
            self._sync_customer_type_to_leads()
        return res

    def _sync_industry_to_leads(self):
        """Homologa "Industria" hacia los Leads/Oportunidades vinculados a
        este contacto, solo en los que todavía no tienen una capturada —
        nunca pisa un valor ya existente en el Lead. Dirección inversa
        (lead -> contacto) en CrmLeadCustom._sync_industry_to_partner.

        sudo(): a diferencia de la dirección lead->contacto (que opera
        directo sobre lead.partner_id, ya en memoria), aquí se necesita un
        search() sobre crm.lead. Sin sudo, ese search queda sujeto a las
        reglas de registro estándar de CRM ("un vendedor solo ve sus
        propios leads") según el usuario que edita el contacto — quien
        puede no tener el nivel "Administrador" específico de Ventas/CRM
        aunque sea Administrador de Configuración. Sin sudo, el contacto se
        guarda bien pero el Lead relacionado queda fuera del resultado del
        search sin ningún error visible."""
        for partner in self:
            leads = self.env['crm.lead'].sudo().search([
                ('partner_id', '=', partner.id),
                ('custom_industry_id', '=', False),
            ])
            if leads:
                leads.write({'custom_industry_id': partner.industry_id.id})

    def _sync_subindustry_to_leads(self):
        """Homologa "Subgiro" igual que _sync_industry_to_leads. Dirección
        inversa en CrmLeadCustom._sync_subindustry_to_partner."""
        for partner in self:
            leads = self.env['crm.lead'].sudo().search([
                ('partner_id', '=', partner.id),
                ('custom_subindustry_id', '=', False),
            ])
            if leads:
                leads.write({'custom_subindustry_id': partner.custom_subindustry_id.id})

    def _sync_customer_type_to_leads(self):
        """Homologa "Tipo de cliente" hacia las oportunidades abiertas
        vinculadas a este contacto (ni ganadas ni perdidas — las perdidas
        quedan archivadas y el search ya las excluye), solo en las que
        todavía no tienen uno. sudo() por la misma razón que
        _sync_industry_to_leads. Dirección inversa en
        CrmLeadCustom._sync_customer_type_to_partner."""
        for partner in self:
            leads = self.env['crm.lead'].sudo().search([
                ('partner_id', '=', partner.id),
                ('custom_customer_type', '=', False),
                ('stage_id.is_won', '=', False),
            ])
            if leads:
                leads.write({'custom_customer_type': partner.custom_customer_type})

    def _call_conn_24_blacklist_check(self):
        try:
            from odoo.addons.api.services import outbound_sync
        except ImportError:
            return

        partners = self.filtered(lambda p: p.vat)
        if not partners:
            return

        try:
            # GET /api/OdooCRM/blacklist/{rfc}: una llamada por partner con
            # RFC. La cascada a CRM ("Prospecto" -> "En
            # revisión") vive en outbound_sync.sync_blacklist_catalog.
            outbound_sync.sync_blacklist_catalog(self.env, partners=partners)
        except Exception as exc:
            _logger.warning('conn_24_blacklist_check: error para partners %s: %s', partners.ids, exc)

    def _trigger_executive_change_request(self):
        self.ensure_one()

        if not self.custom_proposed_executive_id:
            raise ValidationError(_(
                'Selecciona el "Nuevo ejecutivo propuesto" antes de solicitar '
                'el cambio de ejecutivo.'
            ))

        approver_emails = self.env['custom.approver'].search([]).mapped('user_id.email')
        # Un usuario puede estar en ambos grupos (Gobierno / Comercial).
        approver_emails = list(dict.fromkeys(email for email in approver_emails if email))

        template = self.env.ref('custom_crm_totvs.mail_template_executive_change_request')

        if approver_emails:
            template.send_mail(
                self.id,
                force_send=True,
                email_values={'email_to': ','.join(approver_emails)},
            )
            self._post_executive_change_email_content(template, approver_emails)
        else:
            self.message_post(body=_(
                '⚠️ Solicitud de cambio de ejecutivo a "%(proposed)s": no se '
                'envió correo porque no hay usuarios en Custom crm totvs > '
                'Aprobadores y Notificaciones > Aprobadores de Venta.'
            ) % {'proposed': self.custom_proposed_executive_id.display_name})

        self.with_context(skip_executive_change_trigger=True).write({
            'custom_request_executive_change': False,
            'custom_executive_change_status': 'pending',
        })

    def _post_executive_change_email_content(self, template, approver_emails):
        """Refleja en el chatter el contenido exacto del correo enviado a
        los aprobadores, no solo un aviso genérico de que se envió."""
        self.ensure_one()
        try:
            # Odoo 19 ya no tiene mail.template.generate_email().
            rendered = template._generate_template([self.id], ('subject', 'body_html')).get(self.id) or {}
            body_html = rendered.get('body_html') or ''
            subject = rendered.get('subject') or template.subject or ''
            self.message_post(
                body=_(
                    '📧 Correo de solicitud de cambio de ejecutivo enviado a: '
                    '%(emails)s<br/><b>Asunto:</b> %(subject)s<hr/>%(body)s'
                ) % {
                    'emails': ', '.join(approver_emails),
                    'subject': subject,
                    'body': body_html,
                },
                subtype_xmlid='mail.mt_note',
            )
        except Exception as exc:
            _logger.warning(
                'executive_change: no se pudo reflejar el contenido del correo en el chatter (partner %s): %s',
                self.id, exc,
            )
            self.message_post(body=_(
                '📧 Correo de solicitud de cambio de ejecutivo enviado a: %(emails)s'
            ) % {'emails': ', '.join(approver_emails)})

    def action_approve_executive_change(self):
        for partner in self:
            if not partner.is_executive_change_approver:
                raise UserError(_(
                    'Solo un aprobador puede aprobar el cambio de ejecutivo. '
                    'Agrega aprobadores desde Custom crm totvs > Aprobadores '
                    'y Notificaciones > Aprobadores de Venta.'
                ))
            if not partner.custom_proposed_executive_id:
                raise UserError(_(
                    'No hay un "Nuevo ejecutivo propuesto" para aplicar.'
                ))
            new_executive = partner.custom_proposed_executive_id
            partner.with_context(skip_executive_change_trigger=True).write({
                'user_id': new_executive.id,
                'custom_executive_change_status': 'approved',
            })
            partner.message_post(body=_(
                '✅ Cambio de ejecutivo aprobado. Nuevo Vendedor asignado: %(executive)s'
            ) % {'executive': new_executive.display_name})

    def action_reject_executive_change(self):
        for partner in self:
            if not partner.is_executive_change_approver:
                raise UserError(_(
                    'Solo un aprobador puede rechazar el cambio de ejecutivo. '
                    'Agrega aprobadores desde Custom crm totvs > Aprobadores '
                    'y Notificaciones > Aprobadores de Venta.'
                ))
            partner.with_context(skip_executive_change_trigger=True).write({
                'custom_executive_change_status': 'rejected',
            })
            partner.message_post(body=_('❌ Cambio de ejecutivo rechazado.'))