"""Add integration sync state for Gmail and WhatsApp automation."""

from alembic import op

revision = "20261226_09"
down_revision = "20261226_08"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    CREATE TABLE IF NOT EXISTS public.integration_sync_state (
      sync_id UUID PRIMARY KEY,
      company_id UUID NOT NULL REFERENCES public.company(company_id),
      provider TEXT NOT NULL CHECK (provider IN ('GMAIL', 'WHATSAPP')),
      environment TEXT NOT NULL,
      status TEXT NOT NULL
        CHECK (status IN ('IDLE', 'RUNNING', 'SUCCESS', 'FAILED', 'EXPIRED')),
      cursor TEXT,
      last_synced_at TIMESTAMPTZ,
      last_error TEXT,
      updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (company_id, provider, environment)
    );
    CREATE INDEX IF NOT EXISTS ix_integration_sync_state_company_provider
      ON public.integration_sync_state(company_id, provider, updated_at DESC);

    ALTER TABLE public.integration_sync_state ENABLE ROW LEVEL SECURITY;
    ALTER TABLE public.integration_sync_state FORCE ROW LEVEL SECURITY;
    CREATE POLICY integration_sync_state_company ON public.integration_sync_state
      USING (company_id = NULLIF(current_setting('loomstack.company_id', true), '')::uuid)
      WITH CHECK (company_id = NULLIF(current_setting('loomstack.company_id', true), '')::uuid);
    GRANT SELECT, INSERT, UPDATE ON public.integration_sync_state TO loomstack_app;
    """)


def downgrade():
    raise RuntimeError("Integration automation audit state cannot be removed by downgrade.")
