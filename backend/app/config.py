"""
Typed application settings and code-enforced hard guardrail constants.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


ENV_FILE_PATH = Path(__file__).resolve().parent.parent / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE_PATH),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Required $0 infrastructure (validated at DB/provider runtime so offline tests never crash on import)
    database_url: str = ""
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_fallback_models: str = "gemini-2.5-flash"

    # Company #2 (Groq), Company #3 (OpenRouter) & Tavily Search
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"
    groq_fallback_models: str = "openai/gpt-oss-20b,qwen/qwen3.8-27b,llama-3.3-70b-versatile"
    openrouter_api_key: str = ""
    openrouter_model: str = "openrouter/free"
    openrouter_fallback_models: str = (
        "baidu/ernie-5.5-flash-preview:free,"
        "nvidia/nemotron-3.5-lightning:free,"
        "nvidia/nemotron-3-ultra-550b-a55b:free"
    )
    tavily_api_key: str = ""

    # Auth & CORS
    auth_mode: str = "dev"  # "dev" locally, "jwt" in production
    auth_secret: str = "dev_only_local_secret_change_in_prod"
    allowed_origins: str = "http://localhost:3000"
    trust_proxy_headers: bool = False

    # Hard code-level execution caps (NEVER prompt-only!)
    max_concurrent_runs: int = 3
    llm_timeout_seconds: float = 18.0
    openrouter_timeout_seconds: float = 40.0
    tool_timeout_seconds: float = 10.0
    node_run_timeout_seconds: float = 60.0
    circuit_cooldown_seconds: int = 60
    circuit_auth_cooldown_seconds: int = 600
    retry_after_min_seconds: float = 5.0
    retry_after_max_seconds: float = 300.0
    max_rounds: int = 2
    max_llm_calls: int = 8
    max_searches: int = 3
    max_fetches: int = 4
    max_repair_retries: int = 1
    daily_free_run_quota: int = 3
    ip_rate_limit_per_min: int = 25
    checkpoint_retention_days: int = 7

    # Optional Langfuse OpenTelemetry Tracing (clean no-op if keys omitted)
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "https://cloud.langfuse.com"
    langfuse_enabled: bool = True

    @property
    def cors_origins_list(self) -> list[str]:
        return [
            origin.strip().rstrip("/")
            for origin in self.allowed_origins.split(",")
            if origin.strip()
        ]

    @staticmethod
    def _split_models(csv_models: str) -> list[str]:
        return [m.strip() for m in csv_models.split(",") if m.strip()]

    def models_for_provider(self, provider: str) -> list[str]:
        """Return deduplicated ordered model list for a provider."""
        p = provider.lower().strip()
        raw: list[str]
        if p == "gemini":
            raw = [self.gemini_model, *self._split_models(self.gemini_fallback_models)]
        elif p == "groq":
            raw = [self.groq_model, *self._split_models(self.groq_fallback_models)]
        elif p == "openrouter":
            explicit_models = self._split_models(self.openrouter_fallback_models)
            if self.openrouter_model.strip() == "openrouter/free" and explicit_models:
                raw = [*explicit_models, self.openrouter_model]
            else:
                raw = [self.openrouter_model, *explicit_models]
        elif p == "anthropic":
            raw = ["claude-sonnet-4-5"]
        elif p == "openai":
            raw = ["gpt-4o-mini"]
        else:
            raw = []

        deduped: list[str] = []
        for model in raw:
            m = model.strip()
            if m and m not in deduped:
                deduped.append(m)
        return deduped


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
