from django.utils.decorators import method_decorator
from drf_yasg.utils import swagger_auto_schema
from rest_framework.generics import CreateAPIView
from rest_framework.permissions import AllowAny
from rest_framework_simplejwt.views import (
    TokenObtainPairView,
    TokenRefreshView,
)

from users.serializers import (
    RegisterResponseSerializer,
    RegisterSerializer,
    TokenPairResponseSerializer,
    TokenRefreshResponseSerializer,
)


@method_decorator(
    name="post",
    decorator=swagger_auto_schema(
        operation_summary="Зарегистрироваться",
        security=[],
        responses={
            201: RegisterResponseSerializer,
            400: "Ошибки email, пароля или часового пояса",
        },
    ),
)
class RegisterView(CreateAPIView):
    """Регистрирует пользователя без предоставления административных прав."""

    serializer_class = RegisterSerializer
    permission_classes = [AllowAny]
    authentication_classes = []


@method_decorator(
    name="post",
    decorator=swagger_auto_schema(
        operation_summary="Войти по email и паролю",
        security=[],
        responses={
            200: TokenPairResponseSerializer,
            401: "Неверные учётные данные или неактивный пользователь",
        },
    ),
)
class LoginView(TokenObtainPairView):
    """Возвращает пару JWT для входа по email."""


@method_decorator(
    name="post",
    decorator=swagger_auto_schema(
        operation_summary="Обновить access-токен",
        security=[],
        responses={
            200: TokenRefreshResponseSerializer,
            401: "Refresh-токен недействителен или истёк",
        },
    ),
)
class RefreshView(TokenRefreshView):
    """Обновляет access-токен без повторного ввода пароля."""
