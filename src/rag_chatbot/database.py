"""Module quan ly co so du lieu SQLite cho nguoi dung va lich su hoi thoai.

Thiet ke toi gian, de hieu va bao mat cao:
1. users: luu tru tai khoan nguoi dung va mat khau da hash.
2. sessions: luu tru phien dang nhap voi token da hash (bao mat server-side).
3. conversations: luu tru cac cuoc tro chuyen cua nguoi dung.
4. messages: luu tru tung tin nhan (user va assistant) theo thu tu thoi gian.
"""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import secrets
import sqlite3
from typing import Any
import uuid

from cryptography.fernet import Fernet, MultiFernet
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives import hashes

from rag_chatbot.config import get_settings

ADMIN_ROLES = {"admin", "super_admin"}
ROLE_RANK = {"user": 0, "admin": 1, "super_admin": 2}


def get_db_path(custom_path: str | None = None) -> str:
    """Lay duong dan file CSDL SQLite tu cau hinh hoac tham so truyen vao."""
    if custom_path:
        return custom_path
    settings = get_settings()
    return getattr(settings, "sqlite_db_path", "data/chat_history.db")


def get_db_connection(db_path: str | None = None) -> sqlite3.Connection:
    """Tao ket noi toi SQLite voi row_factory de tra ve dictionary-like rows va bat foreign keys."""
    path = get_db_path(db_path)
    parent_dir = Path(path).parent
    if parent_dir and not parent_dir.exists():
        parent_dir.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: str | None = None) -> None:
    """Khoi tao cac bang va chi muc trong SQLite neu chua ton tai."""
    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        cursor = conn.cursor()

        # 1. Bang users (ho tro email, role, status va last_login_at)
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                username TEXT UNIQUE NOT NULL,
                email TEXT UNIQUE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'user',
                status TEXT NOT NULL DEFAULT 'active',
                auth_version INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                last_login_at TEXT,
                deleted_at TEXT
            );
            """
        )

        # Tu dong cap nhat cac cot neu CSDL da khoi tao tu truoc chua co
        user_cols = [col["name"] for col in cursor.execute("PRAGMA table_info(users);").fetchall()]
        if "email" not in user_cols:
            cursor.execute("ALTER TABLE users ADD COLUMN email TEXT;")
            cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email ON users (email);")
        if "role" not in user_cols:
            cursor.execute("ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'user';")
        if "status" not in user_cols:
            cursor.execute("ALTER TABLE users ADD COLUMN status TEXT NOT NULL DEFAULT 'active';")
        if "last_login_at" not in user_cols:
            cursor.execute("ALTER TABLE users ADD COLUMN last_login_at TEXT;")

        if "auth_version" not in user_cols:
            cursor.execute("ALTER TABLE users ADD COLUMN auth_version INTEGER NOT NULL DEFAULT 0;")
        if "deleted_at" not in user_cols:
            cursor.execute("ALTER TABLE users ADD COLUMN deleted_at TEXT;")

        # 2. Bang sessions
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                token_hash TEXT UNIQUE NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
            );
            """
        )

        # 3. Bang conversations
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
            );
            """
        )

        # 4. Bang messages
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS messages (
                id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (conversation_id) REFERENCES conversations (id) ON DELETE CASCADE
            );
            """
        )

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS message_feedback (
                message_id TEXT PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
                id TEXT NOT NULL UNIQUE,
                value INTEGER NOT NULL CHECK (value IN (0, 1)),
                comment TEXT
            );
            """
        )

        # 5. Bang password_reset_tokens (luu token khoi phuc mat khau da hash SHA-256)
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS password_reset_tokens (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                token_hash TEXT UNIQUE NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                used_at TEXT,
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
            );
            """
        )

        # 6. Bang password_reset_rate_limits (gioi han tan suat gui yeu cau theo email/IP)
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS password_reset_rate_limits (
                id TEXT PRIMARY KEY,
                rate_key TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )

        # 7. Bang admin_audit_logs (nhat ky kiem toan cac thao tac quan tri)
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS admin_audit_logs (
                id TEXT PRIMARY KEY,
                admin_id TEXT NOT NULL,
                action TEXT NOT NULL,
                target_user_id TEXT NOT NULL,
                details TEXT,
                reason TEXT,
                ip_address TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (admin_id) REFERENCES users (id) ON DELETE CASCADE
            );
            """
        )
        audit_cols = {col["name"] for col in cursor.execute("PRAGMA table_info(admin_audit_logs)")}
        if "reason" not in audit_cols:
            cursor.execute("ALTER TABLE admin_audit_logs ADD COLUMN reason TEXT;")
        if "ip_address" not in audit_cols:
            cursor.execute("ALTER TABLE admin_audit_logs ADD COLUMN ip_address TEXT;")

        # 8. Bang system_settings (luu tru cau hinh he thong ma hoa nhu SMTP)
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS system_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )

        # Tao chi muc de toi uu toc do tim kiem
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_sessions_token_hash ON sessions (token_hash);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_conversations_user_id ON conversations (user_id);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_messages_conversation_id ON messages (conversation_id);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_reset_token_hash ON password_reset_tokens (token_hash);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_reset_user_id ON password_reset_tokens (user_id);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_rate_limits_key ON password_reset_rate_limits (rate_key, created_at);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_audit_created_at ON admin_audit_logs (created_at);")
        conn.commit()


def create_conversation(user_id: str, title: str, db_path: str | None = None) -> dict[str, Any]:
    """Tao mot cuoc tro chuyen moi cho nguoi dung."""
    conv_id = str(uuid.uuid4())
    now_str = datetime.now(timezone.utc).isoformat()
    clean_title = title.strip() or "Cuộc trò chuyện mới"

    with get_db_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO conversations (id, user_id, title, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?);
            """,
            (conv_id, user_id, clean_title, now_str, now_str),
        )
        conn.commit()

    return {
        "id": conv_id,
        "user_id": user_id,
        "title": clean_title,
        "created_at": now_str,
        "updated_at": now_str,
    }


