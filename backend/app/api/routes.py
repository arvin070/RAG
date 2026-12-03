from fastapi import APIRouter
from pydantic import BaseModel

from app.api.auth import router as auth_router
from app.api.cache import router as cache_router
from app.api.conversations import router as conversation_router
from app.api.documents import router as document_router
from app.api.workspaces import router as workspace_router
from app.api.analytics import router as analytics_router

router = APIRouter(prefix="/api/v1")
router.include_router(auth_router)
router.include_router(workspace_router)
router.include_router(document_router)
router.include_router(conversation_router)
router.include_router(cache_router)
router.include_router(analytics_router)


class ApplicationInfo(BaseModel):
    name: str
    version: str
    module: str


@router.get("/info", response_model=ApplicationInfo)
async def application_info() -> ApplicationInfo:
    return ApplicationInfo(name="RAGBalance", version="0.10.0", module="Local Docker setup and documentation")
