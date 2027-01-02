"""Process-level configuration, read once from the environment.

Anything the user can change at runtime lives in ``settings_store`` instead.
"""

from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Env(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="APPLY_", extra="ignore")

    data_dir: Path = Path("/data")
    # Deliberately outside data_dir so a copy of the data never includes the key.
    secrets_dir: Path = Path("/secrets")
    timezone: str = "America/Los_Angeles"
    log_level: str = "INFO"

    # Hard safety switch. While false, APPLY refuses to click the final submit
    # control on any host outside submit_test_hosts.
    live_submission: bool = False
    submit_test_hosts: str = "localhost,127.0.0.1"

    # Lets connectors and the browser reach private addresses. Tests only.
    allow_private_targets: bool = False

    cookie_secure: bool = False
    session_idle_minutes: int = 240
    session_absolute_hours: int = 72
    allowed_origins: str = ""

    headless: bool = False
    confirmation_seconds: int = 45
    vnc_target: str = "browser:6080"

    # Overridable so the test-suite can point at local mock services.
    greenhouse_api: str = "https://boards-api.greenhouse.io"
    lever_api: str = "https://api.lever.co"
    ashby_api: str = "https://api.ashbyhq.com"
    smartrecruiters_api: str = "https://api.smartrecruiters.com"
    gmail_api: str = "https://gmail.googleapis.com"
    google_token_url: str = "https://oauth2.googleapis.com/token"
    google_auth_url: str = "https://accounts.google.com/o/oauth2/v2/auth"
    google_revoke_url: str = "https://oauth2.googleapis.com/revoke"

    @field_validator("data_dir", "secrets_dir")
    @classmethod
    def _absolute(cls, v: Path) -> Path:
        return v.expanduser().resolve()

    @property
    def db_path(self) -> Path:
        return self.data_dir / "db" / "apply.sqlite3"

    @property
    def resumes_dir(self) -> Path:
        return self.data_dir / "resumes"

    @property
    def sessions_dir(self) -> Path:
        return self.data_dir / "sessions"

    @property
    def screenshots_dir(self) -> Path:
        return self.data_dir / "screenshots"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def test_hosts(self) -> set[str]:
        return {h.strip().lower() for h in self.submit_test_hosts.split(",") if h.strip()}

    def ensure_dirs(self) -> None:
        for d in (
            self.db_path.parent,
            self.resumes_dir,
            self.sessions_dir,
            self.screenshots_dir,
            self.logs_dir,
            self.backups_dir,
            self.secrets_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)


@lru_cache
def env() -> Env:
    e = Env()
    e.ensure_dirs()
    return e
