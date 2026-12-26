-- Certus Row-Level Security policies (PostgreSQL).
--
-- Every tenant table restricts access to rows whose org_id equals the
-- request-scoped app.tenant_id session GUC (set per request by
-- app.api.deps.get_tenant_id). Unset/junk GUC reads as NULL, so a
-- misconfigured connection sees zero rows instead of leaking. The
-- organizations table matches on its own id. This is the database-level
-- half of the tenant boundary; the repository layer (db/repository.py)
-- enforces the same rule locally for SQLite dev and as
-- belt-and-suspenders everywhere.

-- These statements are applied automatically by migration 0001 when on
-- PostgreSQL; owners bypass RLS by design, so enforcement is proven with
-- a dedicated NON-OWNER role (tests/ws3 + ws4 provision certus_rls_test /
-- certus_gdpr_nonowner). This file is the reviewable reference.

-- organizations: the tenant itself (match on id)
ALTER TABLE organizations ENABLE ROW LEVEL SECURITY;
CREATE POLICY org_isolation ON organizations
  USING (id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END))
  WITH CHECK (id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END));

-- `users` deliberately has NO RLS policy: login lookups must cross
-- tenants; identity resolution happens in the application layer.

ALTER TABLE suppliers ENABLE ROW LEVEL SECURITY;
CREATE POLICY org_isolation ON suppliers
  USING (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END))
  WITH CHECK (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END));

ALTER TABLE tenders ENABLE ROW LEVEL SECURITY;
CREATE POLICY org_isolation ON tenders
  USING (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END))
  WITH CHECK (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END));

ALTER TABLE pipelines ENABLE ROW LEVEL SECURITY;
CREATE POLICY org_isolation ON pipelines
  USING (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END))
  WITH CHECK (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END));

ALTER TABLE trade_packages ENABLE ROW LEVEL SECURITY;
CREATE POLICY org_isolation ON trade_packages
  USING (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END))
  WITH CHECK (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END));

ALTER TABLE price_requests ENABLE ROW LEVEL SECURITY;
CREATE POLICY org_isolation ON price_requests
  USING (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END))
  WITH CHECK (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END));

ALTER TABLE supplier_quotes ENABLE ROW LEVEL SECURITY;
CREATE POLICY org_isolation ON supplier_quotes
  USING (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END))
  WITH CHECK (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END));

ALTER TABLE priced_lvs ENABLE ROW LEVEL SECURITY;
CREATE POLICY org_isolation ON priced_lvs
  USING (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END))
  WITH CHECK (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END));

ALTER TABLE compliance_reports ENABLE ROW LEVEL SECURITY;
CREATE POLICY org_isolation ON compliance_reports
  USING (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END))
  WITH CHECK (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END));

ALTER TABLE export_records ENABLE ROW LEVEL SECURITY;
CREATE POLICY org_isolation ON export_records
  USING (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END))
  WITH CHECK (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END));

ALTER TABLE audit_log ENABLE ROW LEVEL SECURITY;
CREATE POLICY org_isolation ON audit_log
  USING (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END))
  WITH CHECK (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END));

ALTER TABLE dataset_artifacts ENABLE ROW LEVEL SECURITY;
CREATE POLICY org_isolation ON dataset_artifacts
  USING (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END))
  WITH CHECK (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END));

-- ---------------------------------------------------------------------------
-- ARCHITECTURE_v3.1 skeleton (migration 0009): facilities / vault /
-- pricing_events are tenant data; regulations + regulation_classes are
-- GLOBAL curated reference data and deliberately have NO org_id / NO RLS.
-- ---------------------------------------------------------------------------

ALTER TABLE facilities ENABLE ROW LEVEL SECURITY;
CREATE POLICY org_isolation ON facilities
  USING (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END))
  WITH CHECK (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END));

ALTER TABLE vault_records ENABLE ROW LEVEL SECURITY;
CREATE POLICY org_isolation ON vault_records
  USING (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END))
  WITH CHECK (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END));

ALTER TABLE vault_feedback ENABLE ROW LEVEL SECURITY;
CREATE POLICY org_isolation ON vault_feedback
  USING (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END))
  WITH CHECK (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END));

ALTER TABLE pricing_events ENABLE ROW LEVEL SECURITY;
CREATE POLICY org_isolation ON pricing_events
  USING (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END))
  WITH CHECK (org_id = (CASE WHEN current_setting('app.tenant_id', true) ~* '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN current_setting('app.tenant_id', true)::uuid ELSE NULL END));
