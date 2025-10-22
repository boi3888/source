import time
import contextlib
import logging
import os
from aiogram import Router, F
from aiogram.types import CallbackQuery, Message, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.exceptions import TelegramBadRequest

from services.uistate import UIState
from services.db import DB
from .state import PendingPremium
from settings import (
    PREM_PRICE_1M, PREM_PRICE_3M, PREM_PRICE_6M, PREM_PRICE_12M,
    ADMIN_GROUP_ID, GOOGLE_SHEETS_CRED_PATH, GOOGLE_SHEETS_SPREADSHEET_ID,
    ADMIN_ID,
    SANDBOX_ENABLED,
    GOOGLE_SHEETS_WORKSHEET_TITLE,
)
import datetime
import gspread
from google.oauth2.service_account import Credentials

logger = logging.getLogger(f'shopbot.{__name__}')

router = Router()
pending_premium = PendingPremium()
# In-memory store for admin approval mapping: req_id -> info
_REQ_STORE: dict[str, dict] = {}
RUNTIME_PREM_DIR = os.getenv('RUNTIME_PREM_DIR')
if not RUNTIME_PREM_DIR:
    base_rt = os.getenv('RUNTIME_DIR', 'runtime') or 'runtime'
    RUNTIME_PREM_DIR = os.path.join(str(base_rt), 'pending_prem_requests')
try:
    os.makedirs(RUNTIME_PREM_DIR, exist_ok=True)
except Exception:
    logger.exception('Failed to create runtime pending prem dir')
RUNTIME_PREM_ACTIVE = os.path.join(str(base_rt), 'pending_prem_active')
try:
    os.makedirs(RUNTIME_PREM_ACTIVE, exist_ok=True)
except Exception:
    logger.exception('Failed to create runtime pending prem active dir')


def _prem_prices():
    return {
        '1m': PREM_PRICE_1M,
        '3m': PREM_PRICE_3M,
        '6m': PREM_PRICE_6M,
        '12m': PREM_PRICE_12M,
    }


def _plan_label(code: str) -> str:
    return {
        '1m': '1 tháng',
        '3m': '3 tháng',
        '6m': '6 tháng',
        '12m': '12 tháng',
    }.get(code, code)


async def _waiting_premium_username(m: Message) -> bool:
    st = await pending_premium.get(m.from_user.id)
    return st is not None


async def _edit_or_replace(message: Message | CallbackQuery, text: str, kb, ui: UIState, user_id: int):
    msg = message.message if hasattr(message, 'message') else message
    try:
        await msg.edit_text(text, reply_markup=kb, parse_mode='HTML')
        await ui.set_menu_id(user_id, msg.message_id)
        return
    except TelegramBadRequest as e:
        if 'message is not modified' in str(e).lower():
            return
        sent = await msg.answer(text, reply_markup=kb, parse_mode='HTML')
        await ui.set_menu_id(user_id, sent.message_id)
        with contextlib.suppress(Exception):
            await msg.delete()


async def _edit_menu_by_id(message: Message, ui: UIState, text: str, kb):
    """Try to edit current menu message by id to preserve single-message UI."""
    menu_id = await ui.get_menu_id(message.from_user.id)
    if not menu_id:
        return False
    try:
        await message.bot.edit_message_text(chat_id=message.chat.id, message_id=menu_id, text=text, reply_markup=kb, parse_mode='HTML')
        return True
    except TelegramBadRequest:
        return False


def _render_premium_menu(balance_block: str):
    p = _prem_prices()
    text = (
        f"{balance_block}"
        "🎉 <code>PREMIUM</code>\n"
        "<b>Chúng tôi cung cấp các gói đăng ký Premium chính thức với giá tốt nhất. Sau khi bạn mua, chúng tôi sẽ kích hoạt Premium cho tài khoản của bạn ngay lập tức</b>.\n\n"
        "• 1 tháng (Ultra) - 119.000 VND\n• 3 tháng - 339.000 VND\n• 6 tháng - 539.000 VND\n• 12 tháng - 839.000 VND\n\n"
        "Chọn gói phù hợp và gửi @username cần nâng Premium cho bot."
    )
    # Update button labels to match requested style: star, description, pipe, coin + formatted price
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"⭐ Nâng vip/premium 1 tháng | 💸 {p['1m']:,}", callback_data="premium:plan:1m")],
        [InlineKeyboardButton(text=f"⭐ Nâng vip/premium 3 tháng | 💸 {p['3m']:,}", callback_data="premium:plan:3m")],
        [InlineKeyboardButton(text=f"⭐ Nâng vip/premium 6 tháng | 💸 {p['6m']:,}", callback_data="premium:plan:6m")],
        [InlineKeyboardButton(text=f"⭐ Nâng vip/premium 12 tháng | 💸 {p['12m']:,}", callback_data="premium:plan:12m")],
        [InlineKeyboardButton(text='<< Back Menu', callback_data='back')],
    ])
    return text, kb


