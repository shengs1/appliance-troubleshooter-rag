"""Module quan ly cau hinh ung dung (Configuration Management).

Su dung pydantic-settings de:
1. Doc bien moi truong tu file .env (neu co).
2. Gan gia tri mac dinh an toan khi chua co file .env.
3. Kiem tra kieu du lieu hop le (type validation).
"""

from functools import lru_cache
from fastapi import Response
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Lop luu tru toan bo cau hinh cho he thong RAG."""

    # Cau hinh ung dung chung
    app_name: str = "appliance-troubleshooter-rag"
    app_env: str = "development"
    debug: bool = True

    # Cau hinh ket noi Neo4j (Graph Database)
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: str = ""

    # Cau hinh ket noi ChromaDB (Vector Database)
    chroma_persist_directory: str = "./chroma_data"
    chroma_collection_name: str = "electronics_troubleshooting"

    # Cau hinh mo hinh embedding
    embedding_model_name: str = "BAAI/bge-m3"

    # Cau hinh mo hinh LLM cuc bo (Ollama)
    ollama_base_url: str = "http://localhost:11434"
    llm_model_name: str = "qwen2.5:7b"

    # Cau hinh nguong phat hien cau hoi ngoai pham vi (Scope Guard)
    scope_distance_threshold: float = 0.40

    # Cau hinh trong so Post-Retrieval Reranking
    rerank_brand_bonus: float = 0.08
    rerank_device_bonus: float = 0.08
    rerank_exact_error_code_bonus: float = 0.20
    rerank_both_bonus: float = 0.02
    rerank_exact_question_bonus: float = 0.02

    # Cau hinh co so du lieu quan he SQLite & phien dang nhap
    sqlite_db_path: str = "data/chat_history.db"
    session_expire_days: int = 7
    session_secret_key: str = ""
    db_encryption_key: str = ""

    # Cau hinh SMTP gui email & Dat lai mat khau
    smtp_host: str = "localhost"
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = "noreply@ragchatbot.local"
    smtp_use_tls: bool = True
    dev_capture_reset_email: bool = False
    frontend_base_url: str = "http://localhost:8001"
    password_reset_expire_minutes: int = 15
    password_reset_rate_limit_count: int = 3
    password_reset_rate_limit_minutes: int = 15
    password_reset_cooldown_seconds: int = 15

    @field_validator("password_reset_expire_minutes")
    @classmethod
    def limit_reset_expiry(cls, minutes: int) -> int:
        return min(30, max(15, minutes))

    # Cau hinh Chainlit UI
    chainlit_auth_secret: str = ""
    chainlit_port: int = 8001
    api_port: int = 8000

    # Cau hinh Pydantic Settings
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",  # Bo qua cac bien moi truong khong khai bao
    )


@lru_cache
def get_settings() -> Settings:
    """Tra ve doi tuong Settings (duoc cache lai de tranh doc file lap di lap lai)."""
    return Settings()


def browser_service_urls() -> Response:
    """Cong khai hai cong dich vu de cac trang HTML goi dung may chu."""
    settings = get_settings()
    script = (
        "const serviceUrl = (port) => {"
        "const url = new URL(window.location.origin);"
        "url.port = port;"
        "return url.origin;"
        "};\n"
        f"const API_BASE = serviceUrl({settings.api_port});\n"
        f"const CHAT_BASE = serviceUrl({settings.chainlit_port});\n"
    )
    return Response(script, media_type="text/javascript", headers={"Cache-Control": "no-store"})
