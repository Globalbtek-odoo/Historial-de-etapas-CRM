import logging

_logger = logging.getLogger(__name__)

NEW_PROJECT_TYPE = '03'


def migrate(cr, version):
    """Tipo de proyecto: los códigos 0001/0002 se reemplazaron por los del
    catálogo SX5 de TOTVS (03/11/12/13). Todos los registros existentes pasan
    a 03 - MATERIAL + SERVICIOS (CRM, 20/11/2026)."""
    for table in ('project_project', 'sale_order'):
        cr.execute(
            f"UPDATE {table} SET custom_project_type = %s"
            f" WHERE custom_project_type IS DISTINCT FROM %s",
            (NEW_PROJECT_TYPE, NEW_PROJECT_TYPE),
        )
        _logger.info('Tipo de proyecto: %s registros de %s cambiados a %s', cr.rowcount, table, NEW_PROJECT_TYPE)
    cr.execute("""
        DELETE FROM ir_default
         WHERE field_id IN (
               SELECT id FROM ir_model_fields
                WHERE name = 'custom_project_type'
                  AND model IN ('project.project', 'sale.order'))
    """)
