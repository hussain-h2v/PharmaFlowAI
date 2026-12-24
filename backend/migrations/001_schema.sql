-- PharmaFlow schema. Runs as the owner role; the API connects as the
-- restricted role :app_role, which cannot bypass row-level security.

-- Two tables hold ids only and sit outside tenant isolation on purpose:
-- login must find a tenant before a tenant context exists, and the agent
-- queue is shared between tenants. Neither carries business data.
CREATE TABLE tenant_directory (
  slug text PRIMARY KEY CHECK (slug ~ '^[a-z0-9][a-z0-9-]{1,40}$'),
  tenant_id uuid NOT NULL UNIQUE
);

CREATE TABLE tenant (
  tenant_id uuid PRIMARY KEY,
  name text NOT NULL,
  timezone text NOT NULL DEFAULT 'Asia/Kolkata',
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE app_user (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenant,
  email text NOT NULL CHECK (email = lower(email)),
  name text NOT NULL,
  role text NOT NULL CHECK (role IN ('owner','operations','finance','warehouse','admin')),
  password_hash text NOT NULL,
  active boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, email)
);

CREATE TABLE policy_version (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenant,
  version int NOT NULL,
  rules jsonb NOT NULL,
  created_by uuid,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, version),
  FOREIGN KEY (tenant_id, created_by) REFERENCES app_user (tenant_id, id)
);

CREATE TABLE warehouse (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenant,
  code text NOT NULL,
  name text NOT NULL,
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, code)
);

-- Codes are the only record text an LLM ever sees, so their alphabet is
-- restricted here: no spaces means no sentences.
CREATE DOMAIN record_code AS text CHECK (VALUE ~ '^[A-Za-z0-9][A-Za-z0-9._/-]{0,39}$');

CREATE TABLE product (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenant,
  sku record_code NOT NULL,
  name text NOT NULL,
  formulation text NOT NULL DEFAULT '',
  strength text NOT NULL DEFAULT '',
  unit text NOT NULL DEFAULT 'strip',
  hsn text NOT NULL DEFAULT '',
  gst_rate numeric(5,2) NOT NULL DEFAULT 0 CHECK (gst_rate BETWEEN 0 AND 100),
  unit_price numeric(12,2) NOT NULL CHECK (unit_price >= 0),
  reorder_level int NOT NULL DEFAULT 0 CHECK (reorder_level >= 0),
  controlled boolean NOT NULL DEFAULT false,
  active boolean NOT NULL DEFAULT true,
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, sku)
);

-- on_hand and reserved are maintained only by the triggers below. The CHECK
-- makes overselling impossible at the database, whatever the caller does.
CREATE TABLE batch (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenant,
  product_id uuid NOT NULL,
  warehouse_id uuid NOT NULL,
  batch_no record_code NOT NULL,
  expiry date NOT NULL,
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','quarantined')),
  on_hand int NOT NULL DEFAULT 0,
  reserved int NOT NULL DEFAULT 0,
  created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT batch_no_oversell CHECK (reserved >= 0 AND on_hand >= reserved),
  UNIQUE (tenant_id, id, product_id),
  UNIQUE (tenant_id, product_id, warehouse_id, batch_no),
  FOREIGN KEY (tenant_id, product_id) REFERENCES product (tenant_id, id),
  FOREIGN KEY (tenant_id, warehouse_id) REFERENCES warehouse (tenant_id, id)
);

CREATE TABLE party (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenant,
  kind text NOT NULL CHECK (kind IN ('customer','supplier')),
  code record_code NOT NULL,
  name text NOT NULL,
  phone text NOT NULL DEFAULT '',
  gstin text NOT NULL DEFAULT '',
  licence_no text NOT NULL DEFAULT '',
  licence_expiry date,
  payment_terms_days int NOT NULL DEFAULT 30 CHECK (payment_terms_days BETWEEN 0 AND 365),
  credit_limit numeric(14,2) NOT NULL DEFAULT 0 CHECK (credit_limit >= 0),
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','on_hold')),
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, kind, code)
);

CREATE TABLE counter (
  tenant_id uuid NOT NULL REFERENCES tenant,
  name text NOT NULL,
  value bigint NOT NULL,
  PRIMARY KEY (tenant_id, name)
);

