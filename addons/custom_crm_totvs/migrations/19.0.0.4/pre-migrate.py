def migrate(cr, version):
    """
    Repara la llave foránea de crm_lead.custom_seller creada en versiones
    anteriores para que apunte a res_partner, que es el comodel real.
    """
    cr.execute("""
        ALTER TABLE crm_lead
        ADD COLUMN IF NOT EXISTS custom_seller INTEGER;
    """)
    cr.execute("""
        ALTER TABLE crm_lead
        DROP CONSTRAINT IF EXISTS crm_lead_custom_seller_fkey;
    """)
    cr.execute("""
        UPDATE crm_lead
           SET custom_seller = NULL
         WHERE custom_seller IS NOT NULL
           AND NOT EXISTS (
               SELECT 1
                 FROM res_partner
                WHERE res_partner.id = crm_lead.custom_seller
           );
    """)
    cr.execute("""
        ALTER TABLE crm_lead
        ADD CONSTRAINT crm_lead_custom_seller_fkey
        FOREIGN KEY (custom_seller)
        REFERENCES res_partner(id)
        ON DELETE SET NULL;
    """)
