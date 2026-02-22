"""TelegramBot — long-polling Telegram bot for notifications and approvals.

Runs in a background daemon thread.
Without a token, all methods are no-ops (graceful degradation).

Commands (read-only):
  /status    — node state summary
  /risk      — risk engine status
  /positions — open positions

Approval flow:
  Bot sends a message with inline keyboard [✅ 批准] [❌ 拒绝]
  User taps button → callback_query → actuator.approve / reject
"""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

_TELEGRAM_API = "https://api.telegram.org/bot{token}/{method}"


class TelegramBot:
    """Minimal Telegram bot — long-polling, no external SDK required."""

    def __init__(
        self,
        token: str,
        chat_id: str,
        on_approve: Optional[Callable[[str], None]] = None,   # action_id
        on_reject: Optional[Callable[[str], None]] = None,    # action_id
        status_provider: Optional[Callable[[], str]] = None,
    ) -> None:
        self._token = token
        self._chat_id = chat_id
        self._on_approve = on_approve
        self._on_reject = on_reject
        self._status_provider = status_provider

        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._offset = 0

    # ---- Lifecycle --------------------------------------------------------

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(
            target=self._poll_loop,
            name="telegram-bot",
            daemon=True,
        )
        self._thread.start()
        logger.info("TelegramBot started (chat_id=%s)", self._chat_id)

    def stop(self) -> None:
        self._running = False
        logger.info("TelegramBot stopped")

    # ---- Send methods -----------------------------------------------------

    def send_text(self, text: str) -> bool:
        """Send a plain-text message to the configured chat."""
        return self._call("sendMessage", {
            "chat_id": self._chat_id,
            "text": text,
            "parse_mode": "HTML",
        })

    def send_action_notification(self, action: Any, require_approval: bool) -> bool:
        """Send notification with optional approval inline keyboard."""
        tier_label = {1: "🟢 AUTO", 2: "🟡 NOTIFY", 3: "🔴 REQUIRE APPROVAL"}
        text = (
            f"<b>Z-Trade AI Action</b>\n"
            f"ID: <code>{action.action_id}</code>\n"
            f"Tier: {tier_label.get(action.tier, str(action.tier))}\n"
            f"Type: <b>{action.action_type}</b>\n"
            f"Anomaly: {action.anomaly_type}\n"
            f"Reason: {action.reasoning}\n"
        )
        if require_approval:
            text += f"\n⏱ Auto-reject in {action.timeout_s//60} min if no response."
            return self._call("sendMessage", {
                "chat_id": self._chat_id,
                "text": text,
                "parse_mode": "HTML",
                "reply_markup": json.dumps({
                    "inline_keyboard": [[
                        {"text": "✅ 批准", "callback_data": f"approve:{action.action_id}"},
                        {"text": "❌ 拒绝", "callback_data": f"reject:{action.action_id}"},
                    ]]
                }),
            })
        else:
            text += f"\n⏱ Auto-approve in {action.timeout_s//60} min if no response."
            return self._call("sendMessage", {
                "chat_id": self._chat_id,
                "text": text,
                "parse_mode": "HTML",
                "reply_markup": json.dumps({
                    "inline_keyboard": [[
                        {"text": "❌ 拒绝", "callback_data": f"reject:{action.action_id}"},
                    ]]
                }),
            })

    # ---- Long-polling loop -----------------------------------------------

    def _poll_loop(self) -> None:
        while self._running:
            try:
                updates = self._get_updates()
                for update in updates:
                    self._offset = update["update_id"] + 1
                    self._handle_update(update)
            except Exception:
                logger.debug("Telegram poll error", exc_info=True)
            time.sleep(2)

    def _get_updates(self) -> list[dict]:
        import urllib.request
        url = _TELEGRAM_API.format(token=self._token, method="getUpdates")
        params = f"?offset={self._offset}&timeout=5&limit=10"
        try:
            with urllib.request.urlopen(url + params, timeout=10) as resp:
                data = json.loads(resp.read())
                if data.get("ok"):
                    return data.get("result", [])
        except Exception:
            pass
        return []

    def _handle_update(self, update: dict) -> None:
        # Inline keyboard callback (approval/rejection)
        cb = update.get("callback_query")
        if cb:
            data = cb.get("data", "")
            self._answer_callback(cb["id"])
            if data.startswith("approve:"):
                action_id = data.split(":", 1)[1]
                if self._on_approve:
                    self._on_approve(action_id)
                self.send_text(f"✅ Action <code>{action_id}</code> approved.")
            elif data.startswith("reject:"):
                action_id = data.split(":", 1)[1]
                if self._on_reject:
                    self._on_reject(action_id)
                self.send_text(f"❌ Action <code>{action_id}</code> rejected.")
            return

        # Text commands
        msg = update.get("message", {})
        text = msg.get("text", "").strip()
        chat_id = str(msg.get("chat", {}).get("id", ""))

        # Only respond to configured chat
        if chat_id != str(self._chat_id):
            return

        if text.startswith("/status"):
            status = self._status_provider() if self._status_provider else "N/A"
            self.send_text(f"<b>System Status</b>\n{status}")
        elif text.startswith("/help"):
            self.send_text(
                "<b>Z-Trade Bot Commands</b>\n"
                "/status — system status\n"
                "/risk — risk metrics\n"
                "/positions — open positions\n"
            )

    def _answer_callback(self, callback_id: str) -> None:
        self._call("answerCallbackQuery", {"callback_query_id": callback_id})

    # ---- HTTP helper ------------------------------------------------------

    def _call(self, method: str, params: dict) -> bool:
        import urllib.request
        url = _TELEGRAM_API.format(token=self._token, method=method)
        payload = json.dumps(params).encode()
        req = urllib.request.Request(
            url, data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                result = json.loads(resp.read())
                return bool(result.get("ok"))
        except Exception:
            logger.debug("Telegram API call failed: %s", method, exc_info=True)
            return False
