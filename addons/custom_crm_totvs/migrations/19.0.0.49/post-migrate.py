import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """CRM, 25/11/2026.

    1. "Nombre del Proyecto" (custom_project_id) en oportunidades y ventas:
       se liga el proyecto que ya tiene ese Código proyecto TOTVS. Las que no
       coinciden con ningún proyecto quedan vacías y el vendedor elige uno.
    2. Tipo de cliente: las oportunidades de Gobierno marcadas "NO licitación"
       pasan a "PROYECTO DE INSTALACIÓN GOBIERNO SIN LICITACIÓN".
    """
    for table in ('crm_lead', 'sale_order'):
        cr.execute(f"""
            UPDATE {table} t
               SET custom_project_id = p.project_id
              FROM (SELECT custom_project_code AS code, MIN(id) AS project_id
                      FROM project_project
                     WHERE COALESCE(custom_project_code, '') != ''
                     GROUP BY custom_project_code) p
             WHERE t.custom_project_id IS NULL
               AND TRIM(t.custom_project_code) = p.code
        """)
        _logger.info('Nombre del Proyecto: %s registros de %s ligados por código', cr.rowcount, table)

    cr.execute("""
        UPDATE crm_lead
           SET custom_customer_type = 'proyectos_gobierno_sin_licitacion'
         WHERE custom_customer_type = 'proyectos_gobierno'
           AND custom_government_project_type = 'direct'
    """)
    _logger.info('Tipo de cliente: %s oportunidades pasan a Gobierno SIN licitación', cr.rowcount)
