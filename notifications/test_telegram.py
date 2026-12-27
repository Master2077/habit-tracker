"""Проверки привязки и Telegram API без сетевых обращений."""

from datetime import timedelta
from io import StringIO
from unittest.mock import Mock, patch

import requests
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from notifications.linking import LinkError, consume_link, issue_link
from notifications.models import (
    TelegramConnection,
    TelegramLinkToken,
    TelegramPollingState,
)
from notifications.polling import (
    PollingBusy,
    acquire_lease,
    process_update,
    release_lease,
)
from notifications.telegram import (
    TelegramError,
    call_api,
    get_bot_username,
    get_updates,
)
from users.models import User


class LinkingTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user("owner@example.com", "password")
        self.client.force_authenticate(self.user)
        self.network = patch(
            "requests.sessions.Session.request",
            side_effect=AssertionError("Сеть запрещена в тестах"),
        )
        self.network.start()
        self.addCleanup(self.network.stop)

    @patch(
        "notifications.views.get_bot_username", return_value="habit_test_bot"
    )
    def test_link_endpoint_and_one_time_token(self, bot):
        response = self.client.post("/api/telegram/link/")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response["Cache-Control"], "no-store")
        token = response.data["url"].split("start=")[1]
        self.assertEqual(len(token), 43)
        self.assertNotEqual(TelegramLinkToken.objects.get().token_hash, token)
        consume_link(token, 123)
        self.assertEqual(
            TelegramConnection.objects.get(user=self.user).chat_id, 123
        )
        with self.assertRaises(LinkError):
            consume_link(token, 456)
        self.assertEqual(
            self.client.get("/api/telegram/connection/").data,
            {"connected": True, "active": True},
        )

    def test_expired_replaced_invalid_and_inactive_tokens(self):
        old, _ = issue_link(self.user)
        current, _ = issue_link(self.user)
        with self.assertRaises(LinkError):
            consume_link(old, 123)
        TelegramLinkToken.objects.filter(used_at__isnull=True).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        with self.assertRaises(LinkError):
            consume_link(current, 123)
        for invalid in ("unknown", "x" * 43):
            with self.assertRaises(LinkError):
                consume_link(invalid, 123)
        current, _ = issue_link(self.user)
        self.user.is_active = False
        self.user.save()
        with self.assertRaises(LinkError):
            consume_link(current, 123)
        self.assertFalse(TelegramConnection.objects.exists())

    def test_chat_cannot_be_taken_from_other_account(self):
        other = User.objects.create_user("other@example.com", "password")
        TelegramConnection.objects.create(user=other, chat_id=123)
        token, _ = issue_link(self.user)
        with self.assertRaises(LinkError):
            consume_link(token, 123)
        self.assertIsNone(TelegramLinkToken.objects.get().used_at)
        self.assertEqual(TelegramConnection.objects.get().user, other)

    def test_relink_disconnect_and_revocation(self):
        TelegramConnection.objects.create(
            user=self.user, chat_id=123, is_active=False
        )
        token, _ = issue_link(self.user)
        consume_link(token, 456)
        self.assertTrue(TelegramConnection.objects.get().is_active)
        self.assertEqual(TelegramConnection.objects.get().chat_id, 456)
        token, _ = issue_link(self.user)
        self.assertEqual(
            self.client.delete("/api/telegram/connection/").status_code, 204
        )
        with self.assertRaises(LinkError):
            consume_link(token, 456)
        self.assertEqual(
            self.client.get("/api/telegram/connection/").data,
            {"connected": False, "active": False},
        )

    @patch("notifications.views.get_bot_username")
    def test_authentication_chat_id_rejection_and_api_failure(self, bot):
        self.assertEqual(
            self.client.post(
                "/api/telegram/link/", {"chat_id": 123}
            ).status_code,
            400,
        )
        bot.assert_not_called()
        bot.side_effect = TelegramError("token_missing")
        self.assertEqual(
            self.client.post("/api/telegram/link/").status_code, 503
        )
        self.assertFalse(TelegramLinkToken.objects.exists())
        self.client = APIClient()
        self.assertEqual(
            self.client.post("/api/telegram/link/").status_code, 401
        )
        self.assertEqual(
            self.client.get("/api/telegram/connection/").status_code, 401
        )
        self.assertEqual(
            self.client.delete("/api/telegram/connection/").status_code, 401
        )


