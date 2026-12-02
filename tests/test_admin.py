"""Kiem thu toan dien he thong Quan tri vien (Admin) va quan ly tai khoan.

Cac yeu cau kiem thu bao gom:
1. Nguoi dung dang ky cong khai luon mac dinh role='user', khong the tu nang quyen len admin.
2. Request chua dang nhap truy cap cac endpoint /admin/* bi tu choi voi HTTP 401.
3. Nguoi dung thong thuong (role='user') goi API quan tri bi tu choi voi HTTP 403.
4. Admin dang nhap hop le co the xem thong ke (/admin/stats) va danh sach tai khoan (/admin/users).
5. Tim kiem theo username/email va phan trang hoat dong chinh xac tren danh sach nguoi dung.
6. Khi bi khoa tai khoan:
   - Thu hoi ngay lap tuc tat ca phien dang hoat dong cua user bi khoa.
   - User bi khoa khong the tiep tuc goi cac API yeu cau xac thuc.
   - User bi khoa khong the dang nhap lai (nhan thong bao tai khoan bi khoa).
7. Khi mo khoa tai khoan: user co the dang nhap lai binh thuong.
8. Admin co the thay doi vai tro (promote thanh admin, demote xuong user).
9. Co che bao ve he thong:
   - Admin khong the tu khoa tai khoan cua chinh minh.
   - Admin khong the tu ha quyen cua chinh minh.
   - Khong the khoa hoac ha quyen Admin cuoi cung con hoat dong trong he thong.
10. Admin co the kich hoat gui email dat lai mat khau cho tai khoan co email.
11. Giao dien /admin tu dong redirect sang /admin-ui, va /admin-ui phan hoi 200.
12. Bao toan du lieu: Thao tac khoa/mo khoa la soft-lock, bao toan 100% lich su hoi thoai cua nguoi dung.
"""

from __future__ import annotations

import uuid
import pytest
from fastapi.testclient import TestClient

from rag_chatbot.auth import create_admin_user
from rag_chatbot.database import (
    get_admin_stats,
    get_conversation_messages,
    get_db_connection,
    get_user_conversations,
    save_chat_turn,
)
from rag_chatbot.email_service import clear_dev_emails, get_latest_dev_email
from rag_chatbot.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def clean_test_isolation():
    """Don dep email test va dam bao moi truong sach se."""
    clear_dev_emails()
    yield
    clear_dev_emails()


def make_staff_client(*, super_admin=False):
    uid = uuid.uuid4().hex[:8]
    username = f"admin_{uid}"
    email = f"admin_{uid}@example.com"
    password = "AdminSecretPass123"
    admin = create_admin_user(username, password, email, super_admin=super_admin)
    staff = TestClient(app, client=("127.0.0.1", 50000))
    assert staff.post("/auth/login", json={"username": username, "password": password}).status_code == 200
    return staff, admin | {"password": password}


@pytest.fixture
def admin_client():
    return make_staff_client()


@pytest.fixture
def super_admin_client():
    return make_staff_client(super_admin=True)


@pytest.fixture
def user_client() -> tuple[TestClient, dict[str, str]]:
    """Fixture tao mot User thong thuong va tra ve client da dang nhap."""
    uid = uuid.uuid4().hex[:8]
    username = f"user_{uid}"
    email = f"user_{uid}@example.com"
    password = "UserSecretPass123"

    c = TestClient(app)
    reg_res = c.post(
        "/auth/register",
        json={"username": username, "email": email, "password": password, "role": "admin"},
    )
    assert reg_res.status_code == 201

    login_res = c.post("/auth/login", json={"username": username, "password": password})
    assert login_res.status_code == 200

    user_data = reg_res.json()
    return c, {
        "id": user_data["id"],
        "username": username,
        "email": email,
        "password": password,
    }


# 1. Nguoi dung dang ky cong khai luon co role='user'
def test_01_public_registration_defaults_to_user_role():
    uid = uuid.uuid4().hex[:8]
    username = f"hacker_{uid}"
    email = f"hacker_{uid}@example.com"
    password = "password123"

    # Gui yeu cau dang ky kem payload co tinh truyen role='admin'
    res = client.post(
        "/auth/register",
        json={"username": username, "email": email, "password": password, "role": "admin"},
    )
    assert res.status_code == 201
    data = res.json()
    assert data["role"] == "user"
    assert data["status"] == "active"


