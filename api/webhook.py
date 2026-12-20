"""Vercel-функция: webhook для @iloyou999_bot. Принимает email и пишет в Google Таблицу (лист «Задача 2»)."""
import json
import logging
import os
import re
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler

import gspread
import requests
from google.oauth2.service_account import Credentials

SHEET_NAME = "Задача 2"
HEADER = ["Время (UTC)", "Email", "User ID", "Username"]
SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]
EMAIL_RE = re.compile(r"[a-z0-9._%+\-]+@[a-z0-9\-]+(?:\.[a-z0-9\-]+)*\.[a-z]{2,}")

START_TEXT = (
    "Привет! Отправьте мне email одним сообщением, и я сохраню его в таблицу.\n"
    "Например: name@example.com"
)
INVALID_TEXT = "Не похоже на email. Пришлите адрес в формате name@example.com, пожалуйста."
NOT_TEXT = "Я понимаю только текст. Пришлите email сообщением."
SAVE_ERROR_TEXT = "Не удалось сохранить в таблицу. Попробуйте ещё раз через минуту."

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("webhook")

_ws = None  # кэш листа между вызовами «тёплой» функции


def get_ws():
    global _ws
    if _ws is not None:
        return _ws
    info = json.loads(os.environ["GOOGLE_CREDENTIALS_JSON"])
    info["private_key"] = info["private_key"].replace("\\n", "\n")
    creds = Credentials.from_service_account_info(info, scopes=SCOPES)
    spreadsheet = gspread.authorize(creds).open_by_key(os.environ["SHEET_ID"].strip())
    try:
        ws = spreadsheet.worksheet(SHEET_NAME)
    except gspread.WorksheetNotFound:
        ws = spreadsheet.add_worksheet(title=SHEET_NAME, rows=1000, cols=len(HEADER))
    if not ws.row_values(1):
        ws.append_row(HEADER, value_input_option="RAW")
    _ws = ws
    return ws


def save(row):
    """Две попытки с переподключением к таблице."""
    global _ws
    for attempt in (1, 2):
        try:
            get_ws().append_row(row, value_input_option="RAW")
            return
        except Exception as exc:
            _ws = None
            log.error("Ошибка Google Sheets (попытка %d): %s", attempt, exc)
            if attempt == 2:
                raise


def send(chat_id, text):
    try:
        requests.post(
            f"https://api.telegram.org/bot{os.environ['BOT_TOKEN'].strip()}/sendMessage",
            json={"chat_id": chat_id, "text": text},
            timeout=8,
        )
    except requests.RequestException as exc:
        log.error("Не удалось отправить сообщение в чат %s: %s", chat_id, exc)


def is_valid_email(value):
    return len(value) <= 254 and EMAIL_RE.fullmatch(value) is not None


def process(msg):
    chat_id = msg["chat"]["id"]
    text = msg.get("text")
    if text is None:
        send(chat_id, NOT_TEXT)
        return
    text = text.strip()
    if text.split("@")[0] in ("/start", "/help"):
        send(chat_id, START_TEXT)
        return
    email = text.lower()
    if not is_valid_email(email):
        send(chat_id, INVALID_TEXT)
        return
    user = msg.get("from", {})
    username = f"@{user['username']}" if user.get("username") else ""
    row = [datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"), email, user.get("id", ""), username]
    try:
        save(row)
    except Exception:
        send(chat_id, SAVE_ERROR_TEXT)
        return
    send(chat_id, f"Сохранено ✅ {email}")


class handler(BaseHTTPRequestHandler):
    def _reply(self, code, body=b"ok"):
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._reply(200, b"webhook alive")

    def do_POST(self):
        secret = os.environ.get("WEBHOOK_SECRET", "")
        if secret and self.headers.get("X-Telegram-Bot-Api-Secret-Token") != secret:
            return self._reply(403, b"forbidden")
        try:
            length = int(self.headers.get("Content-Length", 0))
            update = json.loads(self.rfile.read(length) or b"{}")
            msg = update.get("message")
            if msg:
                process(msg)
        except Exception:
            log.exception("Ошибка обработки обновления")
        # Всегда 200, иначе Telegram будет повторять запрос и плодить дубли
        self._reply(200)

    def log_message(self, *args):
        pass
