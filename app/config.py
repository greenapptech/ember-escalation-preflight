"""Configuration settings for Escalation Preflight.

Supports both pydantic-settings (when installed in virtualenvs) and zero-dependency
stdlib fallback so unit tests and CLI tools run cleanly in any Python 3.11 environment.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

try:
    from pydantic_settings import BaseSettings, SettingsConfigDict
    HAS_PYDANTIC_SETTINGS = True
except ImportError:
    HAS_PYDANTIC_SETTINGS = False


def _load_dotenv_if_present(env_path: str = ".env") -> None:
    p = Path(env_path)
    if not p.exists():
        return
    for raw_line in p.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k not in os.environ:
            os.environ[k] = v


_load_dotenv_if_present()


if HAS_PYDANTIC_SETTINGS:
    class Settings(BaseSettings):  # type: ignore[misc]
        model_config = SettingsConfigDict(env_file=".env", extra="ignore")

        model_api_key: str = os.environ.get("MODEL_API_KEY", "")
        model_id: str = os.environ.get("MODEL_ID", "muse-ember-1.0")
        model_base_url: str = os.environ.get("MODEL_BASE_URL", "https://api.meta.ai/v1")
        budget_stop_usd: float = float(os.environ.get("BUDGET_STOP_USD", "9.00"))
        budget_hard_cap_usd: float = float(os.environ.get("BUDGET_HARD_CAP_USD", "10.00"))
        per_ticket_cap_usd: float = float(os.environ.get("PER_TICKET_CAP_USD", "0.02"))
        mock_llm: bool = os.environ.get("MOCK_LLM", "1") in ("1", "true", "True", "yes")
        use_cache: bool = os.environ.get("USE_CACHE", "1") in ("1", "true", "True", "yes")

        # Pricing per 1,000,000 tokens (Meta Muse Ember pricing)
        price_input_per_m: float = 0.10
        price_cached_input_per_m: float = 0.004
        price_output_per_m: float = 0.50

        # Long-context tier (>200,000 input tokens applied to whole request)
        long_context_threshold_tokens: int = 200_000
        price_long_input_per_m: float = 0.30
        price_long_cached_per_m: float = 0.012
        price_long_output_per_m: float = 1.50

        # Agent limits
        max_tool_rounds: int = 6
        tool_round_max_tokens: int = 2000
        final_call_max_tokens: int = 2400
        tool_round_reasoning_effort: str = os.environ.get("TOOL_ROUND_REASONING_EFFORT", "low")
        final_reasoning_effort: str = os.environ.get("FINAL_REASONING_EFFORT", "low")

        # Storage paths
        db_path: str = os.environ.get("PREFLIGHT_DB_PATH", "traces/preflight_ledger.sqlite3")
        traces_dir: str = os.environ.get("PREFLIGHT_TRACES_DIR", "traces")
else:
    @dataclass
    class Settings:
        model_api_key: str = ""
        model_id: str = "muse-ember-1.0"
        model_base_url: str = "https://api.meta.ai/v1"
        budget_stop_usd: float = 9.00
        budget_hard_cap_usd: float = 10.00
        per_ticket_cap_usd: float = 0.02
        mock_llm: bool = True
        use_cache: bool = True

        # Pricing per 1,000,000 tokens (Meta Muse Ember pricing)
        price_input_per_m: float = 0.10
        price_cached_input_per_m: float = 0.004
        price_output_per_m: float = 0.50

        # Long-context tier (>200,000 input tokens applied to whole request)
        long_context_threshold_tokens: int = 200_000
        price_long_input_per_m: float = 0.30
        price_long_cached_per_m: float = 0.012
        price_long_output_per_m: float = 1.50

        # Agent limits
        max_tool_rounds: int = 6
        tool_round_max_tokens: int = 2000
        final_call_max_tokens: int = 2400
        tool_round_reasoning_effort: str = "low"
        final_reasoning_effort: str = "low"

        # Storage paths
        db_path: str = "traces/preflight_ledger.sqlite3"
        traces_dir: str = "traces"

        def __post_init__(self) -> None:
            if "MODEL_API_KEY" in os.environ and not self.model_api_key:
                self.model_api_key = os.environ["MODEL_API_KEY"]
            if "MODEL_ID" in os.environ and self.model_id == "muse-ember-1.0":
                self.model_id = os.environ["MODEL_ID"]
            if "MODEL_BASE_URL" in os.environ and self.model_base_url == "https://api.meta.ai/v1":
                self.model_base_url = os.environ["MODEL_BASE_URL"]
            if "BUDGET_STOP_USD" in os.environ and self.budget_stop_usd == 9.00:
                self.budget_stop_usd = float(os.environ["BUDGET_STOP_USD"])
            if "MOCK_LLM" in os.environ:
                self.mock_llm = os.environ["MOCK_LLM"] in ("1", "true", "True", "yes")
            if "TOOL_ROUND_REASONING_EFFORT" in os.environ and self.tool_round_reasoning_effort == "low":
                self.tool_round_reasoning_effort = os.environ["TOOL_ROUND_REASONING_EFFORT"]
            if "FINAL_REASONING_EFFORT" in os.environ and self.final_reasoning_effort == "low":
                self.final_reasoning_effort = os.environ["FINAL_REASONING_EFFORT"]
            if "PREFLIGHT_DB_PATH" in os.environ and self.db_path == "traces/preflight_ledger.sqlite3":
                self.db_path = os.environ["PREFLIGHT_DB_PATH"]
            if "PREFLIGHT_TRACES_DIR" in os.environ and self.traces_dir == "traces":
                self.traces_dir = os.environ["PREFLIGHT_TRACES_DIR"]


def get_settings() -> Settings:
    return Settings()
