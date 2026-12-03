from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, field_validator, model_validator


class EmailInput(BaseModel):
    email: EmailStr = Field(max_length=320)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return value.lower()


class LoginInput(EmailInput):
    password: SecretStr = Field(min_length=1, max_length=128)


class RegisterInput(EmailInput):
    password: SecretStr = Field(min_length=12, max_length=128)
    name: str = Field(min_length=1, max_length=100)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Name must not be blank")
        return value.strip()


class UserOutput(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    email: str
    name: str


class TokenOutput(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_at: datetime
    user: UserOutput


class WorkspaceInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Workspace name must not be blank")
        return value.strip()


class WorkspaceOutput(BaseModel):
    corpus_revision: int = 0
    id: UUID
    name: str
    role: Literal["owner", "member"]


class MemberOutput(BaseModel):
    user_id: UUID
    name: str
    email: str
    role: Literal["owner", "member"]


class WorkspaceBudgetInput(BaseModel):
    monthly_budget_usd: Decimal = Field(gt=0, le=1_000_000, max_digits=12, decimal_places=6)


class WorkspaceBudgetOutput(BaseModel):
    monthly_budget_usd: Decimal
    spent_usd: Decimal
    reserved_usd: Decimal
    remaining_usd: Decimal
    period_start: datetime


class WorkspaceSettingsInput(BaseModel):
    small_model: str = Field(min_length=1, max_length=255)
    large_model: str = Field(min_length=1, max_length=255)
    semantic_similarity_threshold: float = Field(ge=0, le=1)
    cache_ttl_seconds: int = Field(ge=1, le=2_592_000)
    retrieval_count: int = Field(ge=1, le=50)
    context_token_limit: int = Field(ge=256, le=100_000)
    output_token_limit: int = Field(ge=1, le=32_768)
    request_budget_usd: Decimal = Field(gt=0, le=100, max_digits=12, decimal_places=6)

    @field_validator("small_model", "large_model")
    @classmethod
    def model_name(cls, value):
        value = value.strip()
        if "/" not in value:
            raise ValueError("Use a provider-qualified model name such as openai/model or ollama/model")
        return value

    @model_validator(mode="after")
    def context_capacity(self):
        if self.output_token_limit + 128 >= self.context_token_limit:
            raise ValueError("Context limit must exceed the output reserve plus the fixed margin")
        return self


class WorkspaceSettingsOutput(WorkspaceSettingsInput):
    model_config = ConfigDict(from_attributes=True)
    workspace_id: UUID
    updated_at: datetime
