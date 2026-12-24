"""Проверки расписания и отправки без Redis, Telegram и чтения .env."""

from datetime import datetime, time, timedelta
from datetime import timezone as dt_timezone
from unittest.mock import patch

from django.db import IntegrityError, transaction
from django.test import TestCase
from kombu.exceptions import OperationalError
from rest_framework.test import APITestCase

from habits.models import Habit
from notifications.linking import disconnect
from notifications.models import Notification, TelegramConnection
from notifications.scheduling import due_and_next, first_occurrence, occurrence
from notifications.tasks import (
    dispatch_reminders,
    schedule_due,
    send_notification,
)
from notifications.telegram import TelegramError
from users.models import User

UTC = dt_timezone.utc
NOW = datetime(2026, 12, 23, 6, 0, tzinfo=UTC)


class ReminderTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            "owner@example.com", "password", timezone="Europe/Moscow"
        )
        self.client.force_authenticate(self.user)
        self.habit = Habit.objects.create(
            owner=self.user,
            place="Дом",
            time=time(9),
            action="Зарядка",
            duration=60,
            next_reminder_at=NOW,
            schedule_timezone="Europe/Moscow",
        )
        self.connection = TelegramConnection.objects.create(
            user=self.user, chat_id=123
        )
        self.clock = patch("django.utils.timezone.now", return_value=NOW)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.network = patch(
            "requests.sessions.Session.request",
            side_effect=AssertionError("Сеть запрещена в тестах"),
        )
        self.network.start()
        self.addCleanup(self.network.stop)

    def notification(self, **kwargs):
        return Notification.objects.create(**{
            "habit": self.habit,
            "scheduled_at": NOW,
            "available_at": NOW,
            **kwargs,
        })

    def test_schedule_is_idempotent(self):
        self.assertEqual(schedule_due(), 1)
        self.assertEqual(schedule_due(), 0)
        item = Notification.objects.get()
        self.assertEqual(item.status, Notification.Status.PENDING)
        self.habit.refresh_from_db()
        self.assertEqual(self.habit.next_reminder_at, NOW + timedelta(days=1))
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.notification()

    def test_catch_up_uses_latest_occurrence_without_flood(self):
        self.habit.next_reminder_at = NOW - timedelta(days=8)
        self.habit.periodicity = 2
        self.habit.save()
        schedule_due(NOW + timedelta(minutes=30))
        item = Notification.objects.get()
        self.assertEqual(item.scheduled_at, NOW)
        self.assertEqual(item.status, Notification.Status.PENDING)
        self.habit.refresh_from_db()
        self.assertEqual(self.habit.next_reminder_at, NOW + timedelta(days=2))

    def test_missed_reminder_grace_boundary(self):
        for minutes, expected in (
            (60, Notification.Status.PENDING),
            (61, Notification.Status.SKIPPED),
        ):
            with self.subTest(minutes=minutes):
                Notification.objects.all().delete()
                Habit.objects.filter(pk=self.habit.pk).update(
                    next_reminder_at=NOW
                )
                schedule_due(NOW + timedelta(minutes=minutes))
                self.assertEqual(Notification.objects.get().status, expected)

    def test_no_connection_and_inactive_user(self):
        self.connection.delete()
        schedule_due()
        self.assertEqual(
            Notification.objects.get().last_error, "no_connection"
        )
        Notification.objects.all().delete()
        self.user.is_active = False
        self.user.save()
        Habit.objects.filter(pk=self.habit.pk).update(next_reminder_at=NOW)
        schedule_due()
        self.assertEqual(
            Notification.objects.get().last_error, "inactive_user"
        )

    def test_pleasant_and_initial_schedule(self):
        self.habit.is_pleasant = True
        self.habit.save()
        self.assertEqual(schedule_due(), 0)
        self.habit.is_pleasant = False
        self.habit.next_reminder_at = None
        self.habit.save()
        self.assertEqual(schedule_due(), 0)
        self.habit.refresh_from_db()
        self.assertEqual(self.habit.next_reminder_at, NOW + timedelta(days=1))

    @patch("notifications.tasks.send_message")
    def test_success_and_duplicate_task(self, send):
        item = self.notification()
        send_notification(item.pk)
        send_notification(item.pk)
        send.assert_called_once()
        chat_id, text = send.call_args.args
        self.assertEqual(chat_id, 123)
        for expected in ("09:00", "Europe/Moscow", "Зарядка", "Дом"):
            self.assertIn(expected, text)
        item.refresh_from_db()
        self.assertEqual(item.status, Notification.Status.SENT)
        self.assertEqual(item.attempts, 1)
        self.assertEqual(item.sent_at, NOW)

    @patch(
        "notifications.tasks.send_message",
        side_effect=TelegramError("network_error", retryable=True),
    )
    def test_limited_retries_and_not_before_available_time(self, send):
        item = self.notification()
        send_notification(item.pk)
        item.refresh_from_db()
        self.assertEqual(item.available_at, NOW + timedelta(seconds=60))
        self.assertEqual(item.status, Notification.Status.PENDING)
        send_notification(item.pk)
        self.assertEqual(send.call_count, 1)
        with patch(
            "django.utils.timezone.now",
            return_value=NOW + timedelta(seconds=60),
        ):
            send_notification(item.pk)
        item.refresh_from_db()
        self.assertEqual(item.available_at, NOW + timedelta(seconds=180))
        with patch(
            "django.utils.timezone.now",
            return_value=NOW + timedelta(seconds=180),
        ):
            send_notification(item.pk)
        item.refresh_from_db()
        self.assertEqual(item.status, Notification.Status.FAILED)
        self.assertEqual(item.attempts, 3)

    @patch(
        "notifications.tasks.send_message",
        side_effect=TelegramError(
            "rate_limited", retryable=True, retry_after=300
        ),
    )
    def test_retry_after(self, send):
        item = self.notification()
        send_notification(item.pk)
        item.refresh_from_db()
        self.assertEqual(item.available_at, NOW + timedelta(seconds=300))

    @patch(
        "notifications.tasks.send_message",
        side_effect=TelegramError("bot_blocked"),
    )
    def test_blocked_bot_disables_connection(self, send):
        item = self.notification()
        send_notification(item.pk)
        self.connection.refresh_from_db()
        item.refresh_from_db()
        self.assertFalse(self.connection.is_active)
        self.assertEqual(item.status, Notification.Status.FAILED)

    @patch("notifications.tasks.send_message")
    def test_late_missing_connection_and_deleted_habit(self, send):
        item = self.notification(scheduled_at=NOW - timedelta(hours=2))
        send_notification(item.pk)
        item.refresh_from_db()
        self.assertEqual(item.last_error, "too_late")
        self.connection.delete()
        second = self.notification()
        send_notification(second.pk)
        second.refresh_from_db()
        self.assertEqual(second.last_error, "no_connection")
        self.habit.delete()
        send_notification(second.pk)
        send.assert_not_called()
        self.assertFalse(Notification.objects.exists())

    @patch("notifications.tasks.send_message")
    def test_edit_cancels_pending_and_recalculates(self, send):
        item = self.notification()
        response = self.client.patch(
            f"/api/habits/{self.habit.pk}/",
            {"time": "10:00:00", "periodicity": 3},
        )
        self.assertEqual(response.status_code, 200)
        self.habit.refresh_from_db()
        self.assertEqual(self.habit.next_reminder_at, NOW + timedelta(hours=1))
        item.refresh_from_db()
        self.assertEqual(item.status, Notification.Status.CANCELLED)
        send_notification(item.pk)
        send.assert_not_called()
        response = self.client.patch(
            f"/api/habits/{self.habit.pk}/", {"is_pleasant": True}
        )
        self.assertEqual(response.status_code, 200)
        self.habit.refresh_from_db()
        self.assertIsNone(self.habit.next_reminder_at)

    def test_disconnect_cancels_pending(self):
        item = self.notification()
        disconnect(self.user)
        item.refresh_from_db()
        self.assertEqual(item.status, Notification.Status.CANCELLED)

    def test_timezone_change_resets_schedule(self):
        item = self.notification()
        self.user.timezone = "UTC"
        self.user.save()
        schedule_due()
        self.habit.refresh_from_db()
        item.refresh_from_db()
        self.assertEqual(self.habit.next_reminder_at, NOW + timedelta(hours=3))
        self.assertEqual(self.habit.schedule_timezone, "UTC")
        self.assertEqual(item.status, Notification.Status.CANCELLED)

    @patch(
        "notifications.tasks.send_notification.delay",
        side_effect=OperationalError("broker unavailable"),
    )
    def test_broker_failure_keeps_pending_notification(self, delay):
        dispatch_reminders()
        self.assertEqual(
            Notification.objects.get().status, Notification.Status.PENDING
        )
        delay.side_effect = None
        dispatch_reminders()
        self.assertEqual(Notification.objects.count(), 1)
        self.assertEqual(delay.call_count, 2)

    def test_new_habit_schedule_is_read_only(self):
        response = self.client.post(
            "/api/habits/",
            {
                "place": "Дом",
                "time": "10:00:00",
                "action": "Читать",
                "duration": 60,
                "next_reminder_at": "2000-01-01T00:00:00Z",
            },
        )
        self.assertEqual(response.status_code, 201)
        habit = Habit.objects.get(pk=response.data["id"])
        self.assertEqual(habit.next_reminder_at, NOW + timedelta(hours=1))


