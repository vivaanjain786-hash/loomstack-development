# Backend security architecture

## Authentication interface

The authentication boundary is implemented through explicit internal and customer
authenticator configuration keys:

- `INTERNAL_AUTHENTICATOR` for internal-company requests.
- `CUSTOMER_AUTHENTICATOR` for customer-portal requests.
- `AUTHENTICATE_REQUEST` remains supported as a legacy internal authenticator fallback.

An authenticator returns an application user identity only. It must be implemented by
the trusted authentication provider; request headers, query parameters, JSON fields,
route values, tenant IDs, company IDs and customer-account IDs are never accepted as
the authenticated identity. The parsed identity must be a UUID and is bound to the
selected principal type. Internal and customer authentication are not interchangeable.

The database `app_user.status` must be exactly `ACTIVE`. Invited, suspended, revoked,
deactivated, inactive, missing and unknown statuses deny access. Company membership
must be active and `revoked_at IS NULL`; customer membership must be active,
non-revoked, and associated with an active account, portal and company.

## Transaction context and unresolved identity verification

The request context starts in a database transaction and sets `loomstack.user_id`
first. Internal selectors are resolved after that bootstrap user context. Customer
account membership determines its associated company and optional tenant path.
Transaction-local settings are cleared on commit/rollback and the connection is
closed in `finally`.

This remains an application-context model, not an authenticated database claim.
PostgreSQL custom GUCs are caller-settable by a session holding the runtime database
credential. Asymmetric verification is unresolved. Do not implement HMAC or custom
cryptography as a substitute. Database-level isolation must not be claimed until the
verifier dependency is approved and actual PostgreSQL tests demonstrate it.

## Current application architecture

The Flask app is created by `app.create_app`. SQLAlchemy Core is used through one
lazy, pooled `Engine` stored in `app.extensions`; there is currently no ORM
`Session`, authentication module, business API blueprint, or mapped model
metadata. The health blueprint is the only existing API. Alembic has
`target_metadata = None` and the repository intentionally does not generate
database schema from guessed models.

The latest read-only Neon connector inspection on 2026-12-26 found 84 RLS-enabled
public tables, no forced RLS, and 29 policies across 25 tables. 59 tables have no
policy. The runtime role is a non-superuser and non-`BYPASSRLS` login. The current
validation schema includes `tenant` and `tenant_user_access` and `company.tenant_id`;
the earlier checked-in inventory and tenant statements below are stale. See
`docs/NEON_RECONCILIATION_REPORT.md` for the live results.

## Authentication flow

Protected view functions use `require_internal_company` or
`require_customer_portal` from `app.security.tenant_context`. Identity is
obtained only by calling the server-side `AUTHENTICATE_REQUEST` callable in
Flask configuration. The backend does not interpret a user ID, token, or
account identity from request headers, query parameters, or JSON. The
authenticator must validate the existing identity provider's credential and
return the associated application `user_id`; it returns `None` for an
unauthenticated request. No authenticator is currently present in this
repository, so protected requests fail closed until the existing provider is
wired into that setting.

The identity must be a UUID and the database `app_user.status` must be
`ACTIVE`. Invited, suspended, deactivated, missing, or otherwise non-active
users are denied.

## Tenant and company membership validation

Internal routes require both tenant and company selectors. Selectors may be
provided as route arguments, query arguments, JSON fields, or `X-Tenant-Id` /
`X-Company-Id` headers, but are only requests to switch context: they are
never treated as authorization. Conflicting selectors are rejected.

The backend checks `user_company_access` for an active, non-revoked row and an
active `company` before setting the company context. Tenant validation is a
server-configured `TENANT_MEMBERSHIP_VALIDATOR` callback receiving the same
connection, authenticated user, requested tenant, and company. It must verify
that the company belongs to that tenant and that the user has active tenant
membership. Missing tenant validation configuration denies access with a
service-unavailable response.

**Integration dependency:** live validation schema includes tenant and tenant
membership records, but their canonical DB-00/ERD-01 definition and the schema
comparison with the parent branch are unresolved. Reconcile the model and live
constraints before enabling tenant routes. No migration or database policy is
created by this implementation.

## Customer portal authorization

Customer portal routes use the separate `require_customer_portal` path; they
do not require or imply internal `user_company_access`. The backend checks the
authenticated active user against an active, non-revoked
`customer_portal_membership`, active `customer_company_account` with an active
portal, and active company. The authorized account determines the company
context; a caller cannot choose a different company for that account.

After membership validation, portal context includes the associated company,
the authorized `loomstack.customer_account_id`, and
`loomstack.principal_type = 'customer'`. Portal handlers must scope all reads
and writes to the validated `SecurityContext.customer_account_id` and must not
expose internal inventory, procurement, sales, or financial access. Internal
context sets `loomstack.principal_type = 'internal'` and an empty
`loomstack.customer_account_id`; internal requests cannot choose either value.
No customer portal route currently exists. RLS must enforce the account
boundary as well as company scope before portal endpoints are added.

