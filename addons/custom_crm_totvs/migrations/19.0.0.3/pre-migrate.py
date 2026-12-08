def migrate(cr, version):
    cr.execute("""
        CREATE TABLE IF NOT EXISTS custom_outbound_sync (
            id                  SERIAL PRIMARY KEY,
            create_uid          INTEGER,
            write_uid           INTEGER,
            create_date         TIMESTAMP WITHOUT TIME ZONE,
            write_date          TIMESTAMP WITHOUT TIME ZONE,
            connection_name     VARCHAR NOT NULL,
            last_sync_date      TIMESTAMP WITHOUT TIME ZONE,
            last_status         VARCHAR,
            records_sent        INTEGER DEFAULT 0,
            records_processed   INTEGER DEFAULT 0,
            CONSTRAINT custom_outbound_sync_connection_name_uniq UNIQUE (connection_name)
        );
    """)

    cr.execute("""
        CREATE TABLE IF NOT EXISTS custom_tes_group (
            id          SERIAL PRIMARY KEY,
            create_uid  INTEGER,
            write_uid   INTEGER,
            create_date TIMESTAMP WITHOUT TIME ZONE,
            write_date  TIMESTAMP WITHOUT TIME ZONE,
            custom_tes_code        VARCHAR NOT NULL,
            custom_tes_description VARCHAR,
            custom_movement_type   VARCHAR,
            custom_active          BOOLEAN DEFAULT TRUE
        );
    """)

    # Postgres no soporta "ADD CONSTRAINT IF NOT EXISTS".
    # Se valida la existencia contra pg_constraint antes de crearlo.
    cr.execute("""
        SELECT 1 FROM pg_constraint
        WHERE conname = 'custom_tes_group_custom_tes_code_uniq'
    """)
    if not cr.fetchone():
        cr.execute("""
            ALTER TABLE custom_tes_group
            ADD CONSTRAINT custom_tes_group_custom_tes_code_uniq
            UNIQUE (custom_tes_code);
        """)

    cr.execute("""
        CREATE TABLE IF NOT EXISTS custom_tes_tax_line (
            id                   SERIAL PRIMARY KEY,
            create_uid           INTEGER,
            write_uid            INTEGER,
            create_date          TIMESTAMP WITHOUT TIME ZONE,
            write_date           TIMESTAMP WITHOUT TIME ZONE,
            custom_tes_group_id  INTEGER NOT NULL
                REFERENCES custom_tes_group (id) ON DELETE CASCADE,
            custom_account_tax_id INTEGER NOT NULL
                REFERENCES account_tax (id) ON DELETE RESTRICT,
            custom_transfer_type  VARCHAR,
            custom_sat_tax_code   VARCHAR
        );
    """)

    cr.execute("""
        SELECT 1 FROM pg_constraint
        WHERE conname = 'custom_tes_tax_line_group_tax_uniq'
    """)
    if not cr.fetchone():
        cr.execute("""
            ALTER TABLE custom_tes_tax_line
            ADD CONSTRAINT custom_tes_tax_line_group_tax_uniq
            UNIQUE (custom_tes_group_id, custom_account_tax_id);
        """)