class TimezoneTests(TestCase):
    def test_dst_gap_and_repeated_hour(self):
        # В Берлине 29 марта 02:30 не существует: получаем 03:30
        # местного времени.
        self.assertEqual(
            occurrence(
                datetime(2026, 3, 29).date(), time(2, 30), "Europe/Berlin"
            ),
            datetime(2026, 3, 29, 1, 30, tzinfo=UTC),
        )
        # При осеннем повторе часа выбирается первое 02:30.
        self.assertEqual(
            occurrence(
                datetime(2026, 10, 25).date(), time(2, 30), "Europe/Berlin"
            ),
            datetime(2026, 10, 25, 0, 30, tzinfo=UTC),
        )

    def test_periodicity_uses_local_days_across_dst(self):
        user = User(timezone="Europe/Berlin")
        habit = Habit(
            owner=user,
            time=time(9),
            periodicity=1,
            next_reminder_at=datetime(2026, 3, 28, 8, tzinfo=UTC),
        )
        due, following = due_and_next(
            habit, datetime(2026, 3, 28, 8, tzinfo=UTC)
        )
        self.assertEqual(following - due, timedelta(hours=23))
        self.assertEqual(following, datetime(2026, 3, 29, 7, tzinfo=UTC))

    def test_first_occurrence_tomorrow_then_seven_day_period(self):
        habit = Habit(
            owner=User(timezone="Europe/Moscow"), time=time(9), periodicity=7
        )
        self.assertEqual(
            first_occurrence(habit, NOW + timedelta(minutes=1)),
            NOW + timedelta(days=1),
        )
        habit.next_reminder_at = NOW
        due, following = due_and_next(habit, NOW + timedelta(days=20))
        self.assertEqual(due, NOW + timedelta(days=14))
        self.assertEqual(following, NOW + timedelta(days=21))
