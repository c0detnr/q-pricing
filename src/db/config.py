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
    openrouter_model: str = ""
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

    # mem0 (öğrenen bellek katmanı)
    mem0_enabled: bool = True
    mem0_api_key: str = ""
    mem0_embedding_api_key: str = ""
    mem0_vector_store_path: str = ""  # boş = in-memory (chroma)

    # Evolution API (WhatsApp webhook kaynağı)
    evolution_enabled: bool = True
    evolution_url: str = "http://192.168.1.205"  # örn. http://192.168.1.205
    evolution_api_key: str = "120363411910229892"  # instance API key
    evolution_instance_name: str = "emir"  # Evolution'daki instance adı
    evolution_group_jids: str = ""  # virgülle ayrılmış; boş = tüm gruplar
    evolution_webhook_secret: str = ""  # opsiyonel paylaşımlı secret (boş = doğrulama yok)

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8", "extra": "ignore"}


settings = Settings()