async def _balance_header(db: DB, user_id: int) -> str:
    bal = await db.get_balance(user_id)
    return (
        "━━━━━━━━━━━━━━━━\n"
        f"💠 Số Dư: <code>{bal:,}</code> <b>VND</b>\n"
        "━━━━━━━━━━━━━━━━\n"
    )


@router.callback_query(F.data == 'menu:premium')
async def premium_entry(cq: CallbackQuery, ui: UIState, db: DB):
    await ui.push(cq.from_user.id, 'home')
    bal_block = await _balance_header(db, cq.from_user.id)
    text, kb = _render_premium_menu(bal_block)
    await _edit_or_replace(cq, text, kb, ui, cq.from_user.id)
    await cq.answer()


@router.callback_query(F.data.startswith('premium:plan:'))
async def premium_choose_plan(cq: CallbackQuery, ui: UIState, db: DB):
    plan = cq.data.split(':', 2)[-1]
    prices = _prem_prices()
    price = prices.get(plan)
    if not price:
        await cq.answer('❌ Dữ liệu không hợp lệ. Vui lòng thử lại.', show_alert=True)
        return
    # Check user balance before proceeding
    bal = await db.get_balance(cq.from_user.id)
    if bal < price:
        need = price - bal
        await cq.answer(
            (
                "❌ Số dư không đủ để đăng ký gói Premium.\n"
                f"• Gói: {_plan_label(plan)} — Giá: {price:,} VND\n"
                f"• Số dư hiện tại: {bal:,} VND\n"
                f"• Cần nạp thêm: {need:,} VND"
            ),
            show_alert=True
        )
        return
    # ask for @username
    await pending_premium.set(cq.from_user.id, plan)
    bal_block = await _balance_header(db, cq.from_user.id)
    text = (
        f"{bal_block}"
        f"Bạn đã chọn gói <code>{_plan_label(plan)}</code>\n"
        f"Giá <code>{price:,}</code> <b>VND</b>.\n\n"
        "Vui lòng gửi chính xác @username  cần nâng Premium\n ( ví dụ: @boi39 )"
    )
    await _edit_or_replace(cq, text, None, ui, cq.from_user.id)
    await cq.answer()


