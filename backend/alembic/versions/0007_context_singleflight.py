"""Context optimization and single-flight response metadata."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0007_context_singleflight"
down_revision = "0006_model_routing"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("conversation_turns", sa.Column(
        "context_metadata", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb"),
    ))
    op.add_column("conversation_turns", sa.Column(
        "deduplication_metadata", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb"),
    ))


def downgrade():
    op.drop_column("conversation_turns", "deduplication_metadata")
    op.drop_column("conversation_turns", "context_metadata")
