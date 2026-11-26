"""Checks for account, SMTP, and RAG behavior fixed during the review."""

import sqlite3
from pathlib import Path
from runpy import run_path

import pytest
from jwt import InvalidTokenError

from rag_chatbot.auth import create_admin_user, register_user, reset_password_with_token
from rag_chatbot.config import get_settings
from rag_chatbot.database import (
    create_password_reset_token,
    get_user_by_id,
    init_db,
    save_smtp_config_to_db,
    update_user_status,
)
from rag_chatbot.email_service import clear_dev_emails, get_latest_dev_email, send_password_reset_email
from rag_chatbot.rag import generate_rag_answer, has_verified_answer
from rag_chatbot.retrieval import analyze_source_authority


def test_chainlit_session_requires_current_account():
    from chainlit.auth.jwt import create_jwt
    from rag_chatbot.chainlit_app import auth_callback, decode_active_chainlit_jwt

    name, password = "flow_chainlit", "test-account-password"
    user = register_user(name, password, email="flow-chainlit@example.test")
    admin = create_admin_user("flow_admin", password, "flow-admin@example.test")
    session = create_jwt(auth_callback(name, password))
    assert decode_active_chainlit_jwt(session).identifier == name

    update_user_status(user["id"], "locked", admin["id"])
    assert auth_callback(name, password) is None
    with pytest.raises(InvalidTokenError):
        decode_active_chainlit_jwt(session)

    update_user_status(user["id"], "active", admin["id"])
    assert auth_callback(name, password).metadata["auth_version"] != 0
    with pytest.raises(InvalidTokenError):
        decode_active_chainlit_jwt(session)

    fresh_session = create_jwt(auth_callback(name, password))
    token, _ = create_password_reset_token(user["id"])
    assert reset_password_with_token(token, "new-test-account-password")[0]
    with pytest.raises(InvalidTokenError):
        decode_active_chainlit_jwt(fresh_session)


def test_reset_invalidates_other_pending_reset_links():
    user = register_user("flow_reset", "test-reset-password", email="flow-reset@example.test")
    first, _ = create_password_reset_token(user["id"])
    second, _ = create_password_reset_token(user["id"])
    assert reset_password_with_token(first, "replacement-test-password")[0]
    assert not reset_password_with_token(second, "another-test-password")[0]
    assert get_user_by_id(user["id"])["auth_version"] == 1


def test_smtp_export_preserves_accounts_and_rejects_existing_file(tmp_path):
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    export = run_path(str(scripts / "export_clean_smtp_db.py"))["export_clean_smtp_db"]
    import_config = run_path(str(scripts / "import_smtp_config.py"))["import_smtp_config"]
    source, template, target = (tmp_path / f"{name}.sqlite3" for name in ("source", "template", "target"))
    for path in (source, target):
        init_db(str(path))
    register_user("source_user", "test-account-password", db_path=str(source))
    target_user = register_user("target_user", "test-account-password", db_path=str(target))
    save_smtp_config_to_db(
        "smtp.example.test", 587, "demo", "test-only-smtp-value", "sender@example.test",
        db_path=str(source),
    )
    export(str(source), str(template))
    with sqlite3.connect(template) as conn:
        assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
    with pytest.raises(FileExistsError):
        export(str(source), str(template))
    with pytest.raises(ValueError):
        export(str(source), str(source))
    import_config(str(template), str(target))
    assert get_user_by_id(target_user["id"], str(target))["username"] == "target_user"


def test_smtp_real_mode_keeps_recovery_material_out_of_dev_capture(monkeypatch):
    clear_dev_emails()
    settings = get_settings()
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "smtp_host", "localhost")
    monkeypatch.setattr(settings, "smtp_username", "")
    assert not send_password_reset_email("recipient@example.test", "https://example.test", "fixture")
    assert get_latest_dev_email() is None


def test_rag_reports_unavailable_without_returning_retrieved_instructions(monkeypatch):
    from rag_chatbot import rag

    documents = [{
        "question_id": "QTEST", "brand": "Samsung", "device": "Điều hòa",
        "error_code": "CF", "answer": "Nội dung tài liệu thử.", "distance": 0.1,
    }]
    monkeypatch.setattr(rag, "search_hybrid", lambda *args, **kwargs: documents)
    def offline(*args, **kwargs):
        raise ConnectionError("test service offline")
    monkeypatch.setattr(rag, "call_local_llm", offline)
    result = generate_rag_answer("Máy điều hòa Samsung lỗi CF")
    assert result["llm_status"] == "unavailable"
    assert "Nội dung tài liệu thử." not in result["answer"]
    assert not has_verified_answer(result)


def test_source_label_follows_website_hostname():
    official = analyze_source_authority("https://www.samsung.com/vn/support/")
    assert official["is_official"] and official["brand_owner"] == "Samsung"
    general = analyze_source_authority("https://dienmayxanh.com/support/samsung.com")
    assert not general["is_official"] and general["domain"] == "dienmayxanh.com"
