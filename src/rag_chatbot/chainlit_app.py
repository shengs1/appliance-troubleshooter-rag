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
from functools import wraps
from hashlib import sha256
import os
from pathlib import Path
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
from chainlit.config import config as chainlit_config
from chainlit.session import WebsocketSession
from chainlit.types import DeleteFeedbackRequest, UpdateFeedbackRequest
from chainlit.user import User
from fastapi import HTTPException

from rag_chatbot.auth import authenticate_user, create_user_session
from rag_chatbot.chainlit_data_layer import SQLiteDataLayer
from rag_chatbot.database import (
    ADMIN_ROLES,
    init_db,
    get_user_by_id,
)
from rag_chatbot.rag import generate_rag_answer, has_verified_answer
from rag_chatbot.retrieval import extract_matching_sources

# Patch Chainlit's avatar endpoint to support Vietnamese author names safely
import chainlit.server as cl_server
import chainlit.auth as cl_auth
from chainlit.socket import sio
from chainlit.auth.jwt import decode_jwt
from jwt import InvalidTokenError

init_db()

ADMIN_DASHBOARD_LINK = "[Mở bảng quản trị](/public/admin.html)"

if chainlit_config.ui.custom_js == "/public/custom.js":
    public_script = Path(__file__).resolve().parents[2] / "public" / "custom.js"
    revision = sha256(public_script.read_bytes()).hexdigest()[:12]
    chainlit_config.ui.custom_js = f"/public/custom.js?v={revision}"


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


def require_active_socket(handler):
    @wraps(handler)
    async def guarded(sid, *args):
        session = WebsocketSession.get(sid)
        if not session or not get_active_chainlit_user(session.user):
            await sio.disconnect(sid)
            return
        return await handler(sid, *args)
    return guarded


# Socket da mo cung kiem tra phien truoc moi thao tac.
for _event, _handler in list(sio.handlers["/"].items()):
    if _event not in {"connect", "disconnect"}:
        sio.on(_event, handler=require_active_socket(_handler))

from starlette.responses import FileResponse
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

    raw_token, _ = create_user_session(user_id=admin_user["id"], expected_version=admin_user["auth_version"])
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
    return account if account and account["role"] in ADMIN_ROLES else None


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
        role_label = "Super Admin" if admin_user["role"] == "super_admin" else "Quản trị viên"
        admin_hint = f"\n\n> 🛡️ **{role_label}** · {ADMIN_DASHBOARD_LINK}"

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
            content=f"🛡️ {ADMIN_DASHBOARD_LINK}"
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

    if not get_active_chainlit_user(current_user):
        return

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

@cl.action_callback("admin_open_panel")
@cl.action_callback("admin_refresh_dashboard")
@cl.action_callback("admin_list_users")
@cl.action_callback("admin_toggle_status")
@cl.action_callback("admin_toggle_role")
@cl.action_callback("admin_trigger_reset")
@cl.action_callback("admin_view_audit_logs")
async def redirect_legacy_admin_action(action: cl.Action):
    """Cuoc chat cu van co the chua nut quan tri tu phien ban truoc."""
    if check_admin_privilege(cl.user_session.get("user")):
        await cl.Message(content=f"🛡️ {ADMIN_DASHBOARD_LINK}").send()
    else:
        await cl.Message(content="Bạn cần quyền quản trị để thực hiện thao tác này.").send()


# Alias ham de tuong thich test suite
oauth_callback = auth_callback
main = on_message