def get_user_conversations(user_id: str, db_path: str | None = None) -> list[dict[str, Any]]:
    """Lay danh sach cuoc tro chuyen cua mot nguoi dung, sap xep theo thoi gian cap nhat moi nhat."""
    with get_db_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT id, user_id, title, created_at, updated_at
            FROM conversations
            WHERE user_id = ?
            ORDER BY updated_at DESC;
            """,
            (user_id,),
        ).fetchall()
        return [dict(row) for row in rows]


def get_conversation_by_id(conversation_id: str, user_id: str | None = None, db_path: str | None = None) -> dict[str, Any] | None:
    """Lay thong tin cuoc tro chuyen neu no thuoc ve user_id chi dinh (hoac theo id neu khong truyen user_id)."""
    with get_db_connection(db_path) as conn:
        if user_id:
            row = conn.execute(
                """
                SELECT id, user_id, title, created_at, updated_at
                FROM conversations
                WHERE id = ? AND user_id = ?;
                """,
                (conversation_id, user_id),
            ).fetchone()
        else:
            row = conn.execute(
                """
                SELECT id, user_id, title, created_at, updated_at
                FROM conversations
                WHERE id = ?;
                """,
                (conversation_id,),
            ).fetchone()
        return dict(row) if row else None


def get_conversation_messages(conversation_id: str, db_path: str | None = None) -> list[dict[str, Any]]:
    """Lay toan bo tin nhan cua mot cuoc tro chuyen theo thu tu thoi gian tao tang dan."""
    with get_db_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT id, conversation_id, role, content, created_at
            FROM messages
            WHERE conversation_id = ?
            ORDER BY created_at ASC;
            """,
            (conversation_id,),
        ).fetchall()
        return [dict(row) for row in rows]


