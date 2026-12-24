"""Изолированные настройки тестов: основной settings и .env не загружаются."""

from config.api_settings import CORS_URLS_REGEX as CORS_URLS_REGEX
from config.api_settings import DEFAULT_CORS_ORIGINS
from config.api_settings import SWAGGER_SETTINGS as SWAGGER_SETTINGS

SECRET_KEY = "local-tests-only-not-a-production-secret"
DEBUG = False
USE_TZ = True
LANGUAGE_CODE = "ru-ru"
ROOT_URLCONF = "config.urls"
AUTH_USER_MODEL = "users.User"
INSTALLED_APPS = [
    "corsheaders",
    "drf_yasg",
    "django.contrib.staticfiles",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "rest_framework",
    "users",
    "habits",
    "notifications",
]
DATABASES = {
    "default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}
}
MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
]
CORS_ALLOWED_ORIGINS = DEFAULT_CORS_ORIGINS.copy()
CORS_ALLOW_ALL_ORIGINS = False
CORS_ALLOW_CREDENTIALS = False
ALLOWED_HOSTS = ["testserver", "localhost", "127.0.0.1"]
STATIC_URL = "/static/"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
    }
]
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {
        "NAME": (
            "django.contrib.auth.password_validation.CommonPasswordValidator"
        ),
    },
]
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework_simplejwt.authentication.JWTAuthentication"
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated"
    ],
}
SIMPLE_JWT = {
    "TOKEN_OBTAIN_SERIALIZER": (
        "users.serializers.EmailTokenObtainPairSerializer"
    ),
}

TG_SECRET_KEY = "test-token-never-used-on-network"
TELEGRAM_LINK_TTL_SECONDS = 600
REMINDER_GRACE_SECONDS = 3600
REMINDER_MAX_ATTEMPTS = 3
CELERY_BROKER_URL = "memory://"
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True
CELERY_TASK_IGNORE_RESULT = True
