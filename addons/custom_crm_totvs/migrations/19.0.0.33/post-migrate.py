import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """El RFC dejó de heredarse de la empresa a sus contactos y ahora es único
    entre todos los res.partner. Se borra el RFC heredado de los contactos de
    una empresa (el que es igual al de su empresa) para que no choquen con la
    nueva restricción de duplicados. Un contacto con un RFC distinto al de su
    empresa se conserva."""
    cr.execute("""
        UPDATE res_partner child
           SET vat = NULL
          FROM res_partner company
         WHERE child.parent_id IS NOT NULL
           AND company.id = child.commercial_partner_id
           AND company.id <> child.id
           AND UPPER(TRIM(child.vat)) = UPPER(TRIM(company.vat))
    """)
    _logger.info('RFC heredado borrado en %s contactos de empresa', cr.rowcount)

    cr.execute("""
        SELECT UPPER(TRIM(vat)), ARRAY_AGG(id ORDER BY id)
          FROM res_partner
         WHERE COALESCE(TRIM(vat), '') <> ''
         GROUP BY UPPER(TRIM(vat))
        HAVING COUNT(*) > 1
    """)
    for rfc, partner_ids in cr.fetchall():
        _logger.warning('RFC duplicado existente (revisar a mano): %s en res.partner %s', rfc, partner_ids)