def save_chat_turn(
    user_id: str,
    question: str,
    answer: str,
    conversation_id: str | None = None,
    db_path: str | None = None,
) -> dict[str, Any]:
    """Luu ca tin nhan user va cau tra loi assistant trong cung mot transaction.
    
    Neu conversation_id chua ton tai: tao cuoc tro chuyen moi voi tieu de tu cau hoi dau tien.
    Neu conversation_id da ton tai: kiem tra quyen so huu truoc khi luu.
    """
    now_str = datetime.now(timezone.utc).isoformat()
    with get_db_connection(db_path) as conn:
        cursor = conn.cursor()

        if conversation_id:
            # Kiem tra quyen so huu cuoc tro chuyen
            row = cursor.execute(
                "SELECT id, title FROM conversations WHERE id = ? AND user_id = ?;",
                (conversation_id, user_id),
            ).fetchone()
            if not row:
                raise ValueError("Cuộc trò chuyện không tồn tại hoặc không thuộc sở hữu của bạn.")
            active_conv_id = conversation_id
            title = row["title"]
            # Cap nhat thoi gian cap nhat
            cursor.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?;",
                (now_str, active_conv_id),
            )
        else:
            # Tao cuoc tro chuyen moi voi tieu de cat ngan tu cau hoi
            active_conv_id = str(uuid.uuid4())
            title = question.strip()[:60] or "Cuộc trò chuyện mới"
            cursor.execute(
                """
                INSERT INTO conversations (id, user_id, title, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?);
                """,
                (active_conv_id, user_id, title, now_str, now_str),
            )

        # 1. Luu tin nhan nguoi dung
        user_msg_id = str(uuid.uuid4())
        cursor.execute(
            """
            INSERT INTO messages (id, conversation_id, role, content, created_at)
            VALUES (?, ?, 'user', ?, ?);
            """,
            (user_msg_id, active_conv_id, question, now_str),
        )

        # 2. Luu tin nhan bot tra loi
        bot_msg_id = str(uuid.uuid4())
        # Đảm bảo mốc thời gian của assistant đến sau để duy trì thứ tự ổn định
        now_bot_str = datetime.now(timezone.utc).isoformat()
        cursor.execute(
            """
            INSERT INTO messages (id, conversation_id, role, content, created_at)
            VALUES (?, ?, 'assistant', ?, ?);
            """,
            (bot_msg_id, active_conv_id, answer, now_bot_str),
        )

        conn.commit()

    return {
        "conversation_id": active_conv_id,
        "title": title,
        "user_message_id": user_msg_id,
        "bot_message_id": bot_msg_id,
    }


def delete_conversation(conversation_id: str, user_id: str, db_path: str | None = None) -> bool:
    """Xoa cuoc tro chuyen va cac tin nhan lien quan neu thuoc ve user_id."""
    with get_db_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM conversations WHERE id = ? AND user_id = ?;",
            (conversation_id, user_id),
        )
        conn.commit()
        return cursor.rowcount > 0


# ==============================================================
# Cac thao tac quan ly Khoi phuc mat khau & Gioi han tan suat
# ==============================================================

def get_user_by_email(email: str, db_path: str | None = None) -> dict[str, Any] | None:
    """Tim kiem nguoi dung dua vao dia chi email (khong phan biet hoa thuong)."""
    clean_email = email.strip()
    if not clean_email:
        return None
    with get_db_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT id, username, email, password_hash, status, created_at
            FROM users
            WHERE LOWER(email) = LOWER(?) AND deleted_at IS NULL;
            """,
            (clean_email,),
        ).fetchone()
        return dict(row) if row else None


def check_rate_limit_cooldown(
    rate_key: str,
    cooldown_seconds: int = 15,
    db_path: str | None = None,
) -> tuple[bool, int]:
    """Kiem tra khoang cach thoi gian toi thieu (cooldown) giua cac lan gui yeu cau.
    
    Tra ve (True, 0) neu da du thoi gian gian cach.
    Tra ve (False, remaining_seconds) neu gui qua nhanh (chua du cooldown_seconds).
    """
    now = datetime.now(timezone.utc)
    with get_db_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT created_at
            FROM password_reset_rate_limits
            WHERE rate_key = ?
            ORDER BY created_at DESC
            LIMIT 1;
            """,
            (rate_key,),
        ).fetchone()

        if row:
            last_time = datetime.fromisoformat(row["created_at"])
            elapsed = (now - last_time).total_seconds()
            if elapsed < cooldown_seconds:
                remaining = int(math.ceil(cooldown_seconds - elapsed))
                return False, max(1, remaining)

        return True, 0


def check_and_record_rate_limit(
    rate_key: str,
    max_requests: int = 3,
    window_minutes: int = 15,
    db_path: str | None = None,
) -> bool:
    """Kiem tra va ghi nhan gioi han tan suat (Rate Limiting).
    
    Tra ve True neu yeu cau duoc chap thuan.
    Tra ve False neu vuot qua so luong yeu cau toi da trong khung thoi gian.
    """
    now = datetime.now(timezone.utc)
    cutoff = (now - timedelta(minutes=window_minutes)).isoformat()
    now_str = now.isoformat()

    with get_db_connection(db_path) as conn:
        cursor = conn.cursor()
        row = cursor.execute(
            """
            SELECT COUNT(*) AS req_count
            FROM password_reset_rate_limits
            WHERE rate_key = ? AND created_at > ?;
            """,
            (rate_key, cutoff),
        ).fetchone()

        count = row["req_count"] if row else 0
        if count >= max_requests:
            return False

        # Ghi nhan yeu cau moi
        cursor.execute(
            """
            INSERT INTO password_reset_rate_limits (id, rate_key, created_at)
            VALUES (?, ?, ?);
            """,
            (str(uuid.uuid4()), rate_key, now_str),
        )
        conn.commit()
        return True


