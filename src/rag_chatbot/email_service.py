"""Dich vu gui email khoi phuc mat khau su dung SMTP va co che dev mock an toan.

Tuan thu cac nguyen tac bao mat:
1. Chi tao URL khoi phuc tu FRONTEND_BASE_URL hoac cau hinh tin cay, khong doc Host Header tuy y tu request.
2. Khong ghi token hoac mat khau vao log he thong.
3. Khi chua co may chu SMTP thuc te, co che phat trien cuc bo luu tam vao bo nho (in-memory)
   de phuc vu kiem thu tu dong ma khong lam lo token ra ngoai cho nguoi dung production.
"""

from __future__ import annotations

from datetime import datetime, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import logging
import smtplib
import ssl
from collections import deque
from typing import Any

from rag_chatbot.config import get_settings
from rag_chatbot.database import get_smtp_config_from_db


logger = logging.getLogger(__name__)

# Danh sach luu tam email trong moi truong phat trien / kiem thu cuc bo
DEV_SENT_EMAILS: deque[dict[str, Any]] = deque(maxlen=20)


def build_reset_password_url(raw_token: str) -> str:
    """Tao URL khoi phuc mat khau dua tren FRONTEND_BASE_URL (Chainlit port) voi token chi nam o URL fragment (#token=...)."""
    settings = get_settings()
    base_url = getattr(settings, "frontend_base_url", "http://localhost:8001").rstrip("/")
    return f"{base_url}/public/reset-password.html#token={raw_token}"


def clear_dev_emails() -> None:
    """Xoa danh sach email dev tam thoi (dung cho test setup/teardown)."""
    DEV_SENT_EMAILS.clear()


def get_latest_dev_email() -> dict[str, Any] | None:
    """Lay email gui gan nhat trong bo nho dev/test."""
    if not DEV_SENT_EMAILS:
        return None
    return DEV_SENT_EMAILS[-1]


def send_password_reset_email(
    to_email: str, reset_url: str, raw_token: str, db_path: str | None = None,
) -> bool:
    """Gui SMTP hoac ghi email gia lap khi bat che do dev/test ro rang."""
    settings = get_settings()
    if settings.dev_capture_reset_email and settings.app_env in {"development", "test"}:
        DEV_SENT_EMAILS.append({
            "to": to_email, "reset_url": reset_url, "token": raw_token,
            "created_at": datetime.now(timezone.utc).isoformat(),
        })
        return True

    db_smtp = get_smtp_config_from_db(db_path)
    if db_smtp and db_smtp.get("host") and db_smtp.get("username") and db_smtp.get("password"):
        smtp_host = db_smtp["host"]
        smtp_port = int(db_smtp.get("port", 587))
        smtp_username = db_smtp["username"]
        smtp_password = db_smtp["password"]
        smtp_from = db_smtp.get("from_email") or getattr(settings, "smtp_from", "noreply@ragchatbot.local")
        smtp_use_tls = db_smtp.get("use_tls", True)
    else:
        smtp_host = getattr(settings, "smtp_host", "localhost")
        smtp_port = getattr(settings, "smtp_port", 587)
        smtp_username = getattr(settings, "smtp_username", "")
        smtp_password = getattr(settings, "smtp_password", "")
        smtp_from = getattr(settings, "smtp_from", "noreply@ragchatbot.local")
        smtp_use_tls = getattr(settings, "smtp_use_tls", True)

    if smtp_host and (smtp_username or smtp_host != "localhost"):
        if not smtp_use_tls and smtp_host not in {"localhost", "127.0.0.1", "::1"}:
            logger.warning("SMTP yêu cầu TLS khi máy chủ không nằm trên loopback.")
            return False
        try:
            msg = MIMEMultipart("alternative")
            msg["Subject"] = "Yêu cầu đặt lại mật khẩu - Trợ Lý Sự Cố Thiết Bị Điện Gia Dụng"
            msg["From"] = smtp_from
            msg["To"] = to_email

            text_content = (
                f"Xin chào,\n\n"
                f"Bạn (hoặc ai đó) vừa yêu cầu đặt lại mật khẩu cho tài khoản liên kết với email này.\n"
                f"Vui lòng truy cập liên kết sau trong vòng {settings.password_reset_expire_minutes} phút để tạo mật khẩu mới:\n\n"
                f"{reset_url}\n\n"
                f"Nếu bạn không yêu cầu điều này, xin hãy bỏ qua email này. Tài khoản của bạn vẫn được bảo mật an toàn.\n"
            )

            html_content = f"""
            <html>
                <body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
                    <div style="max-width: 600px; margin: 0 auto; padding: 20px; border: 1px solid #e2e8f0; border-radius: 8px;">
                        <h2 style="color: #ea580c;">Trợ Lý Sự Cố Thiết Bị Điện Gia Dụng</h2>
                        <p>Xin chào,</p>
                        <p>Bạn vừa yêu cầu đặt lại mật khẩu tài khoản. Vui lòng bấm vào nút bên dưới để tiến hành tạo mật khẩu mới:</p>
                        <p style="text-align: center; margin: 30px 0;">
                            <a href="{reset_url}" style="background-color: #ea580c; color: #ffffff; padding: 12px 24px; text-decoration: none; border-radius: 6px; font-weight: bold; display: inline-block;">Đặt lại mật khẩu</a>
                        </p>
                        <p style="font-size: 0.9em; color: #64748b;">
                            Liên kết có hiệu lực trong <strong>{settings.password_reset_expire_minutes} phút</strong> và chỉ sử dụng được <strong>một lần</strong> duy nhất.
                        </p>
                        <p style="font-size: 0.85em; color: #94a3b8;">
                            Nếu không bấm được vào nút trên, hãy sao chép đường dẫn sau vào trình duyệt:<br>
                            <code>{reset_url}</code>
                        </p>
                        <hr style="border: none; border-top: 1px solid #e2e8f0; margin: 20px 0;">
                        <p style="font-size: 0.8em; color: #94a3b8;">Nếu bạn không yêu cầu hành động này, vui lòng bỏ qua thư này.</p>
                    </div>
                </body>
            </html>
            """

            msg.attach(MIMEText(text_content, "plain", "utf-8"))
            msg.attach(MIMEText(html_content, "html", "utf-8"))

            with smtplib.SMTP(smtp_host, smtp_port, timeout=10) as server:
                if smtp_use_tls:
                    server.starttls(context=ssl.create_default_context())
                if smtp_username and smtp_password:
                    server.login(smtp_username, smtp_password)
                server.send_message(msg)

            logger.info("Đã gửi email khôi phục mật khẩu thành công tới người nhận.")
            return True
        except (OSError, smtplib.SMTPException, ValueError):
            logger.warning("Không gửi được email khôi phục qua SMTP.")
            return False

    logger.warning("Chưa cấu hình máy chủ SMTP.")
    return False
