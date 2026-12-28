"""Persist ordered roll counts for purchase order lines.

This is an additive, repeatable revision. It must only be applied after the
existing Neon validation schema and Alembic baseline have been reconciled by an
approved restricted migration role.
"""

from alembic import op

revision = "20261226_01"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    ALTER TABLE public.procurement_order_line
      ADD COLUMN IF NOT EXISTS requested_roll_count INTEGER NOT NULL DEFAULT 0;
    DO $$
    BEGIN
      IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'procurement_order_line_requested_roll_count_check'
          AND conrelid = 'public.procurement_order_line'::regclass
      ) THEN
        ALTER TABLE public.procurement_order_line
          ADD CONSTRAINT procurement_order_line_requested_roll_count_check
          CHECK (requested_roll_count >= 0);
      END IF;
    END $$;

    ALTER TABLE public.supplier_confirmation_line
      ADD COLUMN IF NOT EXISTS confirmed_roll_count INTEGER NOT NULL DEFAULT 0;
    DO $$
    BEGIN
      IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'supplier_confirmation_line_confirmed_roll_count_check'
          AND conrelid = 'public.supplier_confirmation_line'::regclass
      ) THEN
        ALTER TABLE public.supplier_confirmation_line
          ADD CONSTRAINT supplier_confirmation_line_confirmed_roll_count_check
          CHECK (confirmed_roll_count >= 0);
      END IF;
    END $$;

    ALTER TABLE public.supplier_challan_line
      ADD COLUMN IF NOT EXISTS declared_roll_count INTEGER NOT NULL DEFAULT 0;
    DO $$
    BEGIN
      IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'supplier_challan_line_declared_roll_count_check'
          AND conrelid = 'public.supplier_challan_line'::regclass
      ) THEN
        ALTER TABLE public.supplier_challan_line
          ADD CONSTRAINT supplier_challan_line_declared_roll_count_check
          CHECK (declared_roll_count >= 0);
      END IF;
    END $$;
    """)


def downgrade():
    op.execute("""
    ALTER TABLE public.procurement_order_line
      DROP CONSTRAINT IF EXISTS procurement_order_line_requested_roll_count_check;
    ALTER TABLE public.procurement_order_line DROP COLUMN IF EXISTS requested_roll_count;
    ALTER TABLE public.supplier_confirmation_line
      DROP CONSTRAINT IF EXISTS supplier_confirmation_line_confirmed_roll_count_check;
    ALTER TABLE public.supplier_confirmation_line DROP COLUMN IF EXISTS confirmed_roll_count;
    ALTER TABLE public.supplier_challan_line
      DROP CONSTRAINT IF EXISTS supplier_challan_line_declared_roll_count_check;
    ALTER TABLE public.supplier_challan_line DROP COLUMN IF EXISTS declared_roll_count;
    """)