## SQLAlchemy transaction and RLS context lifecycle

Protected views authenticate first with `AUTHENTICATE_REQUEST`, obtain one
connection from the shared engine, begin a transaction, and immediately set
`loomstack.user_id` transaction-locally from that trusted identity. This is
necessary for self-scoped bootstrap policies. The backend then checks
`app_user.status = 'ACTIVE'`. Internal requests validate active company access
and tenant membership before setting `loomstack.company_id`; customer requests
validate portal membership and the account/company status before setting
company and customer-account context. Finally it sets the fixed principal type
before calling the handler. Every `set_config` call passes `true` for the
transaction-local flag. The protected handler must use `get_db_connection()`
and must not create another engine connection or session.

Successful responses commit; error responses and raised exceptions roll back.
The connection and request context are removed in a `finally` block. PostgreSQL
clears transaction-local settings on either commit or rollback, preventing
settings from leaking when pooled connections are reused. Routes without a
validated context cannot obtain the protected connection through
`get_db_connection()`.

The application still exposes the shared Engine internally for infrastructure
operations such as the public readiness endpoint. Business routes must use
the security decorators and protected connection helper; no business routes
exist yet. A before-request guard rejects unmarked routes in the `/api/v1/`
namespace; only the health endpoints are public by default. Protected routes
must not return streamed responses because they would outlive the transaction.
If ORM sessions are introduced later, they must be bound to the active
protected connection and transaction rather than opening a separate
connection.

## Roles, permissions, and super administrators

`require_internal_company(..., permission=(module_code, action_code))` checks
the existing `user_role`, `role_permission`, and `permission` tables within the
validated transaction. `require_super_administrator(role_code)` checks a
configured database role code rather than trusting a client-supplied role.
Owner-only permissions are denied unless the trusted server config lists an
authorized role code in `OWNER_ROLE_CODES`.
Customer portal authorization remains separate from these internal roles.

## Connection pooling and runtime role

The lazy engine is constructed at most once per Flask app under a lock; engine
construction does not open a DB connection. `DATABASE_RUNTIME_ROLE` defaults
to `loomstack_app`. The `DATABASE_URL` username must match that exact configured
role, and `neondb_owner` is rejected even if configured. On each newly opened
pooled DBAPI connection, a connect hook verifies `current_user`, `rolcanlogin`,
`rolsuper`, and `rolbypassrls` in `pg_roles`. An unapproved, non-login,
superuser, or BYPASSRLS role prevents use of that connection. Role errors do
not include the URL or credentials. No privileged connection, RLS disablement,
session-scope `SET`, or schema-changing migration is introduced.

## Required database policy and schema dependencies

The following are historical exploratory examples only—not approved policy
design, not applied migrations, and not tested against PostgreSQL. Do not copy
them into the validation migration without re-deriving and reviewing them
against DB-00, ERD-01, and the disposable branch. They illustrate the kinds of
bootstrap predicates that may be needed and use `NULLIF` to avoid UUID-cast
errors for absent or empty settings:

```sql
CREATE POLICY app_user_bootstrap_self_select ON public.app_user
FOR SELECT TO loomstack_app
USING (
  user_id = NULLIF(current_setting('loomstack.user_id', true), '')::uuid
);

CREATE POLICY user_company_access_bootstrap_self_select ON public.user_company_access
FOR SELECT TO loomstack_app
USING (
  user_id = NULLIF(current_setting('loomstack.user_id', true), '')::uuid
  AND access_status = 'ACTIVE'
  AND revoked_at IS NULL
);

CREATE POLICY customer_portal_membership_bootstrap_self_select
ON public.customer_portal_membership
FOR SELECT TO loomstack_app
USING (
  user_id = NULLIF(current_setting('loomstack.user_id', true), '')::uuid
  AND status = 'ACTIVE'
  AND revoked_at IS NULL
);

CREATE POLICY customer_company_account_portal_bootstrap_select
ON public.customer_company_account
FOR SELECT TO loomstack_app
USING (
  EXISTS (
    SELECT 1
    FROM public.customer_portal_membership AS membership
    WHERE membership.customer_account_id = customer_company_account.customer_account_id
      AND membership.user_id =
          NULLIF(current_setting('loomstack.user_id', true), '')::uuid
      AND membership.status = 'ACTIVE'
      AND membership.revoked_at IS NULL
  )
  AND account_status = 'ACTIVE'
  AND portal_status = 'ACTIVE'
);

CREATE POLICY company_bootstrap_authorized_select ON public.company
FOR SELECT TO loomstack_app
USING (
  (
    EXISTS (
      SELECT 1
      FROM public.user_company_access AS access
      WHERE access.company_id = company.company_id
        AND access.user_id = NULLIF(current_setting('loomstack.user_id', true), '')::uuid
        AND access.access_status = 'ACTIVE'
        AND access.revoked_at IS NULL
    )
    OR EXISTS (
      SELECT 1
      FROM public.customer_portal_membership AS membership
      JOIN public.customer_company_account AS account
        ON account.customer_account_id = membership.customer_account_id
      WHERE account.company_id = company.company_id
        AND membership.user_id =
            NULLIF(current_setting('loomstack.user_id', true), '')::uuid
        AND membership.status = 'ACTIVE'
        AND membership.revoked_at IS NULL
        AND account.account_status = 'ACTIVE'
        AND account.portal_status = 'ACTIVE'
    )
  )
  AND status = 'ACTIVE'
);
```

