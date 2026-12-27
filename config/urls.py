"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from django.conf import settings
from django.contrib import admin
from django.urls import path, re_path
from drf_yasg import openapi
from drf_yasg.views import get_schema_view
from rest_framework.permissions import AllowAny
from rest_framework.routers import DefaultRouter

from habits.views import HabitViewSet
from notifications.views import TelegramConnectionView, TelegramLinkView
from users.views import LoginView, RefreshView, RegisterView

from .health import health

router = DefaultRouter()
router.register("api/habits", HabitViewSet, basename="habit")

schema_view = get_schema_view(
    openapi.Info(
        title="HabitTracker API",
        default_version="v1",
        description=(
            "Трекер полезных привычек. Для защищённых запросов нажмите "
            "Authorize и введите Bearer <access>. Время привычки задаётся в "
            "часовом поясе пользователя, next_reminder_at возвращается в "
            "UTC."
        ),
    ),
    public=True,
    permission_classes=[AllowAny],
    authentication_classes=[],
)

urlpatterns = [
    path("health/", health, name="health"),
    re_path(
        r"^swagger(?P<format>\.json|\.yaml)$",
        schema_view.without_ui(cache_timeout=0),
        name="schema-json",
    ),
    path(
        "swagger/",
        schema_view.with_ui("swagger", cache_timeout=0),
        name="schema-swagger-ui",
    ),
    path(
        "redoc/",
        schema_view.with_ui("redoc", cache_timeout=0),
        name="schema-redoc",
    ),
    path(
        "api/telegram/link/", TelegramLinkView.as_view(), name="telegram-link"
    ),
    path(
        "api/telegram/connection/",
        TelegramConnectionView.as_view(),
        name="telegram-connection",
    ),
    path("api/users/register/", RegisterView.as_view(), name="register"),
    path("api/token/", LoginView.as_view(), name="token_obtain_pair"),
    path("api/token/refresh/", RefreshView.as_view(), name="token_refresh"),
]

if "django.contrib.admin" in settings.INSTALLED_APPS:
    urlpatterns += [path("admin/", admin.site.urls)]

urlpatterns += router.urls
