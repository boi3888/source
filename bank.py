"""
PayOS Bank integration

- Provides a PayOS client class for creating payment links and verifying webhooks
- Exposes a FastAPI app to receive PayOS webhooks (run via run_bank_webhook.cmd)
- Exports build_qr_for_user(user_id, amount) for legacy callers: creates a PayOS
  payment request and returns (local_png_path, caption)

Environment variables (set in config/.env):
- PAYOS_CLIENT_ID
- PAYOS_API_KEY
- PAYOS_CHECKSUM_KEY
- PAYOS_BASE_URL (optional, default: https://api.payos.vn)
- PAYOS_RETURN_URL (optional)
- PAYOS_CANCEL_URL (optional)
"""

from __future__ import annotations

import os
import hmac
import hashlib
import json
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple
from pathlib import Path
from urllib import request, parse

from fastapi import FastAPI, Request, HTTPException
import json as _json
from fastapi.responses import JSONResponse
import re
from services.db import DB
from settings import DATA_DIR, ADMIN_GROUP_ID, BOT_TOKEN
try:
	import telegram
except Exception:
	telegram = None
import uvicorn

# ---------- Configuration helpers ----------


@dataclass
class PayOSConfig:
	client_id: str
	api_key: str
	checksum_key: str
	base_url: str = "https://api.payos.vn"
	return_url: Optional[str] = None
	cancel_url: Optional[str] = None

	@staticmethod
	def load_from_env() -> "PayOSConfig":
		return PayOSConfig(
			client_id=os.getenv("PAYOS_CLIENT_ID", ""),
			api_key=os.getenv("PAYOS_API_KEY", ""),
			checksum_key=os.getenv("PAYOS_CHECKSUM_KEY", ""),
			base_url=os.getenv("PAYOS_BASE_URL", "https://api.payos.vn"),
			return_url=os.getenv("PAYOS_RETURN_URL", None),
			cancel_url=os.getenv("PAYOS_CANCEL_URL", None),
		)


# ---------- Client ----------


