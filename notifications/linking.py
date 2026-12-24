import hashlib
import re
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.utils import timezone

from notifications.models import (
    Notification,
    TelegramConnection,
    TelegramLinkToken,
)


class LinkError(Exception):
    """Ошибка подтверждения одноразовой ссылки."""


@transaction.atomic
def issue_link(user):
    """Выдаёт код и отзывает ранее выданные ссылки пользователя."""
    get_user_model().objects.select_for_update().get(pk=user.pk)
    now = timezone.now()
    TelegramLinkToken.objects.filter(user=user, used_at__isnull=True).update(
        used_at=now
    )
    token = secrets.token_urlsafe(32)
    expires_at = now + timedelta(seconds=settings.TELEGRAM_LINK_TTL_SECONDS)
    TelegramLinkToken.objects.create(
        user=user,
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        expires_at=expires_at,
    )
    return token, expires_at


@transaction.atomic
def consume_link(token, chat_id):
    """Связывает аккаунт только после получения кода в личном чате бота."""
    if (
        not re.fullmatch(r"[A-Za-z0-9_-]{43}", token)
        or not isinstance(chat_id, int)
        or chat_id <= 0
    ):
        raise LinkError(
            (
                "Ссылка недействительна или истекла. Получите новую ссылку в"
                " приложении."
            )
        )
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    candidate = TelegramLinkToken.objects.filter(token_hash=token_hash).first()
    if candidate is None:
        raise LinkError(
            (
                "Ссылка недействительна или истекла. Получите новую ссылку в"
                " приложении."
            )
        )
    user = (
        get_user_model().objects.select_for_update().get(pk=candidate.user_id)
    )
    item = TelegramLinkToken.objects.select_for_update().get(pk=candidate.pk)
    now = timezone.now()
    if not user.is_active or item.used_at or item.expires_at <= now:
        raise LinkError(
            (
                "Ссылка недействительна или истекла. Получите новую ссылку в"
                " приложении."
            )
        )
    try:
        with transaction.atomic():
            TelegramConnection.objects.update_or_create(
                user=user,
                defaults={"chat_id": chat_id, "is_active": True},
            )
    except IntegrityError:
        raise LinkError(
            (
                "Этот Telegram уже привязан к другому аккаунту. Сначала "
                "отключите прежнюю привязку."
            )
        ) from None
    item.used_at = now
    item.save(update_fields=["used_at"])


@transaction.atomic
def disconnect(user):
    get_user_model().objects.select_for_update().get(pk=user.pk)
    TelegramConnection.objects.filter(user=user).delete()
    TelegramLinkToken.objects.filter(user=user, used_at__isnull=True).update(
        used_at=timezone.now()
    )
    Notification.objects.filter(
        habit__owner=user, status=Notification.Status.PENDING
    ).update(
        status=Notification.Status.CANCELLED,
        last_error="disconnected",
    )
