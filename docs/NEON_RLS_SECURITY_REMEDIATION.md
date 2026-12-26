# Neon RLS security remediation

## Scope and current status

Target: project `round-sunset-88148264`, branch `loomstack-rls-validation`
(`br-wandering-bar-bio3699x`), database `neondb`.

The branch was re-identified through Neon before this work. The previously
configured connection authenticated as `neondb_owner`, which has `BYPASSRLS`;
it was rejected by the test harness. The current `backend/.env` URL has since
been changed and verified read-only as `loomstack_app` on the target branch.
The existing `loomstack_app` role is login-enabled, non-superuser,
does not have `BYPASSRLS`, has no inherited memberships, and owns no public
objects. Existing CONNECT, public USAGE, and required SELECT grants are present.
The migration draft does not alter role memberships or table grants.

Before the migration, `company` had a membership-scoped SELECT policy using
forgeable `loomstack.user_id` and `loomstack.company_id` settings, and
`customer_company_account` had RLS enabled but no policies. The live audit also
found no policies on `customer_portal_membership` or `customer_identity`.

After approval, the SQL was applied transactionally to the validation branch
only. No role or membership was changed and no business row was inserted,
updated, or deleted. The migration's function EXECUTE grant to `loomstack_app`
was applied as written. The configured `neondb_owner` role was used only by the
Neon migration connector; it was not used for RLS tests.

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
database key table. The app environment now contains a valid key, but Neon
currently reports zero active private database keys. Signed-context policies
therefore still fail closed. Do not put the key into SQL, a migration literal,
test fixture, or log. Key rotation needs an overlap plan and must not delete the
previous key until old signed transactions expire.

Direct holders of `loomstack_app` cannot create a valid signature with only
database credentials. The function is SECURITY DEFINER with a fixed search
path and reads the key table; PUBLIC and the application role have no table
access. It is granted only function execution to `loomstack_app`. This does
not defend against compromise of the Flask signing secret, database owner, or
the secret manager. Avoid logging signed payloads and signatures.

### Provision the key on the validation branch

The app URL must remain `loomstack_app` for tests. For the one-time database
insert, set `LOOMSTACK_VALIDATION_PROVISION_DATABASE_URL` privately in
`backend/.env` to a privileged connection for the exact validation branch.
Do not paste either value into chat or a SQL editor. Then run from `backend`:

```powershell
.\.venv\Scripts\python.exe scripts\provision_context_signing_key.py
```

The script checks project, branch, and database identity, requires INSERT
privilege on the private key table, and uses a bound parameter. It inserts only
when there is no active key; it is idempotent for the same key and refuses to
replace a different active key. It never prints the connection string or key.
The privileged URL is used only by this script, never by the integration test
runner.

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

The exact applied SQL is
[`20261226_signed_context_customer_rls.sql`](../backend/migrations/drafts/20261226_signed_context_customer_rls.sql).
It installs `pgcrypto`, creates a private schema and key table, creates a
fail-closed verifier, gates existing GUC policies, forces RLS on the customer
portal membership/account/identity tables, and adds the policies above. The
SQL was applied in one Neon transaction (23 statements) on
`br-wandering-bar-bio3699x`. The migration does not insert a key or business
fixture rows. It was not recorded in Alembic or `schema_migrations`; migration
tracking remains inconsistent and this applied SQL must be reconciled into the
authoritative chain before any further migration.

Read-only post-apply checks confirmed 36 `loomstack_app` policies reference the
signed verifier, the account/identity/portal tables have forced RLS, and the
verifier returns false for an empty or forged context. `loomstack_app` remains
non-superuser and `BYPASSRLS=false`. The active key count is zero. Consequently,
the policies currently fail closed and deny protected rows until the same
signing key is provisioned to the app secret store and private database table.
The app role has neither USAGE on the private schema nor SELECT on that table;
it can execute only the verifier. Do not apply this draft to
`loomstack-development` or production.

The current `customer_company_account_internal_insert` and
`customer_identity_internal_insert` checks require active company membership
but do not also require active tenant membership. The app role currently has
no INSERT grant on these tables, so this is not presently an available insert
path. A follow-up least-privilege policy amendment should add the tenant check
before any future grant enables those writes. The proposed amendment is
[`20261226_signed_context_tenant_write_scope.sql`](../backend/migrations/drafts/20261226_signed_context_tenant_write_scope.sql).
It has not been applied and needs separate approval.

## Test status

| Check | Result |
|---|---|
| Validation branch identity | PASSED (project, branch ID, and database verified before and after migration) |
| Restricted role properties | PASSED (`loomstack_app`: login, non-superuser, `BYPASSRLS=false`) |
| Signed policy gate | PASSED (36 app policies reference verifier; forged GUC/signature rejected; empty context invalid) |
| No-context company/account access | PASSED through `loomstack_app` (both visible row counts were zero) |
| Customer account and portal RLS flags | PASSED (enabled and forced on account, identity, and portal membership tables) |
| Configured backend URL runtime role | PASSED (read-only check: `loomstack_app`, target branch, non-superuser, `BYPASSRLS=false`) |
| Signed-context and integration-gate local tests | PASSED (8 passed; 7 live tests explicitly skipped) |
| Seven Neon integration tests | SKIPPED by opt-in gate; local key is set but no active DB key or fixture IDs |
| Positive company/customer isolation | NOT VERIFIED; no synthetic fixtures and no active DB signing key |
| Full backend suite | PASSED (121 passed, 7 skipped) |
| Full Ruff | PASSED |