# 2. Request chua dang nhap bi tu choi voi HTTP 401
def test_02_unauthenticated_requests_to_admin_endpoints_rejected_with_401():
    unauth = TestClient(app)

    res_stats = unauth.get("/admin/stats")
    assert res_stats.status_code == 401
    assert "chưa đăng nhập" in res_stats.json()["detail"].lower()

    res_users = unauth.get("/admin/users")
    assert res_users.status_code == 401


# 3. User thong thuong bi tu choi truy cap quan tri voi HTTP 403
def test_03_standard_user_rejected_from_admin_endpoints_with_403(user_client):
    u_client, _ = user_client

    res_stats = u_client.get("/admin/stats")
    assert res_stats.status_code == 403
    assert "admin" in res_stats.json()["detail"].lower()

    res_users = u_client.get("/admin/users")
    assert res_users.status_code == 403


# 4. Admin hop le co the xem thong ke va danh sach tai khoan
def test_04_admin_can_access_stats_and_users_list(admin_client):
    a_client, admin_info = admin_client

    # Kiem tra /admin/stats
    res_stats = a_client.get("/admin/stats")
    assert res_stats.status_code == 200
    stats = res_stats.json()
    assert stats["total_users"] >= 1
    assert stats["active_users"] >= 1
    assert "locked_users" in stats

    # Kiem tra /admin/users
    res_users = a_client.get("/admin/users")
    assert res_users.status_code == 200
    user_list = res_users.json()
    assert "users" in user_list
    assert user_list["total"] >= 1
    assert user_list["page"] == 1

    # Khong bao gio tra ve password hoac password_hash
    for u in user_list["users"]:
        assert "password" not in u
        assert "password_hash" not in u


# 5. Tim kiem theo username/email va phan trang hoat dong dung
def test_05_admin_can_search_and_paginate_users(admin_client):
    a_client, _ = admin_client

    unique_mark = uuid.uuid4().hex[:6]
    client.post(
        "/auth/register",
        json={"username": f"alpha_{unique_mark}", "email": f"alpha_{unique_mark}@test.com", "password": "pass123456"},
    )
    client.post(
        "/auth/register",
        json={"username": f"beta_{unique_mark}", "email": f"beta_{unique_mark}@test.com", "password": "pass123456"},
    )

    # Tim kiem alpha
    res_search = a_client.get(f"/admin/users?search=alpha_{unique_mark}")
    assert res_search.status_code == 200
    data = res_search.json()
    assert data["total"] == 1
    assert data["users"][0]["username"] == f"alpha_{unique_mark}"

    # Tim kiem theo domain email
    res_search_email = a_client.get(f"/admin/users?search=beta_{unique_mark}@test.com")
    assert res_search_email.status_code == 200
    data_email = res_search_email.json()
    assert data_email["total"] == 1
    assert data_email["users"][0]["username"] == f"beta_{unique_mark}"

    # Phan trang
    res_page = a_client.get("/admin/users?page=1&page_size=2")
    assert res_page.status_code == 200
    page_data = res_page.json()
    assert len(page_data["users"]) <= 2
    assert page_data["page_size"] == 2


# 6. Khoa tai khoan: thu hoi phien lap tuc va chan dang nhap
def test_06_locking_user_revokes_session_and_blocks_login(admin_client, user_client):
    a_client, _ = admin_client
    u_client, user_info = user_client

    # Kiem tra truoc khi khoa: user dang nhap binh thuong
    res_me_before = u_client.get("/auth/me")
    assert res_me_before.status_code == 200

    endpoint = f"/admin/users/{user_info['id']}/status"
    assert a_client.patch(endpoint, json={"status": "locked", "reason": "  "}).status_code == 400

    # Admin khoa tai khoan cua user
    lock_res = a_client.patch(
        f"/admin/users/{user_info['id']}/status",
        json={"status": "locked", "reason": "Test cho phép khóa"},
    )
    assert lock_res.status_code == 200
    assert lock_res.json()["status"] == "locked"

    # 1. Phien dang hoat dong bi thu hoi ngay lap tuc
    res_me_after = u_client.get("/auth/me")
    assert res_me_after.status_code in (401, 403)

    # 2. Dang nhap lai bang dung username & password bi tu choi
    new_client = TestClient(app)
    login_attempt = new_client.post(
        "/auth/login",
        json={"username": user_info["username"], "password": user_info["password"]},
    )
    assert login_attempt.status_code in (400, 401, 403)
    assert "khóa" in login_attempt.json()["detail"].lower()


