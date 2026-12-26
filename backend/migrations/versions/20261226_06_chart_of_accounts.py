"""Add the company-specific chart of accounts."""

from alembic import op

revision = "20261226_06"
down_revision = "20261226_05"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    CREATE TABLE IF NOT EXISTS public.accounting_account (
      account_id UUID PRIMARY KEY,
      company_id UUID NOT NULL REFERENCES public.company(company_id),
      account_code TEXT NOT NULL,
      account_name TEXT NOT NULL,
      account_type TEXT NOT NULL CHECK (
        account_type IN ('ASSET', 'LIABILITY', 'EQUITY', 'INCOME', 'EXPENSE')
      ),
      balance_nature TEXT NOT NULL CHECK (
        balance_nature IN ('DEBIT', 'CREDIT')
      ),
      active BOOLEAN NOT NULL DEFAULT TRUE,
      created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (company_id, account_code)
    );
    ALTER TABLE public.accounting_account ENABLE ROW LEVEL SECURITY;
    ALTER TABLE public.accounting_account FORCE ROW LEVEL SECURITY;
    CREATE POLICY accounting_account_company ON public.accounting_account
      USING (company_id = NULLIF(current_setting('loomstack.company_id', true), '')::uuid)
      WITH CHECK (company_id = NULLIF(current_setting('loomstack.company_id', true), '')::uuid);
    GRANT SELECT, INSERT, UPDATE ON public.accounting_account TO loomstack_app;
    """)


def downgrade():
    raise RuntimeError(
        "The chart of accounts is an accounting master record and cannot be removed."
    )
