"""Versioned documents, durable ingestion jobs, and workspace corpus revisions."""
from alembic import op
import sqlalchemy as sa

revision = "0003_documents"
down_revision = "0002_auth_workspaces"
branch_labels = None
depends_on = None


def ownership():
    return sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)


def upgrade():
    op.add_column("workspaces", sa.Column("corpus_revision", sa.BigInteger(), nullable=False, server_default="0"))
    op.create_table("documents",
        sa.Column("id", sa.Uuid(), primary_key=True), ownership(),
        sa.Column("latest_version", sa.Integer(), nullable=False),
        sa.Column("active_version", sa.Integer()),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_documents_workspace_id", "documents", ["workspace_id"])
    op.create_table("document_versions",
        sa.Column("id", sa.Uuid(), primary_key=True), ownership(),
        sa.Column("document_id", sa.Uuid(), sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("file_type", sa.String(8), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("storage_key", sa.String(512), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("message", sa.Text()),
        sa.Column("chunk_count", sa.Integer(), nullable=False),
        sa.Column("chunk_size", sa.Integer(), nullable=False),
        sa.Column("chunk_overlap", sa.Integer(), nullable=False),
        sa.Column("embedding_model", sa.String(255), nullable=False),
        sa.Column("collection_name", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("document_id", "number", name="uq_document_versions_document_id"),
        sa.CheckConstraint("state IN ('queued', 'processing', 'ready', 'failed')", name=op.f("ck_document_versions_valid_state")),
    )
    op.create_index("ix_document_versions_workspace_id", "document_versions", ["workspace_id"])
    op.create_index("ix_document_versions_document_id", "document_versions", ["document_id"])
    op.create_table("document_jobs",
        sa.Column("id", sa.Uuid(), primary_key=True), ownership(),
        sa.Column("document_id", sa.Uuid(), sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version_id", sa.Uuid(), sa.ForeignKey("document_versions.id", ondelete="CASCADE")),
        sa.Column("requested_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("message", sa.Text()),
    )
    for name in ("workspace_id", "document_id", "available_at"):
        op.create_index(f"ix_document_jobs_{name}", "document_jobs", [name])


def downgrade():
    op.drop_table("document_jobs")
    op.drop_table("document_versions")
    op.drop_table("documents")
    op.drop_column("workspaces", "corpus_revision")
