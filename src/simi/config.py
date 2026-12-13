"""Local configuration. Secrets never belong in conversation storage."""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Config:
    sheet: Path = ROOT / "examples/robin.yaml"
    db: Path = ROOT / "data/conversations.sqlite3"
    usage_db: Path = ROOT / "data/api-usage.sqlite3"
    conversation_id: str = "first-conversation"
    participant_id: str = "alex"
    participant_name: str = "Alex"
    model: str = "gpt-6-luna"
    api_limit_usd: float = 18.0
    prior_spend_usd: float = 0.0

    @classmethod
    def from_env(cls):
        load_dotenv(ROOT / ".env")

        def path(key, default):
            value = Path(os.getenv(key, str(default))).expanduser()
            return value if value.is_absolute() else ROOT / value

        config = cls(
            sheet=path("CHARACTER_SHEET", cls.sheet),
            db=path("SIMI_DB_PATH", cls.db),
            usage_db=path("SIMI_USAGE_DB_PATH", cls.usage_db),
            conversation_id=os.getenv("SIMI_CONVERSATION_ID", cls.conversation_id),
            participant_id=os.getenv("SIMI_PARTICIPANT_ID", cls.participant_id),
            participant_name=os.getenv("SIMI_PARTICIPANT_NAME", cls.participant_name),
            model=os.getenv("SIMI_MODEL", cls.model),
            api_limit_usd=float(os.getenv("SIMI_API_LIMIT_USD", "18")),
            prior_spend_usd=float(os.getenv("SIMI_PRIOR_API_SPEND_USD", "0")),
        )
        if not 0 < config.api_limit_usd <= 20 or not 0 <= config.prior_spend_usd <= 20:
            raise ValueError("API limits must fit the project's $20 allowance.")
        if not config.conversation_id.strip() or not config.participant_id.strip():
            raise ValueError("Conversation and participant identifiers are required.")
        if config.db.resolve() == config.usage_db.resolve():
            raise ValueError("Conversation and API usage databases must be separate.")
        return config
