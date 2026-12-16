"""Runtime settings. The defaults run the whole demo with no credentials and no network."""
from typing import Literal

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', extra='ignore')

    db_path: str = 'data/demo.db'
    allowed_hosts: str = 'localhost,127.0.0.1'
    public_base_url: str = 'http://localhost:8080'

    mail_source: Literal['fixture', 'gmail'] = 'fixture'
    llm_provider: Literal['mock', 'anthropic', 'openai'] = 'mock'
    llm_model: str = ''
    llm_api_key: SecretStr | None = None
    llm_base_url: str = 'https://api.openai.com/v1'
    # Lets a viewer watch each pipeline step; has no effect on the results.
    mock_llm_delay_ms: int = 350

    gmail_client_id: str = ''
    gmail_client_secret: SecretStr | None = None
    gmail_refresh_token: SecretStr | None = None
    gmail_query: str = '-in:sent -in:drafts newer_than:7d'
    gmail_max_results: int = 20

    discord_webhook_url: SecretStr | None = None

    @model_validator(mode='after')
    def _require_live_credentials(self):
        if self.llm_provider != 'mock' and not (self.llm_api_key and self.llm_model):
            raise ValueError('LLM_API_KEY and LLM_MODEL are required unless LLM_PROVIDER=mock')
        if self.mail_source == 'gmail' and not (
                self.gmail_client_id and self.gmail_client_secret and self.gmail_refresh_token):
            raise ValueError('GMAIL_CLIENT_ID, GMAIL_CLIENT_SECRET and GMAIL_REFRESH_TOKEN are required')
        return self