def create_password_reset_token(
    user_id: str,
    db_path: str | None = None,
    *,
    admin_id: str | None = None,
    actor_version: int | None = None,
) -> tuple[str, str]:
    """Tao token khoi phuc mat khau an toan, luu hash SHA-256 vao CSDL va tra ve token tho cung han su dung."""
    settings = get_settings()
    expire_minutes = settings.password_reset_expire_minutes

    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    token_id = str(uuid.uuid4())

    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=expire_minutes)

    now_str = now.isoformat()
    expires_str = expires_at.isoformat()

    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        if admin_id is not None:
            get_managed_user(conn, admin_id, user_id, actor_version)
        inserted = conn.execute(
            """
            INSERT INTO password_reset_tokens (id, user_id, token_hash, created_at, expires_at, used_at)
            SELECT ?, id, ?, ?, ?, NULL FROM users
            WHERE id = ? AND status = 'active' AND deleted_at IS NULL;
            """,
            (token_id, token_hash, now_str, expires_str, user_id),
        )
        if inserted.rowcount != 1:
            raise ValueError("Tài khoản chưa sẵn sàng để nhận email khôi phục.")

    return raw_token, expires_str


def get_valid_password_reset_token(raw_token: str, db_path: str | None = None) -> dict[str, Any] | None:
    """Xac thuc token khoi phuc mat khau.
    
    Yeu cau bat buoc:
    - Token phai ton tai.
    - Token chua tung duoc su dung (used_at IS NULL).
    - Token chua het han (now <= expires_at).
    """
    if not raw_token:
        return None

    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    with get_db_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT id, user_id, token_hash, created_at, expires_at, used_at
            FROM password_reset_tokens
            WHERE token_hash = ?;
            """,
            (token_hash,),
        ).fetchone()

        if not row:
            return None

        # Kiem tra da su dung chua
        if row["used_at"] is not None:
            return None

        # Kiem tra thoi han
        expires_at = datetime.fromisoformat(row["expires_at"])
        if datetime.now(timezone.utc) > expires_at:
            return None

        return dict(row)


def update_user_password(
    user_id: str,
    new_password_hash: str,
    reset_token_id: str | None = None,
    db_path: str | None = None,
    *,
    expected_version: int | None = None,
) -> bool:
    """Doi mat khau va thu hoi phien trong cung giao dich SQLite."""
    now = datetime.now(timezone.utc).isoformat()
    with get_db_connection(db_path) as conn:
        if reset_token_id:
            consumed = conn.execute(
                """
                UPDATE password_reset_tokens SET used_at = ?
                WHERE id = ? AND user_id = ? AND used_at IS NULL AND expires_at >= ?;
                """,
                (now, reset_token_id, user_id, now),
            )
            if consumed.rowcount != 1:
                return False

        updated = conn.execute(
            """
            UPDATE users SET password_hash = ?, auth_version = auth_version + 1
            WHERE id = ? AND status = 'active' AND deleted_at IS NULL
              AND (? IS NULL OR auth_version = ?)
            """,
            (new_password_hash, user_id, expected_version, expected_version),
        )
        if updated.rowcount != 1:
            conn.rollback()
            return False
        conn.execute(
            "UPDATE password_reset_tokens SET used_at = ? WHERE user_id = ? AND used_at IS NULL;",
            (now, user_id),
        )
        conn.execute("DELETE FROM sessions WHERE user_id = ?;", (user_id,))
        return True


def revoke_all_user_sessions(user_id: str, db_path: str | None = None) -> None:
    """Huy toan bo phien dang nhap cua mot user."""
    with get_db_connection(db_path) as conn:
        conn.execute("DELETE FROM sessions WHERE user_id = ?;", (user_id,))
        conn.commit()


# ==============================================================
# Cac thao tac Quan tri tai khoan (Admin Operations)
# ==============================================================

AUDIT_ACTION_DETAILS = {
    "LOCK": "Đã khóa đăng nhập và thu hồi các phiên hiện có.",
    "UNLOCK": "Đã mở khóa. Tài khoản có thể đăng nhập lại.",
    "PROMOTE": "Đã đổi vai trò từ USER lên ADMIN.",
    "DEMOTE": "Đã đổi vai trò từ ADMIN xuống USER.",
    "SEND_RESET_PASS": "Đã gửi email hướng dẫn đặt lại mật khẩu cho tài khoản.",
    "DELETE": "Đã ẩn tài khoản và thu hồi các phiên. Lịch sử hội thoại được giữ lại.",
    "admin_change_own_password": "Quản trị viên đã đổi mật khẩu của mình và thu hồi các phiên cũ.",
}


def insert_audit_log(
    conn: sqlite3.Connection,
    admin_id: str,
    action: str,
    target_user_id: str,
    *,
    details: str | None = None,
    reason: str | None = None,
    ip_address: str | None = None,
) -> None:
    """Ghi cung giao dich voi thay doi tai khoan."""
    description = details or AUDIT_ACTION_DETAILS.get(action)
    conn.execute(
        """
        INSERT INTO admin_audit_logs (id, admin_id, action, target_user_id, details, reason, ip_address, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (str(uuid.uuid4()), admin_id, action, target_user_id, description, reason, ip_address,
         datetime.now(timezone.utc).isoformat()),
    )


