from django.conf import settings
from django.db import models


class TelegramConnection(models.Model):
    """Подтверждённый личный чат пользователя с ботом."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE
    )
    chat_id = models.BigIntegerField(unique=True)
    is_active = models.BooleanField(default=True)
    linked_at = models.DateTimeField(auto_now=True)


class TelegramLinkToken(models.Model):
    """Одноразовый код: в БД хранится только его хеш."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE
    )
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)


class Notification(models.Model):
    """Сохранённое назначение и результат отправки напоминания."""

    class Status(models.TextChoices):
        PENDING = "pending", "Ожидает отправки"
        SENT = "sent", "Отправлено"
        FAILED = "failed", "Ошибка"
        CANCELLED = "cancelled", "Отменено"
        SKIPPED = "skipped", "Пропущено"

    habit = models.ForeignKey(
        "habits.Habit", on_delete=models.CASCADE, related_name="notifications"
    )
    scheduled_at = models.DateTimeField()
    available_at = models.DateTimeField()
    status = models.CharField(
        max_length=12, choices=Status.choices, default=Status.PENDING
    )
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.CharField(max_length=64, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["habit", "scheduled_at"],
                name="notification_habit_time_unique",
            )
        ]
        indexes = [
            models.Index(
                fields=["status", "available_at"], name="notification_due_idx"
            )
        ]


class TelegramPollingState(models.Model):
    """Курсор и временная блокировка единственного локального обработчика."""

    id = models.PositiveSmallIntegerField(
        primary_key=True, default=1, editable=False
    )
    offset = models.BigIntegerField(default=0)
    lease_owner = models.CharField(max_length=32, blank=True)
    lease_until = models.DateTimeField(null=True, blank=True)
