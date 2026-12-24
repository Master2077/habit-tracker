import logging
from datetime import timedelta
from zoneinfo import ZoneInfo

from celery import shared_task
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone
from kombu.exceptions import OperationalError

from habits.models import Habit
from notifications.models import Notification, TelegramConnection
from notifications.scheduling import due_and_next, reset_schedule
from notifications.telegram import TelegramError, send_message

logger = logging.getLogger(__name__)


def schedule_due(now=None):
    """
    Назначает не более одного актуального напоминания для каждой
    привычки.
    """
    now = now or timezone.now()
    due_filter = (
        Q(next_reminder_at__lte=now)
        | Q(next_reminder_at__isnull=True)
        | ~Q(schedule_timezone=F("owner__timezone"))
    )
    owners = (
        Habit.objects
        .filter(due_filter, is_pleasant=False)
        .order_by()
        .values_list("owner_id", flat=True)
        .distinct()
    )
    created = 0
    for owner_id in owners.iterator():
        with transaction.atomic():
            owner = (
                get_user_model()
                .objects.select_for_update(skip_locked=True)
                .filter(pk=owner_id)
                .first()
            )
            if owner is None:
                continue
            habits = Habit.objects.filter(
                due_filter, owner=owner, is_pleasant=False
            )
            for habit in habits:
                habit.owner = owner
                if (
                    habit.next_reminder_at is None
                    or habit.schedule_timezone != owner.timezone
                ):
                    reset_schedule(habit, now)
                    continue
                due, following = due_and_next(habit, now)
                reason = ""
                if now - due > timedelta(
                    seconds=settings.REMINDER_GRACE_SECONDS
                ):
                    reason = "too_late"
                elif not owner.is_active:
                    reason = "inactive_user"
                elif not TelegramConnection.objects.filter(
                    user=owner, is_active=True
                ).exists():
                    reason = "no_connection"
                _, was_created = Notification.objects.get_or_create(
                    habit=habit,
                    scheduled_at=due,
                    defaults={
                        "available_at": now,
                        "status": Notification.Status.SKIPPED
                        if reason
                        else Notification.Status.PENDING,
                        "last_error": reason,
                    },
                )
                created += was_created
                habit.next_reminder_at = following
                habit.save(update_fields=["next_reminder_at"])
    return created


@shared_task(ignore_result=True)
def dispatch_reminders():
    """
    Запускается Beat раз в минуту; БД сохраняет очередь при
    недоступности брокера.
    """
    now = timezone.now()
    schedule_due(now)
    pending = (
        Notification.objects
        .filter(
            status=Notification.Status.PENDING,
            available_at__lte=now,
        )
        .order_by("available_at", "pk")
        .values_list("pk", flat=True)[:100]
    )
    for notification_id in pending:
        try:
            send_notification.delay(notification_id)
        except OperationalError:
            logger.warning(
                (
                    "Брокер недоступен; напоминания остаются в БД до "
                    "следующего запуска."
                )
            )
            break


@shared_task(ignore_result=True)
def send_notification(notification_id):
    """Повторные задачи проверяют статус под общей блокировкой владельца."""
    owner_id = (
        Notification.objects
        .filter(pk=notification_id)
        .values_list("habit__owner_id", flat=True)
        .first()
    )
    if owner_id is None:
        return
    with transaction.atomic():
        owner = (
            get_user_model()
            .objects.select_for_update()
            .filter(pk=owner_id)
            .first()
        )
        if owner is None:
            return
        item = (
            Notification.objects
            .select_related("habit")
            .filter(pk=notification_id)
            .first()
        )
        now = timezone.now()
        if (
            item is None
            or item.status != Notification.Status.PENDING
            or item.available_at > now
            or item.scheduled_at > now
        ):
            return
        habit = item.habit
        connection = TelegramConnection.objects.filter(
            user=owner, is_active=True
        ).first()
        reason = ""
        if habit.is_pleasant or habit.schedule_timezone != owner.timezone:
            reason = "schedule_changed"
        elif not owner.is_active:
            reason = "inactive_user"
        elif now - item.scheduled_at > timedelta(
            seconds=settings.REMINDER_GRACE_SECONDS
        ):
            reason = "too_late"
        elif connection is None:
            reason = "no_connection"
        if reason:
            item.status = Notification.Status.SKIPPED
            item.last_error = reason
            item.save(update_fields=["status", "last_error"])
            return
        local_time = item.scheduled_at.astimezone(ZoneInfo(owner.timezone))
        text = (
            "Пора выполнить привычку!\n"
            f"Время: {local_time:%d.%m.%Y %H:%M} ({owner.timezone})"
            f"\nДействие: {habit.action}\nМесто: {habit.place}"
        )
        item.attempts += 1
        try:
            # Блокировка также не даёт удалить привычку во время отправки.
            send_message(connection.chat_id, text)
        except TelegramError as exc:
            item.last_error = exc.code
            if exc.code == "bot_blocked":
                connection.is_active = False
                connection.save(update_fields=["is_active"])
            if (
                exc.retryable
                and item.attempts < settings.REMINDER_MAX_ATTEMPTS
            ):
                delay = max(60 * 2 ** (item.attempts - 1), exc.retry_after)
                item.available_at = now + timedelta(seconds=delay)
            else:
                item.status = Notification.Status.FAILED
        else:
            item.status = Notification.Status.SENT
            item.sent_at = now
            item.last_error = ""
        item.save(
            update_fields=[
                "attempts",
                "status",
                "sent_at",
                "last_error",
                "available_at",
            ]
        )