CREATE TABLE sales_order (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenant,
  order_no record_code NOT NULL,
  customer_id uuid NOT NULL,
  state text NOT NULL DEFAULT 'pending_review' CHECK (state IN
    ('pending_review','awaiting_approval','manual_review','reserved','picking',
     'dispatched','exception','rejected','cancelled')),
  note text NOT NULL DEFAULT '',
  exception_reason text NOT NULL DEFAULT '',
  created_by uuid NOT NULL,
  correlation_id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, order_no),
  FOREIGN KEY (tenant_id, customer_id) REFERENCES party (tenant_id, id),
  FOREIGN KEY (tenant_id, created_by) REFERENCES app_user (tenant_id, id)
);
CREATE INDEX ON sales_order (tenant_id, state, created_at DESC);
CREATE INDEX ON sales_order (tenant_id, customer_id);

CREATE TABLE order_line (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenant,
  order_id uuid NOT NULL,
  line_no int NOT NULL,
  product_id uuid NOT NULL,
  requested_qty int NOT NULL CHECK (requested_qty > 0),
  allocated_qty int NOT NULL DEFAULT 0 CHECK (allocated_qty BETWEEN 0 AND requested_qty),
  unit_price numeric(12,2) NOT NULL,
  gst_rate numeric(5,2) NOT NULL,
  UNIQUE (tenant_id, id),
  UNIQUE (order_id, line_no),
  UNIQUE (order_id, product_id),
  FOREIGN KEY (tenant_id, order_id) REFERENCES sales_order (tenant_id, id),
  FOREIGN KEY (tenant_id, product_id) REFERENCES product (tenant_id, id)
);

CREATE TABLE stock_movement (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenant,
  batch_id uuid NOT NULL,
  product_id uuid NOT NULL,
  qty int NOT NULL CHECK (qty <> 0),
  kind text NOT NULL CHECK (kind IN ('receipt','adjustment','dispatch','return','import')),
  reason text NOT NULL CHECK (length(trim(reason)) > 0),
  order_id uuid,
  actor_id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (tenant_id, batch_id, product_id) REFERENCES batch (tenant_id, id, product_id),
  FOREIGN KEY (tenant_id, order_id) REFERENCES sales_order (tenant_id, id),
  FOREIGN KEY (tenant_id, actor_id) REFERENCES app_user (tenant_id, id)
);
CREATE INDEX ON stock_movement (tenant_id, batch_id, id DESC);

CREATE TABLE reservation (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenant,
  order_id uuid NOT NULL,
  line_id uuid NOT NULL,
  batch_id uuid NOT NULL,
  product_id uuid NOT NULL,
  qty int NOT NULL CHECK (qty > 0),
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','consumed','released')),
  created_at timestamptz NOT NULL DEFAULT now(),
  closed_at timestamptz,
  FOREIGN KEY (tenant_id, order_id) REFERENCES sales_order (tenant_id, id),
  FOREIGN KEY (tenant_id, line_id) REFERENCES order_line (tenant_id, id),
  FOREIGN KEY (tenant_id, batch_id, product_id) REFERENCES batch (tenant_id, id, product_id)
);
CREATE INDEX ON reservation (tenant_id, order_id);
CREATE INDEX ON reservation (tenant_id, batch_id) WHERE status = 'active';

CREATE TABLE invoice (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenant,
  customer_id uuid NOT NULL,
  invoice_no record_code NOT NULL,
  invoice_date date NOT NULL,
  due_date date NOT NULL CHECK (due_date >= invoice_date),
  amount numeric(14,2) NOT NULL CHECK (amount > 0),
  order_id uuid,
  source text NOT NULL DEFAULT 'manual' CHECK (source IN ('manual','import')),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, invoice_no),
  FOREIGN KEY (tenant_id, customer_id) REFERENCES party (tenant_id, id),
  FOREIGN KEY (tenant_id, order_id) REFERENCES sales_order (tenant_id, id)
);
CREATE INDEX ON invoice (tenant_id, customer_id);

CREATE TABLE invoice_entry (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenant,
  invoice_id uuid NOT NULL,
  kind text NOT NULL CHECK (kind IN ('payment','credit_note','import')),
  amount numeric(14,2) NOT NULL CHECK (amount > 0),
  reference text NOT NULL DEFAULT '',
  actor_id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (tenant_id, invoice_id) REFERENCES invoice (tenant_id, id),
  FOREIGN KEY (tenant_id, actor_id) REFERENCES app_user (tenant_id, id)
);
CREATE INDEX ON invoice_entry (tenant_id, invoice_id);

