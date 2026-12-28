"""Scope document metadata to its company without deleting older records."""

from alembic import op

revision = "20261226_05"
down_revision = "20261226_04"
branch_labels = None
depends_on = None

_UUID_KEY_PATTERN = (
    "^companies/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    "[0-9a-fA-F]{4}-[0-9a-fA-F]{12}/documents/"
)
_UUID_CAPTURE_PATTERN = (
    "^companies/([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    "[0-9a-fA-F]{4}-[0-9a-fA-F]{12})/"
)


def upgrade():
    op.execute(f"""
    ALTER TABLE public.document_asset
      ADD COLUMN IF NOT EXISTS company_id UUID REFERENCES public.company(company_id);
    UPDATE public.document_asset
      SET company_id=substring(storage_key from '{_UUID_CAPTURE_PATTERN}')::uuid
      WHERE company_id IS NULL
        AND storage_key ~ '{_UUID_KEY_PATTERN}';
    CREATE INDEX IF NOT EXISTS ix_document_asset_company_id
      ON public.document_asset(company_id);
    ALTER TABLE public.document_asset ENABLE ROW LEVEL SECURITY;
    ALTER TABLE public.document_asset FORCE ROW LEVEL SECURITY;

    DROP POLICY IF EXISTS document_asset_company ON public.document_asset;
    CREATE POLICY document_asset_company ON public.document_asset
      FOR ALL TO loomstack_app
      USING (
        public.loomstack_context_is_valid()
        AND NULLIF(current_setting('loomstack.principal_type', TRUE), '') = 'internal'
        AND company_id = NULLIF(current_setting('loomstack.company_id', TRUE), '')::uuid
        AND EXISTS (
          SELECT 1 FROM public.user_company_access access
          WHERE access.company_id = document_asset.company_id
            AND access.user_id = NULLIF(current_setting('loomstack.user_id', TRUE), '')::uuid
            AND access.access_status = 'ACTIVE'
            AND access.revoked_at IS NULL
        )
        AND EXISTS (
          SELECT 1 FROM public.company company
          JOIN public.tenant_user_access tenant_access
            ON tenant_access.tenant_id = company.tenant_id
          WHERE company.company_id = document_asset.company_id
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
          WHERE access.company_id = document_asset.company_id
            AND access.user_id = NULLIF(current_setting('loomstack.user_id', TRUE), '')::uuid
            AND access.access_status = 'ACTIVE'
            AND access.revoked_at IS NULL
        )
        AND EXISTS (
          SELECT 1 FROM public.company company
          JOIN public.tenant_user_access tenant_access
            ON tenant_access.tenant_id = company.tenant_id
          WHERE company.company_id = document_asset.company_id
            AND tenant_access.user_id = NULLIF(current_setting('loomstack.user_id', TRUE), '')::uuid
            AND tenant_access.access_status = 'ACTIVE'
        )
      );
    """)


def downgrade():
    raise RuntimeError("Document ownership metadata is business data and cannot be removed.")
