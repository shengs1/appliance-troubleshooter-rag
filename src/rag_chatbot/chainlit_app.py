"""Chainlit Application - Giao dien Chatbot RAG va Quan tri Admin tap trung duy nhat.

Tich hop:
1. SQLite Data Layer luu tru lich su hoi thoai ben vung voi phan quyen nghiem ngat.
2. Authentication bang password_auth_callback lien ket CSDL nguoi dung duy nhat.
3. RAG Pipeline (ChromaDB + Neo4j + Hybrid Reranker + Answer Validator).
4. Ho tro tieng Viet co dau, khong dau, tron dau, alias.
5. Trai nghiem hoi dap truc quan: streaming cau tra loi, starters, markdown, nguon tham khao.
6. Quan tri Admin truc tiep trong Chainlit qua lenh /admin va Action buttons tuong tac.
"""

from __future__ import annotations

import asyncio
import os
from typing import Any, Optional
import logging

# Tat cac log debug gay roi terminal tu websockets va engineio/socketio
for _noisy_logger in [
    "websockets",
    "websockets.server",
    "websockets.client",
    "websockets.protocol",
    "engineio",
    "socketio",
]:
    logging.getLogger(_noisy_logger).setLevel(logging.INFO)

from dotenv import load_dotenv
from secrets import token_urlsafe
from rag_chatbot.config import browser_service_urls, get_settings

load_dotenv()
settings = get_settings()
if not settings.chainlit_auth_secret:
    if settings.app_env not in {"development", "test"}:
        raise RuntimeError("Phải cấu hình CHAINLIT_AUTH_SECRET khi triển khai.")
    os.environ["CHAINLIT_AUTH_SECRET"] = token_urlsafe(32)
elif len(settings.chainlit_auth_secret) < 32:
    raise RuntimeError("CHAINLIT_AUTH_SECRET phải có ít nhất 32 ký tự.")

import chainlit as cl
from chainlit.types import DeleteFeedbackRequest, UpdateFeedbackRequest
from chainlit.user import User
from fastapi import HTTPException

from rag_chatbot.auth import authenticate_user, create_user_session, request_password_reset
from rag_chatbot.chainlit_data_layer import SQLiteDataLayer
from rag_chatbot.database import (
    init_db,
    count_active_admins,
    get_admin_audit_logs,
    get_admin_stats,
    get_admin_users,
    get_user_by_id,
    get_user_by_username,
    record_admin_audit_log,
    update_user_role,
    update_user_status,
)
from rag_chatbot.rag import generate_rag_answer, has_verified_answer
from rag_chatbot.retrieval import extract_matching_sources

# Patch Chainlit's avatar endpoint to support Vietnamese author names safely
import chainlit.server as cl_server
import chainlit.auth as cl_auth
from chainlit.auth.jwt import decode_jwt
from jwt import InvalidTokenError

init_db()


def get_active_chainlit_user(user: User | None) -> dict[str, Any] | None:
    """Kiem tra lai id, trang thai va phien ban phien trong SQLite."""
    metadata = user.metadata if user and user.metadata else {}
    user_id = metadata.get("id")
    if not user_id:
        return None
    account = get_user_by_id(user_id)
    if not account or account["status"] != "active":
        return None
    if metadata.get("auth_version") != account["auth_version"]:
        return None
    return account


def decode_active_chainlit_jwt(token: str) -> User:
    """Xac minh JWT cua Chainlit va doi chieu phien voi CSDL ung dung."""
    user = decode_jwt(token)
    if not get_active_chainlit_user(user):
        raise InvalidTokenError("Phiên đăng nhập không còn hiệu lực.")
    return user


# Both the authenticated dependencies and the JWT login route must reject revoked sessions.
cl_auth.decode_jwt = decode_active_chainlit_jwt
cl_server.decode_jwt = decode_active_chainlit_jwt

from starlette.responses import FileResponse
from pathlib import Path
import mimetypes

