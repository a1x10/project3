from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date


def _str(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _int(name: str, default: int) -> int:
    raw = os.getenv(name)
    return int(raw) if raw not in (None, "") else default


def _float(name: str, default: float) -> float:
    raw = os.getenv(name)
    return float(raw) if raw not in (None, "") else default


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw in (None, ""):
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on", "да")


def _list(name: str) -> list[str]:
    return [x.strip() for x in os.getenv(name, "").split(",") if x.strip()]


def _date(name: str) -> date | None:
    raw = _str(name)
    return date.fromisoformat(raw) if raw else None


def _digits(value: str) -> str:
    return "".join(ch for ch in value if ch.isdigit())


ANTHROPIC_BACKENDS = ("agent_sdk", "messages_api")

DEFAULT_LIMIT_MESSAGE = ("Вы достигли лимита сообщений на сегодня 🙏 Чтобы общаться без ограничений, купите подписку — "
                         "вся информация у техподдержки: {support}")


@dataclass
class Settings:
    llm_backend: str = field(default_factory=lambda: _str("LLM_BACKEND", "openrouter"))
    llm_model: str = field(default_factory=lambda: _str("LLM_MODEL", "claude-opus-5-5"))
    llm_effort: str = field(default_factory=lambda: _str("LLM_EFFORT", "high"))
    llm_memory_model: str = field(default_factory=lambda: _str("LLM_MEMORY_MODEL", "claude-sonnet-5-5"))
    llm_memory_effort: str = field(default_factory=lambda: _str("LLM_MEMORY_EFFORT", "medium"))
    llm_switch_at: date | None = field(default_factory=lambda: _date("LLM_SWITCH_AT"))
    llm_backend_after: str = field(default_factory=lambda: _str("LLM_BACKEND_AFTER", "openrouter"))
    alt_model: str = field(default_factory=lambda: _str("ALT_MODEL"))
    openrouter_api_key: str = field(default_factory=lambda: _str("OPENROUTER_API_KEY"))
    model_off_message: str = field(default_factory=lambda: _str("MODEL_OFF_MESSAGE", "Я пока на паузе 🙏"))
    llm_model_after: str = field(default_factory=lambda: _str("LLM_MODEL_AFTER", "claude-opus-5-5"))
    llm_timeout: float = field(default_factory=lambda: _float("LLM_TIMEOUT", 600))
    llm_max_call_usd: float = field(default_factory=lambda: _float("LLM_MAX_CALL_USD", 1.5))
    llm_web_search: bool = field(default_factory=lambda: _bool("LLM_WEB_SEARCH", True))
    llm_max_turns: int = field(default_factory=lambda: _int("LLM_MAX_TURNS", 5))
    daily_budget_usd: float = field(default_factory=lambda: _float("DAILY_BUDGET_USD", 0.0))
    llm_concurrency: int = field(default_factory=lambda: _int("LLM_CONCURRENCY", 3))

    media_enabled: bool = field(default_factory=lambda: _bool("MEDIA_ENABLED", True))
    media_per_day: int = field(default_factory=lambda: _int("MEDIA_PER_DAY", 0))
    anim_enabled: bool = field(default_factory=lambda: _bool("ANIM_ENABLED", True))
    anim_per_day: int = field(default_factory=lambda: _int("ANIM_PER_DAY", 0))
    html_enabled: bool = field(default_factory=lambda: _bool("HTML_ENABLED", True))
    html_model: str = field(default_factory=lambda: _str("HTML_MODEL", "claude-opus-5-5"))
    html_effort: str = field(default_factory=lambda: _str("HTML_EFFORT", "max"))
    html_max_tokens: int = field(default_factory=lambda: _int("HTML_MAX_TOKENS", 128000))
    html_timeout: float = field(default_factory=lambda: _float("HTML_TIMEOUT", 1500))
    html_task_budget: int = field(default_factory=lambda: _int("HTML_TASK_BUDGET", 100000))
    html_polish: bool = field(default_factory=lambda: _bool("HTML_POLISH", True))
    html_polish_effort: str = field(default_factory=lambda: _str("HTML_POLISH_EFFORT", "max"))
    deck_studio: bool = field(default_factory=lambda: _bool("DECK_STUDIO", True))
    html_per_day: int = field(default_factory=lambda: _int("HTML_PER_DAY", 0))
    html_per_day_total: int = field(default_factory=lambda: _int("HTML_PER_DAY_TOTAL", 0))
    html_concurrency: int = field(default_factory=lambda: _int("HTML_CONCURRENCY", 2))
    video_dl_enabled: bool = field(default_factory=lambda: _bool("VIDEO_DL_ENABLED", True))
    my_style_enabled: bool = field(default_factory=lambda: _bool("MY_STYLE_ENABLED", False))
    style_examples_enabled: bool = field(default_factory=lambda: _bool("STYLE_EXAMPLES_ENABLED", False))
    image_gen_enabled: bool = field(default_factory=lambda: _bool("IMAGE_GEN_ENABLED", True))
    image_gen_model: str = field(default_factory=lambda: _str("IMAGE_GEN_MODEL", "recraft/recraft-v4.1-flash-v2"))
    video_gen_enabled: bool = field(default_factory=lambda: _bool("VIDEO_GEN_ENABLED", True))
    video_gen_model: str = field(default_factory=lambda: _str("VIDEO_GEN_MODEL", "tbc/mischief-1"))
    video_gen_resolution: str = field(default_factory=lambda: _str("VIDEO_GEN_RESOLUTION", "480p"))
    video_gen_seconds: int = field(default_factory=lambda: _int("VIDEO_GEN_SECONDS", 5))
    video_gen_per_day: int = field(default_factory=lambda: _int("VIDEO_GEN_PER_DAY", 0))
    video_long_per_day: int = field(default_factory=lambda: _int("VIDEO_LONG_PER_DAY", 1))
    image_gen_price: float = field(default_factory=lambda: _float("IMAGE_GEN_PRICE", 0.007))
    video_dl_per_day: int = field(default_factory=lambda: _int("VIDEO_DL_PER_DAY", 0))
    video_dl_max_seconds: int = field(default_factory=lambda: _int("VIDEO_DL_MAX_SECONDS", 300))
    video_dl_max_mb: int = field(default_factory=lambda: _int("VIDEO_DL_MAX_MB", 30))
    video_dl_cookies: str = field(default_factory=lambda: _str("VIDEO_DL_COOKIES", ""))
    vision_enabled: bool = field(default_factory=lambda: _bool("VISION_ENABLED", True))
    vision_max_images: int = field(default_factory=lambda: _int("VISION_MAX_IMAGES", 3))
    personas_enabled: bool = field(default_factory=lambda: _bool("PERSONAS_ENABLED", True))
    persona_vote_first: bool = field(default_factory=lambda: _bool("PERSONA_VOTE_FIRST", True))
    mark_can_leave: bool = field(default_factory=lambda: _bool("MARK_CAN_LEAVE", True))
    elevenlabs_api_key: str = field(default_factory=lambda: _str("ELEVENLABS_API_KEY"))
    elevenlabs_voice_stella: str = field(default_factory=lambda: _str("ELEVENLABS_VOICE_STELLA", "OowtKaZH9N7iuGbsd00l"))
    elevenlabs_voice_mark: str = field(default_factory=lambda: _str("ELEVENLABS_VOICE_MARK", "g1G73EpCIdK4HUyDiLYF"))
    elevenlabs_tts_model: str = field(default_factory=lambda: _str("ELEVENLABS_TTS_MODEL", "eleven_multilingual_v2"))
    video_sound_enabled: bool = field(default_factory=lambda: _bool("VIDEO_SOUND_ENABLED", True))
    calls_enabled: bool = field(default_factory=lambda: _bool(
        "CALLS_ENABLED", "calls" in os.getenv("COMPOSE_PROFILES", "").replace(" ", "").split(",")))
    caller_url: str = field(default_factory=lambda: _str("CALLER_URL", "http://caller:8090"))
    video_watch_enabled: bool = field(default_factory=lambda: _bool("VIDEO_WATCH_ENABLED", True))
    video_watch_model: str = field(default_factory=lambda: _str("VIDEO_WATCH_MODEL", "bytedance-seed/seed-2-1-turbo"))
    video_watch_max_mb: int = field(default_factory=lambda: _int("VIDEO_WATCH_MAX_MB", 64))
    voice_enabled: bool = field(default_factory=lambda: _bool("VOICE_ENABLED", True))
    voice_stt_model: str = field(default_factory=lambda: _str("VOICE_STT_MODEL", "base"))
    voice_tts_voice: str = field(default_factory=lambda: _str("VOICE_TTS_VOICE", "ru_RU-irina-medium"))
    voice_max_seconds: int = field(default_factory=lambda: _int("VOICE_MAX_SECONDS", 180))
    documents_enabled: bool = field(default_factory=lambda: _bool("DOCUMENTS_ENABLED", True))
    sandbox_enabled: bool = field(default_factory=lambda: _bool("SANDBOX_ENABLED", True))
    sandbox_model: str = field(default_factory=lambda: _str("SANDBOX_MODEL", "claude-opus-5-5"))
    sandbox_effort: str = field(default_factory=lambda: _str("SANDBOX_EFFORT", "max"))
    sandbox_project_timeout: float = field(default_factory=lambda: _float("SANDBOX_PROJECT_TIMEOUT", 1800))
    sandbox_per_day: int = field(default_factory=lambda: _int("SANDBOX_PER_DAY", 0))
    sandbox_quick_seconds: float = field(default_factory=lambda: _float("SANDBOX_QUICK_SECONDS", 150))
    sandbox_max_run_usd: float = field(default_factory=lambda: _float("SANDBOX_MAX_RUN_USD", 10))
    sandbox_ultra: str = field(default_factory=lambda: _str("SANDBOX_ULTRA", "projects"))
    outreach_per_day: int = field(default_factory=lambda: _int("OUTREACH_PER_DAY", 0))
    sandbox_ultra_rounds: int = field(default_factory=lambda: _int("SANDBOX_ULTRA_ROUNDS", 3))
    sandbox_ultra_max_usd: float = field(default_factory=lambda: _float("SANDBOX_ULTRA_MAX_USD", 30))
    sandbox_ultra_timeout: float = field(default_factory=lambda: _float("SANDBOX_ULTRA_TIMEOUT", 3600))

    panel_password_1: str = field(default_factory=lambda: _str("PANEL_PASSWORD_1"))
    panel_password_2: str = field(default_factory=lambda: _str("PANEL_PASSWORD_2"))
    panel_origins: list[str] = field(default_factory=lambda: _list("PANEL_ORIGINS") or ["https://a1x10.github.io"])
    panel_public_url: str = field(default_factory=lambda: _str("PANEL_PUBLIC_URL", "https://a1x10.github.io/project3/"))
    panel_session_hours: float = field(default_factory=lambda: _float("PANEL_SESSION_HOURS", 8))
    panel_idle_minutes: float = field(default_factory=lambda: _float("PANEL_IDLE_MINUTES", 30))
    tunnel_metrics_url: str = field(default_factory=lambda: _str("TUNNEL_METRICS_URL", "http://tunnel:2000"))

    giveaway_enabled: bool = field(default_factory=lambda: _bool("GIVEAWAY_ENABLED", True))
    giveaway_public_url: str = field(default_factory=lambda: _str("GIVEAWAY_PUBLIC_URL"))
    giveaway_title: str = field(default_factory=lambda: _str("GIVEAWAY_TITLE", "Розыгрыш"))
    giveaway_prize: str = field(default_factory=lambda: _str("GIVEAWAY_PRIZE", "Безлимитный ИИ на 35 дней"))
    giveaway_smtp_host: str = field(default_factory=lambda: _str("GIVEAWAY_SMTP_HOST"))
    giveaway_smtp_port: int = field(default_factory=lambda: _int("GIVEAWAY_SMTP_PORT", 465))
    giveaway_smtp_user: str = field(default_factory=lambda: _str("GIVEAWAY_SMTP_USER"))
    giveaway_smtp_pass: str = field(default_factory=lambda: _str("GIVEAWAY_SMTP_PASS"))
    giveaway_smtp_from: str = field(default_factory=lambda: _str("GIVEAWAY_SMTP_FROM"))

    evolution_url: str = field(default_factory=lambda: _str("EVOLUTION_URL", "http://evolution:8080").rstrip("/"))
    evolution_api_key: str = field(default_factory=lambda: _str("EVOLUTION_API_KEY"))
    evolution_instance: str = field(default_factory=lambda: _str("EVOLUTION_INSTANCE", "stella"))
    evolution_auto_setup: bool = field(default_factory=lambda: _bool("EVOLUTION_AUTO_SETUP", True))
    webhook_url: str = field(default_factory=lambda: _str("BOT_WEBHOOK_URL", "http://bot:8000/webhook"))
    webhook_secret: str = field(default_factory=lambda: _str("WEBHOOK_SECRET"))

    database_url: str = field(default_factory=lambda: _str("DATABASE_URL", "sqlite:///data/bot.db"))
    data_dir: str = field(default_factory=lambda: _str("DATA_DIR", "data"))
    stickers_dir: str = field(default_factory=lambda: _str("STICKERS_DIR", "data/stickers"))

    bot_name: str = field(default_factory=lambda: _str("BOT_NAME", "Стелла"))
    bot_model_name: str = field(default_factory=lambda: _str("BOT_MODEL_NAME", "Stells"))
    bot_creator: str = field(default_factory=lambda: _str("BOT_CREATOR", "Алексей"))
    bot_project: str = field(default_factory=lambda: _str("BOT_PROJECT", "Codex"))
    swear_level: int = field(default_factory=lambda: _int("SWEAR_LEVEL", 0))
    timezone: str = field(default_factory=lambda: _str("BOT_TIMEZONE", "Asia/Almaty"))
    audience: str = field(default_factory=lambda: _str("BOT_AUDIENCE", "school"))
    prompt_style: str = field(default_factory=lambda: _str("PROMPT_STYLE", "minimal"))

    owner_phone: str = field(default_factory=lambda: _digits(_str("OWNER_PHONE")))
    admin_phones: list[str] = field(default_factory=lambda: [_digits(x) for x in _list("ADMIN_PHONES")])
    allow_dms: bool = field(default_factory=lambda: _bool("ALLOW_DMS", True))
    friends_mode: bool = field(default_factory=lambda: _bool("FRIENDS_MODE", False))
    allowed_groups: list[str] = field(default_factory=lambda: _list("ALLOWED_GROUPS"))
    telegram_bot_token: str = field(default_factory=lambda: _str("TELEGRAM_BOT_TOKEN"))
    telegram_owner_id: str = field(default_factory=lambda: _str("TELEGRAM_OWNER_ID"))
    telegram_allowed_chats: list[str] = field(default_factory=lambda: _list("TELEGRAM_ALLOWED_CHATS"))
    telegram_dm_per_day: int = field(default_factory=lambda: _int("TELEGRAM_DM_PER_DAY", 0))

    free_replies_per_day: int = field(default_factory=lambda: _int("FREE_REPLIES_PER_DAY", 0))
    limit_message: str = field(default_factory=lambda: _str("LIMIT_MESSAGE") or DEFAULT_LIMIT_MESSAGE)
    support_contact: str = field(default_factory=lambda: _str("SUPPORT_CONTACT"))

    reply_delay_min: float = field(default_factory=lambda: _float("REPLY_DELAY_MIN", 2))
    reply_delay_max: float = field(default_factory=lambda: _float("REPLY_DELAY_MAX", 5))
    batch_window_min: float = field(default_factory=lambda: _float("BATCH_WINDOW_MIN", 3))
    batch_window_max: float = field(default_factory=lambda: _float("BATCH_WINDOW_MAX", 5))
    batch_max_wait: float = field(default_factory=lambda: _float("BATCH_MAX_WAIT", 12))
    typing_chars_per_sec: float = field(default_factory=lambda: _float("TYPING_CHARS_PER_SEC", 9))
    typo_rate: float = field(default_factory=lambda: _float("TYPO_RATE", 0.0))
    typo_fix_rate: float = field(default_factory=lambda: _float("TYPO_FIX_RATE", 0.4))
    max_bubbles: int = field(default_factory=lambda: _int("MAX_BUBBLES", 3))
    rate_limit_per_min: int = field(default_factory=lambda: _int("RATE_LIMIT_PER_MIN", 20))
    chime_default: str = field(default_factory=lambda: _str("CHIME_IN", "rare"))
    continue_window: float = field(default_factory=lambda: _float("CONTINUE_WINDOW", 120))
    history_window: int = field(default_factory=lambda: _int("HISTORY_WINDOW", 40))
    owner_takeover_minutes: int = field(default_factory=lambda: _int("OWNER_TAKEOVER_MINUTES", 30))
    reply_stale_minutes: float = field(default_factory=lambda: _float("REPLY_STALE_MINUTES", 30))
    reply_each_max: int = field(default_factory=lambda: _int("REPLY_EACH_MAX", 5))

    initiative_per_week: float = field(default_factory=lambda: _float("INITIATIVE_PER_WEEK", 1))
    initiative_hours: str = field(default_factory=lambda: _str("INITIATIVE_HOURS", "10-22"))
    initiative_min_gap_hours: float = field(default_factory=lambda: _float("INITIATIVE_MIN_GAP_HOURS", 36))
    initiative_quiet_minutes: float = field(default_factory=lambda: _float("INITIATIVE_QUIET_MINUTES", 60))
    initiative_open_minutes: float = field(default_factory=lambda: _float("INITIATIVE_OPEN_MINUTES", 30))

    memory_extract_every: int = field(default_factory=lambda: _int("MEMORY_EXTRACT_EVERY", 15))
    memory_facts_in_prompt: int = field(default_factory=lambda: _int("MEMORY_FACTS_IN_PROMPT", 15))
    memory_people_in_prompt: int = field(default_factory=lambda: _int("MEMORY_PEOPLE_IN_PROMPT", 20))
    memory_max_facts: int = field(default_factory=lambda: _int("MEMORY_MAX_FACTS", 150))
    memory_share_across_chats: bool = field(default_factory=lambda: _bool("MEMORY_SHARE_ACROSS_CHATS", False))

    casino_start_balance: int = field(default_factory=lambda: _int("CASINO_START_BALANCE", 2000))
    casino_bonus: int = field(default_factory=lambda: _int("CASINO_BONUS", 500))
    casino_bonus_hours: float = field(default_factory=lambda: _float("CASINO_BONUS_HOURS", 12))
    casino_min_bet: int = field(default_factory=lambda: _int("CASINO_MIN_BET", 10))

    sticker_collect: bool = field(default_factory=lambda: _bool("STICKER_COLLECT", True))
    sticker_collect_limit: int = field(default_factory=lambda: _int("STICKER_COLLECT_LIMIT", 500))

    alert_webhook_url: str = field(default_factory=lambda: _str("ALERT_WEBHOOK_URL"))
    log_level: str = field(default_factory=lambda: _str("LOG_LEVEL", "INFO"))

    def backend_for(self, today: date) -> tuple[str, str]:
        if self.llm_switch_at and today >= self.llm_switch_at:
            kind, model = self.llm_backend_after, self.llm_model_after
        else:
            kind, model = self.llm_backend, self.llm_model
        if kind not in ANTHROPIC_BACKENDS and kind != "off":
            kind, model = "openrouter", self.alt_model
        return kind, model

    def model_off(self, today: date | None = None) -> bool:
        return self.backend_for(today or self.local_today())[0] == "off"

    def anthropic_off(self, today: date | None = None) -> bool:
        return self.backend_for(today or self.local_today())[0] not in ANTHROPIC_BACKENDS

    def local_today(self) -> date:
        from datetime import datetime
        from zoneinfo import ZoneInfo

        try:
            return datetime.now(ZoneInfo(self.timezone)).date()
        except Exception:
            return date.today()

    def initiative_window(self) -> tuple[int, int]:
        try:
            start, end = (int(x) for x in self.initiative_hours.split("-", 1))
        except ValueError:
            return 10, 22
        start = max(0, min(start, 23))
        end = 24 if end in (0, 24) else max(1, min(end, 23))
        if start == end:
            return 0, 24
        return start, end

    def is_owner(self, phone: str | None) -> bool:
        if not phone:
            return False
        tg = self.telegram_owner_id.strip()
        return phone == self.owner_phone or bool(tg) and phone == f"tg{tg}"

    def is_admin(self, phone: str | None) -> bool:
        if not phone:
            return False
        return self.is_owner(phone) or phone in self.admin_phones


settings = Settings()
