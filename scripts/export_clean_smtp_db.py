"""Script xuat co so du lieu SQLite mau chi chua cau hinh SMTP ma hoa (Clean DB Template).

Muc dich:
- Tao ra mot file CSDL SQLite sach (mac dinh: data/chat_history_smtp_template.db).
- Khoi tao day du cau truc tat ca cac bang (users, sessions, conversations, messages, v.v.).
- Doc cau hinh SMTP va ma hoa lai bang DB_ENCRYPTION_KEY hien tai.
- Khong kem tai khoan nguoi dung, lich su chat, token hay audit log (dam bao an toan thong tin).
- CSDL mau phuc vu khoi tao moi truong moi hoac nạp vao may khac qua script import_smtp_config.py.
"""

from __future__ import annotations

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

# Dam bao import duoc rag_chatbot tu thu muc src
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from rag_chatbot.database import decrypt_setting_value, encrypt_setting_value, get_db_path, init_db


def export_clean_smtp_db(
    source_db_path: str | None = None,
    output_db_path: str = "data/chat_history_smtp_template.db",
) -> None:
    source_path = Path(get_db_path(source_db_path)).resolve()
    output_path = Path(output_db_path)
    if source_path.resolve() == output_path.resolve():
        raise ValueError("Tệp nguồn và tệp đích phải khác nhau.")

    if not source_path.exists():
        raise ValueError(f"Không tìm thấy cơ sở dữ liệu SMTP tại {source_path}.")

    # 1. Doc cac ban ghi cau hinh tu system_settings cua CSDL goc
    with closing(sqlite3.connect(source_path.as_uri() + "?mode=ro", uri=True)) as src_conn:
        settings = src_conn.execute(
            "SELECT key, value, updated_at FROM system_settings WHERE key IN ('smtp_config', 'smtp_admin_pin', 'smtp_wipe_code');"
        ).fetchall()

    encrypted = next((value for key, value, _ in settings if key == "smtp_config"), "")
    if not encrypted:
        raise ValueError("Cơ sở dữ liệu nguồn chưa có cấu hình SMTP.")

    clear_config = decrypt_setting_value(encrypted)
    if not clear_config:
        raise ValueError("Khóa hiện tại không giải mã được cấu hình SMTP nguồn. Chưa tạo tệp mẫu.")
    try:
        config = json.loads(clear_config)
    except json.JSONDecodeError:
        raise ValueError("Dữ liệu cấu hình SMTP nguồn không hợp lệ.") from None
    if not isinstance(config, dict):
        raise ValueError("Dữ liệu cấu hình SMTP nguồn không hợp lệ.")

    export_ciphertext = encrypt_setting_value(clear_config)
    export_rows = [
        (key, export_ciphertext if key == "smtp_config" else value, updated_at)
        for key, value, updated_at in settings
    ]

    # Exclusive creation also prevents concurrent exports from replacing a file.
    output_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with output_path.open("xb"):
            pass
    except FileExistsError:
        raise FileExistsError("Tệp đích đã tồn tại. Hãy chọn một tên tệp mới.") from None
    try:
        init_db(db_path=str(output_path))
        with closing(sqlite3.connect(output_path)) as dst_conn, dst_conn:
            dst_conn.executemany(
                "INSERT INTO system_settings (key, value, updated_at) VALUES (?, ?, ?);",
                export_rows,
            )
    except (OSError, sqlite3.Error):
        output_path.unlink(missing_ok=True)
        raise

    print("==================================================================")
    print("  XUAT CSDL MAU SMTP (CLEAN DB TEMPLATE) THANH CONG!")
    print("==================================================================")
    print(f"  * File CSDL mau:  {output_path.resolve()}")
    print(f"  * So muc SMTP: {len(export_rows)}")
    print("  * Cau hinh SMTP da duoc ma hoa lai bang DB_ENCRYPTION_KEY hien tai.")
    print("  * Dung scripts/import_smtp_config.py de nhap tep mau.")
    print("==================================================================")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Xuat CSDL mau chi chua cau hinh SMTP ma hoa")
    parser.add_argument(
        "--output",
        "-o",
        type=str,
        default="data/chat_history_smtp_template.db",
        help="Duong dan file CSDL dich can tao (mac dinh: data/chat_history_smtp_template.db)",
    )
    args = parser.parse_args()
    try:
        export_clean_smtp_db(output_db_path=args.output)
    except (ValueError, OSError, sqlite3.Error) as exc:
        raise SystemExit(str(exc)) from None

