"""Merkezi yapılandırma — .env değişkenlerini pydantic-settings ile okur."""

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """Uygulama genelindeki yapılandırma değişkenleri.

    Tüm env değişkenleri burada toplanır; proje içinde dağınık os.getenv()
    çağrıları yerine bu sınıf kullanılır.
    """

    # OpenRouter
    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_model: str = "google/gemini-2.0-flash-lite-001"
    openrouter_timeout: int = 60
    openrouter_max_retries: int = 3

    # MySQL
    mysql_host: str = "localhost"
    mysql_port: int = 3306
    mysql_user: str = ""
    mysql_password: str = ""
    mysql_database: str = ""

    # Pipeline
    pipeline_poll_interval_seconds: int = 60
    auto_accept_threshold: float = 0.85

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}


settings = Settings()
