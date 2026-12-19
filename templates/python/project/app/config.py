"""Settings from the environment (prefix {{ENV}}_), with local defaults."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="{{ENV}}_", env_file=".env", extra="ignore")

    service_name: str = "{{name}}"
    api_prefix: str = "/{{name}}"
    port: int = {{port}}


@lru_cache
def get_settings() -> Settings:
    return Settings()
