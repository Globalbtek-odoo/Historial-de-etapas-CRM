import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """CRM, 04/12/2026: "Código TOTVS" inicial de las monedas (C5_MOEDA),
    solo donde está vacío. Después se administra en Contabilidad >
    Configuración > Monedas."""
    for currency, code in (('MXN', '1'), ('USD', '2')):
        cr.execute("""
            UPDATE res_currency
               SET custom_totvs_code = %s
             WHERE name = %s
               AND COALESCE(TRIM(custom_totvs_code), '') = ''
        """, (code, currency))
        _logger.info('Código TOTVS de %s = %s (%s registros)', currency, code, cr.rowcount)
