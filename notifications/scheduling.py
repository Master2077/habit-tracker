from datetime import datetime, timedelta
from datetime import timezone as datetime_timezone
from zoneinfo import ZoneInfo

from django.utils import timezone

from notifications.models import Notification


def occurrence(day, local_time, timezone_name):
    """
    При повторе часа выбирает первое вхождение, при пропуске
    сдвигает вперёд.
    """
    local = datetime.combine(day, local_time).replace(
        tzinfo=ZoneInfo(timezone_name), fold=0
    )
    return local.astimezone(datetime_timezone.utc)


def first_occurrence(habit, now):
    zone = ZoneInfo(habit.owner.timezone)
    day = now.astimezone(zone).date()
    result = occurrence(day, habit.time, habit.owner.timezone)
    if result <= now:
        result = occurrence(
            day + timedelta(days=1), habit.time, habit.owner.timezone
        )
    return result


def due_and_next(habit, now):
    """
    Возвращает последнее наступившее время и следующее, сохраняя
    периодичность.
    """
    zone = ZoneInfo(habit.owner.timezone)
    anchor = habit.next_reminder_at.astimezone(zone).date()
    elapsed_days = (now.astimezone(zone).date() - anchor).days
    steps = max(0, elapsed_days // habit.periodicity)
    day = anchor + timedelta(days=steps * habit.periodicity)
    due = occurrence(day, habit.time, habit.owner.timezone)
    if due > now:
        day -= timedelta(days=habit.periodicity)
        due = occurrence(day, habit.time, habit.owner.timezone)
    following = occurrence(
        day + timedelta(days=habit.periodicity),
        habit.time,
        habit.owner.timezone,
    )
    return due, following


def reset_schedule(habit, now=None):
    """Пересчитывает расписание под блокировкой владельца в вызывающем коде."""
    now = now or timezone.now()
    Notification.objects.filter(
        habit=habit, status=Notification.Status.PENDING
    ).update(
        status=Notification.Status.CANCELLED,
        last_error="schedule_changed",
    )
    habit.next_reminder_at = (
        None if habit.is_pleasant else first_occurrence(habit, now)
    )
    habit.schedule_timezone = habit.owner.timezone
    habit.save(update_fields=["next_reminder_at", "schedule_timezone"])
