import logging

from markupsafe import Markup

from odoo import _

_logger = logging.getLogger(__name__)

# Contexto para no duplicar la notificación cuando un endpoint publica /
# confirma el documento y después notifica él mismo al final de la petición.
SKIP_CONTEXT_KEY = 'custom_skip_document_notification'


def notify_document_recipients(records, notification_type, template_xmlid, source, group_label):
    """Notificación al usuario final (OC, factura de proveedor, factura de
    cliente).

    Publica en el chatter del documento un mensaje con el contenido de la
    plantilla `template_xmlid` y notifica a los usuarios configurados en
    custom.notification.recipient para `notification_type` (Bandeja de
    Odoo o correo, según la preferencia de cada usuario).

    Nunca levanta excepción: un error al notificar no debe impedir crear,
    confirmar o publicar el documento ni romper la respuesta del endpoint.
    """
    if not records:
        return
    env = records.env
    recipients = env['custom.notification.recipient'].sudo().search([
        ('notification_type', '=', notification_type),
    ])
    partners = recipients.mapped('user_id.partner_id')
    template = env.ref(template_xmlid, raise_if_not_found=False)
    if template:
        # No se usa compute_lang: el idioma no cambia el contenido y así no
        # depende del campo `lang` de la plantilla.
        template = template.sudo().with_context(custom_notification_source=source)

    for record in records:
        try:
            subject = body = None
            if template:
                subject = template._render_field('subject', record.ids).get(record.id)
                body = template._render_field('body_html', record.ids).get(record.id)
            if not body:
                subject = subject or record.display_name
                body = Markup('<p>%s</p>') % _(
                    'Se registró el documento %(name)s (%(source)s).',
                    name=record.display_name,
                    source=source,
                )
            if not partners:
                body = Markup('%s<p><i>%s</i></p>') % (
                    body,
                    _('No hay usuarios configurados en "%s"; nadie recibió esta notificación.')
                    % group_label,
                )
            record.sudo().message_post(
                body=body,
                subject=subject,
                partner_ids=partners.ids,
                message_type='comment',
                # Nota interna: con mt_comment el mensaje también llegaba por
                # correo a los seguidores del documento (el cliente de la
                # factura, el proveedor de la OC). Solo partner_ids lo recibe.
                subtype_xmlid='mail.mt_note',
            )
        except Exception as exc:  # pylint: disable=broad-except
            _logger.exception(
                'Error notificando %s (%s): %s', record.display_name, notification_type, exc,
            )
            try:
                record.sudo().message_post(body=_(
                    'El documento se registró, pero ocurrió un error al '
                    'notificar a "%(group)s": %(error)s',
                    group=group_label,
                    error=str(exc),
                ))
            except Exception:  # pylint: disable=broad-except
                pass
