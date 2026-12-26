"""Add idempotent company-scoped accounting journals and approved mappings.

This source migration is not deployed until an approved Neon validation target
and migration role are available.
"""

from alembic import op

revision = "20261226_03"
down_revision = "20261226_02"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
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
    CREATE POLICY accounting_policy_company ON public.accounting_policy
      USING (company_id = NULLIF(current_setting('loomstack.company_id', true), '')::uuid)
      WITH CHECK (company_id = NULLIF(current_setting('loomstack.company_id', true), '')::uuid);
    CREATE POLICY accounting_journal_company ON public.accounting_journal
      USING (company_id = NULLIF(current_setting('loomstack.company_id', true), '')::uuid)
      WITH CHECK (company_id = NULLIF(current_setting('loomstack.company_id', true), '')::uuid);
    CREATE POLICY accounting_journal_line_company ON public.accounting_journal_line
      USING (company_id = NULLIF(current_setting('loomstack.company_id', true), '')::uuid)
      WITH CHECK (company_id = NULLIF(current_setting('loomstack.company_id', true), '')::uuid);
    GRANT SELECT, INSERT, UPDATE ON public.accounting_policy TO loomstack_app;
    GRANT SELECT, INSERT, UPDATE ON public.accounting_journal TO loomstack_app;
    GRANT SELECT, INSERT ON public.accounting_journal_line TO loomstack_app;
    """)


def downgrade():
    raise RuntimeError(
        "Accounting journals are business records and cannot be removed by downgrade."
    )
