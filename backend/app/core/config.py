from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[2] / ".env",
        env_file_encoding="utf-8", extra="ignore",
    )
    app_name: str = "RAGBalance"
    environment: Literal["development", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    cors_origins: list[str] = ["http://localhost:5173"]
    storage_root: Path = Path(__file__).resolve().parents[2] / "storage"
    upload_max_bytes: int = Field(default=20 * 1024 * 1024, ge=1024, le=100 * 1024 * 1024)
    document_max_characters: int = Field(default=2_000_000, ge=1000)
    document_max_pages: int = Field(default=1000, ge=1)
    docx_max_uncompressed_bytes: int = Field(default=100 * 1024 * 1024, ge=1024)
    chunk_size: int = Field(default=800, ge=100, le=8000)
    chunk_overlap: int = Field(default=120, ge=0)
    document_max_chunks: int = Field(default=10000, ge=1)
    embedding_batch_size: int = Field(default=32, ge=1, le=128)

    @model_validator(mode="after")
    def ingestion_configuration(self):
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("CHUNK_OVERLAP must be smaller than CHUNK_SIZE")
        if not self.storage_root.is_absolute():
            raise ValueError("STORAGE_ROOT must be an absolute path shared by API and worker")
        return self

    answer_cache_enabled: bool = True
    answer_cache_ttl_seconds: int = Field(default=3600, ge=1, le=2592000)
    answer_cache_similarity_threshold: float = Field(default=0.92, ge=0, le=1)
    answer_cache_candidates: int = Field(default=5, ge=1, le=25)
    answer_cache_collection: str = "answer_cache"
    cache_operation_timeout_seconds: float = Field(default=3, gt=0, le=30)
    prompt_config_version: str = Field(default="rag-prompt-v1", min_length=1)
    embedding_config_version: str = Field(default="sentence-transformers-v1", min_length=1)

    @model_validator(mode="after")
    def cache_configuration(self):
        if self.answer_cache_collection == self.qdrant_collection:
            raise ValueError("ANSWER_CACHE_COLLECTION must differ from QDRANT_COLLECTION")
        return self

    retrieval_resolve_followups: bool = True
    retrieval_history_turns: int = Field(default=3, ge=1, le=8)
    retrieval_history_characters: int = Field(default=1500, ge=100, le=8000)
    retrieval_hybrid_enabled: bool = True
    retrieval_candidates: int = Field(default=24, ge=1, le=100)
    retrieval_optional_timeout_seconds: float = Field(default=2, gt=0, le=30)
    retrieval_rerank_enabled: bool = True
    retrieval_lexical_weight: float = Field(default=0.02, ge=0, le=1)
    ingestion_config_version: str = Field(default="structure-v2", min_length=1)
    chunk_token_limit: int = Field(default=800, ge=32, le=2000)

    chat_context_token_limit: int = Field(default=4096, ge=256, le=100000)
    chat_history_token_limit: int = Field(default=2048, ge=0, le=50000)
    chat_history_turns: int = Field(default=8, ge=0, le=50)
    chat_retrieval_top_k: int = Field(default=8, ge=1, le=50)
    chat_min_similarity: float = Field(default=0.25, ge=-1, le=1)
    context_max_chunks: int = Field(default=8, ge=1, le=50)
    context_overlap_threshold: float = Field(default=0.82, ge=0.5, le=1)
    context_shingle_words: int = Field(default=5, ge=2, le=20)
    context_document_repeat_penalty: float = Field(default=0.03, ge=0, le=1)

    singleflight_enabled: bool = True
    singleflight_lock_ttl_seconds: int = Field(default=60, ge=15, le=1800)
    singleflight_wait_timeout_seconds: float = Field(default=240, gt=0, le=1800)
    singleflight_poll_interval_seconds: float = Field(default=0.25, ge=0.05, le=5)
    singleflight_result_ttl_seconds: int = Field(default=30, ge=5, le=300)

    router_version: str = Field(default="rules-v1", min_length=1)
    router_large_score_threshold: int = Field(default=4, ge=1, le=20)
    router_question_length_threshold: int = Field(default=500, ge=50, le=8000)
    router_complexity_signal_threshold: int = Field(default=2, ge=1, le=20)
    router_context_token_threshold: int = Field(default=2500, ge=100)
    router_low_relevance_threshold: float = Field(default=0.45, ge=-1, le=1)
    router_multi_document_minimum: int = Field(default=2, ge=2, le=20)
    router_request_budget_usd: float = Field(default=0.05, gt=0)
    workspace_monthly_budget_usd: float = Field(default=25.0, gt=0)
    provider_max_attempts: int = Field(default=2, ge=1, le=5)
    provider_retry_base_seconds: float = Field(default=0.5, ge=0, le=10)
    provider_large_to_small_fallback: bool = True

    @model_validator(mode="after")
    def chat_configuration(self):
        if self.llm_max_tokens + 1024 >= self.small_model_context_tokens:
            raise ValueError("SMALL_MODEL_CONTEXT_TOKENS must leave room for the prompt and LLM_MAX_TOKENS")
        if self.llm_max_tokens + 1024 >= self.large_model_context_tokens:
            raise ValueError("LARGE_MODEL_CONTEXT_TOKENS must leave room for the prompt and LLM_MAX_TOKENS")
        if self.singleflight_wait_timeout_seconds <= self.singleflight_lock_ttl_seconds:
            raise ValueError("SINGLEFLIGHT_WAIT_TIMEOUT_SECONDS must exceed SINGLEFLIGHT_LOCK_TTL_SECONDS")
        return self

    auth_token_ttl_minutes: int = Field(default=60, ge=1, le=10080)
    database_url: SecretStr
    redis_url: SecretStr
    celery_broker_url: SecretStr
    celery_result_backend: SecretStr
    qdrant_url: str = "http://localhost:6333"
    qdrant_api_key: SecretStr = SecretStr("")
    qdrant_collection: str = "documents"
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_device: str = "cpu"
    small_model: str = "openai/gpt-4o-mini"
    large_model: str = "openai/gpt-4o"
    small_model_api_key: SecretStr = SecretStr("")
    large_model_api_key: SecretStr = SecretStr("")
    small_model_api_base: str = ""
    large_model_api_base: str = ""
    small_model_context_tokens: int = Field(default=16384, ge=2048)
    large_model_context_tokens: int = Field(default=128000, ge=2048)
    small_model_input_cost_per_million: float = Field(default=0.15, ge=0)
    small_model_output_cost_per_million: float = Field(default=0.60, ge=0)
    large_model_input_cost_per_million: float = Field(default=2.50, ge=0)
    large_model_output_cost_per_million: float = Field(default=10.0, ge=0)
    embedding_cost_per_million: float | None = Field(default=None, ge=0)
    llm_timeout_seconds: float = Field(default=60, gt=0)
    llm_max_tokens: int = Field(default=1024, gt=0)

    @field_validator("database_url")
    @classmethod
    def async_postgres_url(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith("postgresql+asyncpg://"):
            raise ValueError("DATABASE_URL must use postgresql+asyncpg")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
