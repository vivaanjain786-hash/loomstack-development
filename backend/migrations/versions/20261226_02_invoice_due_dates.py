"""Add invoice due dates for the default thirty day credit policy.

This revision is additive and must be applied only after the existing Neon
validation schema and Alembic baseline have been reconciled by an approved role.
"""

from alembic import op

revision = "20261226_02"
down_revision = "20261226_01"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE public.sales_invoice ADD COLUMN IF NOT EXISTS due_date DATE")


def downgrade():
    op.execute("ALTER TABLE public.sales_invoice DROP COLUMN IF EXISTS due_date")