@router.message(_waiting_premium_username)
async def premium_capture_username(m: Message, ui: UIState, db: DB):
    st = await pending_premium.get(m.from_user.id)
    if not st:
        return  # not in premium username capture
    logger.info(f"premium_capture_username triggered for user={m.from_user.id}, plan={st.plan}, text={m.text!r}")
    text = (m.text or '').strip()
    if not text:
        return
    raw = text.split()[0]
    # Accept forms: @username, username, t.me/username, https://t.me/username
    u = raw.strip().strip(',.;:')
    if 't.me/' in u:
        # extract path part
        try:
            # normalize scheme-less
            if u.startswith('http'):
                from urllib.parse import urlparse
                p = urlparse(u)
                path = p.path
            else:
                # handle t.me/username directly
                path = u.split('t.me/', 1)[1]
            base = path.lstrip('/').split('/', 1)[0]
            uname = f"@{base}" if not base.startswith('@') else base
        except Exception:
            uname = u if u.startswith('@') else f"@{u}"
    else:
        uname = u if u.startswith('@') else f"@{u}"
    # minimal validation: telegram usernames are 5-32 chars letters, digits, _
    import re
    m_user = re.fullmatch(r"@([A-Za-z0-9_]{5,32})", uname)
    if not m_user:
        logger.info(f"premium_capture_username: invalid username input from user={m.from_user.id}: {uname}")
        await m.reply("❌ Username không hợp lệ. Vui lòng gửi dạng @username hoặc liên kết t.me/username.")
        return
    # Build admin request and notify
    req_id = f"PREM-{int(time.time()*1000)}-{m.from_user.id}"
    price = _prem_prices().get(st.plan, 0)
    info = {
        'req_id': req_id,
        'from_user_id': m.from_user.id,
        'from_name': m.from_user.first_name,
        'username': uname,
        'plan': st.plan,
        'amount': price,
    }
    # Send to admin group (with DM fallback). Only store when sent successfully.
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text='✅ Duyệt', callback_data=f'prem_admin:approve:{req_id}'),
            InlineKeyboardButton(text='❌ Từ chối', callback_data=f'prem_admin:reject:{req_id}'),
        ]
    ])
    admin_msg = (
        "🅾️  <b>TIỀN VỀ SẾP ƠI</b>  🔔\n"
        f"• Use cần nâng : <code>{uname}</code>\n"
        f"• Gói: <code>{_plan_label(st.plan)}</code>\n"
        f"• Giá: <code>{price:,}</code> <b>VND</b>\n"
        f"• From: {m.from_user.first_name} (id {m.from_user.id})\n"
        f"• Request ID: {req_id}\n"
    )
    logger.info(f"Sending premium request to admin group {ADMIN_GROUP_ID}: {admin_msg}")
    sent_ok = False
    try:
        logger.debug(f"Attempting to send premium request {req_id} to admin group {ADMIN_GROUP_ID}")
        await m.bot.send_message(chat_id=ADMIN_GROUP_ID, text=admin_msg, reply_markup=kb, parse_mode='HTML')
        logger.info(f"Successfully sent premium request {req_id} to admin group {ADMIN_GROUP_ID}")
        sent_ok = True
    except Exception as e_group:
        logger.warning(f"Send to admin group failed ({ADMIN_GROUP_ID}): {e_group}. Falling back to ADMIN_ID DM {ADMIN_ID}.")
        try:
            await m.bot.send_message(chat_id=ADMIN_ID, text=admin_msg + "\n\n[Được gửi qua DM vì không gửi được vào nhóm]", reply_markup=kb, parse_mode='HTML')
            logger.info(f"Sent premium request {req_id} to ADMIN_ID DM fallback")
            sent_ok = True
        except Exception as e_dm:
            logger.error(f"Failed to send admin request {req_id} to both group and DM: group_err={e_group}, dm_err={e_dm}")
            # Best-effort: persist the request to disk for later admin processing
            try:
                p = os.path.join(str(RUNTIME_PREM_DIR), f"{req_id}.json")
                with open(p, 'w', encoding='utf-8') as f:
                    import json
                    json.dump(info, f, ensure_ascii=False)
                logger.info(f"Persisted pending premium request {req_id} to disk at {p}")
            except Exception as e_persist:
                logger.exception(f"Failed to persist pending premium request {req_id}: {e_persist}")
            await m.reply(f"❌ Có lỗi khi gửi yêu cầu đến Admin. Yêu cầu của bạn đã được lưu lại, admin sẽ kiểm tra sau.")
            return
    if sent_ok:
        logger.info(f"premium_capture_username: stored request {req_id} for user={m.from_user.id}")
        _REQ_STORE[req_id] = info
        # persist active request to survive restarts
        try:
            p = os.path.join(str(RUNTIME_PREM_ACTIVE), f"{req_id}.json")
            with open(p, 'w', encoding='utf-8') as f:
                import json
                json.dump(info, f, ensure_ascii=False)
            logger.debug(f"Persisted active premium request {req_id} to {p}")
        except Exception:
            logger.exception(f"Failed to persist active premium request {req_id}")
    await pending_premium.clear(m.from_user.id)
    # Acknowledge to user by editing current menu if possible
    ack = "\n✅ Vui lòng đợi ít phút để Bot xử lý \n  Trân thành cảm ơn !"
    bal_block = await _balance_header(db, m.from_user.id)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='<< Back Menu', callback_data='back')]])
    edited = await _edit_menu_by_id(m, ui, f"{bal_block}{ack}", kb)
    if not edited:
        await m.reply(ack)


