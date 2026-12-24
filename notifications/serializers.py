from rest_framework import serializers


class TelegramLinkResponseSerializer(serializers.Serializer):
    """Ответ с одноразовой ссылкой, действующей 10 минут."""

    url = serializers.URLField(
        help_text="Откройте ссылку и нажмите Start в личном чате бота."
    )
    expires_at = serializers.DateTimeField(
        help_text="Срок действия ссылки в UTC."
    )


class TelegramConnectionSerializer(serializers.Serializer):
    """Состояние привязки без идентификатора личного чата."""

    connected = serializers.BooleanField(
        help_text="Личный чат привязан к аккаунту."
    )
    active = serializers.BooleanField(
        help_text="Бот может отправлять напоминания в привязанный чат."
    )