for _r in cl_server.router.routes:
    if getattr(_r, "path", "") == "/avatars/{avatar_id:str}":
        _orig_endpoint = _r.endpoint
        async def _safe_get_avatar(avatar_id: str):
            if ".." in avatar_id or "/" in avatar_id or "\\" in avatar_id:
                from fastapi import HTTPException
                raise HTTPException(status_code=400, detail="Invalid avatar_id")
            norm_id = avatar_id.strip().lower()
            if norm_id in ["assistant", "default"] or "trợ lý" in norm_id or "tro ly" in norm_id:
                av_dir = Path(__file__).resolve().parent.parent.parent / "public" / "avatars"
                for cand in ["assistant.png", "assistant.svg"]:
                    p = av_dir / cand
                    if p.exists():
                        m, _ = mimetypes.guess_type(str(p))
                        return FileResponse(p, media_type=m or "image/png")
            return await _orig_endpoint(avatar_id)
        _r.endpoint = _safe_get_avatar
        break

# Route cap session token an toan cho Admin Dashboard
@cl_server.router.get("/admin/bridge-token")
async def cl_admin_bridge_token(current_user: cl_server.UserParam):
    if not current_user:
        from fastapi import HTTPException
        raise HTTPException(status_code=401, detail="Chưa đăng nhập")

    admin_user = check_admin_privilege(current_user)
    if not admin_user:
        from fastapi import HTTPException
        raise HTTPException(status_code=403, detail="Yêu cầu quyền Quản trị viên")

    raw_token, _ = create_user_session(user_id=admin_user["id"])
    return {"token": raw_token}


@cl_server.router.put("/feedback")
async def save_message_feedback(update: UpdateFeedbackRequest, current_user: cl_server.UserParam):
    account = get_active_chainlit_user(current_user)
    if not account:
        raise HTTPException(status_code=401, detail="Phiên đăng nhập không còn hiệu lực.")
    feedback_id = await setup_data_layer().upsert_feedback(update.feedback, user_id=account["id"])
    if not feedback_id:
        raise HTTPException(status_code=404, detail="Không tìm thấy tin nhắn.")
    return {"success": True, "feedbackId": feedback_id}


@cl_server.router.delete("/feedback")
async def remove_message_feedback(payload: DeleteFeedbackRequest, current_user: cl_server.UserParam):
    account = get_active_chainlit_user(current_user)
    if not account:
        raise HTTPException(status_code=401, detail="Phiên đăng nhập không còn hiệu lực.")
    if not await setup_data_layer().delete_feedback(payload.feedbackId, user_id=account["id"]):
        raise HTTPException(status_code=404, detail="Không tìm thấy đánh giá.")
    return {"success": True}


# Dua cac route rieng len truoc wildcard cua Chainlit.
cl_server.router.get("/service-urls.js", include_in_schema=False)(browser_service_urls)
for _route in list(cl_server.router.routes):
    if getattr(_route, "endpoint", None) in (
        cl_admin_bridge_token, save_message_feedback, remove_message_feedback, browser_service_urls
    ):
        cl_server.router.routes.remove(_route)
        cl_server.router.routes.insert(0, _route)




# ==============================================================================
# 1. Dang ky Data Layer ben vung voi SQLite
# ==============================================================================

@cl.data_layer
def setup_data_layer():
    """Khoi tao va tra ve Data Layer ket noi toi SQLite chat_history.db."""
    settings = get_settings()
    return SQLiteDataLayer(db_path=settings.sqlite_db_path)


# ==============================================================================
# 2. Xac thuc nguoi dung (Authentication Callback)
# ==============================================================================

@cl.password_auth_callback
def auth_callback(username: str, password: str) -> Optional[User]:
    """Xac thuc nguoi dung voi CSDL tai khoan duy nhat cua he thong.
    
    Chap nhan username hoac email.
    Tu choi cac tai khoan bi khoa (status == 'locked').
    """
    try:
        user = authenticate_user(username, password)
    except ValueError:
        return None
    if not user:
        return None

    if user.get("status") == "locked":
        return None

    role = user.get("role", "user")
    return User(
        identifier=user["username"],
        metadata={
            "id": user["id"],
            "auth_version": user["auth_version"],
            "role": role,
            "email": user.get("email"),
            "status": user.get("status", "active"),
        },
    )


# ==============================================================================
# 3. Helper xac thuc quyen Admin tu CSDL backend
# ==============================================================================

def check_admin_privilege(user: Optional[User]) -> dict[str, Any] | None:
    """Xac thuc quyen Quản trị viên truc tiep tu CSDL backend (khong tin cay cache browser)."""
    account = get_active_chainlit_user(user)
    return account if account and account["role"] == "admin" else None


# ==============================================================================
# 4. Goi y cau hoi mau (Prompt Starters)
# ==============================================================================

