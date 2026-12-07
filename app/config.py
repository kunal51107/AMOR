from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LiveProvider = Literal["gemini", "openai", "anthropic", "grok"]
ProviderName = Literal["gemini", "openai", "anthropic", "grok", "mock"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_ignore_empty=True, extra="ignore")

    default_llm_provider: ProviderName = "gemini"
    verifier_llm_provider: ProviderName | None = None
    enable_gemini: bool = True
    gemini_api_key: SecretStr = SecretStr("")
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_verifier_model: str | None = None
    enable_grok: bool = False
    xai_api_key: SecretStr = SecretStr("")
    xai_model: str = "grok-4.7"
    enable_mock: bool = True
    enable_tavily: bool = True
    tavily_api_key: SecretStr = SecretStr("")
    openalex_api_key: SecretStr = SecretStr("")
    semantic_scholar_api_key: SecretStr = SecretStr("")
    crossref_mailto: str = ""
    enable_academic: bool = True
    local_corpus_dir: Path | None = None
    database_url: str = "sqlite:///./amor.db"
    environment: Literal["development", "production"] = "development"
    legacy_local: bool = False
    credential_encryption_key: SecretStr = SecretStr("")
    session_secret_key: SecretStr = SecretStr("")
    session_ttl: int = Field(86400, ge=60, le=2592000)
    frontend_origins: str = "http://127.0.0.1:3000,http://localhost:3000"
    cross_site_cookies: bool = False
    max_user_runs: int = Field(1, ge=1, le=8)
    request_body_bytes: int = Field(16384, ge=4096, le=65536)

    @property
    def origins(self) -> list[str]:
        return [item.strip().rstrip("/") for item in self.frontend_origins.split(",") if item.strip()]

    max_execution_tokens: int = Field(30000, ge=512)
    reserved_report_tokens: int = Field(4000, ge=0)
    max_model_calls: int = Field(15, ge=1, le=100)
    max_retrieval_calls: int = Field(36, ge=1, le=250)
    max_retrieval_results: int = Field(100, ge=1, le=500)
    max_reflection_rounds: int = Field(2, ge=0, le=5)
    request_timeout_seconds: float = Field(15.0, gt=0, le=120)
    max_execution_seconds: float = Field(120.0, gt=1, le=600)
    reserved_report_seconds: float = Field(1.0, ge=0)
    retries: int = Field(1, ge=0, le=3)
    retrieval_page_size: int = Field(4, ge=1, le=20)
    retrieval_pages: int = Field(2, ge=1, le=3)
    retrieval_cache_seconds: int = Field(900, ge=0)
    verify_audit_rate: float = Field(0.0, ge=0, le=1)
    max_concurrent_runs: int = Field(2, ge=1, le=16)

    @model_validator(mode="after")
    def reserves_fit(self):
        if "*" in self.origins:
            raise ValueError("FRONTEND_ORIGINS must list individual origins")
        if self.environment == "production":
            if self.legacy_local or not self.origins or any(not origin.startswith("https://") for origin in self.origins):
                raise ValueError("Production requires HTTPS frontend origins and authenticated research")
            if len(secret(self.session_secret_key)) < 32 or not secret(self.credential_encryption_key):
                raise ValueError("Production requires SESSION_SECRET_KEY and CREDENTIAL_ENCRYPTION_KEY")
            if not self.database_url.startswith(("postgresql", "postgres://")):
                raise ValueError("Production requires PostgreSQL")
            if self.local_corpus_dir:
                raise ValueError("A shared local corpus is disabled in production")
        if self.reserved_report_tokens >= self.max_execution_tokens:
            raise ValueError("RESERVED_REPORT_TOKENS must be below MAX_EXECUTION_TOKENS")
        if self.reserved_report_seconds >= self.max_execution_seconds:
            raise ValueError("RESERVED_REPORT_SECONDS must be below MAX_EXECUTION_SECONDS")
        return self


def secret(value: SecretStr) -> str:
    return value.get_secret_value().strip()
