"""Persistent usage accounting, prices, and budget reservations."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0008_usage_accounting"
down_revision = "0007_context_singleflight"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("workspaces", sa.Column("budget_reserved_usd", sa.Numeric(12, 6), nullable=False, server_default="0"))
    op.create_table("model_prices",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("model", sa.String(255), nullable=False), sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("input_per_million", sa.Numeric(16, 8), nullable=False),
        sa.Column("output_per_million", sa.Numeric(16, 8), nullable=False),
        sa.Column("embedding_per_million", sa.Numeric(16, 8), nullable=True),
        sa.Column("effective_date", sa.Date(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("workspace_id", "model", "effective_date"))
    op.create_index("ix_model_prices_workspace_id", "model_prices", ["workspace_id"])
    op.create_table("usage_requests",
        sa.Column("id", sa.Uuid(), primary_key=True), sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False), sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), sa.ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("turn_id", sa.Uuid(), sa.ForeignKey("conversation_turns.id", ondelete="SET NULL"), nullable=True),
        sa.Column("cache_status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("deduplication_status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("model", sa.String(255)), sa.Column("routing_reason", sa.Text()),
        sa.Column("input_tokens", sa.Integer()), sa.Column("output_tokens", sa.Integer()), sa.Column("embedding_tokens", sa.Integer()),
        sa.Column("embedding_calls", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cache_latency_ms", sa.Integer()), sa.Column("retrieval_latency_ms", sa.Integer()),
        sa.Column("generation_latency_ms", sa.Integer()), sa.Column("total_latency_ms", sa.Integer()),
        sa.Column("cost_amount", sa.Numeric(16, 8)), sa.Column("cost_currency", sa.String(3), nullable=False, server_default="USD"),
        sa.Column("cost_source", sa.String(16), nullable=False, server_default="unknown"),
        sa.Column("reserved_amount", sa.Numeric(16, 8), nullable=False, server_default="0"),
        sa.Column("error_status", sa.String(64)), sa.Column("metadata_json", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True)))
    for column in ("workspace_id", "user_id", "conversation_id"):
        op.create_index(f"ix_usage_requests_{column}", "usage_requests", [column])
    op.create_table("provider_calls",
        sa.Column("id", sa.Uuid(), primary_key=True), sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("usage_request_id", sa.Uuid(), sa.ForeignKey("usage_requests.id", ondelete="CASCADE"), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False), sa.Column("tier", sa.String(16), nullable=False),
        sa.Column("model", sa.String(255), nullable=False), sa.Column("outcome", sa.String(32), nullable=False),
        sa.Column("fallback_reason", sa.Text()), sa.Column("input_tokens", sa.Integer()), sa.Column("output_tokens", sa.Integer()),
        sa.Column("latency_ms", sa.Integer()), sa.Column("cost_amount", sa.Numeric(16, 8)),
        sa.Column("cost_source", sa.String(16), nullable=False, server_default="unknown"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))
    op.create_index("ix_provider_calls_workspace_id", "provider_calls", ["workspace_id"])
    op.create_index("ix_provider_calls_usage_request_id", "provider_calls", ["usage_request_id"])


def downgrade():
    op.drop_table("provider_calls")
    op.drop_table("usage_requests")
    op.drop_table("model_prices")
    op.drop_column("workspaces", "budget_reserved_usd")
