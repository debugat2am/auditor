import re
from pathlib import Path
from typing import List
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent          # backend/
APP_DIR = BASE_DIR / "app"
CONFIG_DIR = APP_DIR / "configs"
DEFAULT_STORAGE = BASE_DIR / "storage"


class Settings(BaseSettings):
    APP_NAME: str = "AUditor"
    APP_ENV: str = "development"
    DB_FILENAME: str = "auditor.db"      # SQLite file name (configurable)
    DATABASE_URL: str = ""               # derived from STORAGE_ROOT + DB_FILENAME when unset
    STORAGE_ROOT: Path = DEFAULT_STORAGE

    # Provisional governance defaults per the submitted Phase 3 proposal
    CONFIDENCE_PROVISIONAL_THRESHOLD: float = 0.85
    RATIO_COMPARISON_TOLERANCE_PCT: float = 0.05
    EXCEL_PARITY_REL_TOLERANCE: float = 1e-9
    DECIMAL_PRECISION: int = 28

    # Public-filing LLM extraction configuration (provider-agnostic; offline fallback by default)
    LLM_PROVIDER: str = "offline"       # offline | gemini | openai_compat
    LLM_MODEL: str = "gemini-2.5-flash"
    LLM_TEMPERATURE: float = 0.0
    LLM_CACHE_ENABLED: bool = True
    GEMINI_API_KEY: str = ""
    OPENAI_API_KEY: str = ""
    OPENAI_BASE_URL: str = ""

    # Modular OCR & Office backends
    OCR_BACKEND: str = "auto"           # auto | rapidocr | tesseract | paddleocr
    OFFICE_BACKEND: str = "auto"        # auto | com_win32 | libreoffice | none
    SOFFICE_PATH: str = ""
    TESSERACT_CMD: str = ""
    RAILWAY_VOLUME_MOUNT_PATH: str = ""

    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Public prototype hardening: read-only API, synthetic demo case only, redacted health,
    # API docs disabled. Leave unset/false for local development and tests.
    PUBLIC_DEMO_MODE: bool = False
    REVIEWER_TOKEN_HASHES: dict[str, str] = Field(default_factory=dict, repr=False)

    @field_validator("REVIEWER_TOKEN_HASHES")
    @classmethod
    def validate_reviewer_keys(cls, hashes: dict[str, str]) -> dict[str, str]:
        # Tolerate copy/paste whitespace and upper-case hex in .env; compare on a canonical form.
        hashes = {str(k).strip(): str(v).strip().lower() for k, v in hashes.items()}
        if len(set(hashes.values())) != len(hashes):
            raise ValueError("Each reviewer needs a distinct credential.")
        for name, digest in hashes.items():
            if not re.fullmatch(r"[A-Za-z0-9_.@-]{2,128}", name) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ValueError("Expected a reviewer ID and lowercase SHA-256 digest.")
        return hashes

    model_config = SettingsConfigDict(
        # Resolve .env independently of the working directory: uvicorn may be started from the repo
        # root or from backend/. Later files win, so backend/.env overrides a repo-root .env.
        env_file=(BASE_DIR.parent / ".env", BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    def model_post_init(self, __context: object) -> None:
        mount = self.RAILWAY_VOLUME_MOUNT_PATH.strip()
        if mount:
            vol_storage = Path(mount) / "storage"
            if "STORAGE_ROOT" not in self.model_fields_set:
                self.STORAGE_ROOT = vol_storage

        if "DATABASE_URL" not in self.model_fields_set or not self.DATABASE_URL:
            target_dir = self.STORAGE_ROOT.resolve()
            db_name = self.DB_FILENAME
            if (
                "DB_FILENAME" not in self.model_fields_set
                and not (target_dir / db_name).exists()
                and (target_dir / "tracenote.db").exists()
            ):
                db_name = "tracenote.db"
            self.DATABASE_URL = f"sqlite:///{(target_dir / db_name).as_posix()}"

    @property
    def cors_origin_list(self) -> List[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]


settings = Settings()