@router.callback_query(F.data.startswith('prem_admin:'))
async def premium_admin_action(cq: CallbackQuery, db: DB, ui: UIState):
    # Restrict approvals strictly to ADMIN_ID regardless of chat
    if not (cq.from_user and cq.from_user.id == ADMIN_ID):
        # Silent ignore for non-admin clicks: do not answer, do not edit, keep state intact
        return
    parts = cq.data.split(':', 2)
    if len(parts) != 3:
        await cq.answer('Dữ liệu không hợp lệ', show_alert=True)
        return
    action, req_id = parts[1], parts[2]
    rec = _REQ_STORE.pop(req_id, None)
    # If in-memory record missing (e.g. after restart), try to load from disk
    if rec is None:
        try:
            p = os.path.join(str(RUNTIME_PREM_ACTIVE), f"{req_id}.json")
            if os.path.exists(p):
                import json
                with open(p, 'r', encoding='utf-8') as f:
                    rec = json.load(f)
                logger.info(f"Loaded pending premium request {req_id} from disk at {p}")
                # also ensure it's cached in memory for the short term
                _REQ_STORE[req_id] = rec
        except Exception:
            logger.exception(f"Failed to load pending premium request {req_id} from disk")
    # Here you can implement balance checks or actual granting logic if needed
    if action == 'approve':
        txt = f"✅ Đã duyệt yêu cầu Premium ({req_id})."
        # Grant premium and log to Google Sheets
        if rec:
            # Grant premium in DB
            months_map = {'1m': 1, '3m': 3, '6m': 6, '12m': 12}
            months = months_map.get(rec['plan'], 1)
            exp_iso = await db.grant_premium(rec['from_user_id'], rec['plan'], months)
            # Append to Google Sheets
            try:
                # Verify credential file exists and is readable
                from pathlib import Path
                cred_path = Path(GOOGLE_SHEETS_CRED_PATH)
                # If provided path is missing extension and <path>.json exists, use it
                if cred_path.suffix.lower() != '.json':
                    alt = cred_path.with_suffix('.json')
                    if alt.exists():
                        cred_path = alt
                if not cred_path.exists():
                    raise FileNotFoundError(f"Credential file not found: {cred_path}")
                if not os.access(cred_path, os.R_OK):
                    raise PermissionError(f"Credential file not readable: {cred_path}")

                # Use spreadsheets + drive scopes to avoid 403 in some sharing configurations
                scope = [
                    'https://www.googleapis.com/auth/spreadsheets',
                    'https://www.googleapis.com/auth/drive',
                ]
                creds = Credentials.from_service_account_file(str(cred_path), scopes=scope)
                gs = gspread.authorize(creds)
                sh = gs.open_by_key(GOOGLE_SHEETS_SPREADSHEET_ID)
                # Choose worksheet by title if provided; otherwise default to first sheet
                ws = None
                title = (GOOGLE_SHEETS_WORKSHEET_TITLE or '').strip()
                if title:
                    with contextlib.suppress(Exception):
                        ws = sh.worksheet(title)
                if ws is None:
                    ws = sh.sheet1
                now = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                ws.append_row([now, rec['username'], _plan_label(rec['plan']), exp_iso], value_input_option='USER_ENTERED')
            except Exception as e:
                # Log detailed error and notify admin to help diagnose
                import traceback
                tb = ''.join(traceback.format_exception_only(type(e), e)).strip()
                logger.error(f"Failed to write to Google Sheets: {tb}")
                with contextlib.suppress(Exception):
                    # Try to get the SA email if available
                    sa_email = getattr(locals().get('creds', None), 'service_account_email', 'unknown')
                    await cq.bot.send_message(
                        ADMIN_ID,
                        (
                            "❌ Lỗi ghi Google Sheet khi DUYỆT Premium.\n"
                            f"• Lý do: <code>{tb}</code>\n"
                            f"• Spreadsheet: <code>{GOOGLE_SHEETS_SPREADSHEET_ID}</code>\n"
                            f"• Service Account: <code>{sa_email}</code>\n"
                            "• Gợi ý: Kiểm tra sheet đã share quyền Chỉnh sửa cho email trên và tab đích tồn tại."
                        ),
                        parse_mode='HTML'
                    )
            # Notify user
            with contextlib.suppress(Exception):
                await cq.bot.send_message(rec['from_user_id'], (
                    "🎉 <b>Chúc mừng : Premium đã nâng thành công</b>!\n"
                    f"• Use  : {rec['username']}\n"
                    f"• Gói : <code>{_plan_label(rec['plan'])}</code>\n"
                    f"• Ngày Hết hạn : <code>{exp_iso}</code>\n\n"
                    "Cần vip đeo và tele tiếng Việt ở đây nhé >> @televip39."
                ), parse_mode='HTML')
            # remove persisted active file if exists
            try:
                p = os.path.join(str(RUNTIME_PREM_ACTIVE), f"{req_id}.json")
                if os.path.exists(p):
                    os.remove(p)
            except Exception:
                logger.exception(f"Failed to remove persisted active request file for {req_id}")
    else:
        txt = f"❌ Đã từ chối yêu cầu Premium ({req_id})."
        if rec:
            with contextlib.suppress(Exception):
                await cq.bot.send_message(rec['from_user_id'], (
                    "❌ Yêu cầu Premium của bạn đã bị từ chối bởi @boi39.\n"
                    "Bạn có thể liên hệ hỗ trợ để biết thêm chi tiết."
                ))
            # remove persisted active file if exists
            try:
                p = os.path.join(str(RUNTIME_PREM_ACTIVE), f"{req_id}.json")
                if os.path.exists(p):
                    os.remove(p)
            except Exception:
                logger.exception(f"Failed to remove persisted active request file for {req_id}")
    with contextlib.suppress(Exception):
        await cq.message.edit_text(txt)
    await cq.answer()