@cl.set_starters
async def set_starters():
    """Cung cap cac cau hoi goi y ban dau theo de bai yeu cau."""
    return [
        cl.Starter(
            label="Điều hòa Panasonic lỗi F16",
            message="Điều hòa Panasonic báo lỗi F16 là bị làm sao thợ ơi?",
        ),
        cl.Starter(
            label="Tủ lạnh LG lỗi SB",
            message="Tủ lạnh LG lỗi SB cách khắc phục thế nào?",
        ),
        cl.Starter(
            label="Máy giặt rung lắc lúc vắt",
            message="Máy giặt Samsung rung lắc mạnh và kêu lúc vắt thì xử lý sao?",
        ),
        cl.Starter(
            label="Bếp từ Panasonic lỗi U04",
            message="Bếp từ Panasonic báo lỗi U04 nguyên nhân do đâu?",
        ),
    ]


# ==============================================================================
# 5. Lifecycle Hooks: Bat dau cuoc tro chuyen va Nhan tin nhan
# ==============================================================================

@cl.author_rename
async def rename_author(author: str) -> str:
    """Chuan hoa ten hien thi cua assistant tren giao dien Chainlit thanh ten chinh thuc."""
    if author.lower() in ["assistant", "default", "tro ly ky thuat dien tu"]:
        return "Trợ Lý Sự Cố Thiết Bị Điện Gia Dụng"
    return author


@cl.on_chat_start
async def on_chat_start():
    """Khoi tao phien chat moi va hien thi thong tin nguoi dung."""
    current_user: Optional[User] = cl.user_session.get("user")
    username = current_user.identifier if current_user else "Bạn"
    admin_user = check_admin_privilege(current_user)

    admin_hint = ""
    if admin_user:
        admin_hint = (
            f"\n\n> 🛡️ **Quản trị viên:** Bạn có toàn quyền quản trị hệ thống. "
            f"Vui lòng nhấn nút **Quản trị** ở góc trên bên phải để mở Bảng điều khiển quản trị."
        )

    welcome_text = (
        f"Xin chào **{username}**! 👋\n\n"
        f"Chào mừng bạn đến với **Trợ Lý Sự Cố Thiết Bị Điện Gia Dụng**. Bạn đang gặp sự cố gì với thiết bị điện tử gia dụng?\n\n"
        f"Tôi có thể hỗ trợ bạn tra cứu mã lỗi, chẩn đoán nguyên nhân và hướng dẫn xử lý sự cố cho máy giặt, điều hòa, tủ lạnh, bếp từ, lò vi sóng..."
        f"{admin_hint}"
    )

    quick_actions = [
        cl.Action(
            name="quick_sample_question",
            payload={"query": "Điều hòa Panasonic báo lỗi F16 là bị làm sao thợ ơi?"},
            label="❄️ ĐH Panasonic F16",
        ),
        cl.Action(
            name="quick_sample_question",
            payload={"query": "Tủ lạnh LG lỗi SB cách khắc phục thế nào?"},
            label="🧊 Tủ lạnh LG SB",
        ),
        cl.Action(
            name="quick_sample_question",
            payload={"query": "Máy giặt Samsung rung lắc mạnh và kêu lúc vắt thì xử lý sao?"},
            label="🧺 Máy giặt Samsung rung",
        ),
    ]

    await cl.Message(content=welcome_text, actions=quick_actions).send()


@cl.on_chat_resume
async def on_chat_resume(thread: cl.types.ThreadDict):
    """Kich hoat tiep tuc tro chuyen khi nguoi dung mo lai mot cuoc hoi thoai cu tu lich su."""
    # Khi nguoi dung truy cap lai thread cu, hook nay giu khung chat composer mo
    # va cho phep nguoi dung tiep tuc gui tin nhan hoi tiep trong cuoc hoi thoai do.
    pass


