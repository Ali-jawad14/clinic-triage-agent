from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    groq_api_key: str
    groq_model: str = "llama-3.3-70b-versatile"
    sqlite_db_path: str = str(BASE_DIR / "clinic_triage.db")
    kb_dir: str = str(BASE_DIR / "clinic_kb")
    workspace_dir: str = str(BASE_DIR / "workspace")

    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
Path(settings.workspace_dir).mkdir(parents=True, exist_ok=True)