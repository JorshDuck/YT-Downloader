from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """App Settings from .env"""

    DOWNLOAD_DIR: str = "./downloads"
    MAX_CONCURRENT_DOWNLOADS: int = 3
    CORS_ORIGINS: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def download_path(self) -> Path:
        """Ruta de descargas, confinada dentro de backend/"""
        path = (BASE_DIR / self.DOWNLOAD_DIR).resolve()
        if not path.is_relative_to(BASE_DIR.resolve()):
            raise ValueError("DOWNLOAD_DIR debe estar dentro de backend/")
        return path


settings = Settings()