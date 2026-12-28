"""Add financial-period controls and journal reversal audit metadata."""

from alembic import op

revision = "20261226_07"
down_revision = "20261226_06"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    ALTER TABLE public.accounting_journal
      ADD COLUMN IF NOT EXISTS reversed_at TIMESTAMPTZ,
      ADD COLUMN IF NOT EXISTS reversal_id UUID,
      ADD COLUMN IF NOT EXISTS reversal_reason TEXT,
      ADD COLUMN IF NOT EXISTS description TEXT;

    ALTER TABLE public.accounting_policy
      DROP CONSTRAINT IF EXISTS accounting_policy_event_type_check;
    ALTER TABLE public.accounting_policy
      ADD CONSTRAINT accounting_policy_event_type_check
      CHECK (event_type IN (
        'SALES_INVOICE', 'CUSTOMER_PAYMENT', 'CREDIT_NOTE', 'DEBIT_NOTE'
      ));

    CREATE TABLE IF NOT EXISTS public.accounting_period (
      period_id UUID PRIMARY KEY,
      company_id UUID NOT NULL REFERENCES public.company(company_id),
      financial_year TEXT NOT NULL,
      period_start DATE NOT NULL,
      period_end DATE NOT NULL,
      status TEXT NOT NULL DEFAULT 'OPEN'
        CHECK (status IN ('OPEN', 'CLOSED', 'LOCKED')),
      closed_at TIMESTAMPTZ,
      closed_by UUID REFERENCES public.app_user(user_id),
      UNIQUE (company_id, financial_year)
    );
    ALTER TABLE public.accounting_period ENABLE ROW LEVEL SECURITY;
    ALTER TABLE public.accounting_period FORCE ROW LEVEL SECURITY;

    DROP POLICY IF EXISTS accounting_period_company ON public.accounting_period;
    CREATE POLICY accounting_period_company ON public.accounting_period
      FOR ALL TO loomstack_app
      USING (
        public.loomstack_context_is_valid()
        AND NULLIF(current_setting('loomstack.principal_type', TRUE), '') = 'internal'
        AND company_id = NULLIF(current_setting('loomstack.company_id', TRUE), '')::uuid
        AND EXISTS (
          SELECT 1 FROM public.user_company_access access
          WHERE access.company_id = accounting_period.company_id
            AND access.user_id = NULLIF(current_setting('loomstack.user_id', TRUE), '')::uuid
            AND access.access_status = 'ACTIVE'
            AND access.revoked_at IS NULL
        )
        AND EXISTS (
          SELECT 1 FROM public.company company
          JOIN public.tenant_user_access tenant_access
            ON tenant_access.tenant_id = company.tenant_id
          WHERE company.company_id = accounting_period.company_id
            AND tenant_access.user_id = NULLIF(current_setting('loomstack.user_id', TRUE), '')::uuid
            AND tenant_access.access_status = 'ACTIVE'
        )
      )
      WITH CHECK (
        public.loomstack_context_is_valid()
        AND NULLIF(current_setting('loomstack.principal_type', TRUE), '') = 'internal'
        AND company_id = NULLIF(current_setting('loomstack.company_id', TRUE), '')::uuid
        AND EXISTS (
          SELECT 1 FROM public.user_company_access access
          WHERE access.company_id = accounting_period.company_id
            AND access.user_id = NULLIF(current_setting('loomstack.user_id', TRUE), '')::uuid
            AND access.access_status = 'ACTIVE'
            AND access.revoked_at IS NULL
        )
        AND EXISTS (
          SELECT 1 FROM public.company company
          JOIN public.tenant_user_access tenant_access
            ON tenant_access.tenant_id = company.tenant_id
          WHERE company.company_id = accounting_period.company_id
            AND tenant_access.user_id = NULLIF(current_setting('loomstack.user_id', TRUE), '')::uuid
            AND tenant_access.access_status = 'ACTIVE'
        )
      );
    GRANT SELECT, INSERT, UPDATE ON public.accounting_period TO loomstack_app;
    """)


def downgrade():
    raise RuntimeError(
        "Accounting period and reversal audit records cannot be removed by downgrade."
    )
