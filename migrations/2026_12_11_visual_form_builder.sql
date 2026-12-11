-- Visual Form Builder (Platform Studio) schema. Safe to re-run.

CREATE TABLE IF NOT EXISTS ll_tenant_custom_tables (
    id            BIGSERIAL PRIMARY KEY,
    tenant_id     TEXT NOT NULL,
    table_name    TEXT NOT NULL,              -- always prefixed with custom_
    display_name  TEXT NOT NULL,
    created_by    TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (tenant_id, table_name)
);

CREATE TABLE IF NOT EXISTS ll_tenant_custom_columns (
    id            BIGSERIAL PRIMARY KEY,
    tenant_id     TEXT NOT NULL,
    table_name    TEXT NOT NULL,              -- core ll_* table or custom_* table
    field_key     TEXT NOT NULL,
    field_label   TEXT NOT NULL,
    data_type     TEXT NOT NULL DEFAULT 'text', -- text|number|currency|date|boolean|dropdown|user_lookup
    options       TEXT,                       -- comma list or @ALL_USERS / @ALL_PROJECTS / @ALL_CLIENTS
    created_by    TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (tenant_id, table_name, field_key)
);

CREATE TABLE IF NOT EXISTS ll_form_layouts (
    layout_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     TEXT NOT NULL,
    form_name     TEXT NOT NULL,
    target_page   TEXT NOT NULL,              -- Form Builder module label, e.g. 'Projects'
    target_table  TEXT NOT NULL,
    form_mode     TEXT NOT NULL DEFAULT 'new', -- 'existing' (extends a built-in form) | 'new'
    layout_json   JSONB NOT NULL DEFAULT '{"fields": []}'::jsonb,
    is_published  BOOLEAN NOT NULL DEFAULT FALSE,
    created_by    TEXT,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (tenant_id, target_page, form_name)
);

CREATE TABLE IF NOT EXISTS ll_tenant_custom_records (
    record_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     TEXT NOT NULL,
    table_name    TEXT NOT NULL,
    record_data   JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_by    TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_custom_records_tenant_table ON ll_tenant_custom_records (tenant_id, table_name);

-- Custom columns on core tables are stored in each row's custom_data JSONB.
DO $$
DECLARE t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY['ll_projects','ll_opportunities','ll_allocations','ll_users','ll_expenses',
                             'll_tasks','ll_invoices','ll_clients','ll_subcontractors','ll_employee_profiles']
    LOOP
        IF to_regclass(t) IS NOT NULL THEN
            EXECUTE format('ALTER TABLE %I ADD COLUMN IF NOT EXISTS custom_data JSONB DEFAULT ''{}''::jsonb', t);
        END IF;
    END LOOP;
END $$;
