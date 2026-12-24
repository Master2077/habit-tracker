"""Конкурентные проверки выполняются только на БД с блокировками строк."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timezone
from threading import Barrier
from unittest.mock import patch

from django.db import close_old_connections
from django.test import TransactionTestCase, skipUnlessDBFeature

from habits.models import Habit
from notifications.models import Notification, TelegramConnection
from notifications.tasks import schedule_due, send_notification
from users.models import User


@skipUnlessDBFeature("has_select_for_update_skip_locked")
class ConcurrentReminderTests(TransactionTestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 23, 6, tzinfo=timezone.utc)
        self.user = User.objects.create_user(
            "owner@example.com", "password", timezone="UTC"
        )
        self.habit = Habit.objects.create(
            owner=self.user,
            place="Дом",
            time=time(6),
            action="Читать",
            duration=60,
            next_reminder_at=self.now,
            schedule_timezone="UTC",
        )
        TelegramConnection.objects.create(user=self.user, chat_id=123)

    def run_concurrently(self, callback):
        barrier = Barrier(2)

        def run():
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return callback()
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(run) for _ in range(2)]
            return [future.result(timeout=20) for future in futures]

    def test_schedulers_create_one_notification(self):
        self.run_concurrently(lambda: schedule_due(self.now))
        self.assertEqual(Notification.objects.count(), 1)

    @patch("notifications.tasks.send_message")
    def test_workers_send_once(self, send):
        schedule_due(self.now)
        item = Notification.objects.get()
        with patch("django.utils.timezone.now", return_value=self.now):
            self.run_concurrently(lambda: send_notification(item.pk))
        send.assert_called_once()
        item.refresh_from_db()
        self.assertEqual(item.status, Notification.Status.SENT)
