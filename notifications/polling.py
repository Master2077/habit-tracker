from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from notifications.linking import LinkError, consume_link
from notifications.models import TelegramPollingState


class PollingBusy(Exception):
    """Другой процесс уже обрабатывает сообщения этого проекта."""


@transaction.atomic
def acquire_lease(owner):
    state, _ = TelegramPollingState.objects.get_or_create(pk=1)
    state = TelegramPollingState.objects.select_for_update().get(pk=state.pk)
    now = timezone.now()
    if (
        state.lease_owner != owner
        and state.lease_until
        and state.lease_until > now
    ):
        raise PollingBusy()
    state.lease_owner = owner
    state.lease_until = now + timedelta(seconds=90)
    state.save(update_fields=["lease_owner", "lease_until"])
    return state.offset


def release_lease(owner):
    TelegramPollingState.objects.filter(pk=1, lease_owner=owner).update(
        lease_owner="", lease_until=None
    )


def handle_message(update):
    """Обрабатывает только /start из личного чата с самим отправителем."""
    message = update.get("message", {})
    chat = message.get("chat", {})
    sender = message.get("from", {})
    chat_id = chat.get("id")
    if (
        chat.get("type") != "private"
        or chat_id != sender.get("id")
        or sender.get("is_bot")
    ):
        return None
    text = message.get("text", "")
    parts = text.split()
    if not parts or parts[0] != "/start":
        return None
    if len(parts) != 2:
        return (
            chat_id,
            "Получите ссылку привязки в приложении и откройте её в Telegram.",
        )
    try:
        consume_link(parts[1], chat_id)
    except LinkError as exc:
        return chat_id, str(exc)
    return (
        chat_id,
        (
            "Telegram привязан. Теперь сюда будут приходить напоминания о "
            "полезных привычках."
        ),
    )


@transaction.atomic
def process_update(owner, update):
    """Сохраняет привязку и курсор одной транзакцией до ответа пользователю."""
    state = TelegramPollingState.objects.select_for_update().get(pk=1)
    now = timezone.now()
    if (
        state.lease_owner != owner
        or state.lease_until is None
        or state.lease_until <= now
    ):
        raise PollingBusy()
    update_id = update["update_id"]
    if update_id < state.offset:
        return None
    result = handle_message(update)
    state.offset = update_id + 1
    state.lease_until = now + timedelta(seconds=90)
    state.save(update_fields=["offset", "lease_until"])
    return result
