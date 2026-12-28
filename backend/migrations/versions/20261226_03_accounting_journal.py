"""Add idempotent company-scoped accounting journals and approved mappings.

This source migration is not deployed until an approved Neon validation target,
reconciled baseline, signed-context verifier, and restricted migration role are
available.
"""

from alembic import op

revision = "20261226_03"
down_revision = "20261226_02"
branch_labels = None
depends_on = None

_SIGNED_INTERNAL_COMPANY_PREDICATE = """
  public.loomstack_context_is_valid()
  AND NULLIF(current_setting('loomstack.principal_type', TRUE), '') = 'internal'
  AND company_id = NULLIF(current_setting('loomstack.company_id', TRUE), '')::uuid
  AND EXISTS (
    SELECT 1 FROM public.user_company_access access
    WHERE access.company_id = {table}.company_id
      AND access.user_id = NULLIF(current_setting('loomstack.user_id', TRUE), '')::uuid
      AND access.access_status = 'ACTIVE'
      AND access.revoked_at IS NULL
  )
  AND EXISTS (
    SELECT 1 FROM public.company company
    JOIN public.tenant_user_access tenant_access
      ON tenant_access.tenant_id = company.tenant_id
    WHERE company.company_id = {table}.company_id
      AND tenant_access.user_id = NULLIF(current_setting('loomstack.user_id', TRUE), '')::uuid
      AND tenant_access.access_status = 'ACTIVE'
  )
"""


def upgrade():
    policy_pred = _SIGNED_INTERNAL_COMPANY_PREDICATE.format(table="accounting_policy")
    journal_pred = _SIGNED_INTERNAL_COMPANY_PREDICATE.format(table="accounting_journal")
    line_pred = _SIGNED_INTERNAL_COMPANY_PREDICATE.format(table="accounting_journal_line")
    op.execute(f"""
    CREATE TABLE IF NOT EXISTS public.accounting_policy (
      policy_id UUID PRIMARY KEY,
      company_id UUID NOT NULL REFERENCES public.company(company_id),
      event_type TEXT NOT NULL CHECK (event_type IN ('SALES_INVOICE', 'CUSTOMER_PAYMENT')),
      account_mapping JSONB NOT NULL,
      approved_by UUID NOT NULL REFERENCES public.app_user(user_id),
      approved_at TIMESTAMPTZ NOT NULL,
      UNIQUE (company_id, event_type)
    );
    CREATE TABLE IF NOT EXISTS public.accounting_journal (
      journal_id UUID PRIMARY KEY,
      company_id UUID NOT NULL REFERENCES public.company(company_id),
      source_type TEXT NOT NULL,
      source_id UUID NOT NULL,
      status TEXT NOT NULL CHECK (status IN ('PENDING_POLICY', 'POSTED')),
      idempotency_key TEXT NOT NULL,
      debit_total NUMERIC(18, 2) NOT NULL DEFAULT 0,
      credit_total NUMERIC(18, 2) NOT NULL DEFAULT 0,
      created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
      posted_at TIMESTAMPTZ,
      UNIQUE (company_id, idempotency_key),
      UNIQUE (company_id, source_type, source_id),
      UNIQUE (company_id, journal_id)
    );
    CREATE TABLE IF NOT EXISTS public.accounting_journal_line (
      journal_line_id UUID PRIMARY KEY,
      company_id UUID NOT NULL REFERENCES public.company(company_id),
      journal_id UUID NOT NULL,
      line_no INTEGER NOT NULL CHECK (line_no > 0),
      account_code TEXT NOT NULL,
      debit NUMERIC(18, 2) NOT NULL DEFAULT 0 CHECK (debit >= 0),
      credit NUMERIC(18, 2) NOT NULL DEFAULT 0 CHECK (credit >= 0),
      CHECK ((debit > 0 AND credit = 0) OR (credit > 0 AND debit = 0)),
      FOREIGN KEY (company_id, journal_id)
        REFERENCES public.accounting_journal(company_id, journal_id),
      UNIQUE (journal_id, line_no)
    );
    ALTER TABLE public.accounting_policy ENABLE ROW LEVEL SECURITY;
    ALTER TABLE public.accounting_policy FORCE ROW LEVEL SECURITY;
    ALTER TABLE public.accounting_journal ENABLE ROW LEVEL SECURITY;
    ALTER TABLE public.accounting_journal FORCE ROW LEVEL SECURITY;
    ALTER TABLE public.accounting_journal_line ENABLE ROW LEVEL SECURITY;
    ALTER TABLE public.accounting_journal_line FORCE ROW LEVEL SECURITY;

    DROP POLICY IF EXISTS accounting_policy_company ON public.accounting_policy;
    CREATE POLICY accounting_policy_company ON public.accounting_policy
      FOR ALL TO loomstack_app
      USING ({policy_pred})
      WITH CHECK ({policy_pred});

    DROP POLICY IF EXISTS accounting_journal_company ON public.accounting_journal;
    CREATE POLICY accounting_journal_company ON public.accounting_journal
      FOR ALL TO loomstack_app
      USING ({journal_pred})
      WITH CHECK ({journal_pred});

    DROP POLICY IF EXISTS accounting_journal_line_company ON public.accounting_journal_line;
    CREATE POLICY accounting_journal_line_company ON public.accounting_journal_line
      FOR ALL TO loomstack_app
      USING ({line_pred})
      WITH CHECK ({line_pred});

    GRANT SELECT, INSERT, UPDATE ON public.accounting_policy TO loomstack_app;
    GRANT SELECT, INSERT, UPDATE ON public.accounting_journal TO loomstack_app;
    GRANT SELECT, INSERT ON public.accounting_journal_line TO loomstack_app;
    """)


def downgrade():
    raise RuntimeError(
        "Accounting journals are business records and cannot be removed by downgrade."
    )
