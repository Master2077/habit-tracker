import logging
import re

import requests
from django.conf import settings

logger = logging.getLogger(__name__)


def network_failure_kind(error):
    """Returns a fixed diagnostic label without exception text or URLs."""
    for error_type, label in (
        (requests.exceptions.SSLError, "tls_error"),
        (requests.exceptions.ProxyError, "proxy_error"),
        (requests.exceptions.ConnectTimeout, "connect_timeout"),
        (requests.exceptions.ReadTimeout, "read_timeout"),
        (requests.exceptions.Timeout, "timeout"),
        (requests.exceptions.ConnectionError, "connection_error"),
    ):
        if isinstance(error, error_type):
            return label
    return "request_error"


class TelegramError(Exception):
    """Безопасная ошибка без URL, токена и тела ответа Telegram."""

    def __init__(self, code, *, retryable=False, retry_after=0):
        super().__init__(code)
        self.code = code
        self.retryable = retryable
        self.retry_after = retry_after


def call_api(method, payload=None, *, read_timeout=15):
    """
    Вызывает Bot API с ограничением времени и безопасной обработкой
    ошибок.
    """
    token = settings.TG_SECRET_KEY
    if not token:
        raise TelegramError("token_missing")
    try:
        response = requests.post(
            f"https://api.telegram.org/bot{token}/{method}",
            json=payload or {},
            timeout=(5, read_timeout),
            allow_redirects=False,
        )
    except requests.RequestException as exc:
        # Exception messages may contain the bot token in the request URL.
        logger.warning(
            "Telegram request failed: %s", network_failure_kind(exc)
        )
        raise TelegramError("network_error", retryable=True) from None
    try:
        data = response.json()
    except ValueError:
        raise TelegramError("invalid_response", retryable=True) from None
    if not isinstance(data, dict):
        raise TelegramError("invalid_response", retryable=True)
    if (
        response.status_code == 200
        and data.get("ok") is True
        and "result" in data
    ):
        return data["result"]
    code = data.get("error_code", response.status_code)
    if code == 403:
        raise TelegramError("bot_blocked")
    if code == 409:
        raise TelegramError("polling_conflict")
    if code == 401:
        raise TelegramError("token_invalid")
    if code == 429:
        parameters = data.get("parameters")
        delay = (
            parameters.get("retry_after", 60)
            if isinstance(parameters, dict)
            else 60
        )
        delay = delay if isinstance(delay, int) and delay > 0 else 60
        raise TelegramError("rate_limited", retryable=True, retry_after=delay)
    if isinstance(code, int) and code >= 500:
        raise TelegramError("telegram_unavailable", retryable=True)
    raise TelegramError("telegram_rejected")


def get_bot_username():
    result = call_api("getMe")
    username = result.get("username", "") if isinstance(result, dict) else ""
    if not isinstance(username, str) or not re.fullmatch(
        r"[A-Za-z0-9_]{5,32}", username
    ):
        raise TelegramError("invalid_bot_username")
    return username


def send_message(chat_id, text):
    return call_api("sendMessage", {"chat_id": chat_id, "text": text})


def get_updates(offset):
    result = call_api(
        "getUpdates",
        {
            "offset": offset,
            "timeout": 30,
            "limit": 20,
            "allowed_updates": ["message"],
        },
        read_timeout=40,
    )
    if not isinstance(result, list):
        raise TelegramError("invalid_response", retryable=True)
    return result