def record_admin_audit_log(
    admin_id: str,
    action: str,
    target_user_id: str,
    details: str | None = None,
    db_path: str | None = None,
    *,
    ip_address: str | None = None,
) -> None:
    with get_db_connection(db_path) as conn:
        insert_audit_log(conn, admin_id, action, target_user_id, details=details, ip_address=ip_address)


def get_admin_stats(db_path: str | None = None) -> dict[str, int]:
    """Lay so lieu tong quan ve tai khoan cho trang Admin Dashboard."""
    with get_db_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT 
                COUNT(*) AS total_users,
                COALESCE(SUM(CASE WHEN status = 'active' THEN 1 ELSE 0 END), 0) AS active_users,
                COALESCE(SUM(CASE WHEN status = 'locked' THEN 1 ELSE 0 END), 0) AS locked_users
            FROM users WHERE deleted_at IS NULL;
            """
        ).fetchone()

        conv_row = conn.execute("SELECT COUNT(*) AS total_conversations FROM conversations;").fetchone()

        return {
            "total_users": int(row["total_users"]) if row else 0,
            "active_users": int(row["active_users"]) if row else 0,
            "locked_users": int(row["locked_users"]) if row else 0,
            "total_conversations": int(conv_row["total_conversations"]) if conv_row else 0,
        }


def get_user_by_id(user_id: str, db_path: str | None = None) -> dict[str, Any] | None:
    """Lay thong tin co ban mot user theo id (khong chua password_hash)."""
    with get_db_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT id, username, email, role, status, auth_version, created_at, last_login_at
            FROM users
            WHERE id = ? AND deleted_at IS NULL;
            """,
            (user_id,),
        ).fetchone()
        return dict(row) if row else None


def get_user_by_username(username: str, db_path: str | None = None) -> dict[str, Any] | None:
    """Tim kiem nguoi dung dua vao username hoac email (khong phan biet hoa thuong)."""
    clean_u = (username or "").strip()
    if not clean_u:
        return None
    with get_db_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT id, username, email, password_hash, role, status, auth_version, created_at, last_login_at
            FROM users
            WHERE (LOWER(username) = LOWER(?) OR LOWER(email) = LOWER(?)) AND deleted_at IS NULL;
            """,
            (clean_u, clean_u),
        ).fetchone()
        return dict(row) if row else None


def count_active_admins(db_path: str | None = None) -> int:
    """Dem so luong Admin dang o trang thai active."""
    with get_db_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS admin_count FROM users
            WHERE role IN ('admin', 'super_admin') AND status = 'active' AND deleted_at IS NULL
            """
        ).fetchone()
        return int(row["admin_count"]) if row else 0


