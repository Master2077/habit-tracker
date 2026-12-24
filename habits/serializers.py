from rest_framework import serializers

from habits.models import Habit


class LocalHabitTimeField(serializers.TimeField):
    """Время выполнения в часовом поясе владельца с примером для Swagger."""

    class Meta:
        swagger_schema_fields = {
            "type": "string",
            "example": "09:00:00",
            "description": (
                "Местное время владельца, например 09:00:00. Часовой пояс "
                "задаётся при регистрации."
            ),
        }


class HabitSerializer(serializers.ModelSerializer):
    time = LocalHabitTimeField()
    related_habit = serializers.PrimaryKeyRelatedField(
        queryset=Habit.objects.none(),
        allow_null=True,
        required=False,
    )

    class Meta:
        model = Habit
        fields = (
            "id",
            "owner",
            "place",
            "time",
            "action",
            "is_pleasant",
            "related_habit",
            "periodicity",
            "reward",
            "duration",
            "is_public",
            "next_reminder_at",
        )
        read_only_fields = ("id", "owner", "next_reminder_at")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get("request")
        if request and request.user.is_authenticated:
            self.fields["related_habit"].queryset = Habit.objects.filter(
                owner=request.user
            )

    def validate(self, attrs):
        """
        Проверяет итоговое состояние, включая сохранённые
        значения при PATCH.
        """

        def value(name, default=None):
            return attrs.get(name, getattr(self.instance, name, default))

        reward = value("reward", "")
        related = value("related_habit")
        pleasant = value("is_pleasant", False)
        if reward and related:
            raise serializers.ValidationError(
                (
                    "Нельзя одновременно указать вознаграждение и связанную "
                    "привычку."
                )
            )
        if pleasant and (reward or related):
            raise serializers.ValidationError(
                (
                    "У приятной привычки не может быть вознаграждения или "
                    "связанной привычки."
                )
            )
        if related:
            if self.instance and related.pk == self.instance.pk:
                raise serializers.ValidationError({
                    "related_habit": "Привычка не может ссылаться на себя."
                })
            if not related.is_pleasant:
                raise serializers.ValidationError({
                    "related_habit": "Связанная привычка должна быть приятной."
                })
        if (
            self.instance
            and not pleasant
            and self.instance.rewarded_habits.exists()
        ):
            raise serializers.ValidationError({
                "is_pleasant": (
                    "На эту приятную привычку уже ссылаются другие привычки."
                )
            })
        return attrs


class HabitPatchSerializer(HabitSerializer):
    """Схема PATCH: можно передать только изменяемые поля."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.required = False


class PublicHabitSerializer(serializers.ModelSerializer):
    """
    Публичное представление без данных владельца и ссылок на
    приватные привычки.
    """

    class Meta:
        model = Habit
        fields = (
            "id",
            "place",
            "time",
            "action",
            "is_pleasant",
            "periodicity",
            "reward",
            "duration",
            "is_public",
        )
