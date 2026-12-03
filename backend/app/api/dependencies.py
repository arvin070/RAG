from fastapi import Request
from qdrant_client import AsyncQdrantClient
from redis.asyncio import Redis

from app.services.embeddings import EmbeddingService
from app.services.llm import LLMService


def get_cache(request: Request) -> Redis:
    return request.app.state.redis


def get_vector_store(request: Request) -> AsyncQdrantClient:
    return request.app.state.qdrant


def get_embeddings(request: Request) -> EmbeddingService:
    return request.app.state.embeddings


def get_llm(request: Request) -> LLMService:
    return request.app.state.llm
