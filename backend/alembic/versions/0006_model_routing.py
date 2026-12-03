"""Workspace budgets and explainable routing metadata."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0006_model_routing"
down_revision = "0005_answer_cache"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("workspaces", sa.Column("monthly_budget_usd", sa.Numeric(12, 6), nullable=False, server_default="25"))
    op.add_column("workspaces", sa.Column("budget_spent_usd", sa.Numeric(12, 6), nullable=False, server_default="0"))
    op.add_column("workspaces", sa.Column(
        "budget_period_start", sa.DateTime(timezone=True), nullable=False,
        server_default=sa.text("date_trunc('month', now())"),
    ))
    op.add_column("conversation_turns", sa.Column(
        "routing_metadata", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb"),
    ))


def downgrade():
    op.drop_column("conversation_turns", "routing_metadata")
    op.drop_column("workspaces", "budget_period_start")
    op.drop_column("workspaces", "budget_spent_usd")
    op.drop_column("workspaces", "monthly_budget_usd")
