import json


def migrate(cr, version):
    """Backfill de columnas de product_template declaradas required=True en
    product_template_custom.py (description, custom_vendor_code,
    custom_brand_name, custom_part_number, custom_vendor_unit_cost,
    custom_tes_group_te_id, custom_tes_group_ts_id) que tienen registros
    viejos en NULL. Postgres no puede aplicarles el NOT NULL con esos NULL
    existentes, lo que Odoo loguea como ERROR ("column X contains null
    values") durante "verifying fields for every extended model" — sin
    tumbar el proceso, pero Odoo.sh interpreta cualquier ERROR de arranque
    como build fallido y no lo promueve a la build activa de staging.

    Los valores de texto/número usan un placeholder explícito ('PENDIENTE'
    / 0), fácil de ubicar después. Los dos campos TES (que se envían a
    TOTVS como B1_TE/B1_TS si el producto llega a sincronizarse) NO se
    apuntan a un grupo TES real: se crea un custom.tes.group dedicado,
    inactivo, para dejar constancia de que falta asignarlo de verdad.

    ``description`` hereda ``translate=True`` del product.template nativo
    (nuestro override solo agrega required=True) — desde Odoo 17 los campos
    traducibles se guardan como JSONB (una clave por idioma), no texto
    plano. Un UPDATE con un string HTML directo revienta con "invalid
    input syntax for type json". Hay que armar el JSON con una clave por
    idioma activo.
    """
    cr.execute("""
        SELECT id FROM custom_tes_group WHERE custom_tes_code = 'PEND';
    """)
    row = cr.fetchone()
    if row:
        placeholder_tes_id = row[0]
    else:
        cr.execute("""
            INSERT INTO custom_tes_group (
                custom_tes_code, custom_tes_description,
                custom_movement_type, custom_active,
                create_date, write_date
            )
            VALUES (
                'PEND', 'Pendiente de asignar (backfill 19.0.0.18)',
                'ambos', FALSE,
                now() AT TIME ZONE 'UTC', now() AT TIME ZONE 'UTC'
            )
            RETURNING id;
        """)
        placeholder_tes_id = cr.fetchone()[0]

    cr.execute("""
        UPDATE product_template
           SET custom_tes_group_te_id = %s
         WHERE custom_tes_group_te_id IS NULL;
    """, (placeholder_tes_id,))

    cr.execute("""
        UPDATE product_template
           SET custom_tes_group_ts_id = %s
         WHERE custom_tes_group_ts_id IS NULL;
    """, (placeholder_tes_id,))

    cr.execute("SELECT code FROM res_lang WHERE active = true;")
    active_langs = [row[0] for row in cr.fetchall()] or ['en_US']
    description_json = json.dumps({
        lang: '<p>PENDIENTE</p>' for lang in active_langs
    })

    cr.execute("""
        UPDATE product_template
           SET description = %s
         WHERE description IS NULL;
    """, (description_json,))

    cr.execute("""
        UPDATE product_template
           SET custom_vendor_code = 'PENDIENTE'
         WHERE custom_vendor_code IS NULL;
    """)

    cr.execute("""
        UPDATE product_template
           SET custom_brand_name = 'PENDIENTE'
         WHERE custom_brand_name IS NULL;
    """)

    cr.execute("""
        UPDATE product_template
           SET custom_part_number = 'PENDIENTE'
         WHERE custom_part_number IS NULL;
    """)

    cr.execute("""
        UPDATE product_template
           SET custom_vendor_unit_cost = 0
         WHERE custom_vendor_unit_cost IS NULL;
    """)
