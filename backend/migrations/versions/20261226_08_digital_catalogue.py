"""Add the company-scoped digital catalogue and enquiry workflow."""

from alembic import op

revision = "20261226_08"
down_revision = "20261226_07"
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


def _company_policy_sql(table: str) -> str:
    pred = _SIGNED_INTERNAL_COMPANY_PREDICATE.format(table=table)
    return f"""
    DROP POLICY IF EXISTS {table}_company ON public.{table};
    CREATE POLICY {table}_company ON public.{table}
      FOR ALL TO loomstack_app
      USING ({pred})
      WITH CHECK ({pred});
    """


def upgrade():
    settings_pred = _SIGNED_INTERNAL_COMPANY_PREDICATE.format(table="catalogue_settings")
    policies_sql = "\n".join(
        _company_policy_sql(table)
        for table in (
            "catalogue_category",
            "catalogue_product",
            "catalogue_product_image",
            "catalogue_enquiry",
            "catalogue_enquiry_note",
            "catalogue_enquiry_activity",
            "catalogue_quotation",
            "catalogue_favourite",
        )
    )
    op.execute(f"""
    CREATE TABLE IF NOT EXISTS public.catalogue_settings (
      company_id UUID PRIMARY KEY REFERENCES public.company(company_id),
      slug TEXT NOT NULL UNIQUE,
      business_name TEXT NOT NULL,
      contact_phone TEXT,
      contact_email TEXT,
      logo_document_id UUID REFERENCES public.document_asset(document_id),
      display_prices BOOLEAN NOT NULL DEFAULT FALSE,
      display_stock BOOLEAN NOT NULL DEFAULT TRUE,
      display_availability BOOLEAN NOT NULL DEFAULT TRUE,
      allow_enquiries BOOLEAN NOT NULL DEFAULT TRUE,
      allow_customer_accounts BOOLEAN NOT NULL DEFAULT TRUE,
      updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
      updated_by UUID REFERENCES public.app_user(user_id)
    );

    CREATE TABLE IF NOT EXISTS public.catalogue_category (
      category_id UUID PRIMARY KEY,
      company_id UUID NOT NULL REFERENCES public.company(company_id),
      name TEXT NOT NULL,
      sort_order INTEGER NOT NULL DEFAULT 0,
      active BOOLEAN NOT NULL DEFAULT TRUE,
      created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (company_id, name)
    );

    CREATE TABLE IF NOT EXISTS public.catalogue_product (
      catalogue_product_id UUID PRIMARY KEY,
      company_id UUID NOT NULL REFERENCES public.company(company_id),
      design_id UUID NOT NULL REFERENCES public.fabric_design(design_id),
      shade_id UUID REFERENCES public.fabric_shade(shade_id),
      category_id UUID REFERENCES public.catalogue_category(category_id),
      status TEXT NOT NULL DEFAULT 'DRAFT'
        CHECK (status IN ('DRAFT', 'PUBLISHED', 'UNPUBLISHED', 'ARCHIVED')),
      published_snapshot JSONB NOT NULL DEFAULT '{{}}'::jsonb,
      description TEXT,
      specifications JSONB NOT NULL DEFAULT '{{}}'::jsonb,
      search_tags TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
      featured BOOLEAN NOT NULL DEFAULT FALSE,
      display_price BOOLEAN NOT NULL DEFAULT FALSE,
      display_stock BOOLEAN NOT NULL DEFAULT TRUE,
      wholesale_price NUMERIC(14, 4),
      cover_document_id UUID REFERENCES public.document_asset(document_id),
      created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
      updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
      published_at TIMESTAMPTZ,
      archived_at TIMESTAMPTZ,
      UNIQUE (company_id, design_id, shade_id)
    );
    CREATE INDEX IF NOT EXISTS ix_catalogue_product_company_status
      ON public.catalogue_product(company_id, status);
    CREATE INDEX IF NOT EXISTS ix_catalogue_product_search
      ON public.catalogue_product USING GIN(search_tags);

    CREATE TABLE IF NOT EXISTS public.catalogue_product_image (
      image_id UUID PRIMARY KEY,
      catalogue_product_id UUID NOT NULL REFERENCES public.catalogue_product(catalogue_product_id),
      company_id UUID NOT NULL REFERENCES public.company(company_id),
      document_id UUID NOT NULL REFERENCES public.document_asset(document_id),
      sort_order INTEGER NOT NULL DEFAULT 0,
      cover BOOLEAN NOT NULL DEFAULT FALSE,
      active BOOLEAN NOT NULL DEFAULT TRUE,
      created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    );
    CREATE UNIQUE INDEX IF NOT EXISTS ux_catalogue_one_cover
      ON public.catalogue_product_image(catalogue_product_id)
      WHERE cover=TRUE AND active=TRUE;
    CREATE INDEX IF NOT EXISTS ix_catalogue_product_image_company
      ON public.catalogue_product_image(company_id, catalogue_product_id);

    CREATE TABLE IF NOT EXISTS public.catalogue_enquiry (
      catalogue_enquiry_id UUID PRIMARY KEY,
      company_id UUID NOT NULL REFERENCES public.company(company_id),
      catalogue_product_id UUID REFERENCES public.catalogue_product(catalogue_product_id),
      design_id UUID NOT NULL REFERENCES public.fabric_design(design_id),
      shade_id UUID REFERENCES public.fabric_shade(shade_id),
      customer_account_id UUID REFERENCES public.customer_company_account(customer_account_id),
      business_name TEXT NOT NULL,
      gstin TEXT NOT NULL,
      office_location TEXT NOT NULL,
      contact_name TEXT NOT NULL,
      phone TEXT NOT NULL,
      email TEXT,
      quantity NUMERIC(14, 3) NOT NULL CHECK (quantity > 0),
      quantity_unit TEXT NOT NULL CHECK (quantity_unit IN ('METRE', 'TAKA', 'ROLL')),
      message TEXT,
      status TEXT NOT NULL DEFAULT 'NEW'
        CHECK (status IN (
          'NEW', 'CONTACTED', 'QUOTATION_PENDING', 'QUOTATION_SENT',
          'CONVERTED', 'REJECTED', 'CLOSED'
        )),
      assigned_agent_id UUID REFERENCES public.agent(agent_id),
      sales_enquiry_id UUID REFERENCES public.sales_enquiry(enquiry_id),
      sales_order_id UUID REFERENCES public.sales_order(sales_order_id),
      created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
      updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    );
    CREATE INDEX IF NOT EXISTS ix_catalogue_enquiry_company_status
      ON public.catalogue_enquiry(company_id, status, created_at DESC);

    CREATE TABLE IF NOT EXISTS public.catalogue_enquiry_note (
      note_id UUID PRIMARY KEY,
      catalogue_enquiry_id UUID NOT NULL REFERENCES public.catalogue_enquiry(catalogue_enquiry_id),
      company_id UUID NOT NULL REFERENCES public.company(company_id),
      author_user_id UUID REFERENCES public.app_user(user_id),
      note TEXT NOT NULL,
      created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    );

    CREATE TABLE IF NOT EXISTS public.catalogue_enquiry_activity (
      activity_id UUID PRIMARY KEY,
      catalogue_enquiry_id UUID NOT NULL REFERENCES public.catalogue_enquiry(catalogue_enquiry_id),
      company_id UUID NOT NULL REFERENCES public.company(company_id),
      actor_user_id UUID REFERENCES public.app_user(user_id),
      activity_type TEXT NOT NULL,
      payload JSONB NOT NULL DEFAULT '{{}}'::jsonb,
      created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    );

    CREATE TABLE IF NOT EXISTS public.catalogue_quotation (
      quotation_id UUID PRIMARY KEY,
      catalogue_enquiry_id UUID NOT NULL REFERENCES public.catalogue_enquiry(catalogue_enquiry_id),
      company_id UUID NOT NULL REFERENCES public.company(company_id),
      quotation_number TEXT NOT NULL,
      status TEXT NOT NULL DEFAULT 'DRAFT'
        CHECK (status IN ('DRAFT', 'SENT', 'ACCEPTED', 'REJECTED', 'EXPIRED')),
      payload JSONB NOT NULL,
      valid_until DATE,
      created_by UUID REFERENCES public.app_user(user_id),
      created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (company_id, quotation_number)
    );

    CREATE TABLE IF NOT EXISTS public.catalogue_favourite (
      favourite_id UUID PRIMARY KEY,
      company_id UUID NOT NULL REFERENCES public.company(company_id),
      customer_account_id UUID NOT NULL
        REFERENCES public.customer_company_account(customer_account_id),
      catalogue_product_id UUID NOT NULL REFERENCES public.catalogue_product(catalogue_product_id),
      created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (customer_account_id, catalogue_product_id)
    );

    ALTER TABLE public.catalogue_settings ENABLE ROW LEVEL SECURITY;
    ALTER TABLE public.catalogue_settings FORCE ROW LEVEL SECURITY;
    ALTER TABLE public.catalogue_category ENABLE ROW LEVEL SECURITY;
    ALTER TABLE public.catalogue_category FORCE ROW LEVEL SECURITY;
    ALTER TABLE public.catalogue_product ENABLE ROW LEVEL SECURITY;
    ALTER TABLE public.catalogue_product FORCE ROW LEVEL SECURITY;
    ALTER TABLE public.catalogue_product_image ENABLE ROW LEVEL SECURITY;
    ALTER TABLE public.catalogue_product_image FORCE ROW LEVEL SECURITY;
    ALTER TABLE public.catalogue_enquiry ENABLE ROW LEVEL SECURITY;
    ALTER TABLE public.catalogue_enquiry FORCE ROW LEVEL SECURITY;
    ALTER TABLE public.catalogue_enquiry_note ENABLE ROW LEVEL SECURITY;
    ALTER TABLE public.catalogue_enquiry_note FORCE ROW LEVEL SECURITY;
    ALTER TABLE public.catalogue_enquiry_activity ENABLE ROW LEVEL SECURITY;
    ALTER TABLE public.catalogue_enquiry_activity FORCE ROW LEVEL SECURITY;
    ALTER TABLE public.catalogue_quotation ENABLE ROW LEVEL SECURITY;
    ALTER TABLE public.catalogue_quotation FORCE ROW LEVEL SECURITY;
    ALTER TABLE public.catalogue_favourite ENABLE ROW LEVEL SECURITY;
    ALTER TABLE public.catalogue_favourite FORCE ROW LEVEL SECURITY;

    -- Internal signed-context company policies (all writes and private reads).
    DROP POLICY IF EXISTS catalogue_settings_company ON public.catalogue_settings;
    DROP POLICY IF EXISTS catalogue_settings_public_read ON public.catalogue_settings;
    DROP POLICY IF EXISTS catalogue_settings_internal_write ON public.catalogue_settings;
    CREATE POLICY catalogue_settings_company ON public.catalogue_settings
      FOR ALL TO loomstack_app
      USING ({settings_pred})
      WITH CHECK ({settings_pred});
    CREATE POLICY catalogue_settings_public_read ON public.catalogue_settings
      FOR SELECT TO loomstack_app
      USING (current_setting('loomstack.public_catalogue_read', true) = 'true');

    {policies_sql}

    -- Narrow read-only public catalogue policies (never expose unpublished products).
    DROP POLICY IF EXISTS catalogue_category_public_read ON public.catalogue_category;
    CREATE POLICY catalogue_category_public_read ON public.catalogue_category
      FOR SELECT TO loomstack_app
      USING (
        current_setting('loomstack.public_catalogue_read', true) = 'true'
        AND company_id = NULLIF(current_setting('loomstack.company_id', true), '')::uuid
        AND active = TRUE
      );

    DROP POLICY IF EXISTS catalogue_product_public_read ON public.catalogue_product;
    CREATE POLICY catalogue_product_public_read ON public.catalogue_product
      FOR SELECT TO loomstack_app
      USING (
        current_setting('loomstack.public_catalogue_read', true) = 'true'
        AND company_id = NULLIF(current_setting('loomstack.company_id', true), '')::uuid
        AND status = 'PUBLISHED'
      );

    DROP POLICY IF EXISTS catalogue_product_image_public_read ON public.catalogue_product_image;
    CREATE POLICY catalogue_product_image_public_read ON public.catalogue_product_image
      FOR SELECT TO loomstack_app
      USING (
        current_setting('loomstack.public_catalogue_read', true) = 'true'
        AND company_id = NULLIF(current_setting('loomstack.company_id', true), '')::uuid
        AND active = TRUE
      );

    DROP POLICY IF EXISTS catalogue_enquiry_public_insert ON public.catalogue_enquiry;
    CREATE POLICY catalogue_enquiry_public_insert ON public.catalogue_enquiry
      FOR INSERT TO loomstack_app
      WITH CHECK (
        current_setting('loomstack.public_catalogue_read', true) = 'true'
        AND company_id = NULLIF(current_setting('loomstack.company_id', true), '')::uuid
        AND status = 'NEW'
      );

    GRANT SELECT, INSERT, UPDATE ON
      public.catalogue_settings,
      public.catalogue_category,
      public.catalogue_product,
      public.catalogue_product_image,
      public.catalogue_enquiry,
      public.catalogue_enquiry_note,
      public.catalogue_enquiry_activity,
      public.catalogue_quotation,
      public.catalogue_favourite
    TO loomstack_app;

    -- Do NOT install an unsigned permissive policy on public.inventory_unit.
    -- Public availability queries use the narrow read-only projection below so
    -- public.inventory_unit RLS stays fail-closed.
    DROP POLICY IF EXISTS catalogue_inventory_public_company ON public.inventory_unit;

    CREATE OR REPLACE FUNCTION public.catalogue_public_availability(
      p_company_id UUID,
      p_design_id UUID,
      p_shade_id UUID
    )
    RETURNS TABLE (metres NUMERIC, takas BIGINT, rolls BIGINT)
    LANGUAGE plpgsql
    STABLE
    SECURITY DEFINER
    SET search_path = pg_catalog, public
    AS $pub_avail$
    BEGIN
      IF NOT EXISTS (
        SELECT 1
        FROM public.catalogue_settings cs
        JOIN public.catalogue_product cp
          ON cp.company_id = cs.company_id
        WHERE cs.company_id = p_company_id
          AND cs.display_availability = TRUE
          AND cp.design_id = p_design_id
          AND (p_shade_id IS NULL OR cp.shade_id = p_shade_id)
          AND cp.status = 'PUBLISHED'
      ) THEN
        RETURN QUERY SELECT 0::NUMERIC, 0::BIGINT, 0::BIGINT;
        RETURN;
      END IF;

      RETURN QUERY
      SELECT
        COALESCE(SUM(iu.measured_metres), 0)::NUMERIC AS metres,
        COALESCE(COUNT(*) FILTER (WHERE iu.unit_type = 'TAKA'), 0)::BIGINT AS takas,
        COALESCE(COUNT(*) FILTER (WHERE iu.unit_type = 'ROLL'), 0)::BIGINT AS rolls
      FROM public.inventory_unit iu
      WHERE iu.company_id = p_company_id
        AND iu.design_id = p_design_id
        AND (p_shade_id IS NULL OR iu.shade_id = p_shade_id)
        AND iu.unit_status = 'AVAILABLE';
    END;
    $pub_avail$;

    REVOKE ALL ON FUNCTION public.catalogue_public_availability(UUID, UUID, UUID) FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION public.catalogue_public_availability(UUID, UUID, UUID)
      TO loomstack_app;
    """)


def downgrade():
    raise RuntimeError("Catalogue records are business data and cannot be removed by downgrade.")
