from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class Habit(models.Model):
    """Полезная или приятная привычка пользователя."""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="habits",
    )
    place = models.CharField("Место", max_length=255)
    time = models.TimeField("Время")
    action = models.CharField("Действие", max_length=255)
    is_pleasant = models.BooleanField("Приятная привычка", default=False)
    related_habit = models.ForeignKey(
        "self",
        verbose_name="Связанная привычка",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="rewarded_habits",
    )
    periodicity = models.PositiveSmallIntegerField(
        "Периодичность в днях",
        default=1,
        validators=[MinValueValidator(1), MaxValueValidator(7)],
    )
    reward = models.CharField(
        "Вознаграждение", max_length=255, blank=True, default=""
    )
    duration = models.PositiveSmallIntegerField(
        "Продолжительность в секундах",
        validators=[MinValueValidator(1), MaxValueValidator(120)],
    )
    is_public = models.BooleanField("Публичная привычка", default=False)
    next_reminder_at = models.DateTimeField(
        "Следующее напоминание", null=True, blank=True, db_index=True
    )
    schedule_timezone = models.CharField(
        "Часовой пояс расписания", max_length=64, blank=True
    )

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(duration__gte=1, duration__lte=120),
                name="habit_duration_range",
            ),
            models.CheckConstraint(
                condition=models.Q(periodicity__gte=1, periodicity__lte=7),
                name="habit_periodicity_range",
            ),
            models.CheckConstraint(
                condition=models.Q(reward="")
                | models.Q(related_habit__isnull=True),
                name="habit_one_reward",
            ),
            models.CheckConstraint(
                condition=models.Q(is_pleasant=False)
                | models.Q(reward="", related_habit__isnull=True),
                name="habit_pleasant_without_reward",
            ),
            models.CheckConstraint(
                condition=~models.Q(related_habit=models.F("id")),
                name="habit_not_self_related",
            ),
        ]

    def __str__(self):
        return self.action
