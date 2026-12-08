from markupsafe import Markup

from odoo import _


def notify_seller_of_approval(record, seller, approved, record_label, reasons):
    """Notifica al vendedor el resultado de una aprobación con una nota del
    chatter dirigida solo a él: Odoo se la manda por correo (o a su bandeja
    de Odoo, según su preferencia) y la nota queda como registro de lo que
    se notificó. Sin vendedor, solo deja la nota."""
    result = _('APROBÓ') if approved else _('RECHAZÓ')
    body = Markup(
        '<p>%(approver)s <b>%(result)s</b> %(record)s.</p>'
        '<p>Tipo de aprobación: %(reasons)s</p>'
    ) % {
        'approver': record.env.user.name,
        'result': result,
        'record': record_label,
        'reasons': reasons,
    }
    subject = _('%(result)s: %(record)s') % {
        'result': _('Aprobada') if approved else _('Rechazada'),
        'record': record_label,
    }
    if not seller:
        record.message_post(
            body=body + Markup('<p><i>%s</i></p>') % _(
                'No se notificó a nadie: el registro no tiene Vendedor.'),
            subtype_xmlid='mail.mt_note',
        )
        return
    record.message_post(
        body=body + Markup('<p><i>%s</i></p>') % (_('Notificado al vendedor: %s') % seller.display_name),
        subject=subject,
        partner_ids=seller.ids,
        # Nota interna: solo se notifica al vendedor, no a los seguidores
        # (el cliente puede ser seguidor de la cotización).
        subtype_xmlid='mail.mt_note',
    )