# 7. Mo khoa tai khoan: cho phep user dang nhap lai binh thuong
def test_07_unlocking_user_restores_login(admin_client, user_client):
    a_client, _ = admin_client
    _, user_info = user_client

    # Khoa tai khoan
    a_client.patch(f"/admin/users/{user_info['id']}/status", json={"status": "locked", "reason": "Test cho phép khóa"})

    # Mo khoa tai khoan
    unlock_res = a_client.patch(f"/admin/users/{user_info['id']}/status", json={"status": "active"})
    assert unlock_res.status_code == 200
    assert unlock_res.json()["status"] == "active"

    # User dang nhap lai thanh cong
    fresh_client = TestClient(app)
    login_res = fresh_client.post(
        "/auth/login",
        json={"username": user_info["username"], "password": user_info["password"]},
    )
    assert login_res.status_code == 200
    assert login_res.json()["user"]["status"] == "active"


def test_08_admin_role_change_promote_and_demote(admin_client, super_admin_client, user_client):
    admin, admin_info = admin_client
    operator, operator_info = super_admin_client
    target, user = user_client
    endpoint = f"/admin/users/{user['id']}/role"
    password = operator_info["password"]

    assert admin.patch(endpoint, json={"role": "admin", "current_password": admin_info["password"]}).status_code == 403
    assert operator.patch(endpoint, json={"role": "super_admin", "current_password": password}).status_code == 400
    assert operator.patch(endpoint, json={"role": "admin"}).status_code == 422
    assert operator.patch(endpoint, json={"role": "admin", "current_password": "incorrect"}).status_code == 403
    assert operator.patch(endpoint, json={"role": "admin", "current_password": password}).json()["role"] == "admin"
    assert target.get("/auth/me").status_code == 401

    credentials = {"username": user["username"], "password": user["password"]}
    assert target.post("/auth/login", json=credentials).status_code == 200
    from chainlit.auth.jwt import create_jwt
    from jwt import InvalidTokenError
    from rag_chatbot.chainlit_app import auth_callback, decode_active_chainlit_jwt

    jwt = create_jwt(auth_callback(user["username"], user["password"]))
    assert target.get("/admin/me").json()["role"] == "admin"
    assert operator.patch(endpoint, json={"role": "user", "current_password": password}).json()["role"] == "user"
    assert target.get("/auth/me").status_code == 401
    with pytest.raises(InvalidTokenError):
        decode_active_chainlit_jwt(jwt)

    assert target.post("/auth/login", json=credentials).status_code == 200
    assert target.get("/admin/me").status_code == 403
    audit = operator.get("/admin/audit-logs").json()
    assert [entry["action"] for entry in audit if entry["target_id"] == user["id"]] == ["DEMOTE", "PROMOTE"]


def assert_management_forbidden(operator, target_id, password):
    endpoint = f"/admin/users/{target_id}"
    assert operator.patch(endpoint + "/status", json={"status": "locked", "reason": "test"}).status_code == 403
    assert operator.patch(endpoint + "/status", json={"status": "active"}).status_code == 403
    assert operator.patch(endpoint + "/role", json={"role": "user", "current_password": password}).status_code == 403
    assert operator.post(endpoint + "/password-reset").status_code == 403
    assert operator.request("DELETE", endpoint, json={"current_password": password}).status_code == 403
    assert get_latest_dev_email() is None


def test_09_no_admin_or_super_admin_can_manage_self(admin_client, super_admin_client):
    for operator, info in (admin_client, super_admin_client):
        assert_management_forbidden(operator, info["id"], info["password"])


@pytest.mark.parametrize("operator_root,target_root", [(False, False), (False, True), (True, True)])
def test_10_only_lower_role_accounts_can_be_managed(operator_root, target_root):
    operator, info = make_staff_client(super_admin=operator_root)
    target, target_info = make_staff_client(super_admin=target_root)
    assert_management_forbidden(operator, target_info["id"], info["password"])
    assert target.get("/admin/me").json()["role"] == target_info["role"]


