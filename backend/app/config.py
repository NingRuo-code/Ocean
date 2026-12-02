from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from .monthly_models import MonthlyResearchApproval

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    app_name: str = "Ocean Front Offline API"
    api_prefix: str = "/api"
    raw_data_dir: Path = PROJECT_ROOT / "data" / "raw"
    cache_dir: Path = PROJECT_ROOT / "data" / "cache"
    prototype_data_dir: Path = PROJECT_ROOT / "frontend" / "prototype" / "data"
    dataset_id: str = "global-daily-mesoscale-front-v1"
    dataset_version: str = "V1.0"
    ai_provider: str = "rules"
    local_llm_endpoint: str = "http://127.0.0.1:11434/api/generate"
    local_llm_model: str = "qwen2.5:1.5b-instruct"
    ai_timeout_seconds: float = 3.0
    monthly_execution_token: SecretStr | None = None
    case_store_path: Path | None = None
    case_chart_png_node: Path | None = None
    case_chart_png_browser: Path | None = None
    synthetic_run_store_path: Path | None = None
    qualified_distance_run_store_path: Path | None = None
    owner_tracking_run_store_path: Path | None = None
    owner_prediction_run_store_path: Path | None = None
    owner_prediction_batch_registry_path: Path | None = None
    advice_front_display_enabled: bool = True
    advice_release_path: Path | None = None
    advice_release_sha256: str | None = None
    demo_effort_summary_path: Path | None = None
    owner_environment_catalog_store_path: Path | None = None
    owner_preparation_registry_path: Path | None = None
    owner_preparation_manifest_path: Path | None = None
    owner_preparation_store_path: Path | None = None
    owner_preparation_payload_budget_bytes: int | None = Field(default=None, ge=1)
    owner_preparation_cleanup_min_bytes: int | None = Field(default=None, ge=1)
    support_snapshot_path: Path | None = None
    support_state_path: Path | None = None
    monthly_distance_input_path: Path | None = None
    monthly_research_input_path: Path | None = None
    monthly_research_approval: MonthlyResearchApproval | None = None

    model_config = SettingsConfigDict(
        env_prefix="OCEAN_",
        env_file=PROJECT_ROOT / ".env",
        extra="ignore",
    )


settings = Settings()
