"""Cache invalidation generation and persisted chat cache/usage metadata."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0005_answer_cache"
down_revision = "0004_conversations"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("workspaces", sa.Column("cache_generation", sa.BigInteger(), nullable=False, server_default="0"))
    op.add_column("conversation_turns", sa.Column("cache_status", sa.String(16), nullable=False, server_default="miss"))
    op.add_column("conversation_turns", sa.Column("cache_metadata", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")))
    op.add_column("conversation_turns", sa.Column("usage_metadata", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")))


def downgrade():
    op.drop_column("conversation_turns", "usage_metadata")
    op.drop_column("conversation_turns", "cache_metadata")
    op.drop_column("conversation_turns", "cache_status")
    op.drop_column("workspaces", "cache_generation")
