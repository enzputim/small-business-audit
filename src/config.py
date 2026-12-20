"""Application configuration.

All settings are configurable via environment variables with sensible defaults.
No credentials are stored here; secrets are read from the environment at runtime.
A `.env` file in the repo root is loaded automatically (it is gitignored).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List


def _load_env() -> None:
    """Load variables from a .env file if present (no external dependency)."""
    env_file = Path(__file__).resolve().parents[1] / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


_load_env()


def _env(name: str, default: str) -> str:
    return os.getenv(name, default)


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _env_bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).lower() in ("1", "true", "yes", "on")


@dataclass
class AppConfig:
    # --- directories ---
    repo_root: Path = Path(_env("AUDIT_REPO_ROOT", Path(__file__).resolve().parents[1]))
    private_dir: Path = Path(_env("AUDIT_PRIVATE_DIR", "{repo_root}/private"))
    db_path: Path = Path(_env("AUDIT_DB_PATH", "{private_dir}/audit.db"))
    backup_dir: Path = Path(_env("AUDIT_BACKUP_DIR", "{private_dir}/backups"))
    log_dir: Path = Path(_env("AUDIT_LOG_DIR", "{private_dir}/logs"))
    emails_dir: Path = Path(_env("AUDIT_EMAILS_DIR", "{private_dir}/emails"))
    pdfs_dir: Path = Path(_env("AUDIT_PDFS_DIR", "{private_dir}/pdfs"))
    screenshots_dir: Path = Path(_env("AUDIT_SCREENSHOTS_DIR", "{private_dir}/screenshots"))

    # resolve path templates referencing other config values
    def __post_init__(self) -> None:
        repo_root = str(self.repo_root)
        private_dir = str(self.private_dir).format(repo_root=repo_root)
        self.private_dir = Path(private_dir)
        self.db_path = Path(str(self.db_path).format(repo_root=repo_root, private_dir=private_dir))
        self.backup_dir = Path(str(self.backup_dir).format(repo_root=repo_root, private_dir=private_dir))
        self.log_dir = Path(str(self.log_dir).format(repo_root=repo_root, private_dir=private_dir))
        self.emails_dir = Path(str(self.emails_dir).format(repo_root=repo_root, private_dir=private_dir))
        self.pdfs_dir = Path(str(self.pdfs_dir).format(repo_root=repo_root, private_dir=private_dir))
        self.screenshots_dir = Path(str(self.screenshots_dir).format(repo_root=repo_root, private_dir=private_dir))
        for path in (
            self.private_dir,
            self.backup_dir,
            self.log_dir,
            self.emails_dir,
            self.pdfs_dir,
            self.screenshots_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)
        self.private_dir.mkdir(parents=True, exist_ok=True)

    # --- discovery ---
    discovery_countries: List[str] = field(
        default_factory=lambda: [s.strip() for s in _env("AUDIT_COUNTRIES", "GB,US").split(",") if s.strip()]
    )
    discovery_cities: List[str] = field(
        default_factory=lambda: [s.strip() for s in _env("AUDIT_CITIES", "London,Bristol").split(",") if s.strip()]
    )
    discovery_industries: List[str] = field(
        default_factory=lambda: [s.strip() for s in _env("AUDIT_INDUSTRIES", "bakery,florist,bookshop,cafe,bike shop,pet grooming").split(",") if s.strip()]
    )
    max_new_prospects_per_run: int = _env_int("AUDIT_MAX_NEW_PROSPECTS", 10)
    crawl_limit: int = _env_int("AUDIT_CRAWL_LIMIT", 25)
    crawl_depth: int = _env_int("AUDIT_CRAWL_DEPTH", 3)
    request_timeout_seconds: int = _env_int("AUDIT_REQUEST_TIMEOUT", 20)
    request_delay_seconds: float = _env_int("AUDIT_REQUEST_DELAY", 1)
    user_agent: str = _env("AUDIT_USER_AGENT", "SmallBusinessAudit/1.0 (contact: enzputim@gmail.com)")
    respect_robots_txt: bool = _env_bool("AUDIT_RESPECT_ROBOTS", True)

    # --- AI provider ---
    ai_provider: str = _env("AUDIT_AI_PROVIDER", "opencode")  # opencode | openrouter | mock
    ai_primary_model: str = _env("AUDIT_AI_PRIMARY_MODEL", "google/gemini-2.5-flash-lite")
    ai_fix_model: str = _env("AUDIT_AI_FIX_MODEL", "google/gemini-2.5-flash-lite")
    ai_reviewer_model: str = _env("AUDIT_AI_REVIEWER_MODEL", "google/gemini-2.5-flash-lite")
    ai_fallback_model: str = _env("AUDIT_AI_FALLBACK_MODEL", "google/gemini-2.5-flash-lite")
    ai_temperature: float = float(_env("AUDIT_AI_TEMPERATURE", "0.3"))
    ai_max_tokens: int = _env_int("AUDIT_AI_MAX_TOKENS", 1500)
    ai_timeout_seconds: int = _env_int("AUDIT_AI_TIMEOUT", 60)
    ai_max_retries: int = _env_int("AUDIT_AI_MAX_RETRIES", 3)
    ai_max_cost_per_business: float = float(_env("AUDIT_AI_MAX_COST_PER_BUSINESS", "0.10"))
    ai_max_daily_budget: float = float(_env("AUDIT_AI_MAX_DAILY_BUDGET", "2.00"))
    openrouter_api_key: str = _env("AUDIT_OPENROUTER_API_KEY", "")
    openrouter_base_url: str = _env("AUDIT_OPENROUTER_BASE_URL", "https://api.openrouter.ai/v1")

    # --- OpenCode service (AI provider via local OpenCode service) ---
    opencode_base_url: str = _env("AUDIT_OPENCODE_BASE_URL", "http://127.0.0.1:49374")

    # --- email ---
    email_provider: str = _env("AUDIT_EMAIL_PROVIDER", "mcp")  # mcp | smtp | mock | none
    email_imap_host: str = _env("AUDIT_EMAIL_IMAP_HOST", "imap.gmail.com")
    email_imap_port: int = _env_int("AUDIT_EMAIL_IMAP_PORT", 993)
    email_smtp_host: str = _env("AUDIT_EMAIL_SMTP_HOST", "")
    email_smtp_port: int = _env_int("AUDIT_EMAIL_SMTP_PORT", 587)
    email_address: str = _env("AUDIT_EMAIL_ADDRESS", "")
    email_name: str = _env("AUDIT_EMAIL_NAME", "")
    email_send_enabled: bool = _env_bool("AUDIT_EMAIL_SEND_ENABLED", False)
    email_mcp_socket: str = _env("AUDIT_EMAIL_MCP_SOCKET", "")  # path if using MCP stdio

    # --- automation ---
    automation_enabled: bool = _env_bool("AUDIT_AUTOMATION_ENABLED", True)
    automation_scheduler: str = _env("AUDIT_AUTOMATION_SCHEDULER", "opencode")  # opencode | cron | none
    automation_cron: str = _env("AUDIT_AUTOMATION_CRON", "0 9 * * *")
    automation_timezone: str = _env("AUDIT_AUTOMATION_TZ", "Europe/London")
    automation_max_concurrent: int = _env_int("AUDIT_AUTOMATION_MAX_CONCURRENT", 1)

    # --- outreach ---
    max_outreach_per_day: int = _env_int("AUDIT_MAX_OUTREACH_PER_DAY", 5)
    outreach_subject_prefix: str = _env("AUDIT_OUTREACH_SUBJECT_PREFIX", "")

    # --- portfolio ---
    portfolio_public_url: str = _env("AUDIT_PORTFOLIO_URL", "https://enzputim.github.io/small-business-audit/")
    portfolio_publish_enabled: bool = _env_bool("AUDIT_PORTFOLIO_PUBLISH", False)

    # --- quality control ---
    max_recommendations_per_business: int = _env_int("AUDIT_MAX_RECOMMENDATIONS", 3)


CONFIG = AppConfig()