class TelegramClientTests(TestCase):
    @patch("notifications.telegram.requests.post")
    def test_network_logs_classify_failure_without_secrets(self, post):
        for error_type, expected in (
            (requests.exceptions.SSLError, "tls_error"),
            (requests.exceptions.ProxyError, "proxy_error"),
            (requests.exceptions.ConnectTimeout, "connect_timeout"),
            (requests.exceptions.ReadTimeout, "read_timeout"),
            (requests.exceptions.Timeout, "timeout"),
            (requests.exceptions.ConnectionError, "connection_error"),
            (requests.exceptions.RequestException, "request_error"),
        ):
            with self.subTest(error_type=error_type):
                post.side_effect = error_type(
                    "https://api.telegram.org/botSECRET/getMe"
                )
                with (
                    self.assertLogs(
                        "notifications.telegram", level="WARNING"
                    ) as logs,
                    self.assertRaises(TelegramError) as caught,
                ):
                    call_api("getMe")
                self.assertEqual(
                    logs.records[0].getMessage(),
                    f"Telegram request failed: {expected}",
                )
                self.assertIsNone(logs.records[0].exc_info)
                self.assertNotIn("SECRET", " ".join(logs.output))
                self.assertEqual(caught.exception.code, "network_error")
                self.assertTrue(caught.exception.retryable)

    @patch("notifications.telegram.requests.post")
    def test_request_parameters(self, post):
        post.return_value = Mock(status_code=200)
        post.return_value.json.return_value = {
            "ok": True,
            "result": {"username": "habit_test_bot"},
        }
        self.assertEqual(get_bot_username(), "habit_test_bot")
        self.assertEqual(post.call_args.kwargs["timeout"], (5, 15))
        self.assertFalse(post.call_args.kwargs["allow_redirects"])
        post.return_value.json.return_value = {"ok": True, "result": []}
        self.assertEqual(get_updates(42), [])
        self.assertEqual(post.call_args.kwargs["json"]["offset"], 42)
        self.assertEqual(post.call_args.kwargs["timeout"], (5, 40))

    @patch("notifications.telegram.requests.post")
    def test_error_classification_and_redaction(self, post):
        for http_code, code, retryable in (
            (403, "bot_blocked", False),
            (401, "token_invalid", False),
            (409, "polling_conflict", False),
            (400, "telegram_rejected", False),
            (500, "telegram_unavailable", True),
            (429, "rate_limited", True),
        ):
            with self.subTest(http_code=http_code):
                post.return_value = Mock(status_code=http_code)
                post.return_value.json.return_value = {
                    "ok": False,
                    "error_code": http_code,
                    "description": "SECRET",
                    "parameters": {"retry_after": 90},
                }
                with self.assertRaises(TelegramError) as caught:
                    call_api("sendMessage")
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(caught.exception.retryable, retryable)
                self.assertNotIn("SECRET", str(caught.exception))
                if http_code == 429:
                    self.assertEqual(caught.exception.retry_after, 90)
        post.side_effect = requests.Timeout(
            "https://api.telegram.org/botSECRET"
        )
        with self.assertRaises(TelegramError) as caught:
            call_api("sendMessage")
        self.assertEqual(str(caught.exception), "network_error")
        self.assertIsNone(caught.exception.__cause__)

    @patch("notifications.telegram.requests.post")
    def test_bad_json_and_missing_token(self, post):
        post.return_value.json.side_effect = ValueError("bad json")
        with self.assertRaises(TelegramError) as caught:
            call_api("getMe")
        self.assertTrue(caught.exception.retryable)
        post.reset_mock()
        with (
            override_settings(TG_SECRET_KEY=""),
            self.assertRaises(TelegramError),
        ):
            call_api("getMe")
        post.assert_not_called()


class PollingTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("owner@example.com", "password")
        self.token, _ = issue_link(self.user)
        self.update = {
            "update_id": 10,
            "message": {
                "chat": {"id": 123, "type": "private"},
                "from": {"id": 123},
                "text": f"/start {self.token}",
            },
        }

    def test_single_poller_cursor_and_duplicate_update(self):
        self.assertEqual(acquire_lease("first"), 0)
        with self.assertRaises(PollingBusy):
            acquire_lease("second")
        self.assertIn("привязан", process_update("first", self.update)[1])
        self.assertEqual(TelegramPollingState.objects.get().offset, 11)
        self.assertIsNone(process_update("first", self.update))
        release_lease("second")
        with self.assertRaises(PollingBusy):
            acquire_lease("second")
        release_lease("first")
        self.assertEqual(acquire_lease("second"), 11)

    def test_group_and_sender_mismatch_do_not_bind(self):
        acquire_lease("first")
        self.update["message"]["chat"]["type"] = "group"
        self.assertIsNone(process_update("first", self.update))
        self.update["update_id"] += 1
        self.update["message"]["chat"]["type"] = "private"
        self.update["message"]["from"]["id"] = 999
        self.assertIsNone(process_update("first", self.update))
        self.assertFalse(TelegramConnection.objects.exists())
        self.assertIsNone(TelegramLinkToken.objects.get().used_at)

    def test_expired_lease_can_be_reclaimed(self):
        acquire_lease("first")
        TelegramPollingState.objects.update(
            lease_until=timezone.now() - timedelta(seconds=1)
        )
        acquire_lease("second")
        with self.assertRaises(PollingBusy):
            process_update("first", self.update)

    @patch("notifications.management.commands.poll_telegram.time.sleep")
    @patch(
        "notifications.management.commands.poll_telegram.get_updates",
        side_effect=KeyboardInterrupt,
    )
    @patch("notifications.management.commands.poll_telegram.call_api")
    def test_startup_retries_transient_error(self, api, updates, sleep):
        api.side_effect = [
            TelegramError("network_error", retryable=True),
            {"url": ""},
        ]
        errors = StringIO()
        call_command("poll_telegram", stdout=StringIO(), stderr=errors)
        self.assertEqual(api.call_count, 2)
        sleep.assert_called_once_with(5)
        updates.assert_called_once_with(0)
        self.assertIn("getWebhookInfo", errors.getvalue())
        self.assertEqual(TelegramPollingState.objects.get().lease_owner, "")

    @patch("notifications.management.commands.poll_telegram.time.sleep")
    @patch("notifications.management.commands.poll_telegram.get_updates")
    @patch("notifications.management.commands.poll_telegram.call_api")
    def test_startup_fatal_error_and_once_do_not_retry(
        self, api, updates, sleep
    ):
        for error, once in (
            (TelegramError("token_invalid"), False),
            (TelegramError("network_error", retryable=True), True),
        ):
            with self.subTest(code=error.code, once=once):
                api.reset_mock()
                api.side_effect = error
                with self.assertRaisesMessage(CommandError, error.code):
                    call_command("poll_telegram", once=once, stdout=StringIO())
                api.assert_called_once_with("getWebhookInfo")
                self.assertEqual(
                    TelegramPollingState.objects.get().lease_owner, ""
                )
        sleep.assert_not_called()
        updates.assert_not_called()

    @patch("notifications.management.commands.poll_telegram.time.sleep")
    @patch("notifications.management.commands.poll_telegram.get_updates")
    @patch(
        "notifications.management.commands.poll_telegram.call_api",
        return_value={"url": ""},
    )
    def test_polling_retry_renews_lease_during_long_wait(
        self, api, updates, sleep
    ):
        updates.side_effect = [
            TelegramError("rate_limited", retryable=True, retry_after=95),
            KeyboardInterrupt,
        ]
        start = timezone.now()
        elapsed = 0

        def wait(seconds):
            nonlocal elapsed
            elapsed += seconds
            with self.assertRaises(PollingBusy):
                acquire_lease("competing-poller")

        sleep.side_effect = wait
        with patch(
            "notifications.polling.timezone.now",
            side_effect=lambda: start + timedelta(seconds=elapsed),
        ):
            call_command("poll_telegram", stdout=StringIO(), stderr=StringIO())
        self.assertEqual(
            [call.args[0] for call in sleep.call_args_list], [30, 30, 30, 5]
        )
        self.assertEqual(updates.call_count, 2)
        self.assertEqual(TelegramPollingState.objects.get().lease_owner, "")

    @patch("notifications.management.commands.poll_telegram.send_message")
    @patch("notifications.management.commands.poll_telegram.get_updates")
    @patch(
        "notifications.management.commands.poll_telegram.call_api",
        return_value={"url": ""},
    )
    def test_command_once_and_webhook_refusal(self, api, updates, send):
        updates.return_value = [self.update]
        call_command("poll_telegram", once=True, stdout=StringIO())
        send.assert_called_once()
        self.assertEqual(TelegramPollingState.objects.get().lease_owner, "")
        api.return_value = {"url": "https://example.com/webhook"}
        with self.assertRaises(CommandError):
            call_command("poll_telegram", once=True, stdout=StringIO())
        self.assertEqual(updates.call_count, 1)

    @patch(
        "notifications.management.commands.poll_telegram.get_updates",
        side_effect=TelegramError("polling_conflict"),
    )
    @patch(
        "notifications.management.commands.poll_telegram.call_api",
        return_value={"url": ""},
    )
    def test_conflict_stops_command(self, api, updates):
        with self.assertRaisesMessage(CommandError, "polling_conflict"):
            call_command("poll_telegram", once=True, stdout=StringIO())
        self.assertEqual(TelegramPollingState.objects.get().lease_owner, "")


