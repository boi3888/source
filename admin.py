# src/bot/handlers/admin.py
import os
import logging
from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from settings import ADMIN_ID, Config
from ..keyboards import main_menu
from services.inventory import Inventory
from services.db import DB
from settings import (
    ADMIN_GROUP_ID,
    SANDBOX_ENABLED,
    GOOGLE_SHEETS_CRED_PATH,
    GOOGLE_SHEETS_SPREADSHEET_ID,
    GOOGLE_SHEETS_WORKSHEET_TITLE,
)
import datetime
import contextlib
import gspread
from google.oauth2.service_account import Credentials

logger = logging.getLogger(f'shopbot.{__name__}')

router = Router()


@router.message(Command('admin'))
async def admin_panel(m: Message):
    user = m.from_user
    if not user or not Config.is_admin(user.id):
        await m.reply("Bạn không có quyền truy cập.")
        return
    await m.reply(
        "Bảng điều khiển Admin:\n- Bấm '✅ Xác nhận' dưới tin nhắn giao dịch để xác nhận.",
        reply_markup=main_menu(),
    )


@router.message(Command('reload'))
async def reload_inventory(m: Message, inv: Inventory):
    if m.from_user.id != ADMIN_ID:
        await m.reply("Bạn không có quyền dùng lệnh này.")
        return
    await inv.reload()
    await m.reply(
        "Đã nạp lại kho từ file. Tồn hiện tại: "
        f"A:{inv.count('A')} | B:{inv.count('B')} | C:{inv.count('C')} | D:{inv.count('D')} | E:{inv.count('E')}"
    )


@router.message(Command('stock'))
async def stock_diagnostics(m: Message, inv: Inventory):
    """Admin-only: show cache vs snapshot vs raw file counts to verify stock correctness."""
    if m.from_user.id != ADMIN_ID:
        await m.reply("Bạn không có quyền dùng lệnh này.")
        return
    await inv.reload()
    parts = []
    for key in ('A', 'B', 'C', 'D', 'E'):
        cache = inv.count(key)
        snap = await inv.debug_count_snapshot(key)
        raw = await inv.debug_count_from_files(key)
        parts.append(f"{key}: cache={cache}, snapshot={snap if snap is not None else '—'}, raw={raw}")
    await m.reply("Kiểm tra kho:\n" + "\n".join(parts))


@router.message(Command('rebuild'))
async def rebuild_stock(m: Message, inv: Inventory):
    if m.from_user.id != ADMIN_ID:
        await m.reply("Bạn không có quyền dùng lệnh này.")
        return
    await inv.rebuild_from_files()
    await m.reply(
        "Đã rebuild kho từ file và ghi snapshot mới. Tồn hiện tại: "
        f"A:{inv.count('A')} | B:{inv.count('B')} | C:{inv.count('C')} | D:{inv.count('D')} | E:{inv.count('E')}"
    )


@router.message(Command('whoami'))
async def whoami(m: Message):
    await m.reply(f"ID của bạn: <code>{m.from_user.id}</code>", parse_mode='HTML')


@router.message(Command('stock_ls'))
async def stock_ls(m: Message, inv: Inventory):
    if m.from_user.id != ADMIN_ID:
        await m.reply("Bạn không có quyền dùng lệnh này.")
        return
    await inv.reload()
    lines = []
    for k in ('A','B','C','D','E'):
        cache_n = inv.count(k)
        try:
            samples = [os.path.basename(x) for x in list(inv.cache.get(k, []))[:10]]
        except Exception:
            samples = []
        lines.append(f"{k}: cache={cache_n}, samples={', '.join(samples) if samples else '—'}")
    await m.reply("Mẫu kho:\n" + "\n".join(lines))


@router.message(Command('reset_balances'))
async def reset_balances(m: Message, db: DB):
    if m.from_user.id != ADMIN_ID:
        await m.reply("Bạn không có quyền dùng lệnh này.")
        return
    n = await db.reset_all_balances()
    await m.reply(f"Đã reset số dư về 0 cho {n} ví.")


