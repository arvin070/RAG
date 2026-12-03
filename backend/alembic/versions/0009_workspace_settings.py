"""Workspace runtime settings."""
from alembic import op
import sqlalchemy as sa

revision = "0009_workspace_settings"
down_revision = "0008_usage_accounting"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("workspace_settings",
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("small_model", sa.String(255), nullable=False),
        sa.Column("large_model", sa.String(255), nullable=False),
        sa.Column("semantic_similarity_threshold", sa.Float(), nullable=False),
        sa.Column("cache_ttl_seconds", sa.Integer(), nullable=False),
        sa.Column("retrieval_count", sa.Integer(), nullable=False),
        sa.Column("context_token_limit", sa.Integer(), nullable=False),
        sa.Column("output_token_limit", sa.Integer(), nullable=False),
        sa.Column("request_budget_usd", sa.Numeric(12, 6), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))


def downgrade():
    op.drop_table("workspace_settings")
