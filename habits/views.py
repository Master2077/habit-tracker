from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models.deletion import ProtectedError
from django.utils.decorators import method_decorator
from drf_yasg.utils import swagger_auto_schema
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.pagination import LimitOffsetPagination
from rest_framework.permissions import IsAuthenticated

from habits.models import Habit
from habits.serializers import (
    HabitPatchSerializer,
    HabitSerializer,
    PublicHabitSerializer,
)
from notifications.scheduling import reset_schedule


class HabitPagination(LimitOffsetPagination):
    default_limit = 5
    max_limit = 5
    limit_query_description = "Размер выдачи: от 1 до 5, по умолчанию 5."
    offset_query_description = "Число пропускаемых записей, по умолчанию 0."

    def get_schema_operation_parameters(self, view):
        parameters = super().get_schema_operation_parameters(view)
        for parameter in parameters:
            if parameter["name"] == self.limit_query_param:
                parameter["schema"].update(
                    default=self.default_limit,
                    minimum=1,
                    maximum=self.max_limit,
                )
            else:
                parameter["schema"].update(default=0, minimum=0)
        return parameters


@method_decorator(
    name="list",
    decorator=swagger_auto_schema(
        operation_summary="Мои привычки",
        operation_description=(
            "Только свои привычки. Пагинация limit/offset: по умолчанию и "
            "максимум 5 записей."
        ),
    ),
)
@method_decorator(
    name="retrieve",
    decorator=swagger_auto_schema(
        operation_summary="Моя привычка",
        responses={
            404: "Привычка не найдена или принадлежит другому пользователю"
        },
    ),
)
@method_decorator(
    name="partial_update",
    decorator=swagger_auto_schema(
        operation_summary="Частично изменить привычку",
        operation_description=(
            "Проверяется итоговое состояние, включая сохранённые поля. "
            "Изменение расписания отменяет ожидающие напоминания."
        ),
        request_body=HabitPatchSerializer,
        responses={
            200: HabitSerializer,
            400: "Ошибка валидации",
            404: "Своя привычка не найдена",
        },
    ),
)
class HabitViewSet(viewsets.ModelViewSet):
    serializer_class = HabitSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = HabitPagination

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Habit.objects.none()
        if self.action == "public":
            return Habit.objects.filter(is_public=True).exclude(
                owner=self.request.user
            )
        return Habit.objects.filter(owner=self.request.user).select_related(
            "related_habit"
        )

    def perform_create(self, serializer):
        habit = serializer.save(owner=self.request.user)
        reset_schedule(habit)

    def perform_update(self, serializer):
        fields = ("time", "periodicity", "is_pleasant")
        changed = any(
            name in serializer.validated_data
            and serializer.validated_data[name]
            != getattr(serializer.instance, name)
            for name in fields
        )
        habit = serializer.save()
        if changed:
            reset_schedule(habit)

    def lock_owner(self):
        """
        Упорядочивает изменения привычек владельца, включая
        проверку связей.
        """
        get_user_model().objects.select_for_update().get(
            pk=self.request.user.pk
        )

    @transaction.atomic
    @swagger_auto_schema(
        operation_summary="Создать привычку",
        operation_description=(
            "Владелец назначается сервером. Продолжительность 1–120 секунд, "
            "периодичность 1–7 дней. Вознаграждение и связанная привычка "
            "взаимоисключающие; оба могут быть пустыми. Связанная привычка —"
            " только собственная приятная. У приятной привычки не может быть"
            " награды или связи."
        ),
        responses={400: "Ошибка валидации"},
    )
    def create(self, request, *args, **kwargs):
        self.lock_owner()
        return super().create(request, *args, **kwargs)

    @transaction.atomic
    @swagger_auto_schema(
        operation_summary="Изменить привычку",
        responses={400: "Ошибка валидации", 404: "Своя привычка не найдена"},
    )
    def update(self, request, *args, **kwargs):
        self.lock_owner()
        return super().update(request, *args, **kwargs)

    @transaction.atomic
    @swagger_auto_schema(
        operation_summary="Удалить привычку",
        responses={
            204: "Привычка удалена",
            400: "Сначала уберите ссылки на приятную привычку",
            404: "Своя привычка не найдена",
        },
    )
    def destroy(self, request, *args, **kwargs):
        self.lock_owner()
        try:
            return super().destroy(request, *args, **kwargs)
        except ProtectedError:
            raise serializers.ValidationError(
                "Сначала уберите ссылки на эту привычку из других привычек."
            )

    @action(
        detail=False, methods=["get"], serializer_class=PublicHabitSerializer
    )
    @swagger_auto_schema(
        operation_summary="Публичные привычки других пользователей",
        operation_description=(
            "Нужен JWT. Пагинация limit/offset: по умолчанию и максимум 5 "
            "записей. Без персональных данных владельцев и ссылок на "
            "приватные привычки."
        ),
    )
    def public(self, request):
        """Возвращает публичные привычки других пользователей."""
        return self.list(request)
