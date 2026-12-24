from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.contrib.auth.base_user import BaseUserManager
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.functions import Lower


def validate_timezone(value):
    """Проверяет название часового пояса IANA."""
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValidationError(
            "Укажите существующий часовой пояс, например Europe/Moscow."
        )


class UserManager(BaseUserManager):
    """Создаёт пользователей с email вместо имени пользователя."""

    use_in_migrations = True

    def create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError("Укажите email.")
        user = self.model(
            email=self.normalize_email(email).lower(), **extra_fields
        )
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        if not extra_fields["is_staff"] or not extra_fields["is_superuser"]:
            raise ValueError(
                (
                    "Суперпользователь должен иметь is_staff=True и "
                    "is_superuser=True."
                )
            )
        return self.create_user(email, password, **extra_fields)


class User(AbstractUser):
    """Пользователь трекера с личным часовым поясом."""

    username = None
    email = models.EmailField("Email", unique=True)
    timezone = models.CharField(
        "Часовой пояс",
        max_length=64,
        default="UTC",
        validators=[validate_timezone],
    )

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []
    objects = UserManager()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                Lower("email"), name="users_email_case_insensitive_unique"
            )
        ]

    def __str__(self):
        return self.email
