"""Application settings loaded from environment variables."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration for VivaVoce AI FastAPI backend and ingestion."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "VivaVoce AI Backend"
    app_version: str = "0.1.0"

    frontend_origin: str = Field(default="http://localhost:3000")
    max_repo_files: int = Field(default=500, ge=1, le=5000)
    max_file_bytes: int = Field(default=200_000, ge=1024, le=5_000_000)
    max_repo_total_bytes: int = Field(default=10_000_000, ge=10_240, le=100_000_000)
    clone_timeout_seconds: int = Field(default=45, ge=5, le=300)

    llm_provider: str = Field(default="gemini")
    llm_model: str = Field(default="gemini-3.5-flash-lite")
    llm_api_key: str = Field(default="", repr=False)
    gemini_api_key: str = Field(default="", repr=False)
    llm_timeout_seconds: float = Field(default=30.0, ge=1.0, le=120.0)

    @property
    def resolved_llm_provider(self) -> str:
        """Return normalized provider name, treating blank/placeholder as gemini."""
        normalized = self.llm_provider.strip().lower()
        if not normalized or normalized == "your_selected_provider":
            return "gemini"
        return normalized

    @property
    def resolved_llm_model(self) -> str:
        """Return configured Gemini model, falling back to gemini-3.5-flash-lite if blank/placeholder."""
        model = self.llm_model.strip()
        if not model or model == "your_selected_model":
            return "gemini-3.5-flash-lite"
        return model

    @property
    def resolved_llm_api_key(self) -> str:
        """Return LLM_API_KEY or fallback GEMINI_API_KEY without exposing secrets."""
        return self.llm_api_key.strip() or self.gemini_api_key.strip()

    @property
    def is_gemini_enabled(self) -> bool:
        """Return True when Gemini is selected (or default) and a non-empty API key is configured."""
        return (
            self.resolved_llm_provider in {"gemini", "google", "google-genai"}
            and bool(self.resolved_llm_api_key)
        )

    @property
    def cors_origins(self) -> list[str]:
        """Return explicit non-wildcard local origins configured via FRONTEND_ORIGIN."""
        origins = [
            origin.strip().rstrip("/")
            for origin in self.frontend_origin.split(",")
            if origin.strip() and origin.strip() != "*"
        ]
        return origins or ["http://localhost:3000"]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
