"""Общие настройки документации и разрешённых адресов фронтенда."""

DEFAULT_CORS_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]
CORS_URLS_REGEX = r"^/api/.*$"
SWAGGER_SETTINGS = {
    "USE_SESSION_AUTH": False,
    "PERSIST_AUTH": False,
    "VALIDATOR_URL": None,
    "SECURITY_DEFINITIONS": {
        "Bearer": {
            "type": "apiKey",
            "name": "Authorization",
            "in": "header",
            "description": (
                "Введите Bearer и access-токен через пробел: Bearer <access>."
            ),
        },
    },
}