def get_admin_users(
    search: str | None = None,
    page: int = 1,
    page_size: int = 10,
    db_path: str | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Lay danh sach tai khoan ho tro tim kiem va phan trang (khong tra password_hash)."""
    p = max(1, page)
    ps = max(1, min(page_size, 100))
    offset = (p - 1) * ps

    clean_search = (search or "").strip().lower()

    with get_db_connection(db_path) as conn:
        if clean_search:
            like_term = f"%{clean_search}%"
            count_row = conn.execute(
                """
                SELECT COUNT(*) FROM users
                WHERE deleted_at IS NULL AND (LOWER(username) LIKE ? OR LOWER(email) LIKE ?);
                """,
                (like_term, like_term),
            ).fetchone()
            total = int(count_row[0]) if count_row else 0

            rows = conn.execute(
                """
                SELECT id, username, email, role, status, created_at, last_login_at
                FROM users
                WHERE deleted_at IS NULL AND (LOWER(username) LIKE ? OR LOWER(email) LIKE ?)
                ORDER BY created_at DESC
                LIMIT ? OFFSET ?;
                """,
                (like_term, like_term, ps, offset),
            ).fetchall()
        else:
            count_row = conn.execute("SELECT COUNT(*) FROM users WHERE deleted_at IS NULL;").fetchone()
            total = int(count_row[0]) if count_row else 0

            rows = conn.execute(
                """
                SELECT id, username, email, role, status, created_at, last_login_at
                FROM users
                WHERE deleted_at IS NULL
                ORDER BY created_at DESC
                LIMIT ? OFFSET ?;
                """,
                (ps, offset),
            ).fetchall()

        return [dict(r) for r in rows], total


def get_managed_user(
    conn: sqlite3.Connection, admin_id: str, target_user_id: str, actor_version: int | None
) -> tuple[sqlite3.Row, sqlite3.Row]:
    """Doc lai vai tro va phien tu SQLite truoc khi tac dong len tai khoan dung cap."""
    actor = conn.execute("SELECT * FROM users WHERE id = ?", (admin_id,)).fetchone()
    if (
        not actor or actor["role"] not in ADMIN_ROLES or actor["status"] != "active"
        or actor["deleted_at"] is not None
        or (actor_version is not None and actor["auth_version"] != actor_version)
    ):
        raise PermissionError("Quyền quản trị hoặc phiên đăng nhập không còn hiệu lực.")
    target = conn.execute(
        """SELECT id, username, email, role, status, created_at, last_login_at
           FROM users WHERE id = ? AND deleted_at IS NULL""",
        (target_user_id,),
    ).fetchone()
    if not target:
        raise ValueError("Không tìm thấy tài khoản.")
    if actor["id"] == target["id"] or ROLE_RANK[actor["role"]] <= ROLE_RANK.get(target["role"], 2):
        raise PermissionError("Bạn chỉ được thao tác trên tài khoản có quyền thấp hơn.")
    return actor, target


def verify_admin_password(actor: sqlite3.Row, current_password: str) -> None:
    from rag_chatbot.auth import verify_password

    if not current_password or not verify_password(current_password, actor["password_hash"]):
        raise PermissionError("Mật khẩu hiện tại của bạn không đúng.")


def revoke_account_access(conn: sqlite3.Connection, user_id: str) -> None:
    """Thu hoi phien FastAPI, JWT Chainlit va lien ket khoi phuc dang co."""
    conn.execute("UPDATE users SET auth_version = auth_version + 1 WHERE id = ?", (user_id,))
    conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
    conn.execute("DELETE FROM password_reset_tokens WHERE user_id = ?", (user_id,))


def update_user_status(
    target_user_id: str,
    new_status: str,
    admin_id: str,
    db_path: str | None = None,
    *,
    reason: str | None = None,
    ip_address: str | None = None,
    actor_version: int | None = None,
) -> dict[str, Any]:
    reason = (reason or "").strip()
    if new_status not in {"active", "locked"}:
        raise ValueError("Trạng thái không hợp lệ.")
    if new_status == "locked" and not reason:
        raise ValueError("Vui lòng nhập lý do khóa tài khoản.")
    if len(reason) > 500:
        raise ValueError("Lý do dài tối đa 500 ký tự.")

    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        _, target = get_managed_user(conn, admin_id, target_user_id, actor_version)
        if target["status"] != new_status:
            conn.execute("UPDATE users SET status = ? WHERE id = ?", (new_status, target_user_id))
            if new_status == "locked":
                revoke_account_access(conn, target_user_id)
            insert_audit_log(
                conn, admin_id, "LOCK" if new_status == "locked" else "UNLOCK", target_user_id,
                reason=reason or None, ip_address=ip_address,
            )
        return dict(target) | {"status": new_status}


def update_user_role(
    target_user_id: str,
    new_role: str,
    admin_id: str,
    db_path: str | None = None,
    *,
    current_password: str,
    ip_address: str | None = None,
    actor_version: int | None = None,
) -> dict[str, Any]:
    if new_role not in {"user", "admin"}:
        raise ValueError("Chỉ có thể chuyển đổi giữa vai trò USER và ADMIN.")

    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        actor, target = get_managed_user(conn, admin_id, target_user_id, actor_version)
        if actor["role"] != "super_admin":
            raise PermissionError("Chỉ Super Admin được đổi vai trò quản trị.")
        verify_admin_password(actor, current_password)
        if target["role"] != new_role:
            conn.execute("UPDATE users SET role = ? WHERE id = ?", (new_role, target_user_id))
            revoke_account_access(conn, target_user_id)
            insert_audit_log(
                conn, admin_id, "PROMOTE" if new_role == "admin" else "DEMOTE", target_user_id,
                ip_address=ip_address,
            )
        return dict(target) | {"role": new_role}


def soft_delete_user(
    target_user_id: str,
    admin_id: str,
    current_password: str,
    db_path: str | None = None,
    *,
    ip_address: str | None = None,
    actor_version: int | None = None,
) -> None:
    """An tai khoan va thu hoi quyen truy cap, giu nguyen du lieu lien quan."""
    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        actor, _ = get_managed_user(conn, admin_id, target_user_id, actor_version)
        verify_admin_password(actor, current_password)
        conn.execute(
            "UPDATE users SET deleted_at = ? WHERE id = ?",
            (datetime.now(timezone.utc).isoformat(), target_user_id),
        )
        revoke_account_access(conn, target_user_id)
        insert_audit_log(conn, admin_id, "DELETE", target_user_id, ip_address=ip_address)


def update_last_login(user_id: str, db_path: str | None = None) -> None:
    """Cap nhat moc thoi gian dang nhap gan nhat."""
    now_str = datetime.now(timezone.utc).isoformat()
    with get_db_connection(db_path) as conn:
        conn.execute(
            "UPDATE users SET last_login_at = ? WHERE id = ?;",
            (now_str, user_id),
        )
        conn.commit()


def get_admin_audit_logs(limit: int = 20, db_path: str | None = None) -> list[dict[str, Any]]:
    """Lay danh sach nhat ky kiem toan cac thao tac quan tri gan nhat."""
    with get_db_connection(db_path) as conn:
        cursor = conn.cursor()
        rows = cursor.execute(
            """
            SELECT l.id, l.admin_id, l.admin_id AS actor_id, u.username AS admin_username,
                   l.action, l.target_user_id, l.target_user_id AS target_id, t.username AS target_username,
                   l.details, l.reason, l.ip_address, l.created_at
            FROM admin_audit_logs l
            LEFT JOIN users u ON l.admin_id = u.id
            LEFT JOIN users t ON l.target_user_id = t.id
            ORDER BY l.created_at DESC
            LIMIT ?;
            """,
            (limit,),
        ).fetchall()
        logs = [dict(row) for row in rows]
        # Dien mo ta khi doc cac dong da duoc ghi truoc khi cot chi tiet duoc su dung.
        for log in logs:
            if not (log["details"] or "").strip():
                log["details"] = AUDIT_ACTION_DETAILS.get(log["action"])
        return logs


# ==============================================================================
# 9. Quan ly Cau hinh He thong Ma hoa (Encrypted System Settings - Brevo SMTP)
# ==============================================================================

def _get_encryption_fernet() -> MultiFernet:
    """Dung khoa SMTP rieng, kem khoa cu neu nguoi van hanh cung cap."""
    settings = get_settings()
    if len(settings.db_encryption_key) < 32:
        raise ValueError("Đặt DB_ENCRYPTION_KEY riêng, ít nhất 32 ký tự, trước khi lưu cấu hình SMTP.")

    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(), length=32,
        salt=b"rag_chatbot_pbkdf2_salt_v2_hardened", iterations=100000,
    )
    primary_key = base64.urlsafe_b64encode(kdf.derive(settings.db_encryption_key.encode("utf-8")))
    keys = [Fernet(primary_key)]
    if settings.session_secret_key:
        legacy_digest = hashlib.sha256(
            settings.session_secret_key.encode("utf-8") + b"rag_chatbot_smtp_encrypted_v1"
        ).digest()
        keys.append(Fernet(base64.urlsafe_b64encode(legacy_digest)))
    return MultiFernet(keys)


def encrypt_setting_value(plain_text: str) -> str:
    """Ma hoa chuoi van ban thong tin nhay cam truoc khi luu vao SQLite."""
    if not plain_text:
        return ""
    return _get_encryption_fernet().encrypt(plain_text.encode("utf-8")).decode("utf-8")


def decrypt_setting_value(encrypted_text: str) -> str:
    """Giai ma chuoi van ban nhay cam tu SQLite de su dung trong runtime."""
    if not encrypted_text:
        return ""
    try:
        return _get_encryption_fernet().decrypt(encrypted_text.encode("utf-8")).decode("utf-8")
    except Exception:
        return ""


def _hash_smtp_pin(pin: str) -> str:
    """Bam ma PIN bao ve quan tri SMTP bang SHA-256 va salt bao ve."""
    salt = b"smtp_admin_pin_salt_v1_secure"
    return hashlib.sha256(salt + pin.strip().encode("utf-8")).hexdigest()


def set_smtp_admin_pin(pin: str, db_path: str | None = None) -> None:
    """Thiet lap ma PIN bao ve khi muon xem hoac dieu chinh cau hinh SMTP."""
    hashed = _hash_smtp_pin(pin)
    now_str = datetime.now(timezone.utc).isoformat()
    init_db(db_path)
    with get_db_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO system_settings (key, value, updated_at)
            VALUES ('smtp_admin_pin', ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at;
            """,
            (hashed, now_str),
        )
        conn.commit()