@cl.action_callback("quick_sample_question")
async def on_quick_sample_question(action: cl.Action):
    """Callback xu ly khi nguoi dung bam vao mot trong cac cau hoi goi y mau."""
    if not get_active_chainlit_user(cl.user_session.get("user")):
        await cl.Message(content="Phiên đăng nhập đã hết hiệu lực. Vui lòng đăng nhập lại.").send()
        return
    query = action.payload.get("query", "")
    if query:
        # Dong bo cap nhat tieu de cuoc hoi thoai thanh dung cau hoi mau tieng Viet trong sidebar
        try:
            from chainlit.data import get_data_layer
            data_layer = get_data_layer()
            if data_layer and cl.context.session.thread_id:
                clean_title = query.strip().splitlines()[0][:45]
                await data_layer.update_thread(
                    thread_id=cl.context.session.thread_id,
                    name=clean_title,
                )
                await cl.context.emitter.emit(
                    "first_interaction",
                    {
                        "interaction": clean_title,
                        "thread_id": cl.context.session.thread_id,
                    },
                )
        except Exception:
            pass

        current_user: Optional[User] = cl.user_session.get("user")
        user_ident = current_user.identifier if current_user else "User"
        msg = cl.Message(content=query, author=user_ident, type="user_message")
        await msg.send()
        await on_message(msg)


@cl.on_message
async def on_message(message: cl.Message):
    """Xu ly tin nhan tu nguoi dung, truy van RAG hoac thuc thi lenh /admin."""
    # Tu choi neu nguoi dung gui file dinh kem
    if getattr(message, "elements", None):
        await cl.Message(
            content="⚠️ Hệ thống hiện không hỗ trợ tải lên tệp tin. Vui lòng nhập câu hỏi bằng văn bản."
        ).send()
        return

    user_query = message.content.strip()
    if not user_query:
        return

    current_user: Optional[User] = cl.user_session.get("user")
    if not get_active_chainlit_user(current_user):
        await cl.Message(content="Phiên đăng nhập đã hết hiệu lực. Vui lòng đăng nhập lại.").send()
        return

    # 1. Xu ly lenh Quan tri /admin trong Chainlit: huong dan su dung nut tren Header
    if user_query.lower().startswith("/admin"):
        admin_user = check_admin_privilege(current_user)
        if not admin_user:
            await cl.Message(
                content="⛔ **Từ chối truy cập:** Bạn không có quyền Quản trị viên (Admin) để sử dụng tính năng này."
            ).send()
            return

        await cl.Message(
            content="🛡️ **Bảng điều khiển Quản trị viên:**\n\nVui lòng nhấn nút **Quản trị** ở góc trên bên phải thanh tiêu đề để mở Bảng điều khiển quản trị riêng biệt."
        ).send()
        return

    # 2. Xu ly hoi dap RAG - hien thi trang thai dong "..." ngay lap tuc
    response_msg = cl.Message(content=".")
    await response_msg.send()

    stop_anim = False

    async def animate_dots():
        dots = [".", "..", "..."]
        idx = 0
        while not stop_anim:
            try:
                await asyncio.sleep(0.35)
                if stop_anim:
                    break
                idx = (idx + 1) % len(dots)
                response_msg.content = dots[idx]
                await response_msg.update()
            except asyncio.CancelledError:
                break
            except Exception:
                break

    anim_task = asyncio.create_task(animate_dots())

    loop = asyncio.get_running_loop()
    try:
        rag_result = await loop.run_in_executor(
            None,
            generate_rag_answer,
            user_query,
        )
    except Exception as exc:
        response_msg.content = (
            "⚠️ Đã có lỗi kỹ thuật xảy ra trong quá trình xử lý câu hỏi. "
            "Vui lòng thử lại sau giây lát."
        )
        await response_msg.update()
        return
    finally:
        stop_anim = True
        anim_task.cancel()
        try:
            await anim_task
        except (asyncio.CancelledError, Exception):
            pass

    raw_answer = rag_result.get("answer", "")
    retrieved_docs = rag_result.get("retrieved_documents", [])

    # Chi hien thi lien ket tu tai lieu phu hop voi cau tra loi da kiem dinh.
    matching_sources = extract_matching_sources(retrieved_docs, user_query) if has_verified_answer(rag_result) else []
    source_section = ""
    if matching_sources:
        source_links = "\n".join(f"- [{url}]({url})" for url in matching_sources)
        source_section = f"\n\n---\n**📚 Nguồn tham khảo đối chiếu:**\n{source_links}"

    # Canh bao an toan dien & Phan biet thao tac Nguoi dung va Ky thuat vien
    safety_section = ""
    if has_verified_answer(rag_result) and raw_answer:
        safety_section = (
            "\n\n> ⚡ **CẢNH BÁO AN TOÀN ĐIỆN & PHÂN QUYỀN THAO TÁC:**\n"
            "> - 👤 **Dành cho Người dùng:** Luôn ngắt nguồn điện (rút phích cắm hoặc cúp aptomat) trước khi kiểm tra hoặc vệ sinh máy. Chỉ thực hiện vệ sinh bên ngoài, kiểm tra nguồn điện, nguồn nước hoặc thao tác theo hướng dẫn sử dụng.\n"
            "> - 🛠️ **Dành cho Kỹ thuật viên:** Các thao tác can thiệp sâu (tháo vỏ máy, đo kiểm tụ điện, xử lý bo mạch điều khiển, nạp gas, thay thế linh kiện bên trong) bắt buộc phải do thợ hoặc kỹ thuật viên chuyên nghiệp có trang bị đồ bảo hộ thực hiện."
        )

    full_response = f"{raw_answer}{safety_section}{source_section}"

    # Xoa thong bao trang thai cho truoc khi streaming noi dung cau tra loi
    response_msg.content = ""
    await response_msg.update()

    # Streaming cau tra loi tung tu / cum tu
    words = full_response.split(" ")
    chunk_size = 3
    for i in range(0, len(words), chunk_size):
        chunk = " ".join(words[i : i + chunk_size])
        if i + chunk_size < len(words):
            chunk += " "
        await response_msg.stream_token(chunk)
        await asyncio.sleep(0.015)

    await response_msg.update()


