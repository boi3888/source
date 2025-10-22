# src/bot/keyboards.py
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from services.inventory import Inventory
from settings import PRICE_A, PRICE_B, PRICE_C, PRICE_D, PRICE_E, PRICE_F, PRICE_J

MAIN_KB = InlineKeyboardMarkup(inline_keyboard=[
    [InlineKeyboardButton(text='♨️ SESSION SPAM , KÉO MEM', callback_data='menu:session')],
    [InlineKeyboardButton(text='💥TELEGRAM TDATA ĐĂNG NHẬP ĐT & PC', callback_data='menu:tdata')],
    [InlineKeyboardButton(text='💎 PREMIUM', callback_data='menu:premium'),
     InlineKeyboardButton(text='🌐 PROXY', callback_data='menu:orders')],
    [InlineKeyboardButton(text='💸 NẠP TIỀN QR', callback_data='menu:deposit_sepay'),
     InlineKeyboardButton(text='🔍 HỒ SƠ', callback_data='menu:deposit_usdt')],
    [InlineKeyboardButton(text='📚 CHÍNH SÁCH BẢO HÀNH 📚', callback_data='menu:tos')],
])

PROD_KB = InlineKeyboardMarkup(inline_keyboard=[
    [InlineKeyboardButton(text='SESSION+84', callback_data='prod:A')],
    [InlineKeyboardButton(text='SESSION+503', callback_data='prod:B')],
    [InlineKeyboardButton(text='SESSION+855', callback_data='prod:C')],
    [InlineKeyboardButton(text='<< Back Menu', callback_data='back')],
])


def main_menu():
    return MAIN_KB


def product_menu() -> InlineKeyboardMarkup:
    return PROD_KB


def product_menu_dynamic(inv: Inventory) -> InlineKeyboardMarkup:
    a = inv.count('A')
    b = inv.count('B')
    c = inv.count('C')
    kb = [
        [InlineKeyboardButton(text=f'SESSION+84 • SL: {a} • {PRICE_A//1000}K VND', callback_data='prod:A')],
        [InlineKeyboardButton(text=f'SESSION+503 • SL: {b} • {PRICE_B//1000}K VND', callback_data='prod:B')],
        [InlineKeyboardButton(text=f'SESSION+855 • SL: {c} • {PRICE_C//1000}K VND', callback_data='prod:C')],
        [InlineKeyboardButton(text='<< Back Menu', callback_data='back')],
    ]
    return InlineKeyboardMarkup(inline_keyboard=kb)


def tdata_menu_dynamic(inv: Inventory) -> InlineKeyboardMarkup:
    d = inv.count('D')
    e = inv.count('E')
    j = inv.count('J')
    kb = [
        [InlineKeyboardButton(text=f'TDATA+84 NEW • SL: {d} • {PRICE_D//1000}K VND', callback_data='prod:D')],
        [InlineKeyboardButton(text=f'TDATA+84 TRÊN 1 NĂM • SL: {d} • 70K VND', callback_data='prod:D')],
        [InlineKeyboardButton(text=f'TDATA+855 NEW • SL: {e} • {PRICE_E//1000}K VND', callback_data='prod:E')],
        [InlineKeyboardButton(text='<< Back Menu', callback_data='back')],
    ]
    return InlineKeyboardMarkup(inline_keyboard=kb)


def back_only_menu():
    """Keyboard that contains only the Back button for prompts."""
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text='<< Back Menu', callback_data='back')]]
    )


def proxy_menu_dynamic(inv: Inventory) -> InlineKeyboardMarkup:
    """Menu for PROXY products (warehouse E)"""
    e = inv.count('E')
    kb = [
        # This menu should route to product F (proxy). Use prod:F so choose_qty receives F.
        [InlineKeyboardButton(text='🗯 PROXY 3K/1 SỬ DỤNG 1 THÁNG 🗯', callback_data='prod:E')],
        [InlineKeyboardButton(text='<< Back Menu', callback_data='back')],
    ]
    return InlineKeyboardMarkup(inline_keyboard=kb)