@router.message(Command('show_admin_group'))
async def show_admin_group(m: Message):
    if m.from_user.id != ADMIN_ID:
        await m.reply("Bạn không có quyền dùng lệnh này.")
        return
    await m.reply(f"ADMIN_GROUP_ID hiện tại: <code>{ADMIN_GROUP_ID}</code>\nSANDBOX: <b>{'ON' if SANDBOX_ENABLED else 'OFF'}</b>", parse_mode='HTML')


@router.message(Command('ping_admin_group'))
async def ping_admin_group(m: Message):
    if m.from_user.id != ADMIN_ID:
        await m.reply("Bạn không có quyền dùng lệnh này.")
        return
    try:
        sent = await m.bot.send_message(chat_id=ADMIN_GROUP_ID, text="[Diag] Ping từ bot tới nhóm admin. Nếu bạn thấy tin này, bot có quyền gửi tin.")
        await m.reply(f"Ping OK: message_id={sent.message_id}")
    except Exception as e:
        await m.reply(f"Ping FAIL: {e}")


@router.message(Command('gs_status'))
async def gs_status(m: Message):
    if m.from_user.id != ADMIN_ID:
        await m.reply("Bạn không có quyền dùng lệnh này.")
        return
    # 1) Check credential file
    try:
        from pathlib import Path
        cred_path = Path(GOOGLE_SHEETS_CRED_PATH)
        if not cred_path.exists():
            await m.reply(f"❌ Credential không tồn tại: {cred_path}")
            return
        if not os.access(cred_path, os.R_OK):
            await m.reply(f"❌ Credential không có quyền đọc: {cred_path}")
            return
        # 2) Load credentials and authorize
        scope = [
            'https://www.googleapis.com/auth/spreadsheets',
            'https://www.googleapis.com/auth/drive'
        ]
        creds = Credentials.from_service_account_file(str(cred_path), scopes=scope)
        gc = gspread.authorize(creds)
        # 3) Open spreadsheet
        sh = gc.open_by_key(GOOGLE_SHEETS_SPREADSHEET_ID)
        titles = [ws.title for ws in sh.worksheets()]
        # 4) Resolve worksheet
        title = (GOOGLE_SHEETS_WORKSHEET_TITLE or '').strip()
        ws = None
        if title:
            with contextlib.suppress(Exception):
                ws = sh.worksheet(title)
        if ws is None:
            ws = sh.sheet1
        sa_email = getattr(creds, 'service_account_email', None) or getattr(creds, 'service_account_email', None)
        await m.reply(
            "✅ Google Sheets OK\n"
            f"• File: <code>{cred_path}</code>\n"
            f"• Spreadsheet ID: <code>{GOOGLE_SHEETS_SPREADSHEET_ID}</code>\n"
            f"• Service Account: <code>{sa_email or 'unknown'}</code>\n"
            f"• Worksheet dùng: <b>{ws.title}</b>\n"
            f"• Danh sách tab: {', '.join(titles)}",
            parse_mode='HTML'
        )
    except Exception as e:
        await m.reply(f"❌ GS status lỗi: {e}")


@router.message(Command('gs_append_test'))
async def gs_append_test(m: Message):
    if m.from_user.id != ADMIN_ID:
        await m.reply("Bạn không có quyền dùng lệnh này.")
        return
    try:
        from pathlib import Path
        cred_path = Path(GOOGLE_SHEETS_CRED_PATH)
        scope = [
            'https://www.googleapis.com/auth/spreadsheets',
            'https://www.googleapis.com/auth/drive'
        ]
        creds = Credentials.from_service_account_file(str(cred_path), scopes=scope)
        gc = gspread.authorize(creds)
        sh = gc.open_by_key(GOOGLE_SHEETS_SPREADSHEET_ID)
        ws = None
        title = (GOOGLE_SHEETS_WORKSHEET_TITLE or '').strip()
        if title:
            with contextlib.suppress(Exception):
                ws = sh.worksheet(title)
        if ws is None:
            ws = sh.sheet1
        now = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        ws.append_row([now, '[DIAG]', 'TEST', now], value_input_option='USER_ENTERED')
        await m.reply("✅ Đã thêm 1 dòng test vào Google Sheet (cột A-D).")
    except Exception as e:
        await m.reply(f"❌ Ghi test lỗi: {e}")