# ==============================================================================
# 6. Giao dien va Action Callbacks Quan tri Admin trong Chainlit
# ==============================================================================

async def render_admin_dashboard(admin_user: dict[str, Any]):
    """Cung cap lien ket dieu huong truc tiep toi Trang Dashboard Quan tri Admin rieng."""
    # Sinh session token an toan cho phien quan tri
    raw_token, _ = create_user_session(user_id=admin_user["id"])

    admin_nav_msg = (
        f"### 🛡️ Bảng điều khiển Quản trị viên\n\n"
        f"Xin chào Quản trị viên **{admin_user['username']}**!\n\n"
        f"Bảng điều khiển quản trị hệ thống được mở trong một trang riêng biệt nhằm bảo đảm tính trực quan, "
        f"đầy đủ công cụ quản trị và an toàn bảo mật:\n\n"
        f"👉 [**Mở Bảng Điều Khiển Quản Trị (Admin Dashboard)**](/public/admin.html#token={raw_token})\n\n"
        f"*(Phiên quản trị viên đã được xác thực an toàn. Bạn có thể xem số liệu thống kê, quản lý người dùng, "
        f"khóa/mở khóa tài khoản, phân quyền và tra cứu nhật ký kiểm toán tại trang riêng này).* "
    )

    await cl.Message(content=admin_nav_msg).send()


@cl.action_callback("admin_open_panel")
async def on_admin_open_panel(action: cl.Action):
    """Callback mo Bang dieu khien Admin."""
    current_user: Optional[User] = cl.user_session.get("user")
    admin_user = check_admin_privilege(current_user)
    if not admin_user:
        await cl.Message(content="⛔ Thao tác bị từ chối: Yêu cầu quyền Admin.").send()
        return
    await render_admin_dashboard(admin_user)


@cl.action_callback("admin_refresh_dashboard")
async def on_admin_refresh_dashboard(action: cl.Action):
    """Callback lam moi Bang dieu khien Admin."""
    current_user: Optional[User] = cl.user_session.get("user")
    admin_user = check_admin_privilege(current_user)
    if not admin_user:
        await cl.Message(content="⛔ Thao tác bị từ chối: Yêu cầu quyền Admin.").send()
        return
    await render_admin_dashboard(admin_user)


