# Local security test results

## Scope

This report covers mocked/unit security tests only. No Neon integration run is enabled by
default. Real PostgreSQL tests are explicitly gated by
`LOOMSTACK_RUN_POSTGRES_INTEGRATION=1` and are skipped without that opt-in.

## Mocked security coverage

- Missing and invalid authenticators
- Separate internal and customer authenticators
- Inactive, suspended, revoked, deactivated and missing user statuses
- Revoked company and customer memberships
- Unauthorized company and customer-account access
- Cross-company and cross-customer context rejection
- Role/permission denial and approval
- Missing transaction context
- Commit/rollback context cleanup
- Protected connection use
- Pooled-connection context reset using mocked connection state
- Migration URL, project, branch, database and role rejection

## Neon integration guard

Real PostgreSQL tests do not run by default and must not use a generic application
`DATABASE_URL`. `tests/test_postgres_security_integration.py` is skipped unless
`LOOMSTACK_RUN_POSTGRES_INTEGRATION=1` and `LOOMSTACK_VALIDATION_DATABASE_URL` is
configured. It must additionally pass the live validation project, branch, database and
restricted runtime-role assertions before any test query.

## Asymmetric verification

Transaction-local GUC values are not authenticated claims. A holder of the runtime
database credential can set caller-provided transaction settings in PostgreSQL. This
implementation does not claim database-identity isolation, HMAC, custom cryptography,
or asymmetric verification. Those remain blocked until an approved Neon-compatible
verifier or trusted verification gateway is available.