class PayOSBank:
	def __init__(self, cfg: Optional[PayOSConfig] = None) -> None:
		self.cfg = cfg or PayOSConfig.load_from_env()
		if not (self.cfg.client_id and self.cfg.api_key and self.cfg.checksum_key):
			# Allow running without keys (dev mode), but creating payments will fail
			pass

	# --- HTTP helpers (sync using urllib to keep deps minimal) ---
	def _headers(self) -> Dict[str, str]:
		return {
			"x-client-id": self.cfg.client_id,
			"x-api-key": self.cfg.api_key,
			"Content-Type": "application/json",
		}

	def _post_json(self, url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
		data = json.dumps(payload).encode("utf-8")
		req = request.Request(url, data=data, headers=self._headers(), method="POST")
		with request.urlopen(req, timeout=20) as resp:
			body = resp.read().decode("utf-8", errors="ignore")
			return json.loads(body)

	def _get_json(self, url: str) -> Dict[str, Any]:
		req = request.Request(url, headers=self._headers(), method="GET")
		with request.urlopen(req, timeout=20) as resp:
			body = resp.read().decode("utf-8", errors="ignore")
			return json.loads(body)

	# --- Public API ---
	def create_payment_link(
		self,
		order_code: int,
		amount: int,
		description: str,
		*,
		return_url: Optional[str] = None,
		cancel_url: Optional[str] = None,
		expired_at: Optional[int] = None,
		items: Optional[list[dict]] = None,
		buyer_name: Optional[str] = None,
		buyer_email: Optional[str] = None,
		buyer_phone: Optional[str] = None,
	) -> Dict[str, Any]:
		"""Create a payment request in PayOS and return the response dict.

		Returns response containing keys like data.checkoutUrl and data.qrCode
		"""
		url = self.cfg.base_url.rstrip("/") + "/v2/payment-requests"
		payload: Dict[str, Any] = {
			"orderCode": order_code,
			"amount": amount,
			"description": description,
		}
		if return_url or self.cfg.return_url:
			payload["returnUrl"] = return_url or self.cfg.return_url
		if cancel_url or self.cfg.cancel_url:
			payload["cancelUrl"] = cancel_url or self.cfg.cancel_url
		if expired_at:
			payload["expiredAt"] = expired_at
		if items:
			payload["items"] = items
		if any([buyer_name, buyer_email, buyer_phone]):
			payload["buyer"] = {
				k: v
				for k, v in {
					"name": buyer_name,
					"email": buyer_email,
					"phone": buyer_phone,
				}.items()
				if v
			}
		res = self._post_json(url, payload)
		return res

	def get_order_status(self, order_code: int) -> Dict[str, Any]:
		url = (
			self.cfg.base_url.rstrip("/")
			+ "/v2/payment-requests/"
			+ parse.quote(str(order_code))
		)
		return self._get_json(url)

	def verify_webhook_signature(self, signature: str, raw_body: bytes) -> bool:
		"""Verify HMAC-SHA256 signature using CHECKSUM_KEY.

		PayOS typically sends an HMAC of the raw request body in a header.
		We accept hex signatures.
		"""
		if not signature:
			return False
		mac = hmac.new(
			self.cfg.checksum_key.encode("utf-8"),
			raw_body,
			hashlib.sha256,
		)
		expected = mac.hexdigest()
		# constant-time compare
		return hmac.compare_digest(expected, signature.lower())

	# --- Utilities ---
	def download_qr(self, url: str, dest: Path) -> Path:
		req = request.Request(url, method="GET")
		with request.urlopen(req, timeout=20) as resp:
			data = resp.read()
		dest.parent.mkdir(parents=True, exist_ok=True)
		dest.write_bytes(data)
		return dest


# ---------- Legacy helper used by bot: build_qr_for_user ----------


def _write_placeholder_png(dest: Path) -> None:
	"""Write a tiny 1x1 PNG placeholder (base64-encoded) to avoid missing files.
	"""
	import base64

	tiny_png = (
		b"iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMB/aqc6r8AAAAASUVORK5CYII="
	)
	dest.parent.mkdir(parents=True, exist_ok=True)
	dest.write_bytes(base64.b64decode(tiny_png))


def create_payment_for_user(user_id: int, amount: int) -> Tuple[int, str, str]:
	"""Create a PayOS payment and return (order_code, png_path, caption)."""
	cfg = PayOSConfig.load_from_env()
	client = PayOSBank(cfg)
	order_code = int(str(int(time.time())) + str(user_id)[-4:])
	description = f"NAP_TIEN_USER_{user_id}"
	try:
		res = client.create_payment_link(
			order_code=order_code,
			amount=amount,
			description=description,
			return_url=cfg.return_url,
			cancel_url=cfg.cancel_url,
			expired_at=int(time.time()) + 3600,
		)
		data = res.get("data") or {}
		checkout_url = data.get("checkoutUrl") or data.get("checkoutUrlQr")
		qr_url = data.get("qrCode")
		out_dir = Path("./runtime/qrs")
		out_path = out_dir / f"payos_{order_code}.png"
		if qr_url:
			try:
				client.download_qr(qr_url, out_path)
			except Exception:
				_write_placeholder_png(out_path)
		else:
			_write_placeholder_png(out_path)
		caption_lines = [
			"NẠP TIỀN PAYOS",
			f"Số tiền: {amount:,} VND",
			f"Order: {order_code}",
		]
		if checkout_url:
			caption_lines.append(f"Link: {checkout_url}")
		caption = "\n".join(caption_lines)
		return order_code, str(out_path), caption
	except Exception as e:
		out_dir = Path("./runtime/qrs")
		out_path = out_dir / f"payos_error_{user_id}.png"
		_write_placeholder_png(out_path)
		return 0, str(out_path), f"Không tạo được yêu cầu thanh toán: {e}"


def build_qr_for_user(user_id: int, amount: int) -> Tuple[str, str]:
	"""Create a PayOS payment and return (png_path, caption).

	Synchronous for backward compatibility with older handlers.
	"""
	_, path, caption = create_payment_for_user(user_id, amount)
	return path, caption


# ---------- FastAPI webhook server ----------


def load_sepay_api_key():
	try:
		with open("config/sepay.json", "r", encoding="utf-8") as f:
			return _json.load(f).get("api_key", "")
	except Exception:
		return ""

app = FastAPI(title="PayOS Webhook")
app_state: dict = {"db": None}
# telegram may be optional in dev/debug env; create bot only if package present
if telegram is not None:
	try:
		bot = telegram.Bot(token=BOT_TOKEN)
	except Exception:
		bot = None
else:
	bot = None


@app.on_event("startup")
async def _startup():
	db = DB(DATA_DIR / 'shop.sqlite')
	await db.connect()
	app_state["db"] = db


@app.on_event("shutdown")
async def _shutdown():
	db: DB | None = app_state.get("db")
	if db:
		await db.close()


@app.get("/health")
async def health():
	return {"status": "ok"}


@app.post("/sepay/webhook")
async def sepay_webhook(req: Request):
	"""Endpoint for SePay to POST payment notifications.

	Authentication: Authorization: "Apikey <API_KEY>"
	Body should contain JSON with at least: {"orderCode": ..., "amount": ..., "status": ...}
	We parse orderCode/description to locate user and credit balance on successful payments.
	"""
	# Validate API key header
	sepay_api_key = load_sepay_api_key()
	auth = req.headers.get("Authorization") or ""
	if sepay_api_key:
		if not auth.lower().startswith("apikey "):
			raise HTTPException(status_code=401, detail="Missing Apikey Authorization header")
		given = auth.split(None, 1)[1].strip() if len(auth.split(None, 1)) > 1 else ""
		if given != sepay_api_key:
			raise HTTPException(status_code=401, detail="Invalid SePay API key")

	payload = {}
	try:
		payload = await req.json()
	except Exception:
		payload = {}

	data = payload.get("data") or payload
	order_code = str(data.get("orderCode") or data.get("order") or data.get("id") or "")
	amount = int(data.get("amount") or 0)
	status = (data.get("status") or "").upper()
	desc = data.get("description") or data.get("des") or ""

	# Extract user id from description pattern: NAP_TIEN_USER_<id>_ORDER_<ordercode>
	m = re.search(r"NAP_TIEN_USER_(\d+)_ORDER_(\d+)", desc)
	user_id = int(m.group(1)) if m else 0

	success_status = {"PAID", "SUCCESS", "SUCCEEDED", "COMPLETED"}
	if status in success_status and order_code and user_id and amount > 0:
		try:
			db = DB(DATA_DIR / 'shop.sqlite')
			await db.connect()
			await db.mark_payment_paid_and_credit(order_code, user_id, amount, _json.dumps(payload, ensure_ascii=False))
			await db.close()
			# Optionally notify admin
			try:
				if bot:
					await bot.send_message(chat_id=ADMIN_GROUP_ID, text=f"[SePay] User {user_id} đã nạp {amount:,} VND. Order: {order_code}")
			except Exception:
				pass
		except Exception:
			# Log external to avoid retry storms; still acknowledge
			pass

	return JSONResponse({"ok": True})


@app.post("/bank/webhook")
async def bank_webhook(req: Request):
	# Đọc API KEY SePay từ file config
	sepay_api_key = load_sepay_api_key()
	headers = req.headers
	# Kiểm tra API KEY nếu SePay gửi qua header (ví dụ: x-api-key)
	if sepay_api_key:
		req_api_key = headers.get("x-api-key") or headers.get("api_key")
		if req_api_key != sepay_api_key:
			raise HTTPException(status_code=401, detail="Invalid SePay API KEY")
	cfg = PayOSConfig.load_from_env()
	client = PayOSBank(cfg)
	raw = await req.body()
	# PayOS may use 'x-signature' or 'x-checksum' header names
	signature = headers.get("x-signature") or headers.get("x-checksum") or ""
	if not client.verify_webhook_signature(signature, raw):
		raise HTTPException(status_code=401, detail="Invalid signature")
	try:
		payload = await req.json()
	except Exception:
		payload = {}

	data = payload.get('data') or {}
	order_code = str(data.get('orderCode') or data.get('id') or '')
	amount = int(data.get('amount') or 0)
	status = (data.get('status') or '').upper()
	desc = data.get('description') or ''
	# Extract user id from description "NAP_TIEN_USER_<id>"
	m = re.search(r"NAP_TIEN_USER_(\d+)", desc)
	user_id = int(m.group(1)) if m else 0

	# Only credit on successful statuses
	success_status = {"PAID", "SUCCESS", "SUCCEEDED", "COMPLETED"}
	db: DB | None = app_state.get("db")
	if status in success_status and db and order_code and user_id and amount > 0:
		try:
			await db.mark_payment_paid_and_credit(order_code, user_id, amount, json.dumps(payload, ensure_ascii=False))
			# Gửi thông báo vào nhóm admin
			msg = f"[SePay] User {user_id} đã nạp {amount:,} VND thành công qua QR. Order: {order_code}"
			try:
				await bot.send_message(chat_id=ADMIN_GROUP_ID, text=msg)
			except Exception:
				pass
		except Exception:
			# Still acknowledge to avoid repeated retries; investigate logs externally
			pass
	return JSONResponse({"ok": True})


if __name__ == "__main__":
	# Default host/port for local testing; adapt as needed
	uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8080")))