These bootstrap policies only make the validation lookups possible; the
application SQL still checks active/revoked statuses. They must be reviewed
alongside the current constraints and PostgreSQL's actual policy evaluation.
Do not grant broad company-wide access to customer portal principals.

Every company-owned table needs a company policy based on a validated
`loomstack.company_id`; every customer-visible table additionally needs an
account-scoped predicate based on
`loomstack.principal_type = 'customer'` and
`loomstack.customer_account_id`. Tables without a direct
`customer_account_id` require an explicit relationship predicate to the
account-owned parent. Policies must distinguish internal and customer
principals and must default-deny when settings are missing. The application
cannot establish a cryptographically trusted user identity at the database layer
while policies depend on caller-settable custom GUC values. The current 29-policy
coverage is also incomplete; 59 RLS-enabled tables have no policies.

For example, the inspected `sales_invoice` table has both `company_id` and
`customer_account_id`. A read policy for that table must not grant customer
access on company scope alone:

```sql
CREATE POLICY sales_invoice_principal_select ON public.sales_invoice
FOR SELECT TO loomstack_app
USING (
  company_id = NULLIF(current_setting('loomstack.company_id', true), '')::uuid
  AND (
    current_setting('loomstack.principal_type', true) = 'internal'
    OR (
      current_setting('loomstack.principal_type', true) = 'customer'
      AND customer_account_id =
          NULLIF(current_setting('loomstack.customer_account_id', true), '')::uuid
    )
  )
);
```

This is an illustrative SELECT predicate only; apply equivalent reviewed
policies to each allowed table and define write policies separately. For
customer-visible child tables without `customer_account_id`, derive the
account through a verified parent relationship instead of omitting the
account condition.

There is no tenant relation, tenant-membership relation, or company-to-tenant
key in the inspected schema, so an executable tenant policy or safe concrete
`TENANT_MEMBERSHIP_VALIDATOR` query cannot be documented. Reconcile and approve
that schema first. The resulting tenant membership lookup must be accessible
after only `loomstack.user_id` is set and must prove both active user
membership in the requested tenant and association of the requested company
with that tenant before company context is installed.

## Failure handling

Missing authentication yields 401; malformed identity is rejected; inactive
accounts and invalid/revoked memberships yield 403. Missing security
integration configuration yields 503. SQL or transaction errors propagate to
normal Flask error handling; authorization is never silently bypassed.

## Test coverage and remaining dependencies

`tests/test_tenant_context.py` exercises unauthenticated/invalid identity,
inactive and invited users, revoked company access, denied tenant validation,
ordering of user/company/customer settings, internal/customer principal
separation, commit/rollback cleanup, protected connection use, runtime-role
validation, and concurrent engine initialization using fakes. These unit tests
do not establish PostgreSQL RLS behavior.

`tests/test_postgres_security_integration.py` uses only
`LOOMSTACK_VALIDATION_DATABASE_URL` (never the default application
`DATABASE_URL`) and validates the live role flags, transaction-local context
reset on commit/rollback and pooled reuse, and denial of company rows without
context. It performs read-only queries and does not change policies or schema.
It does not prove positive policy access for internal or customer principals.

Before calling RLS integration complete, the deployment must:

1. Wire the existing trusted authentication provider into
   `AUTHENTICATE_REQUEST`.
2. Provide tenant and tenant-membership schema and wire a real
   `TENANT_MEMBERSHIP_VALIDATOR`.
3. Install/review bootstrap policies for `app_user`, `user_company_access`,
   `company`, `customer_portal_membership`, and `customer_company_account`
   equivalent to the required predicates above. Ensure bootstrap lookups do
   not require company context before authorization.
4. Reconcile tenant/company relationships and membership statuses, then add a
   tenant-membership policy that can validate membership with user context
   alone.
5. Install and review company and customer-account policies for every
   protected table; customer predicates must include the authorized account,
   not just the company.
6. Extend the PostgreSQL integration tests to verify positive and denied
   company, tenant, and customer-account access after policies are installed.
   The current live tests verify role flags, missing-context denial,
   transaction reset, and pooled reuse only.
