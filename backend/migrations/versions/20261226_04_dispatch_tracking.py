"""Add company-scoped delivery tracking and proof documents."""

from alembic import op

revision = "20261226_04"
down_revision = "20261226_03"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    ALTER TABLE public.sales_dispatch
      ADD COLUMN IF NOT EXISTS delivery_status TEXT NOT NULL DEFAULT 'PENDING';
    ALTER TABLE public.sales_dispatch
      ADD COLUMN IF NOT EXISTS delivered_at TIMESTAMPTZ;
    ALTER TABLE public.sales_dispatch
      ADD COLUMN IF NOT EXISTS delivery_acknowledged_by UUID REFERENCES public.app_user(user_id);
    ALTER TABLE public.sales_dispatch
      ADD CONSTRAINT sales_dispatch_delivery_status_check
      CHECK (delivery_status IN ('PENDING', 'IN_TRANSIT', 'DELIVERED', 'EXCEPTION'));

    ALTER TABLE public.lr_record ADD COLUMN IF NOT EXISTS company_id UUID;
    UPDATE public.lr_record lr SET company_id=dispatch.company_id
      FROM public.sales_dispatch dispatch
      WHERE dispatch.dispatch_id=lr.dispatch_id AND lr.company_id IS NULL;
    ALTER TABLE public.lr_record ALTER COLUMN company_id SET NOT NULL;
    ALTER TABLE public.lr_record
      ADD CONSTRAINT lr_record_company_id_fkey
      FOREIGN KEY (company_id) REFERENCES public.company(company_id);
    CREATE INDEX IF NOT EXISTS ix_lr_record_company_dispatch
      ON public.lr_record(company_id, dispatch_id);

    CREATE TABLE IF NOT EXISTS public.dispatch_document (
      dispatch_document_id UUID PRIMARY KEY,
      company_id UUID NOT NULL REFERENCES public.company(company_id),
      dispatch_id UUID NOT NULL,
      document_id UUID NOT NULL REFERENCES public.document_asset(document_id),
      document_kind TEXT NOT NULL CHECK (
        document_kind IN ('DELIVERY_CHALLAN', 'PROOF_OF_DELIVERY', 'OTHER')
      ),
      attached_at TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (company_id, dispatch_id, document_id),
      FOREIGN KEY (company_id, dispatch_id)
        REFERENCES public.sales_dispatch(company_id, dispatch_id)
    );
    ALTER TABLE public.lr_record ENABLE ROW LEVEL SECURITY;
    ALTER TABLE public.lr_record FORCE ROW LEVEL SECURITY;
    ALTER TABLE public.dispatch_document ENABLE ROW LEVEL SECURITY;
    ALTER TABLE public.dispatch_document FORCE ROW LEVEL SECURITY;
    CREATE POLICY lr_record_company ON public.lr_record
      USING (company_id = NULLIF(current_setting('loomstack.company_id', true), '')::uuid)
      WITH CHECK (company_id = NULLIF(current_setting('loomstack.company_id', true), '')::uuid);
    CREATE POLICY dispatch_document_company ON public.dispatch_document
      USING (company_id = NULLIF(current_setting('loomstack.company_id', true), '')::uuid)
      WITH CHECK (company_id = NULLIF(current_setting('loomstack.company_id', true), '')::uuid);
    GRANT SELECT, INSERT, UPDATE ON public.lr_record TO loomstack_app;
    GRANT SELECT, INSERT ON public.dispatch_document TO loomstack_app;
    """)


def downgrade():
    raise RuntimeError(
        "Dispatch and proof-of-delivery records are business records and cannot be removed."
    )
