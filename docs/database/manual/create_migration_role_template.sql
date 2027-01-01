-- MANUAL TEMPLATE (DO NOT ADD TO migration_manifest.json)
-- Provision a dedicated restricted migration role on Neon validation.
-- Execute once as neondb_owner ONLY after explicit authorization.
--
-- Replace <STRONG_RANDOM_PASSWORD> with a generated secret stored ONLY in
-- LOOMSTACK_VALIDATION_PROVISION_DATABASE_URL (never commit passwords!).

CREATE ROLE loomstack_migrator LOGIN PASSWORD '<STRONG_RANDOM_PASSWORD>'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;

GRANT USAGE, CREATE ON SCHEMA public TO loomstack_migrator;
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO loomstack_migrator;
GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public TO loomstack_migrator;
GRANT ALL PRIVILEGES ON ALL FUNCTIONS IN SCHEMA public TO loomstack_migrator;

-- If new tables are created by neondb_owner or loomstack_migrator, keep loomstack_app least-privilege.
ALTER DEFAULT PRIVILEGES FOR ROLE loomstack_migrator IN SCHEMA public
  REVOKE ALL ON TABLES FROM PUBLIC;
ALTER DEFAULT PRIVILEGES FOR ROLE loomstack_migrator IN SCHEMA public
  REVOKE ALL ON FUNCTIONS FROM PUBLIC;

-- After creating loomstack_migrator:
--   1. Store its connection string in LOOMSTACK_VALIDATION_PROVISION_DATABASE_URL
--   2. Run dry-run first:
--      python backend/scripts/migration_runner.py dry-run --only 20270101_operational_security_hardening 20270101_customer_portal_onboarding 20270101_provisional_policies_and_audit
--   3. Apply only after reviewing dry-run output:
--      python backend/scripts/migration_runner.py apply --only 20270101_operational_security_hardening 20270101_customer_portal_onboarding 20270101_provisional_policies_and_audit
