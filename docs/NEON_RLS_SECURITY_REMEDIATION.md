# Neon RLS security remediation

## Scope and current status

Target: project `round-sunset-88148264`, branch `loomstack-rls-validation`
(`br-wandering-bar-bio3699x`), database `neondb`.

The branch was re-identified through Neon before this work. Read-only catalog
inspection found that the repository's configured connection authenticates as
`neondb_owner`, which has `BYPASSRLS`; it is therefore rejected by the test
harness. The existing `loomstack_app` role is login-enabled, non-superuser,
does not have `BYPASSRLS`, has no inherited memberships, and owns no public
objects. Existing CONNECT, public USAGE, and required SELECT grants are present.
The migration draft does not alter role memberships or table grants.

`company` has a membership-scoped SELECT policy. Its membership authorization
uses `loomstack.user_id` and `loomstack.company_id`, which any holder of the
database role can currently set. `customer_company_account` has RLS enabled but
no policies, so it is default-denied. The live audit also found no policies on
`customer_portal_membership` or `customer_identity`; existing login/bootstrap
queries against similarly protected tables must be exercised after policy
changes before application rollout.

The draft migration is **not applied**. No database object, policy, role, grant,
or business row was modified in this work. RLS isolation has not been verified.

## Customer account policy design

The `customer_company_account` row has both `company_id` and
`customer_identity_id`; `(company_id, customer_identity_id)` is unique. Access
is therefore checked against a signed selected company and active membership.
The draft defines:

- Internal SELECT, INSERT, and UPDATE only for the selected company and an
  active `user_company_access` membership. SELECT additionally checks active
  tenant membership through the company relationship.
- Customer SELECT only for the signed customer account, selected company, and
  active, non-revoked `customer_portal_membership` for the signed user.
- No customer INSERT, UPDATE, or DELETE policy. No DELETE policy for internal
  users. PostgreSQL consequently denies those operations to `loomstack_app`.
- `customer_identity` internal SELECT only when linked to an account in the
  selected company. Its INSERT policy requires active membership. The shared
  identity itself is not made directly customer-readable.
- A customer portal membership SELECT policy scoped to the signed customer
  user and selected account. It is needed to evaluate the account policy.

PostgreSQL combines permissive policies with OR, so the draft explicitly gates
every existing `loomstack_app` policy whose expressions reference a
`loomstack.*` GUC with `loomstack_context_is_valid()`. This prevents a policy
that still trusts raw GUC values from becoming an alternate access path.

## Signed transaction context

Flask authenticates the request with the configured server-side request
authenticator, validates the active user and company/customer membership, then
sets transaction-local context on the same database connection. The new Python
signer produces canonical JSON claims authenticated by HMAC-SHA256. Claims bind
user, tenant, company, customer account, principal type, backend PID, issue and
expiry times, and a random nonce. The SQL verifier checks the signature, the
same live backend PID, a 120-second maximum lifetime, and equality with every
context GUC. It fails closed on malformed or invalid values.

The key must be URL-safe base64 for at least 32 random bytes, provisioned
outside Git and stored in the deployment secret manager and the private
database key table. The current environment has no configured
`DATABASE_CONTEXT_SIGNING_KEY`. Applying the draft before securely provisioning
the same key on both sides would make all signed-context policies deny access.
Do not put the key into the SQL file, a migration literal, test fixture, or log.
Key rotation needs an overlap plan and must not delete the previous key until
old signed transactions expire.

Direct holders of `loomstack_app` cannot create a valid signature with only
database credentials. The function is SECURITY DEFINER with a fixed search
path and reads the key table; PUBLIC and the application role have no table
access. It is granted only function execution to `loomstack_app`. This does
not defend against compromise of the Flask signing secret, database owner, or
the secret manager. Avoid logging signed payloads and signatures.

## Integration test gates and synthetic fixtures

Seven Neon tests are explicitly opt-in with
`LOOMSTACK_RUN_POSTGRES_INTEGRATION=1`. Enabling them requires a URL whose
username is exactly `loomstack_app`, a signing key, and all fixture values.
The URL target is checked before test queries. Missing setup is a pytest usage
error; it is not converted to a green skipped test.

There are four fixture-backed tests, but eleven UUID environment values (not
four IDs):

| Group | Required environment values | Relationships to create |
|---|---|---|
| Active company | `LOOMSTACK_RLS_TEST_USER_ID`, `...TENANT_ID`, `...COMPANY_ID`, `...OTHER_COMPANY_ID` | One synthetic active tenant, two synthetic companies in the appropriate authorized/unauthorized scope, and active user-company plus tenant-user membership for the first company. |
| Revoked company | `...REVOKED_COMPANY_USER_ID`, `...REVOKED_COMPANY_TENANT_ID`, `...REVOKED_COMPANY_ID` | Synthetic user, tenant and company with revoked or inactive membership. |
| Customer accounts | `...ACCOUNT_ID`, `...OTHER_ACCOUNT_ID` (also uses active user, tenant, company and other-company IDs above) | Two synthetic accounts and customer identities, with only the first linked to an active synthetic portal membership for the active user. The second must be in the same company to test account isolation; `OTHER_COMPANY_ID` is used for company-GUC forgery. |
| Revoked customer | `...REVOKED_USER_ID`, `...REVOKED_ACCOUNT_ID` (also uses tenant and company IDs above) | Synthetic account and portal membership that is revoked or inactive. |

The exact table columns and FK order must be read from the validation branch
before creating fixtures. Create only rows carrying a unique test marker and
fresh UUIDs. Confirm that all candidate IDs are absent before insertion. Do not
reuse real customer, user, company, invoice, payment, or financial records.
Cleanup may delete only rows created by this fixture run, identified by its
marker and exact UUID allowlist, in reverse FK order, after confirming no
business row references them. If cleanup cannot prove ownership and scope,
leave the synthetic rows for review. No fixture rows have been created yet.

## SQL approval and rollout

The exact review draft is
[`20261226_signed_context_customer_rls.sql`](../backend/migrations/drafts/20261226_signed_context_customer_rls.sql).
It installs `pgcrypto`, creates a private schema and key table, creates a
fail-closed verifier, gates existing GUC policies, forces RLS on the customer
portal membership/account/identity tables, and adds the policies above. The
SQL has not been executed. The migration does not insert a key or business
fixture rows.

Before database application, review the draft against the live policy
definitions and run it on the validation branch only. Verify the migration
returns successfully, inspect all changed policies, prove the application role
cannot read the private key, then set up the signed-key secret and synthetic
fixtures. Run tests only through the restricted app role. Do not apply this
draft to `loomstack-development` or production.

## Test status

| Check | Result |
|---|---|
| Validation branch identity | PASSED (read-only Neon branch lookup) |
| Restricted role catalog properties | PASSED (read-only audit: non-superuser, no BYPASSRLS, no inherited membership) |
| Configured URL runtime role | FAILED for integration use (`neondb_owner`, BYPASSRLS) |
| Signed-context and integration-gate local tests | PASSED (8 passed; 7 live tests explicitly skipped) |
| Seven Neon integration tests | NOT RUN; configured URL is owner/BYPASSRLS, no signer key, and no fixture IDs |
| Policy application / company isolation | NOT VERIFIED; migration is unapplied |
| Full backend suite | PASSED (121 passed, 7 skipped) |
| Full Ruff | PASSED |
