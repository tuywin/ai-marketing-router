from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    cname_target: str = "ai-marketing.plusclouds.com"
    acme_email: str = "devops@plusclouds.com"
    router_api_key: str = ""
    redis_url: str = "redis://redis:6379/0"
    cache_ttl_seconds: int = 86400
    agent_api_url: str = "http://127.0.0.1:8000"
    agent_api_key: str = ""
    tls_require_verified: bool = True
    app_host: str = "0.0.0.0"
    app_port: int = 8080
    # Optional Component 3: PlusClouds CRM / Flow Bridge (apiv4.plusclouds.com)
    plusclouds_api_url: str = "https://apiv4.plusclouds.com"
    plusclouds_api_token: str = ""
    plusclouds_flow_pipeline_id: str = ""
    plusclouds_flow_stage_id: str = ""
    plusclouds_flow_object_type: str = r"NextDeveloper\CRM\Opportunities"
    plusclouds_crm_account_id: str = ""
    lead_webhook_url: str = ""

    @property
    def data_dir(self) -> Path:
        p = BASE_DIR / "data"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def db_path(self) -> Path:
        return self.data_dir / "router.db"


settings = Settings()
