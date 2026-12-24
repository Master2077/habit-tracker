from drf_yasg.utils import no_body, swagger_auto_schema
from rest_framework import serializers, status
from rest_framework.exceptions import APIException
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from notifications.linking import disconnect, issue_link
from notifications.models import TelegramConnection
from notifications.serializers import (
    TelegramConnectionSerializer,
    TelegramLinkResponseSerializer,
)
from notifications.telegram import TelegramError, get_bot_username


class TelegramUnavailable(APIException):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_detail = (
        "Telegram временно недоступен. Проверьте настройку бота и повторите "
        "позже."
    )


class TelegramLinkView(APIView):
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_summary="Получить одноразовую ссылку Telegram",
        operation_description=(
            "Запрос без тела. Ссылка действует 10 минут и отзывает ранее "
            "выданные ссылки. chat_id не принимается."
        ),
        request_body=no_body,
        responses={
            201: TelegramLinkResponseSerializer,
            400: "Запрос должен быть без тела",
            401: "Нужен JWT",
            503: "Telegram недоступен",
        },
    )
    def post(self, request):
        """Возвращает одноразовую ссылку; chat_id от клиента не принимается."""
        if request.data:
            raise serializers.ValidationError(
                (
                    "Отправьте запрос без тела. chat_id определяется "
                    "сообщением боту."
                )
            )
        try:
            username = get_bot_username()
        except TelegramError:
            raise TelegramUnavailable() from None
        token, expires_at = issue_link(request.user)
        response = Response(
            {
                "url": f"https://t.me/{username}?start={token}",
                "expires_at": expires_at,
            },
            status=201,
        )
        response["Cache-Control"] = "no-store"
        return response


class TelegramConnectionView(APIView):
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_summary="Проверить привязку Telegram",
        responses={200: TelegramConnectionSerializer, 401: "Нужен JWT"},
    )
    def get(self, request):
        connection = TelegramConnection.objects.filter(
            user=request.user
        ).first()
        return Response({
            "connected": connection is not None,
            "active": bool(connection and connection.is_active),
        })

    @swagger_auto_schema(
        operation_summary="Отключить Telegram",
        operation_description=(
            "Отзывает ссылки привязки и отменяет ожидающие уведомления."
        ),
        responses={
            204: "Привязка отключена, тело ответа отсутствует",
            401: "Нужен JWT",
        },
    )
    def delete(self, request):
        disconnect(request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)
