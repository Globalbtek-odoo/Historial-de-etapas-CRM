from markupsafe import Markup

from odoo import _, api, models
from odoo.tools import format_date, html2plaintext


class MailActivityCustom(models.Model):
    _inherit = 'mail.activity'

    @api.model_create_multi
    def create(self, vals_list):
        """Al guardar una actividad nueva se manda un correo al usuario de
        "Asignado a" (siempre, también si es quien la crea) y el envío queda
        registrado en el chatter del documento (CRM, 26/11/2026). Reemplaza
        el aviso estándar de Odoo, que solo avisaba si era otro usuario y
        según su preferencia (bandeja de Odoo o correo)."""
        activities = super(MailActivityCustom, self.with_context(mail_activity_quick_update=True)).create(vals_list)
        activities = activities.with_env(self.env)
        if not self.env.context.get('mail_activity_quick_update'):
            activities._custom_send_assignment_email()
        return activities

    def _custom_send_assignment_email(self):
        for activity in self.filtered(lambda act: act.user_id.email):
            record = (
                self.env[activity.res_model].browse(activity.res_id).exists()
                if activity.res_model and activity.res_id else None
            )
            record_name = record.display_name if record else (activity.res_name or '')
            subject = _('Nueva actividad asignada: %(summary)s%(record)s') % {
                'summary': activity.summary or activity.activity_type_id.name or _('Actividad'),
                'record': (' - %s' % record_name) if record_name else '',
            }
            link = ''
            if record:
                link = '%s/mail/view?model=%s&res_id=%s' % (record.get_base_url(), activity.res_model, activity.res_id)
            body = Markup(
                '<p>Hola %(user)s,</p>'
                '<p>%(author)s te asignó una actividad.</p>'
                '<ul>'
                '<li><b>Tipo:</b> %(type)s</li>'
                '<li><b>Resumen:</b> %(summary)s</li>'
                '<li><b>Fecha límite:</b> %(deadline)s</li>'
                '<li><b>Documento:</b> %(record)s</li>'
                '</ul>'
                '%(note)s%(link)s'
            ) % {
                'user': activity.user_id.name,
                'author': self.env.user.name,
                'type': activity.activity_type_id.name or '',
                'summary': activity.summary or '',
                'deadline': format_date(self.env, activity.date_deadline),
                'record': record_name or _('(sin documento)'),
                'note': Markup('<p><b>Nota:</b> %s</p>') % html2plaintext(activity.note) if activity.note and html2plaintext(activity.note).strip() else '',
                'link': Markup('<p><a href="%s">Abrir el documento</a></p>') % link if link else '',
            }
            mail = self.env['mail.mail'].sudo().create({
                'subject': subject,
                'body_html': body,
                'email_from': self.env.user.email_formatted or self.env.company.email_formatted,
                'email_to': activity.user_id.email_formatted,
                'model': activity.res_model or False,
                'res_id': activity.res_id or False,
                'auto_delete': False,
            })
            mail.send()
            if record and hasattr(record, 'message_post'):
                record.sudo().message_post(
                    body=Markup('<p>%s</p>') % (
                        _('Se notificó por correo a %(user)s (%(email)s) la actividad "%(summary)s" '
                          '(fecha límite %(deadline)s). Asunto: "%(subject)s". Estado del envío: %(state)s.') % {
                            'user': activity.user_id.name,
                            'email': activity.user_id.email,
                            'summary': activity.summary or activity.activity_type_id.name or '',
                            'deadline': format_date(self.env, activity.date_deadline),
                            'subject': subject,
                            'state': dict(mail._fields['state'].selection).get(mail.state, mail.state),
                        }
                    ),
                    subtype_xmlid='mail.mt_note',
                )
