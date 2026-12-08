
import logging

from dateutil.relativedelta import relativedelta

from odoo import models, fields, api, _

_logger = logging.getLogger(__name__)


# Nombres de etapa (CRM > Configuracion > Etapas) en las que se ocultan
# los botones "Nueva cotizacion" y "Ganado".
#

CREDIT_REVIEW_STAGE_NAME = 'En revisión de crédito'

HIDDEN_BUTTONS_STAGE_NAMES = [
    'Prospecto',
    'Lead',
    CREDIT_REVIEW_STAGE_NAME,
    'Oportunidad no validada',
]

# Etapa a la que se mueve automáticamente la oportunidad cuando el chequeo
# de crédito (conn_15) confirma que el cliente tiene crédito vigente.
VALIDATED_STAGE_NAME = 'Oportunidad validada'

# Motivo de pérdida (crm.lost.reason) usado cuando una oportunidad lleva
# más de CREDIT_REVIEW_TIMEOUT_MONTHS meses sin salir de "En revisión de
# crédito" (ver cron_close_stale_credit_review_opportunities).
CREDIT_LOST_REASON_NAME = 'Línea de crédito insuficiente +2 meses'
CREDIT_REVIEW_TIMEOUT_MONTHS = 2


class CrmLeadHideButtons(models.Model):
    _inherit = 'crm.lead'

    custom_hide_won_quote_buttons = fields.Boolean(
        string='Ocultar botones Ganado/Cotizacion',
        compute='_compute_custom_hide_won_quote_buttons',
        help='Calculado: True cuando la etapa actual es una de las '
             'etapas iniciales donde no deben mostrarse los botones '
             '"Nueva cotizacion" y "Ganado".',
    )

    @api.depends('stage_id', 'stage_id.name')
    def _compute_custom_hide_won_quote_buttons(self):
        for lead in self:
            lead.custom_hide_won_quote_buttons = (
                lead.stage_id.name in HIDDEN_BUTTONS_STAGE_NAMES
            )

    @api.model_create_multi
    def create(self, vals_list):
        leads = super().create(vals_list)
        for lead in leads:
            if (
                lead.expected_revenue
                and lead.expected_revenue > 0
                and lead.stage_id.name != VALIDATED_STAGE_NAME
            ):
                lead._call_conn_15_credit_check()
        return leads

    def write(self, vals):
        res = super().write(vals)
        if 'stage_id' in vals and not self.env.context.get('conn_15_applying'):
            stage = self.env['crm.stage'].sudo().browse(vals['stage_id'])
            if stage.exists() and stage.name == 'Lead':
                for lead in self:
                    company = lead.partner_id.commercial_partner_id
                    if company and company.vat:
                        company._call_conn_24_blacklist_check()
            if stage.exists() and stage.name == CREDIT_REVIEW_STAGE_NAME:
                for lead in self:
                    lead._call_conn_15_credit_check()

        if 'expected_revenue' in vals and not self.env.context.get('conn_15_applying'):
            for lead in self:
                if (
                    lead.expected_revenue
                    and lead.expected_revenue > 0
                    and lead.stage_id.name != VALIDATED_STAGE_NAME
                ):
                    lead._call_conn_15_credit_check()

        return res

    def _call_conn_15_credit_check(self):
        try:
            from odoo.addons.api.services import erp_client
        except ImportError:
            return
        try:
            if self.type != 'opportunity':
                # Conexión 15 solo aplica a Oportunidades; los Leads se
                # omiten silenciosamente (todavía no hay una oportunidad
                # de negocio real que justifique la consulta a TOTVS).
                return

            if not self.partner_id:
                self.message_post(body=_(
                    'Conexión 15 (Estatus de crédito): no se pudo consultar '
                    'porque la oportunidad no tiene un Contacto vinculado.'
                ))
                return

            rfc = self.partner_id.commercial_partner_id.vat
            if not rfc:
                self.message_post(body=_(
                    'Conexión 15 (Estatus de crédito): no se pudo consultar '
                    'porque el contacto "%s" no tiene RFC configurado.'
                ) % self.partner_id.display_name)
                return

            # Servicio REST Estatus de Crédito - TOTVS (requirements/
            # Especificación Estatus de Crédito.pdf): POST .../odocr/consulta
            # con {MONTO, RFC}, responde {codigo, id_totvs, mensaje, ok,
            # aprobado, disponible, condicionpago}. codigo "00"=éxito,
            # "01"=no localizado, "98"/"99"=error de sintaxis.
            result = erp_client.call_conn_15_credit_check(
                rfc=rfc,
                monto=self.expected_revenue or 0.0,
                record=self,
            )
            if not result.get('success') or not result.get('data'):
                return

            data = result['data']
            if not data.get('ok') or data.get('codigo') != '00':
                # "01" no localizado, "98"/"99" error de sintaxis: nada que
                # aplicar todavía (el cliente no existe en TOTVS o hubo un
                # problema de formato en la petición).
                return

            partner = self.partner_id
            partner_vals = {}

            if data.get('id_totvs'):
                partner_vals['custom_customer_code'] = data['id_totvs']

            aprobado = data.get('aprobado')
            if aprobado is True:
                partner_vals['custom_customer_account_status'] = 'active'
                partner_vals['custom_credit_status'] = 'approved'
            elif aprobado is False:
                partner_vals['custom_credit_status'] = 'rejected'

            if data.get('disponible') is not None:
                partner_vals['custom_credit_line_amount'] = data['disponible']

            if partner and partner_vals:
                partner.with_context(conn_15_applying=True).write(partner_vals)

            disponible_val = data.get('disponible') or 0

            # Crédito vigente: aprobado y con línea de crédito disponible.
            if aprobado and disponible_val > 0:
                self._move_to_validated_customer_stage()

            # Sin línea de crédito disponible: avisar a Dirección aunque
            # el middleware haya respondido "aprobado" (crédito en 0 no es
            # crédito utilizable).
            if disponible_val <= 0:
                self._notify_credit_review_rejected()
        except Exception as exc:
            _logger.warning('conn_15_credit_check: error en lead %s: %s', self.id, exc)

    def _notify_credit_review_rejected(self):
        """Bloque de aviso a Dirección: la Conexión 15 respondió sin línea
        de crédito disponible para esta oportunidad."""
        self.ensure_one()

        try:
            from odoo.addons.api.services import erp_client
            log_enabled = erp_client.notification_log_enabled(self.env)
        except ImportError:
            erp_client = None
            log_enabled = True

        recipients = self.env['custom.notification.recipient'].search([
            ('notification_type', '=', 'credit_review_rejected'),
        ])
        # Además del grupo, el vendedor de la oportunidad (Vendedor y
        # Vendedor lista completa), aunque no esté en el grupo.
        emails = list(dict.fromkeys(
            email
            for email in (
                recipients.mapped('user_id.email')
                + [self.user_id.email, self.custom_seller.email]
            )
            if email
        ))

        if not emails:
            if log_enabled:
                self.message_post(body=_(
                    'Conexión 15 (Estatus de crédito): la oportunidad no tiene '
                    'línea de crédito disponible, pero no hay usuarios '
                    'configurados en "Notificar revisión de crédito rechazada".'
                ))
            return

        template = self.env.ref(
            'custom_crm_totvs.mail_template_credit_review_rejected'
        )
        template.send_mail(
            self.id,
            force_send=True,
            email_values={'email_to': ','.join(emails)},
        )
        if erp_client:
            erp_client.post_email_chatter_log(
                self, template, self.id, ', '.join(emails),
                extra_note=_(
                    'Conexión 15 (Estatus de crédito): sin línea de '
                    'crédito disponible.'
                ),
            )

    def _move_to_validated_customer_stage(self):
        stage = self.env['crm.stage'].sudo().search(
            [('name', '=', VALIDATED_STAGE_NAME)], limit=1
        )
        if stage:
            self.with_context(conn_15_applying=True).write({'stage_id': stage.id})

    @api.model
    def cron_close_stale_credit_review_opportunities(self):
        """Cron: oportunidades que llevan más de
        CREDIT_REVIEW_TIMEOUT_MONTHS meses (desde su creación) atoradas en
        "En revisión de crédito" se marcan como Perdido con el motivo
        CREDIT_LOST_REASON_NAME."""
        review_stage = self.env['crm.stage'].sudo().search(
            [('name', '=', CREDIT_REVIEW_STAGE_NAME)], limit=1
        )
        lost_stage = self.env['crm.stage'].sudo().search(
            [('name', '=', self.LOST_STAGE)], limit=1
        )
        if not review_stage or not lost_stage:
            return

        deadline = fields.Datetime.now() - relativedelta(
            months=CREDIT_REVIEW_TIMEOUT_MONTHS
        )
        stale_opportunities = self.sudo().search([
            ('type', '=', 'opportunity'),
            ('stage_id', '=', review_stage.id),
            ('create_date', '<=', deadline),
        ])
        if not stale_opportunities:
            return

        lost_reason = self.env['crm.lost.reason'].sudo().search(
            [('name', '=', CREDIT_LOST_REASON_NAME)], limit=1
        )
        if not lost_reason:
            lost_reason = self.env['crm.lost.reason'].sudo().create({
                'name': CREDIT_LOST_REASON_NAME,
            })

        for lead in stale_opportunities:
            lead.write({
                'stage_id': lost_stage.id,
                'custom_lost_reason': lost_reason.id,
            })
            lead.message_post(body=_(
                'Oportunidad movida automáticamente a "Perdido": lleva '
                'más de %(months)s meses en "%(stage)s" sin línea de '
                'crédito aprobada.'
            ) % {
                'months': CREDIT_REVIEW_TIMEOUT_MONTHS,
                'stage': CREDIT_REVIEW_STAGE_NAME,
            })
            lead._notify_credit_review_stale()

    def _notify_credit_review_stale(self):
        """Avisa a la lista "Notificar oportunidades +2 meses sin validar
        crédito". Con la lista vacía no hace nada (pendiente que el negocio
        entregue los contactos)."""
        self.ensure_one()
        recipients = self.env['custom.notification.recipient'].sudo().search([
            ('notification_type', '=', 'credit_review_stale'),
        ])
        emails = [email for email in recipients.mapped('user_id.email') if email]
        if not emails:
            _logger.info(
                'credit_review_stale: sin destinatarios configurados; no se '
                'notifica la oportunidad %s', self.id,
            )
            return
        try:
            from odoo.addons.api.services import erp_client
            template = self.env.ref(
                'custom_crm_totvs.mail_template_credit_review_stale'
            )
            template.send_mail(
                self.id,
                force_send=True,
                email_values={'email_to': ','.join(emails)},
            )
            erp_client.post_email_chatter_log(
                self, template, self.id, ', '.join(emails),
                extra_note=_(
                    'Oportunidad +2 meses sin validar crédito: se notificó '
                    'su cierre automático.'
                ),
            )
        except Exception as exc:
            _logger.warning(
                'credit_review_stale: error notificando lead %s: %s',
                self.id, exc,
            )