def verify_smtp_admin_pin(pin: str, db_path: str | None = None) -> bool:
    """Kiem tra ma PIN nhap vao co khop voi ma PIN quan tri SMTP hay khong."""
    init_db(db_path)
    with get_db_connection(db_path) as conn:
        row = conn.execute("SELECT value FROM system_settings WHERE key = 'smtp_admin_pin';").fetchone()
        if not row:
            return False
        return row["value"] == _hash_smtp_pin(pin)


def save_smtp_config_to_db(
    host: str,
    port: int,
    username: str,
    password: str,
    from_email: str,
    use_tls: bool = True,
    db_path: str | None = None,
) -> None:
    """Ma hoa va luu tru toan bo thong so SMTP (Brevo) vao Co so du lieu SQLite."""
    config_dict = {
        "host": host.strip(),
        "port": int(port),
        "username": username.strip(),
        "password": password.strip(),
        "from_email": from_email.strip(),
        "use_tls": bool(use_tls),
    }
    raw_json = json.dumps(config_dict, ensure_ascii=False)
    encrypted_payload = encrypt_setting_value(raw_json)
    now_str = datetime.now(timezone.utc).isoformat()

    init_db(db_path)
    with get_db_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO system_settings (key, value, updated_at)
            VALUES ('smtp_config', ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at;
            """,
            (encrypted_payload, now_str),
        )
        conn.commit()


def get_smtp_config_from_db(db_path: str | None = None) -> dict[str, Any] | None:
    """Doc va giai ma cau hinh SMTP tu bang system_settings de su dung gui thu."""
    init_db(db_path)
    with get_db_connection(db_path) as conn:
        row = conn.execute("SELECT value FROM system_settings WHERE key = 'smtp_config';").fetchone()
        if not row or not row["value"]:
            return None

        decrypted_json = decrypt_setting_value(row["value"])
        if not decrypted_json:
            return None

        try:
            return json.loads(decrypted_json)
        except Exception:
            return None


def has_smtp_config(db_path: str | None = None) -> bool:
    """Kiem tra xem he thong da co cau hinh SMTP trong CSDL hay chua."""
    init_db(db_path)
    with get_db_connection(db_path) as conn:
        row = conn.execute("SELECT 1 FROM system_settings WHERE key = 'smtp_config';").fetchone()
        return row is not None


def purge_smtp_config_from_db(db_path: str | None = None) -> None:
    """Xoa sach toan bo cau hinh SMTP va ma PIN bao ve khoi co so du lieu SQLite."""
    init_db(db_path)
    with get_db_connection(db_path) as conn:
        conn.execute("DELETE FROM system_settings WHERE key IN ('smtp_config', 'smtp_admin_pin');")
        conn.commit()


def verify_smtp_wipe_code(code: str, db_path: str | None = None) -> bool:
    """Kiem tra ma so xoa khan cap (Master Wipe Code)."""
    init_db(db_path)
    with get_db_connection(db_path) as conn:
        row = conn.execute("SELECT value FROM system_settings WHERE key = 'smtp_wipe_code';").fetchone()
        if not row:
            return False
        return row["value"] == _hash_smtp_pin(code.strip())


def set_smtp_wipe_code(code: str, db_path: str | None = None) -> None:
    """Thiet lap ma so xoa khan cap tuy chinh."""
    hashed = _hash_smtp_pin(code)
    now_str = datetime.now(timezone.utc).isoformat()
    init_db(db_path)
    with get_db_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO system_settings (key, value, updated_at)
            VALUES ('smtp_wipe_code', ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at;
            """,
            (hashed, now_str),
        )
        conn.commit()



