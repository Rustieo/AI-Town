import os
from dataclasses import dataclass, field

from dotenv import load_dotenv


def optional_int(value: str | None) -> int | None:
    return int(value) if value else None


def thinking_mode(value: str | None) -> str | None:
    if not value:
        return None
    if value not in {"enabled", "disabled", "situational"}:
        raise ValueError("DEEPSEEK_THINKING must be enabled, disabled, situational or empty")
    return value


@dataclass(frozen=True)
class Settings:
    api_key: str = field(default="", repr=False)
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
    web_search: bool = False
    web_max_calls: int = 4
    web_content_chars: int = 12000
    database: str = "data/town.sqlite3"

    def __post_init__(self):
        if not 1 <= self.web_max_calls <= 20 or not 100 <= self.web_content_chars <= 50000:
            raise ValueError("invalid web tool limits")

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        return cls(
            web_search=os.getenv("AI_TOWN_WEB_SEARCH", "0") == "1",
            web_max_calls=int(os.getenv("AI_TOWN_WEB_MAX_CALLS", "4")),
            api_key=os.getenv("DEEPSEEK_API_KEY", ""),
            base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
            model=os.getenv("DEEPSEEK_MODEL", "deepseek-flash"),
            timeout=float(os.getenv("DEEPSEEK_TIMEOUT", "300")),
            max_tokens=optional_int(os.getenv("DEEPSEEK_MAX_TOKENS")),
            thinking=thinking_mode(os.getenv("DEEPSEEK_THINKING")),
            retries=int(os.getenv("DEEPSEEK_RETRIES", "4")),
            backoff=float(os.getenv("DEEPSEEK_BACKOFF", "2")),
            database=os.getenv("AI_TOWN_DB", "data/town.sqlite3"),
        )