CREATE VIEW receivable WITH (security_invoker = true) AS
  SELECT i.*, i.amount - coalesce((SELECT sum(e.amount) FROM invoice_entry e
                                   WHERE e.tenant_id = i.tenant_id AND e.invoice_id = i.id), 0) AS outstanding
  FROM invoice i;

CREATE TABLE agent_run (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenant,
  order_id uuid NOT NULL,
  status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','succeeded','failed','cancelled')),
  attempts int NOT NULL DEFAULT 0,
  model_version text NOT NULL DEFAULT '',
  tokens_in int NOT NULL DEFAULT 0,
  tokens_out int NOT NULL DEFAULT 0,
  error text NOT NULL DEFAULT '',
  correlation_id uuid NOT NULL,
  queued_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz,
  UNIQUE (tenant_id, id),
  FOREIGN KEY (tenant_id, order_id) REFERENCES sales_order (tenant_id, id)
);
CREATE INDEX ON agent_run (tenant_id, order_id);

CREATE TABLE agent_job (
  run_id uuid PRIMARY KEY REFERENCES agent_run,
  tenant_id uuid NOT NULL,
  attempts int NOT NULL DEFAULT 0,
  lease_until timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE agent_tool_call (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenant,
  run_id uuid NOT NULL,
  agent text NOT NULL,
  tool text NOT NULL,
  outcome text NOT NULL,
  latency_ms int NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (tenant_id, run_id) REFERENCES agent_run (tenant_id, id)
);
CREATE INDEX ON agent_tool_call (tenant_id, run_id);

CREATE TABLE recommendation (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenant,
  order_id uuid NOT NULL,
  run_id uuid,
  source text NOT NULL CHECK (source IN ('agent','rules')),
  action text NOT NULL CHECK (action IN ('reserve_full','reserve_partial','manual_review')),
  assessment jsonb NOT NULL,
  findings jsonb NOT NULL,
  summary text NOT NULL,
  summary_source text NOT NULL CHECK (summary_source IN ('model','template')),
  fingerprint text NOT NULL,
  policy_version int NOT NULL,
  status text NOT NULL DEFAULT 'open' CHECK (status IN ('open','superseded','decided')),
  expires_at timestamptz NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id),
  FOREIGN KEY (tenant_id, order_id) REFERENCES sales_order (tenant_id, id),
  FOREIGN KEY (tenant_id, run_id) REFERENCES agent_run (tenant_id, id)
);
CREATE UNIQUE INDEX one_open_recommendation ON recommendation (order_id) WHERE status = 'open';

CREATE TABLE approval (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenant,
  recommendation_id uuid NOT NULL UNIQUE,
  order_id uuid NOT NULL,
  approver_id uuid NOT NULL,
  decision text NOT NULL CHECK (decision IN ('approved','edited','rejected')),
  reason text NOT NULL DEFAULT '',
  result jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (tenant_id, recommendation_id) REFERENCES recommendation (tenant_id, id),
  FOREIGN KEY (tenant_id, order_id) REFERENCES sales_order (tenant_id, id),
  FOREIGN KEY (tenant_id, approver_id) REFERENCES app_user (tenant_id, id)
);

CREATE TABLE audit_event (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenant,
  actor_type text NOT NULL CHECK (actor_type IN ('user','agent','system')),
  actor_id uuid,
  actor_label text NOT NULL,
  action text NOT NULL,
  entity_type text NOT NULL,
  entity_id text NOT NULL,
  before jsonb,
  after jsonb,
  correlation_id uuid NOT NULL,
  request_id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON audit_event (tenant_id, id DESC);
CREATE INDEX ON audit_event (tenant_id, correlation_id);

CREATE TABLE integration_connection (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenant,
  source_system text NOT NULL,
  entity text NOT NULL CHECK (entity IN ('products','batches','customers','invoices')),
  mapping jsonb NOT NULL,
  sync_watermark timestamptz,
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, source_system, entity)
);

CREATE TABLE import_run (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenant,
  connection_id uuid NOT NULL,
  filename text NOT NULL,
  result jsonb NOT NULL,
  actor_id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (tenant_id, connection_id) REFERENCES integration_connection (tenant_id, id)
);

