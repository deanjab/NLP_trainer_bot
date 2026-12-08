from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _load_dotenv(path: Path = Path(".env")) -> None:
    """Minimal .env loader (KEY=VALUE lines), real env vars win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


@dataclass
class Settings:
    bot_token: str = ""
    allowed_user_ids: set[int] = field(default_factory=set)
    db_path: str = "data/bot.db"
    dataset_path: str = "data/cards.json"
    raw_dir: str = "data/raw"

    buildin_token: str = ""
    buildin_root_page_id: str = ""
    buildin_base_url: str = "https://api.buildin.ai/v1"

    llm_api_key: str = ""
    llm_base_url: str = "https://api.groq.com/openai/v1"
    llm_model: str = "openai/gpt-oss-120b"
    llm_delay_s: float = 8.0
    theses_model: str = "openai/gpt-oss-20b"
    stt_model: str = "whisper-large-v3-turbo"

    blitz_size: int = 10
    auto_theses: bool = True  # extract missing theses in the background on the server



def load_settings() -> Settings:
    _load_dotenv()
    env = os.environ.get
    ids = {int(x) for x in env("ALLOWED_USER_IDS", "").replace(" ", "").split(",") if x}
    return Settings(
        bot_token=env("BOT_TOKEN", ""),
        allowed_user_ids=ids,
        db_path=env("DB_PATH", "data/bot.db"),
        dataset_path=env("DATASET_PATH", "data/cards.json"),
        raw_dir=env("RAW_DIR", "data/raw"),
        buildin_token=env("BUILDIN_TOKEN", ""),
        buildin_root_page_id=env("BUILDIN_ROOT_PAGE_ID", ""),
        buildin_base_url=env("BUILDIN_BASE_URL", "https://api.buildin.ai/v1"),
        llm_api_key=env("LLM_API_KEY", ""),
        llm_base_url=env("LLM_BASE_URL", "https://api.groq.com/openai/v1"),
        llm_model=env("LLM_MODEL", "openai/gpt-oss-120b"),
        llm_delay_s=float(env("LLM_DELAY_S", "8")),
        theses_model=env("THESES_MODEL", "openai/gpt-oss-20b"),
        stt_model=env("STT_MODEL", "whisper-large-v3-turbo"),
        blitz_size=int(env("BLITZ_SIZE", "10")),
        auto_theses=env("AUTO_THESES", "1").strip().lower() not in ("0", "false", "no", ""),
    )
