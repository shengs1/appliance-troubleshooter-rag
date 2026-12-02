"""Checks for account, SMTP, and RAG behavior fixed during the review."""

import asyncio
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
from rag_chatbot.chat_service import chat_fn


def test_chainlit_session_requires_current_account():
    from chainlit.auth.jwt import create_jwt
    from rag_chatbot.chainlit_app import auth_callback, decode_active_chainlit_jwt

    name, password = "flow_chainlit", "test-account-password"
    user = register_user(name, password, email="flow-chainlit@example.test")
    admin = create_admin_user("flow_admin", password, "flow-admin@example.test")
    session = create_jwt(auth_callback(name, password))
    assert decode_active_chainlit_jwt(session).identifier == name

    update_user_status(user["id"], "locked", admin["id"], reason="Kiểm thử thu hồi phiên")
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


def test_smtp_template_uses_current_key_even_if_source_used_legacy_key(tmp_path, monkeypatch):
    from base64 import urlsafe_b64encode
    from hashlib import sha256

    from cryptography.fernet import Fernet
    from rag_chatbot.database import get_smtp_config_from_db

    scripts = Path(__file__).resolve().parents[1] / "scripts"
    export = run_path(str(scripts / "export_clean_smtp_db.py"))["export_clean_smtp_db"]
    import_config = run_path(str(scripts / "import_smtp_config.py"))["import_smtp_config"]
    source, template, target, invalid = (tmp_path / f"{name}.db" for name in ("source", "template", "target", "invalid"))
    settings = get_settings()
    monkeypatch.setattr(settings, "sqlite_db_path", str(source))
    legacy_secret = "test-legacy-session-secret"
    legacy_key = urlsafe_b64encode(sha256(legacy_secret.encode() + b"rag_chatbot_smtp_encrypted_v1").digest())
    legacy_ciphertext = Fernet(legacy_key).encrypt(b'{"host":"smtp.example.test"}').decode()
    init_db()
    with sqlite3.connect(source) as conn:
        conn.execute("INSERT INTO system_settings VALUES ('smtp_config', ?, '2026-01-01')", (legacy_ciphertext,))

    with pytest.raises(ValueError, match="không giải mã"):
        export(output_db_path=str(invalid))
    assert not invalid.exists()

    monkeypatch.setattr(settings, "session_secret_key", legacy_secret)
    export(output_db_path=str(template))
    monkeypatch.setattr(settings, "session_secret_key", "")
    import_config(str(template), str(target))
    assert get_smtp_config_from_db(str(target)) == {"host": "smtp.example.test"}

    with sqlite3.connect(source) as conn:
        assert conn.execute("SELECT value FROM system_settings WHERE key = 'smtp_config'").fetchone()[0] == legacy_ciphertext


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


def test_chat_shows_only_the_matching_source_link(monkeypatch):
    from rag_chatbot import chat_service

    url = "https://www.samsung.com/vn/support/"
    result = {
        "answer": "Kiểm tra và vệ sinh lưới lọc.",
        "llm_status": "success",
        "validation": {"status": "pass"},
        "retrieved_documents": [
            {"brand": "Samsung", "device": "Điều hòa", "source_url": "javascript:bad"},
            {"brand": "LG", "device": "Điều hòa", "source_url": "https://www.lg.com/vn/"},
            {"brand": "Samsung", "device": "Điều hòa", "source_url": url},
        ],
    }
    monkeypatch.setattr(chat_service, "generate_rag_answer", lambda question: result)
    history, _ = chat_fn("Máy điều hòa Samsung lỗi CF")
    assert history[-1]["content"].split("**Nguồn tham khảo đối chiếu:**\n")[1] == f"- [{url}]({url})"


def test_chainlit_history_search_pagination_and_feedback(tmp_path):
    from chainlit.types import Feedback, Pagination, ThreadFilter
    from rag_chatbot.auth import register_user
    from rag_chatbot.chainlit_data_layer import SQLiteDataLayer
    from rag_chatbot.database import create_conversation, init_db

    db_path = str(tmp_path / "threads.db")
    init_db(db_path)
    owner = register_user("owner", "fixture-password", "owner@example.test", db_path=db_path)
    other = register_user("other", "fixture-password", "other@example.test", db_path=db_path)
    first = create_conversation(owner["id"], "Điều hòa Samsung", db_path=db_path)
    second = create_conversation(owner["id"], "Tủ lạnh LG", db_path=db_path)
    create_conversation(other["id"], "Điều hòa riêng", db_path=db_path)
    layer = SQLiteDataLayer(db_path)

    async def verify():
        filters = ThreadFilter(userId=owner["id"], search="Samsung")
        filtered = await layer.list_threads(Pagination(first=5), filters)
        assert [item["id"] for item in filtered.data] == [first["id"]]
        filters.search = None
        page = await layer.list_threads(Pagination(first=1), filters)
        assert page.pageInfo.hasNextPage
        next_page = await layer.list_threads(Pagination(first=1, cursor=page.pageInfo.endCursor), filters)
        assert {page.data[0]["id"], next_page.data[0]["id"]} == {first["id"], second["id"]}

        step = {"id": "reply-1", "threadId": first["id"], "type": "assistant_message", "output": "Câu trả lời"}
        await layer.create_step(step)
        rating = Feedback(forId="reply-1", value=1)
        assert await layer.upsert_feedback(rating, user_id=other["id"]) is None
        feedback_id = await layer.upsert_feedback(rating, user_id=owner["id"])
        await layer.create_step({**step, "output": "Câu trả lời cập nhật"})
        thread = await SQLiteDataLayer(db_path).get_thread(first["id"])
        assert thread["steps"][0]["feedback"]["id"] == feedback_id
        assert not await layer.delete_feedback(feedback_id, user_id=other["id"])
        assert await layer.delete_feedback(feedback_id, user_id=owner["id"])

    asyncio.run(verify())