@cl.action_callback("admin_list_users")
async def on_admin_list_users(action: cl.Action):
    """Hien thi danh sach nguoi dung phan trang kem cac action buttons truc tiep."""
    current_user: Optional[User] = cl.user_session.get("user")
    admin_user = check_admin_privilege(current_user)
    if not admin_user:
        await cl.Message(content="⛔ Thao tác bị từ chối: Yêu cầu quyền Admin.").send()
        return

    page = action.payload.get("page", 1)
    page_size = 5
    users, total = get_admin_users(page=page, page_size=page_size)
    total_pages = max(1, (total + page_size - 1) // page_size)

    lines = [
        f"### 👥 Danh sách người dùng (Trang {page}/{total_pages} - Tổng: {total})\n",
        "| Tên đăng nhập | Email | Vai trò | Trạng thái | Lần đăng nhập cuối |",
        "| :--- | :--- | :--- | :--- | :--- |",
    ]

    action_buttons = []
    for u in users:
        status_icon = "🟢 Hoạt động" if u["status"] == "active" else "🔴 ĐÃ KHÓA"
        role_badge = "🛡️ Admin" if u["role"] == "admin" else "👤 User"
        last_login = u["last_login_at"][:19].replace("T", " ") if u.get("last_login_at") else "Chưa có"
        lines.append(f"| **{u['username']}** | {u['email']} | {role_badge} | {status_icon} | {last_login} |")

        # Tao Action Button cho tung user
        is_self = (u["id"] == admin_user["id"])
        
        # 1. Khoa / Mo khoa
        if u["status"] == "active":
            if not is_self:
                action_buttons.append(
                    cl.Action(
                        name="admin_toggle_status",
                        payload={"user_id": u["id"], "username": u["username"], "new_status": "locked", "page": page},
                        label=f"🔒 Khóa: {u['username']}",
                    )
                )
        else:
            action_buttons.append(
                cl.Action(
                    name="admin_toggle_status",
                    payload={"user_id": u["id"], "username": u["username"], "new_status": "active", "page": page},
                    label=f"🔓 Mở khóa: {u['username']}",
                )
            )

        # 2. Nang quyen / Ha quyen
        if u["role"] == "user":
            action_buttons.append(
                cl.Action(
                    name="admin_toggle_role",
                    payload={"user_id": u["id"], "username": u["username"], "new_role": "admin", "page": page},
                    label=f"⭐ Lên Admin: {u['username']}",
                )
            )
        elif u["role"] == "admin" and not is_self:
            action_buttons.append(
                cl.Action(
                    name="admin_toggle_role",
                    payload={"user_id": u["id"], "username": u["username"], "new_role": "user", "page": page},
                    label=f"👤 Hạ User: {u['username']}",
                )
            )

        # 3. Gui link reset mat khau qua email
        if u.get("email"):
            action_buttons.append(
                cl.Action(
                    name="admin_trigger_reset",
                    payload={"user_id": u["id"], "username": u["username"], "email": u["email"]},
                    label=f"🔑 Gửi Reset: {u['username']}",
                )
            )

    # Nut phan trang
    if page > 1:
        action_buttons.append(
            cl.Action(name="admin_list_users", payload={"page": page - 1}, label="⬅️ Trang trước")
        )
    if page < total_pages:
        action_buttons.append(
            cl.Action(name="admin_list_users", payload={"page": page + 1}, label="Trang sau ➡️")
        )

    action_buttons.append(
        cl.Action(name="admin_refresh_dashboard", payload={}, label="🔙 Về Bảng điều khiển")
    )

    await cl.Message(content="\n".join(lines), actions=action_buttons).send()


@cl.action_callback("admin_toggle_status")
async def on_admin_toggle_status(action: cl.Action):
    """Callback xu ly khoa hoac mo khoa tai khoan."""
    current_user: Optional[User] = cl.user_session.get("user")
    admin_user = check_admin_privilege(current_user)
    if not admin_user:
        await cl.Message(content="⛔ Thao tác bị từ chối: Yêu cầu quyền Admin.").send()
        return

    user_id = action.payload.get("user_id")
    target_username = action.payload.get("username", user_id)
    new_status = action.payload.get("new_status")
    page = action.payload.get("page", 1)

    try:
        update_user_status(target_user_id=user_id, new_status=new_status, admin_id=admin_user["id"])
        status_text = "MỞ KHÓA" if new_status == "active" else "KHÓA"
        await cl.Message(
            content=f"✅ **Thành công:** Đã {status_text} tài khoản **{target_username}**."
        ).send()
        # Cap nhat lai danh sach
        await on_admin_list_users(cl.Action(name="admin_list_users", payload={"page": page}))
    except ValueError as err:
        await cl.Message(content=f"❌ **Lỗi:** {err}").send()


@cl.action_callback("admin_toggle_role")
async def on_admin_toggle_role(action: cl.Action):
    """Callback xu ly nang quyen hoac ha quyen nguoi dung."""
    current_user: Optional[User] = cl.user_session.get("user")
    admin_user = check_admin_privilege(current_user)
    if not admin_user:
        await cl.Message(content="⛔ Thao tác bị từ chối: Yêu cầu quyền Admin.").send()
        return

    user_id = action.payload.get("user_id")
    target_username = action.payload.get("username", user_id)
    new_role = action.payload.get("new_role")
    page = action.payload.get("page", 1)

    try:
        update_user_role(target_user_id=user_id, new_role=new_role, admin_id=admin_user["id"])
        role_text = "Quản trị viên (Admin)" if new_role == "admin" else "Người dùng thông thường (User)"
        await cl.Message(
            content=f"✅ **Thành công:** Đã cập nhật vai trò của **{target_username}** thành **{role_text}**."
        ).send()
        await on_admin_list_users(cl.Action(name="admin_list_users", payload={"page": page}))
    except ValueError as err:
        await cl.Message(content=f"❌ **Lỗi:** {err}").send()


@cl.action_callback("admin_trigger_reset")
async def on_admin_trigger_reset(action: cl.Action):
    """Callback yeu cau gui link reset mat khau qua email (tuyet doi khong tra token trong chat)."""
    current_user: Optional[User] = cl.user_session.get("user")
    admin_user = check_admin_privilege(current_user)
    if not admin_user:
        await cl.Message(content="⛔ Thao tác bị từ chối: Yêu cầu quyền Admin.").send()
        return

    user_id = action.payload.get("user_id")
    target = get_user_by_id(user_id) if user_id else None
    if not target:
        await cl.Message(content="Không tìm thấy tài khoản.").send()
        return
    target_username = target["username"]
    target_email = target["email"]

    if not target_email:
        await cl.Message(content=f"❌ Tài khoản **{target_username}** chưa có địa chỉ email.").send()
        return

    # Gui yeu cau quen mat khau an toan qua SMTP service
    success, msg = request_password_reset(email=target_email, report_delivery=True)
    if not success:
        await cl.Message(content=msg).send()
        return

    record_admin_audit_log(
        admin_id=admin_user["id"],
        action="admin_trigger_password_reset",
        target_user_id=user_id,
        details=f"Admin kích hoạt gửi email khôi phục mật khẩu tới {target_email}",
    )

    await cl.Message(
        content=f"📧 **Đã kích hoạt khôi phục mật khẩu:** Hệ thống đã gửi email hướng dẫn tới **{target_email}** an toàn.\n\n"
                f"*(Bảo mật: Mật khẩu mới và token không được hiển thị trong cuộc trò chuyện)*."
    ).send()


@cl.action_callback("admin_view_audit_logs")
async def on_admin_view_audit_logs(action: cl.Action):
    """Hien thi nhat ky kiem toan cac thao tac quan tri gan nhat."""
    current_user: Optional[User] = cl.user_session.get("user")
    admin_user = check_admin_privilege(current_user)
    if not admin_user:
        await cl.Message(content="⛔ Thao tác bị từ chối: Yêu cầu quyền Admin.").send()
        return

    limit = action.payload.get("limit", 10)
    logs = get_admin_audit_logs(limit=limit)

    if not logs:
        await cl.Message(content="ℹ️ Chưa có nhật ký thao tác quản trị nào được ghi nhận.").send()
        return

    lines = [
        f"### 📜 Nhật ký kiểm toán thao tác Quản trị ({len(logs)} thao tác gần nhất)\n",
        "| Thời gian | Admin | Hành động | Target User ID | Chi tiết thao tác |",
        "| :--- | :--- | :--- | :--- | :--- |",
    ]

    for log in logs:
        time_str = log["created_at"][:19].replace("T", " ")
        admin_name = log.get("admin_username") or log["admin_id"][:8]
        target_id = (log.get("target_user_id") or "N/A")[:8]
        lines.append(f"| {time_str} | **{admin_name}** | `{log['action']}` | `{target_id}` | {log.get('details', '')} |")

    actions = [
        cl.Action(name="admin_list_users", payload={"page": 1}, label="👥 Quản lý người dùng"),
        cl.Action(name="admin_refresh_dashboard", payload={}, label="🔙 Về Bảng điều khiển"),
    ]

    await cl.Message(content="\n".join(lines), actions=actions).send()


# Alias ham de tuong thich test suite
oauth_callback = auth_callback
main = on_message
