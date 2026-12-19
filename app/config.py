from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


@dataclass(frozen=True)
class ModelPricing:
    """USD price per 1,000,000 tokens."""

    input_per_1m: Decimal
    cached_input_per_1m: Decimal
    output_per_1m: Decimal


# Official Gemini API global token pricing (USD per 1M tokens).
MODEL_PRICING: dict[str, ModelPricing] = {
    "gemini-4-hydrogen": ModelPricing(
        input_per_1m=Decimal("1.50"),
        cached_input_per_1m=Decimal("0.075"),
        output_per_1m=Decimal("7.50"),
    ),
    "gemini-3.5-flash-lite": ModelPricing(
        input_per_1m=Decimal("0.30"),
        cached_input_per_1m=Decimal("0.030"),
        output_per_1m=Decimal("2.50"),
    ),
    "gemini-3.1-flash-lite": ModelPricing(
        input_per_1m=Decimal("0.25"),
        cached_input_per_1m=Decimal("0.025"),
        output_per_1m=Decimal("1.50"),
    ),
    "gemini-4-neon": ModelPricing(
        input_per_1m=Decimal("3.00"),
        cached_input_per_1m=Decimal("0.15"),
        output_per_1m=Decimal("15.00"),
    ),
    "gemini-4-carbon": ModelPricing(
        input_per_1m=Decimal("5.00"),
        cached_input_per_1m=Decimal("0.25"),
        output_per_1m=Decimal("25.00"),
    ),
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql://postgres:postgres@db:5432/invoices"

    # Pluggable LLM provider: "gemini" (cloud API) or "local" (Ollama / vLLM OpenAI-compatible).
    llm_provider: Literal["gemini", "local"] = "gemini"

    # Google Gemini configuration (google-genai Interactions API)
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_thinking_level: Literal["minimal", "low", "medium", "high", "xhigh"] = "low"

    # On-premise / local OpenAI-compatible configuration (Ollama or vLLM)
    local_llm_base_url: str = "http://ollama:11434/v1"
    local_llm_model: str = "qwen2.5:7b"
    local_llm_api_key: str = "ollama"
    local_gpu_hourly_cost_usd: float = 0.0

    # HTTP & retry controls
    llm_timeout_seconds: float = 120.0
    llm_max_retries: int = 2
    enable_missing_field_verification: bool = True

    # Optional pricing overrides (USD per 1M tokens)
    model_input_price_per_1m: float | None = None
    model_cached_input_price_per_1m: float | None = None
    model_output_price_per_1m: float | None = None

    def get_model_pricing(self, model: str) -> ModelPricing:
        base = MODEL_PRICING.get(
            model,
            ModelPricing(
                input_per_1m=Decimal(0),
                cached_input_per_1m=Decimal(0),
                output_per_1m=Decimal(0),
            ),
        )
        return ModelPricing(
            input_per_1m=(
                Decimal(str(self.model_input_price_per_1m))
                if self.model_input_price_per_1m is not None
                else base.input_per_1m
            ),
            cached_input_per_1m=(
                Decimal(str(self.model_cached_input_price_per_1m))
                if self.model_cached_input_price_per_1m is not None
                else base.cached_input_per_1m
            ),
            output_per_1m=(
                Decimal(str(self.model_output_price_per_1m))
                if self.model_output_price_per_1m is not None
                else base.output_per_1m
            ),
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
