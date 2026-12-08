def migrate(cr, version):
    """
    Los campos de "Perfil comercial" (Tamaño de la empresa, Mercado,
    Ranking) se mueven de crm.lead a res.partner, y el Ranking de Contacto
    (custom_customer_ranking) cambia sus valores de A/B/C a 1/2/3.

    Corre en post-migrate porque necesita que ya existan las columnas
    nuevas en res_partner (custom_company_size, custom_market), creadas
    por la sincronización de esquema del ORM antes de este paso.
    """

    # 1) Valores ya guardados en res_partner.custom_customer_ranking con la
    #    codificación vieja (a/b/c) se reescriben a la nueva (1/2/3).
    cr.execute("""
        UPDATE res_partner
           SET custom_customer_ranking = CASE custom_customer_ranking
                   WHEN 'a' THEN '1'
                   WHEN 'b' THEN '2'
                   WHEN 'c' THEN '3'
                   ELSE custom_customer_ranking
               END
         WHERE custom_customer_ranking IN ('a', 'b', 'c');
    """)

    # 2) Las columnas custom_contact_ranking/custom_company_size/custom_market
    #    de crm_lead quedan huérfanas (Odoo no elimina columnas automáticamente
    #    al quitar un campo del modelo); se usan aquí, antes de que se pierda
    #    el acceso práctico a ellas, para rellenar res.partner donde el
    #    contacto todavía no tenga esos datos.
    cr.execute("""
        SELECT column_name FROM information_schema.columns
         WHERE table_name = 'crm_lead'
           AND column_name IN (
               'custom_contact_ranking', 'custom_company_size', 'custom_market'
           );
    """)
    crm_lead_columns = {row[0] for row in cr.fetchall()}

    if {'custom_contact_ranking', 'custom_company_size', 'custom_market'} <= crm_lead_columns:
        cr.execute("""
            UPDATE res_partner rp
               SET custom_customer_ranking = COALESCE(
                       rp.custom_customer_ranking,
                       CASE mapped.ranking
                           WHEN 'a' THEN '1'
                           WHEN 'b' THEN '2'
                           WHEN 'c' THEN '3'
                           ELSE NULL
                       END
                   ),
                   custom_company_size = COALESCE(rp.custom_company_size, mapped.company_size),
                   custom_market = COALESCE(rp.custom_market, mapped.market)
              FROM (
                  SELECT DISTINCT ON (partner_id)
                         partner_id,
                         custom_contact_ranking AS ranking,
                         custom_company_size AS company_size,
                         custom_market AS market
                    FROM crm_lead
                   WHERE partner_id IS NOT NULL
                     AND (
                         custom_contact_ranking IS NOT NULL
                         OR custom_company_size IS NOT NULL
                         OR custom_market IS NOT NULL
                     )
                   ORDER BY partner_id, write_date DESC NULLS LAST
              ) AS mapped
             WHERE rp.id = mapped.partner_id;
        """)
