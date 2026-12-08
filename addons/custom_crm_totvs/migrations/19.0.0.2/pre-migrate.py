def migrate(cr, version):
    """
    Agrega la columna custom_seller a crm_lead y res_partner
    si no existe ya.
    """

    # crm.lead -> tabla crm_lead
    cr.execute("""
        ALTER TABLE crm_lead
        ADD COLUMN IF NOT EXISTS custom_seller INTEGER;
    """)

    cr.execute("""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1
                  FROM pg_constraint
                 WHERE conname = 'crm_lead_custom_seller_fkey'
            ) THEN
                ALTER TABLE crm_lead
                ADD CONSTRAINT crm_lead_custom_seller_fkey
                FOREIGN KEY (custom_seller)
                REFERENCES res_partner(id)
                ON DELETE SET NULL;
            END IF;
        END $$;
    """)

    # res.partner -> tabla res_partner
    cr.execute("""
        ALTER TABLE res_partner
        ADD COLUMN IF NOT EXISTS custom_seller INTEGER;
    """)

    cr.execute("""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1
                  FROM pg_constraint
                 WHERE conname = 'res_partner_custom_seller_fkey'
            ) THEN
                ALTER TABLE res_partner
                ADD CONSTRAINT res_partner_custom_seller_fkey
                FOREIGN KEY (custom_seller)
                REFERENCES res_partner(id)
                ON DELETE SET NULL;
            END IF;
        END $$;
    """)
