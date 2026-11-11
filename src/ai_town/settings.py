import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

# Model providers: the prefix of their .env settings, their endpoint and default model.
# Both speak the OpenAI-style Chat Completions API; llm.py keeps their differences.
PROVIDERS = {
    "deepseek": {
        "prefix": "DEEPSEEK",
        "base_url": "https://api.deepseek.com",
        "model": "deepseek-flash",
    },
    "openrouter": {
        "prefix": "OPENROUTER",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "google/gemma-4-31b-it",
    },
}


def optional_int(value: str | None) -> int | None:
    return int(value) if value else None


def names(value: str | None) -> tuple[str, ...]:
    """A comma-separated list from .env, without blanks."""
    return tuple(v.strip() for v in (value or "").split(",") if v.strip())


def thinking_mode(value: str | None, prefix: str = "DEEPSEEK") -> str | None:
    if not value:
        return None
    if value not in {"enabled", "disabled", "situational"}:
        raise ValueError(f"{prefix}_THINKING must be enabled, disabled, situational or empty")
    return value


@dataclass(frozen=True)
class Settings:
    api_key: str = field(default="", repr=False)
    # Which provider serves the model requests (PROVIDERS); recorded in run metadata.
    provider: str = "deepseek"
    base_url: str = "https://api.deepseek.com"
    model: str = "deepseek-flash"
    # Thinking models may reason for minutes before answering.
    timeout: float = 300
    # None leaves the completion length to the provider; reasoning counts against it.
    max_tokens: int | None = None
    # "enabled", "disabled" or "situational" (thinking.py); None sends no switch and keeps
    # the provider's default.
    thinking: str | None = None
    # Transport retries (timeouts, 429, 5xx) and the first backoff in seconds, doubling.
    retries: int = 4
    backoff: float = 2.0
    # OpenRouter routing: upstream providers to use, in this order and with no fallback to
    # others (empty: OpenRouter chooses), the quantizations allowed (empty: any), and
    # whether upstreams that may store or train on prompts can serve ("deny" by default).
    upstreams: tuple[str, ...] = ()
    quantizations: tuple[str, ...] = ()
    data_collection: str = "deny"
    web_search: bool = False
    web_max_calls: int = 4
    web_content_chars: int = 12000
    database: str = "data/town.sqlite3"

    def __post_init__(self):
        if not 1 <= self.web_max_calls <= 20 or not 100 <= self.web_content_chars <= 50000:
            raise ValueError("invalid web tool limits")
        if self.provider not in PROVIDERS:
            raise ValueError(f"unknown model provider {self.provider!r}; use {sorted(PROVIDERS)}")
        if self.web_search and self.provider != "deepseek":
            # The search and fetch tools are DeepSeek's own endpoints.
            raise ValueError("web tools are available only with the deepseek provider")
        if self.data_collection not in {"allow", "deny"}:
            raise ValueError("OPENROUTER_DATA_COLLECTION must be allow or deny")

    @property
    def key_name(self) -> str:
        """The .env variable that holds this provider's API key."""
        return f"{PROVIDERS[self.provider]['prefix']}_API_KEY"

    @classmethod
    def from_env(cls, provider: str | None = None) -> "Settings":
        """Settings of `provider`, or of AI_TOWN_PROVIDER (default deepseek). Each provider
        reads its own prefixed variables: DEEPSEEK_MODEL, OPENROUTER_MODEL, ..."""
        load_dotenv()
        provider = provider or os.getenv("AI_TOWN_PROVIDER") or "deepseek"
        if provider not in PROVIDERS:
            raise ValueError(f"unknown model provider {provider!r}; use {sorted(PROVIDERS)}")
        spec = PROVIDERS[provider]
        prefix = spec["prefix"]

        def env(name: str, default: str | None = None) -> str | None:
            return os.getenv(f"{prefix}_{name}", default)

        routing = provider == "openrouter"
        return cls(
            provider=provider,
            web_search=os.getenv("AI_TOWN_WEB_SEARCH", "0") == "1",
            web_max_calls=int(os.getenv("AI_TOWN_WEB_MAX_CALLS", "4")),
            api_key=env("API_KEY", ""),
            base_url=env("BASE_URL") or spec["base_url"],
            model=env("MODEL") or spec["model"],
            timeout=float(env("TIMEOUT") or "300"),
            max_tokens=optional_int(env("MAX_TOKENS")),
            thinking=thinking_mode(env("THINKING"), prefix),
            retries=int(env("RETRIES") or "4"),
            backoff=float(env("BACKOFF") or "2"),
            upstreams=names(env("PROVIDERS")) if routing else (),
            quantizations=names(env("QUANTIZATIONS")) if routing else (),
            data_collection=(env("DATA_COLLECTION") or "deny") if routing else "deny",
            database=os.getenv("AI_TOWN_DB", "data/town.sqlite3"),
        )
