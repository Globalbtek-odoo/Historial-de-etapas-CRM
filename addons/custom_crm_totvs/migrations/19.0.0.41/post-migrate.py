import json
import logging

_logger = logging.getLogger(__name__)


def _link_products_to_vendors(cr):
    """Liga cada producto con el contacto cuyo Código proveedor coincide con
    el texto capturado. Un código repetido en varios contactos no se liga, y
    tampoco lo que no coincide (algunos vendedores capturaron ahí el SKU):
    esos productos conservan su texto hasta que se elija el proveedor."""
    cr.execute("""
        UPDATE product_template product
           SET custom_vendor_id = vendor.id
          FROM (
                SELECT upper(btrim(custom_vendor_code)) AS code, min(id) AS id
                  FROM res_partner
                 WHERE active AND btrim(COALESCE(custom_vendor_code, '')) != ''
                 GROUP BY 1
                HAVING count(*) = 1
          ) vendor
         WHERE upper(btrim(product.custom_vendor_code)) = vendor.code
           AND product.custom_vendor_id IS NULL
    """)
    linked = cr.rowcount
    cr.execute("SELECT count(*) FROM product_template WHERE custom_vendor_id IS NULL")
    _logger.info(
        'Código proveedor: %s productos ligados a su contacto, %s sin ligar',
        linked,
        cr.fetchone()[0],
    )


def _uppercase_translated(cr, table, column):
    """En Python y no con upper() de SQL: el resultado de este depende del
    locale de la base y puede dejar acentos y eñes sin convertir."""
    cr.execute(f'SELECT id, {column} FROM {table} WHERE {column} IS NOT NULL')
    for record_id, translations in cr.fetchall():
        upper = {lang: value.upper() for lang, value in translations.items() if value}
        if upper != translations:
            cr.execute(
                f'UPDATE {table} SET {column} = %s::jsonb WHERE id = %s',
                (json.dumps(upper), record_id),
            )


def _uppercase_subindustries(cr):
    cr.execute('SELECT id, name FROM custom_subindustry')
    rows = cr.fetchall()
    taken = {name for _id, name in rows}
    for record_id, name in rows:
        upper = name.upper()
        if upper == name:
            continue
        if upper in taken:
            _logger.warning('Subgiro "%s" no se convirtió: ya existe "%s"', name, upper)
            continue
        cr.execute('UPDATE custom_subindustry SET name = %s WHERE id = %s', (upper, record_id))
        taken.add(upper)


def migrate(cr, version):
    _link_products_to_vendors(cr)
    _uppercase_translated(cr, 'res_partner_industry', 'name')
    _uppercase_translated(cr, 'res_partner_industry', 'full_name')
    _uppercase_subindustries(cr)
