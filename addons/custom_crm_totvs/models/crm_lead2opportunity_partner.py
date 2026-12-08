from markupsafe import Markup
from odoo import _, api, fields, models
from odoo.exceptions import UserError


class CrmLead2OpportunityPartner(models.TransientModel):
    _inherit = 'crm.lead2opportunity.partner'

    action = fields.Selection(
        selection_add=[
            ('exist', 'Vincular a un contacto principal existente'),
        ],
    )

    @api.onchange('action')
    def _onchange_action_block_create(self):
        for wizard in self:
            if wizard.action == 'create':
                wizard.action = 'exist'

    @api.model
    def default_get(self, fields_list):
        vals = super().default_get(fields_list)
        if vals.get('action') == 'create':
            vals['action'] = 'exist'
        if 'name' in vals:
            # Siempre proponer "Convertir a oportunidad": el default nativo
            # de Odoo cambia a "merge" en cuanto encuentra oportunidades
            # "similares" para el mismo contacto, lo cual confundía a los
            # usuarios (esperaban ver "Convertir a oportunidad" seleccionado
            # siempre al abrir el wizard).
            vals['name'] = 'convert'
        return vals
    
    custom_seller = fields.Many2one(
        comodel_name='res.partner',
        string='Vendedor lista completa',
        domain=[('custom_is_seller', '=', True)],
        compute='_compute_custom_seller',
        readonly=False,
        store=True,
    )

    @api.depends('lead_id')
    def _compute_custom_seller(self):
        for wizard in self:
            wizard.custom_seller = wizard.lead_id.custom_seller

    def _apply_custom_seller(self, opportunity):
        if self.custom_seller and opportunity:
            opportunity.write({'custom_seller': self.custom_seller.id})

    def _action_convert(self):
        for wizard in self:
            if wizard.action == 'create':
                raise UserError(_(
                    "No está permitido crear un contacto nuevo desde este "
                    "wizard. Selecciona \"Vincular a un contacto principal "
                    "existente\"."
                ))
        # Estas 3 validaciones son sobre datos que ya existen en el Lead
        # ANTES de convertir (no se generan durante la conversión), así
        # que se revisan primero: evita crear/mergear la oportunidad para
        # luego tener que deshacerla.
        self._check_lead_required_fields_before_convert()
        self._check_lead_blacklist_before_convert()
        self._check_lead_approval_before_convert()

        opportunity = super()._action_convert()
        self._check_partner_required_fields_after_convert(opportunity)
        self._apply_custom_seller(opportunity)
        return opportunity

    def _log_blacklist_check_persistent(self, lead, body):
        """Publica un mensaje en el chatter que sobrevive aunque después se
        levante un UserError y se revierta toda la transacción (un
        savepoint normal no alcanza: solo protege contra un rollback
        parcial, no contra el rollback total que Odoo hace al final de la
        petición cuando el error sale sin capturar). Se abre un cursor de
        base de datos aparte, con su propio commit, para que el mensaje
        quede guardado de verdad sin importar qué pase después.
        """
        with self.env.registry.cursor() as new_cr:
            new_env = api.Environment(new_cr, self.env.uid, self.env.context)
            new_env['crm.lead'].browse(lead.id).message_post(body=body)
            new_cr.commit()

    def _check_lead_required_fields_before_convert(self):
        """No permite convertir hasta llenar los datos de contacto
        principal del Lead: Nombre, Empresa, Industria, Cargo y
        Teléfono/Email (al menos uno de los dos últimos).

        Industria (custom_industry_id) SÍ se exige aquí, a diferencia de
        Ranking/Producto de Interés (que siguen exigiéndose solo hasta
        action_sale_quotations_new). La razón por la que antes se quitó
        de aquí era un bug de vista, no de negocio: crm_fields.xml
        insertaba el campo con position="after" sobre
        "//field[@name='user_id']", y ese xpath matchea DOS nodos en la
        vista base de Odoo (uno en el bloque visible solo para type ==
        'opportunity', otro en el visible solo para type == 'lead');
        Odoo siempre toma el primer match, que es el de Oportunidad, así
        que el campo quedaba invisible (no editable) mientras el
        registro seguía siendo Lead — de ahí que el usuario viera
        "falta llenar Industria" incluso creyendo haberlo llenado: no
        había manera de llenarlo antes de convertir. Ya se corrigió en
        crm_fields.xml agregando una copia del campo anclada a team_id
        (único en el bloque de Lead), así que ahora sí es editable antes
        de convertir y este chequeo vuelve a tener sentido."""
        for wizard in self:
            lead = wizard.lead_id

            missing = []
            if not lead.contact_name:
                missing.append(_('Nombre'))
            if not lead.partner_name:
                missing.append(_('Empresa'))
            if not lead.custom_industry_id:
                missing.append(_('Industria'))
            if not lead.function:
                missing.append(_('Cargo'))
            if not lead.phone:
                missing.append(_('Teléfono'))
            if not lead.email_from:
                missing.append(_('Email'))

            if missing:
                raise UserError(_(
                    "No se puede convertir a oportunidad: falta llenar "
                    "%(fields)s en el Lead \"%(lead)s\"."
                ) % {
                    'fields': ', '.join(missing),
                    'lead': lead.name,
                })

    def _check_lead_blacklist_before_convert(self):
        """Registra en el chatter el estatus de lista negra del contacto
        vinculado al Lead antes de convertir, usando el último valor
        sincronizado de custom_blacklist_status (partner_id.custom_blacklist_status
        es el ÚNICO campo que decide si aplica el flujo de aprobación —
        ver crm_lead_form_totvs_tab). Ya no se refresca en tiempo real
        contra TOTVS aquí: ese refresco pisaría el 'Condicionado' que deja
        una aprobación de dirección, forzando a volver a bloquear la
        conversión. El bloqueo real (si sigue 'Bloqueado') lo aplica
        _check_lead_approval_before_convert(), que corre después. Si el
        Lead todavía no tiene contacto vinculado, no hay nada que revisar
        y se deja pasar."""
        for wizard in self:
            lead = wizard.lead_id
            partner = lead.partner_id

            if not partner:
                continue

            if partner.custom_blacklist_status == 'blocked':
                self._log_blacklist_check_persistent(lead, Markup(
                    "Validación de lista negra al convertir a oportunidad:<br/>"
                    "<b>Contacto:</b> %(partner)s<br/>"
                    "<b>Estatus lista negra:</b> Bloqueado<br/>"
                    "<b>Resultado:</b> BLOQUEADO — requiere aprobación de "
                    "dirección para continuar."
                ) % {'partner': partner.name})
                continue

            lead.message_post(body=Markup(
                "Validación de lista negra al convertir a oportunidad:<br/>"
                "<b>Contacto:</b> %(partner)s<br/>"
                "<b>Estatus lista negra:</b> %(status)s<br/>"
                "<b>Resultado:</b> EXITOSO"
            ) % {
                'partner': partner.name,
                'status': dict(partner._fields['custom_blacklist_status'].selection).get(
                    partner.custom_blacklist_status, 'Sin bloqueo'
                ),
            })

    def _check_lead_approval_before_convert(self):
        """Bloquea la conversión mientras el contacto vinculado al Lead
        siga en lista negra (custom_blacklist_status == 'blocked'). Es el
        único campo que se evalúa: "Aprobar prospecto" es lo único que lo
        levanta (lo cambia a 'Condicionado' en crm_lead_custom.py). Si el
        Lead no tiene contacto vinculado todavía, se deja pasar."""
        for wizard in self:
            lead = wizard.lead_id
            partner = lead.partner_id

            if partner and partner.custom_blacklist_status == 'blocked':
                raise UserError(_(
                    "No se puede convertir a oportunidad: el contacto "
                    "\"%(partner)s\" está en lista negra (Bloqueado) y el "
                    "prospecto \"%(lead)s\" todavía no ha sido aprobado "
                    "por dirección."
                ) % {'partner': partner.name, 'lead': lead.name})

    def _check_partner_required_fields_after_convert(self, opportunity):
        """No permitir que quede convertida en oportunidad si al contacto le
        falta Tipo de cliente ('custom_customer_type').

        El RFC ('vat') ya NO se exige aquí: se permite prospección/cotización
        en frío sin RFC (se pide más adelante, al confirmar el pedido de
        venta o, para Gobierno, al mandar la cotización a aprobar — ver
        sale_order_custom.py).

        Se revisa DESPUÉS de la conversión (no antes) porque cuando el
        contacto es nuevo, Odoo lo crea como parte de super()._action_convert();
        revisarlo antes lo dejaba pasar siempre vacío. Si falta algo, se
        lanza el error de todas formas: como sigue dentro de la misma
        transacción, Odoo deshace también la creación del contacto y de la
        oportunidad, no se quedan a medias.
        """
        for lead in opportunity:
            partner = lead.partner_id
            if not partner:
                continue

            if not partner.custom_customer_type:
                raise UserError(_(
                    "No se puede convertir a oportunidad: falta llenar "
                    "Tipo de cliente en el contacto \"%(partner)s\"."
                ) % {'partner': partner.name})

    def _action_merge(self):
        self._check_lead_required_fields_before_convert()
        self._check_lead_blacklist_before_convert()
        self._check_lead_approval_before_convert()

        opportunity = super()._action_merge()
        self._apply_custom_seller(opportunity)
        return opportunity