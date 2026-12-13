from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_prefix="FREEAI_", extra="ignore"
    )

    api_key: str = ""
    base_url: str = "https://www.freeai.com/api/v1"
    timeout_s: float = 120.0

    def require_key(self) -> str:
        if not self.api_key:
            raise SystemExit("FREEAI_API_KEY пуст: заполни .env (см. .env.example)")
        return self.api_key
