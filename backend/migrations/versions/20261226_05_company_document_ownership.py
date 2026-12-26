"""Scope document metadata to its company without deleting older records."""

from alembic import op

revision = "20261226_05"
down_revision = "20261226_04"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    ALTER TABLE public.document_asset
      ADD COLUMN IF NOT EXISTS company_id UUID REFERENCES public.company(company_id);
    UPDATE public.document_asset
      SET company_id=substring(storage_key from '^companies/([0-9a-fA-F-]{36})/')::uuid
      WHERE company_id IS NULL
        AND storage_key ~ '^companies/[0-9a-fA-F-]{36}/documents/';
    CREATE INDEX IF NOT EXISTS ix_document_asset_company_id
      ON public.document_asset(company_id);
    ALTER TABLE public.document_asset ENABLE ROW LEVEL SECURITY;
    ALTER TABLE public.document_asset FORCE ROW LEVEL SECURITY;
    CREATE POLICY document_asset_company ON public.document_asset
      USING (company_id = NULLIF(current_setting('loomstack.company_id', true), '')::uuid)
      WITH CHECK (company_id = NULLIF(current_setting('loomstack.company_id', true), '')::uuid);
    """)


def downgrade():
    raise RuntimeError("Document ownership metadata is business data and cannot be removed.")