# 11. Admin kich hoat gui email dat lai mat khau cho nguoi dung
def test_11_admin_trigger_password_reset(admin_client, user_client):
    a_client, _ = admin_client
    _, user_info = user_client

    # Kich hoat gui reset
    res = a_client.post(f"/admin/users/{user_info['id']}/password-reset")
    assert res.status_code == 200
    assert "đã gửi" in res.json()["message"].lower()

    # Kiem tra email dev duoc tao
    email = get_latest_dev_email()
    assert email is not None
    assert user_info["email"] in email["to"]
    assert "#token=" in email["reset_url"]

    # Kiem tra ghi log kiem toan trong database
    with get_db_connection() as conn:
        log = conn.execute(
            "SELECT * FROM admin_audit_logs WHERE target_user_id = ? ORDER BY created_at DESC LIMIT 1;",
            (user_info["id"],),
        ).fetchone()
        assert log is not None
        assert log["action"] == "SEND_RESET_PASS"
        assert log["ip_address"] == "127.0.0.1"
        assert "hướng dẫn đặt lại mật khẩu" in log["details"]


# 12. Cac endpoint giao dien Admin HTML cu da go bo va bao toan lich su tro chuyen
@pytest.mark.parametrize("target_role", ["user", "admin"])
def test_12_admin_chainlit_integration_and_history_preservation(super_admin_client, user_client, target_role):
    # Kiem tra /admin-ui cu cua Gradio da duoc go bo khoi FastAPI (tra ve 404)
    res_admin_ui = client.get("/admin-ui")
    assert res_admin_ui.status_code == 404

    # Kiem tra logic kiem tra quyen Admin cho Chainlit
    from rag_chatbot.chainlit_app import check_admin_privilege
    from chainlit.user import User

    a_client, admin_info = super_admin_client
    _, user_info = user_client

    admin_cl_user = User(identifier=admin_info["username"], metadata={"id": admin_info["id"], "role": "admin", "auth_version": 0})
    assert check_admin_privilege(admin_cl_user) is not None

    normal_cl_user = User(identifier=user_info["username"], metadata={"id": user_info["id"], "role": "user", "auth_version": 0})
    assert check_admin_privilege(normal_cl_user) is None

    user_id = user_info["id"]
    if target_role == "admin":
        promoted = a_client.patch(f"/admin/users/{user_id}/role", json={"role": "admin", "current_password": admin_info["password"]})
        assert promoted.status_code == 200

    # Tao lich su hoi thoai cho user
    turn = save_chat_turn(
        user_id=user_info["id"],
        question="Tủ lạnh kêu to sửa sao?",
        answer="Kiểm tra lại chân đế tủ lạnh.",
    )
    conv_id = turn["conversation_id"]

    messages = get_conversation_messages(conv_id)
    assert len(messages) == 2

    for new_status in ("locked", "active"):
        response = a_client.patch(f"/admin/users/{user_id}/status", json={"status": new_status, "reason": "Lý do thử khóa" if new_status == "locked" else None})
        assert response.status_code == 200
        account = a_client.get(f"/admin/users/{user_id}").json()
        assert account["id"] == user_id
        assert account["role"] == target_role
        assert account["status"] == new_status
        assert any(c["id"] == conv_id for c in get_user_conversations(user_id))
        assert get_conversation_messages(conv_id) == messages

    audit = a_client.get("/admin/audit-logs").json()
    relevant = [item for item in audit if item["target_id"] == user_id]
    assert [item["action"] for item in relevant[:2]] == ["UNLOCK", "LOCK"]
    assert relevant[1]["reason"] == "Lý do thử khóa"
    assert relevant[1]["actor_id"] == admin_info["id"]
    assert relevant[1]["ip_address"] == "127.0.0.1"


def test_13_admin_bridge_token_and_logout_revocation(admin_client, user_client):
    a_client, admin_info = admin_client
    u_client, _ = user_client

    # 1. Khach chua dang nhap goi /admin/bridge-token phai nhan 401
    unauth_res = client.get("/admin/bridge-token")
    assert unauth_res.status_code == 401

    # 2. User thuong goi /admin/bridge-token phai nhan 403
    user_res = u_client.get("/admin/bridge-token")
    assert user_res.status_code == 403

    # 3. Admin goi /admin/bridge-token phai nhan 200 kem token
    admin_res = a_client.get("/admin/bridge-token")
    assert admin_res.status_code == 200
    token_data = admin_res.json()
    assert "token" in token_data
    bridge_token = token_data["token"]
    assert len(bridge_token) >= 32

    # 4. Kiem tra token lay duoc co the truy cap vao /admin/stats
    bridge_client = TestClient(app)
    stats_res = bridge_client.get("/admin/stats", headers={"Authorization": f"Bearer {bridge_token}"})
    assert stats_res.status_code == 200

    # 5. Dang xuat voi bridge token qua /auth/logout
    logout_res = bridge_client.post("/auth/logout", headers={"Authorization": f"Bearer {bridge_token}"})
    assert logout_res.status_code == 200

    # 6. Sau khi dang xuat, token da bi thu hoi (revoke) -> truy cap lai bi 401
    revoked_res = bridge_client.get("/admin/stats", headers={"Authorization": f"Bearer {bridge_token}"})
    assert revoked_res.status_code == 401