CREATE TABLE idempotency_key (
  tenant_id uuid NOT NULL REFERENCES tenant,
  actor_id uuid NOT NULL,
  scope text NOT NULL,
  key text NOT NULL CHECK (length(key) BETWEEN 8 AND 200),
  request_hash text NOT NULL,
  status int,
  response jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, actor_id, scope, key)
);

-- Stock balances follow the ledger ------------------------------------------
-- SECURITY DEFINER because the app role has no UPDATE on these columns. Row
-- security still applies inside: it is FORCEd on the owner as well.
CREATE FUNCTION apply_movement() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public AS $$
BEGIN
  UPDATE batch SET on_hand = on_hand + NEW.qty WHERE id = NEW.batch_id AND tenant_id = NEW.tenant_id;
  IF NOT FOUND THEN RAISE EXCEPTION 'batch not found for movement'; END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER movement_balance AFTER INSERT ON stock_movement
  FOR EACH ROW EXECUTE FUNCTION apply_movement();

CREATE FUNCTION apply_reservation() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public AS $$
DECLARE delta int;
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.status <> 'active' THEN RAISE EXCEPTION 'a reservation starts active'; END IF;
    delta := NEW.qty;
  ELSE
    IF OLD.status <> 'active' OR NEW.status = 'active' THEN
      RAISE EXCEPTION 'a reservation closes once';
    END IF;
    delta := -OLD.qty;
  END IF;
  UPDATE batch SET reserved = reserved + delta WHERE id = NEW.batch_id AND tenant_id = NEW.tenant_id;
  IF NOT FOUND THEN RAISE EXCEPTION 'batch not found for reservation'; END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER reservation_balance AFTER INSERT OR UPDATE ON reservation
  FOR EACH ROW EXECUTE FUNCTION apply_reservation();

CREATE FUNCTION forbid_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION '% is append-only', TG_TABLE_NAME; END $$;

-- Isolation and grants -------------------------------------------------------
DO $$
DECLARE t text;
BEGIN
  FOR t IN SELECT c.table_name FROM information_schema.columns c
           JOIN information_schema.tables b USING (table_schema, table_name)
           WHERE c.table_schema = 'public' AND c.column_name = 'tenant_id' AND b.table_type = 'BASE TABLE'
             AND c.table_name NOT IN ('tenant_directory','agent_job') LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format($p$CREATE POLICY tenant_isolation ON %I
      USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
      WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)$p$, t);
  END LOOP;
  FOREACH t IN ARRAY ARRAY['stock_movement','invoice','invoice_entry','approval','audit_event','policy_version','agent_tool_call'] LOOP
    EXECUTE format('CREATE TRIGGER append_only BEFORE UPDATE OR DELETE ON %I
                    FOR EACH ROW EXECUTE FUNCTION forbid_change()', t);
  END LOOP;
END $$;

GRANT USAGE ON SCHEMA public TO pharmaflow_app;
GRANT SELECT, INSERT ON ALL TABLES IN SCHEMA public TO pharmaflow_app;
REVOKE INSERT ON tenant, tenant_directory, receivable FROM pharmaflow_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO pharmaflow_app;
GRANT UPDATE (name, role, active, password_hash) ON app_user TO pharmaflow_app;
GRANT UPDATE (name, formulation, strength, unit, hsn, gst_rate, unit_price, reorder_level, controlled, active) ON product TO pharmaflow_app;
GRANT UPDATE (status) ON batch TO pharmaflow_app;
GRANT UPDATE (name, phone, gstin, licence_no, licence_expiry, payment_terms_days, credit_limit, status) ON party TO pharmaflow_app;
GRANT UPDATE (value) ON counter TO pharmaflow_app;
GRANT UPDATE (state, exception_reason, updated_at) ON sales_order TO pharmaflow_app;
GRANT UPDATE (allocated_qty) ON order_line TO pharmaflow_app;
GRANT UPDATE (status, closed_at) ON reservation TO pharmaflow_app;
GRANT UPDATE (status, attempts, model_version, tokens_in, tokens_out, error, finished_at) ON agent_run TO pharmaflow_app;
GRANT UPDATE (attempts, lease_until), DELETE ON agent_job TO pharmaflow_app;
GRANT UPDATE (status) ON recommendation TO pharmaflow_app;
GRANT UPDATE (mapping, sync_watermark) ON integration_connection TO pharmaflow_app;
GRANT UPDATE (status, response) ON idempotency_key TO pharmaflow_app;
