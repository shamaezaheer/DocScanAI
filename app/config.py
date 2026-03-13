from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # App
    APP_HOST: str = "0.0.0.0"
    APP_PORT: int = 8000
    APP_ENV: str = "development"
    APP_LOG_LEVEL: str = "info"

    # Database
    DATABASE_URL: str = "postgresql+asyncpg://docscan:docscan@localhost:5432/docscan"
    DATABASE_POOL_SIZE: int = 10

    # Redis
    REDIS_URL: str = "redis://localhost:6379/0"

    # VLM
    VLM_BACKEND: str = "vllm"
    VLM_MODEL: str = "Qwen/Qwen2.5-VL-3B-Instruct"
    VLM_ENDPOINT: str = "http://localhost:8100/v1"
    VLM_MAX_TOKENS: int = 4096
    VLM_TEMPERATURE: float = 0.7

    # OCR
    OCR_LANGUAGES: str = "en,bengali"
    OCR_USE_GPU: bool = False
    OCR_DET_MODEL: str = "PP-OCRv4"
    OCR_REC_MODEL: str = "PP-OCRv4"

    # Dictionary
    DICT_CACHE_TTL_SECONDS: int = 300
    DICT_MIN_CONFIDENCE: float = 0.8
    DICT_FUZZY_THRESHOLD: float = 0.85

    # File storage
    STORAGE_BACKEND: str = "local"
    STORAGE_LOCAL_PATH: str = "./uploads"
    STORAGE_S3_BUCKET: str = "docscan-uploads"
    STORAGE_S3_REGION: str = "ap-south-1"

    # Routing thresholds
    BANGLA_RATIO_THRESHOLD: float = 0.7
    DICT_COVERAGE_THRESHOLD: float = 0.5
    DICT_ONLY_THRESHOLD: float = 0.8
    CONFIDENCE_REVIEW_THRESHOLD: float = 0.7

    # Rate limiting
    RATE_LIMIT_PER_MINUTE: int = 10
    RATE_LIMIT_BURST: int = 3

    model_config = {"env_file": ".env", "case_sensitive": True}


settings = Settings()