@pytest.mark.parametrize("target_is_admin", [False, True])
def test_14_soft_delete_keeps_the_account_history_and_audit(admin_client, super_admin_client, user_client, target_is_admin):
    operator, info = super_admin_client if target_is_admin else admin_client
    target, user = make_staff_client() if target_is_admin else user_client
    endpoint = f"/admin/users/{user['id']}"
    turn = save_chat_turn(user["id"], "Câu hỏi", "Câu trả lời")
    history = get_conversation_messages(turn["conversation_id"])
    from rag_chatbot.database import create_password_reset_token, get_valid_password_reset_token

    reset_token, _ = create_password_reset_token(user["id"])
    assert operator.delete(endpoint).status_code == 422
    assert operator.request("DELETE", endpoint, json={"current_password": "incorrect"}).status_code == 403
    assert operator.request("DELETE", endpoint, json={"current_password": info["password"]}).status_code == 200
    assert operator.get(endpoint).status_code == 404
    assert operator.get("/admin/users", params={"search": user["username"]}).json()["total"] == 0
    assert target.get("/auth/me").status_code == 401
    assert target.post("/auth/login", json={"username": user["username"], "password": user["password"]}).status_code == 401
    assert get_valid_password_reset_token(reset_token) is None
    with get_db_connection() as conn:
        row = conn.execute("SELECT deleted_at FROM users WHERE id = ?", (user["id"],)).fetchone()
        assert row["deleted_at"]
    assert get_conversation_messages(turn["conversation_id"]) == history
    logs = operator.get("/admin/audit-logs").json()
    action = next(log for log in logs if log["target_id"] == user["id"])
    assert action["action"] == "DELETE"
    assert action["actor_id"] == info["id"] and action["ip_address"] == "127.0.0.1"


def test_15_delete_requires_a_staff_session(user_client):
    user, info = user_client
    endpoint = f"/admin/users/{info['id']}"
    body = {"current_password": info["password"]}
    assert client.request("DELETE", endpoint, json=body).status_code == 401
    assert user.request("DELETE", endpoint, json=body).status_code == 403


def test_audit_describes_older_rows_without_overwriting_original_details(admin_client, user_client):
    from datetime import datetime, timezone

    admin, actor = admin_client
    _, target = user_client
    created_at = datetime.now(timezone.utc).isoformat()
    missing, explicit = uuid.uuid4().hex, uuid.uuid4().hex
    with get_db_connection() as conn:
        conn.executemany(
            """
            INSERT INTO admin_audit_logs
                (id, admin_id, action, target_user_id, details, reason, ip_address, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (missing, actor["id"], "DEMOTE", target["id"], None, None, "127.0.0.1", created_at),
                (explicit, actor["id"], "LOCK", target["id"], "Nội dung đã ghi", "Kiểm tra tài khoản", None, created_at),
            ],
        )

    logs = {item["id"]: item for item in admin.get("/admin/audit-logs").json()}
    assert logs[missing]["details"] == "Đã đổi vai trò từ ADMIN xuống USER."
    assert logs[missing]["ip_address"] == "127.0.0.1"
    assert logs[explicit]["details"] == "Nội dung đã ghi"
    assert logs[explicit]["reason"] == "Kiểm tra tài khoản"
    with get_db_connection() as conn:
        assert conn.execute("SELECT details FROM admin_audit_logs WHERE id = ?", (missing,)).fetchone()[0] is None


def test_admin_cannot_replace_own_password_without_current_password(admin_client):
    operator, info = admin_client
    endpoint = "/admin/change-password"
    payload = {"new_password": "replacement-password"}
    assert operator.post(endpoint, json=payload).status_code == 422
    assert operator.post(endpoint, json=payload | {"current_password": "incorrect"}).status_code == 403
    assert operator.post(endpoint, json=payload | {"current_password": info["password"]}).status_code == 200
    assert operator.get("/auth/me").status_code == 401
    assert operator.post("/auth/login", json={"username": info["username"], "password": payload["new_password"]}).status_code == 200
