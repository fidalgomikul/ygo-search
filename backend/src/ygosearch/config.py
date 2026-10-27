"""Settings, read from environment variables (and a .env file in the working directory)."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=("../.env", ".env"), env_file_encoding="utf-8", extra="ignore"
    )

    database_url: str = "postgresql://ygo:ygo@localhost:5432/ygo"
    data_dir: Path = Path("data")

    ygoprodeck_api_url: str = "https://db.ygoprodeck.com/api/v7"
    # The API blocks you for 1 hour above 20 requests/second. Stay well below it.
    api_requests_per_second: float = 5.0
    # Images come from a separate server that asks you to download each image once.
    image_requests_per_second: float = 5.0
    user_agent: str = "ygo-contextual-search/0.1 (personal project)"

    # How many raw snapshots to keep on disk.
    keep_snapshots: int = 5
    # Refuse to delete cards if a new dump is this much smaller than what we have.
    min_dump_ratio: float = 0.9

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def images_dir(self) -> Path:
        return self.data_dir / "images"


@lru_cache
def get_settings() -> Settings:
    return Settings()
