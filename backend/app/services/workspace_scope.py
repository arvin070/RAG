from qdrant_client.models import FieldCondition, Filter, MatchValue
from sqlalchemy import select

from app.api.authorization import AuthorizedWorkspace


def workspace_select(model, access: AuthorizedWorkspace):
    """Start resource reads from an authorized scope, then add resource predicates."""
    return select(model).where(model.workspace_id == access.id)


def workspace_vector_filter(access: AuthorizedWorkspace) -> Filter:
    """Workspace-only filter for non-document collections.

    Documents MUST use document_vectors.search_active_chunks, which also excludes
    staged, superseded, and deleted document versions.
    """
    return Filter(must=[FieldCondition(
        key="workspace_id", match=MatchValue(value=str(access.id)),
    )])