class TelegramTransportContractTests(TestCase):
    """Проверяет параметры реального сервисного кода, подменяя только HTTP."""

    @patch("notifications.telegram.requests.post")
    def test_reminder_uses_send_message_contract(self, post):
        from datetime import time

        from django.conf import settings

        from habits.models import Habit
        from notifications.models import Notification
        from notifications.tasks import send_notification

        user = User.objects.create_user(
            "transport@example.com", "password", timezone="UTC"
        )
        habit = Habit.objects.create(
            owner=user,
            place="Дома",
            time=time(9),
            action="Читать",
            duration=60,
            schedule_timezone="UTC",
        )
        TelegramConnection.objects.create(user=user, chat_id=123)
        now = timezone.now()
        item = Notification.objects.create(
            habit=habit, scheduled_at=now, available_at=now
        )
        post.return_value = Mock(status_code=200)
        post.return_value.json.return_value = {
            "ok": True,
            "result": {"message_id": 1},
        }
        send_notification(item.pk)
        expected_text = (
            f"Пора выполнить привычку!\nВремя: {now:%d.%m.%Y %H:%M} (UTC)"
            "\nДействие: Читать\nМесто: Дома"
        )
        post.assert_called_once_with(
            f"https://api.telegram.org/bot{settings.TG_SECRET_KEY}/sendMessage",
            json={"chat_id": 123, "text": expected_text},
            timeout=(5, 15),
            allow_redirects=False,
        )
        item.refresh_from_db()
        self.assertEqual(item.status, Notification.Status.SENT)

    @patch("notifications.telegram.requests.post")
    def test_polling_command_uses_documented_http_parameters(self, post):
        from django.conf import settings

        user = User.objects.create_user("transport@example.com", "password")
        token, _ = issue_link(user)
        update = {
            "update_id": 42,
            "message": {
                "chat": {"id": 123, "type": "private"},
                "from": {"id": 123},
                "text": f"/start {token}",
            },
        }
        responses = []
        for result in ({"url": ""}, [update], {"message_id": 1}):
            response = Mock(status_code=200)
            response.json.return_value = {"ok": True, "result": result}
            responses.append(response)
        post.side_effect = responses
        call_command("poll_telegram", once=True, stdout=StringIO())
        self.assertEqual(post.call_count, 3)
        calls = post.call_args_list
        self.assertEqual(
            calls[0].args,
            (
                f"https://api.telegram.org/bot{settings.TG_SECRET_KEY}/getWebhookInfo",
            ),
        )
        self.assertEqual(calls[0].kwargs["json"], {})
        self.assertEqual(
            calls[1].args,
            (
                f"https://api.telegram.org/bot{settings.TG_SECRET_KEY}/getUpdates",
            ),
        )
        self.assertEqual(
            calls[1].kwargs["json"],
            {
                "offset": 0,
                "timeout": 30,
                "limit": 20,
                "allowed_updates": ["message"],
            },
        )
        self.assertEqual(calls[1].kwargs["timeout"], (5, 40))
        self.assertEqual(
            calls[2].args,
            (
                f"https://api.telegram.org/bot{settings.TG_SECRET_KEY}/sendMessage",
            ),
        )
        self.assertEqual(set(calls[2].kwargs["json"]), {"chat_id", "text"})
        self.assertEqual(calls[2].kwargs["json"]["chat_id"], 123)
        self.assertEqual(
            TelegramConnection.objects.get(user=user).chat_id, 123
        )
        self.assertEqual(TelegramPollingState.objects.get().offset, 43)
