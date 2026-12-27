"""Проверки CORS и документации без сети и рабочих настроек."""

from unittest.mock import patch

from django.contrib.staticfiles import finders
from django.db import DatabaseError
from django.test import TestCase
from rest_framework.test import APITestCase
from swagger_spec_validator.validator20 import validate_spec

from users.models import User


class HealthTests(TestCase):
    def test_database_ready(self):
        response = self.client.get("/health/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_database_unavailable(self):
        with patch(
            "config.health.connection.cursor",
            side_effect=DatabaseError("private connection details"),
        ):
            response = self.client.get("/health/")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"status": "unavailable"})


class CorsTests(APITestCase):
    def test_allowed_frontend_preflight(self):
        for origin in ("http://localhost:5173", "http://127.0.0.1:5173"):
            with self.subTest(origin=origin):
                response = self.client.options(
                    "/api/habits/",
                    HTTP_ORIGIN=origin,
                    HTTP_ACCESS_CONTROL_REQUEST_METHOD="POST",
                    HTTP_ACCESS_CONTROL_REQUEST_HEADERS="authorization,content-type",
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    response["Access-Control-Allow-Origin"], origin
                )
                self.assertIn(
                    "authorization", response["Access-Control-Allow-Headers"]
                )
                self.assertIn("POST", response["Access-Control-Allow-Methods"])
                self.assertNotIn("Access-Control-Allow-Credentials", response)

    def test_unlisted_origins_have_no_permission_header(self):
        for origin in (
            "https://untrusted.example",
            "http://localhost:5174",
            "null",
        ):
            response = self.client.options(
                "/api/habits/",
                HTTP_ORIGIN=origin,
                HTTP_ACCESS_CONTROL_REQUEST_METHOD="POST",
            )
            self.assertNotIn("Access-Control-Allow-Origin", response)

    def test_cors_does_not_remove_authentication(self):
        response = self.client.get(
            "/api/habits/", HTTP_ORIGIN="http://localhost:5173"
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(
            response["Access-Control-Allow-Origin"], "http://localhost:5173"
        )
        user = User.objects.create_user("cors@example.com", "password")
        self.client.force_authenticate(user)
        response = self.client.get(
            "/api/habits/", HTTP_ORIGIN="http://localhost:5173"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["Access-Control-Allow-Origin"], "http://localhost:5173"
        )
        self.assertIn("origin", response["Vary"].lower())

    def test_no_cors_for_documentation(self):
        response = self.client.get(
            "/swagger/", HTTP_ORIGIN="http://localhost:5173"
        )
        self.assertNotIn("Access-Control-Allow-Origin", response)


class DocumentationTests(TestCase):
    def setUp(self):
        self.network = patch(
            "requests.sessions.Session.request",
            side_effect=AssertionError("Сеть запрещена в тестах"),
        )
        self.network.start()
        self.addCleanup(self.network.stop)

    def schema(self):
        response = self.client.get("/swagger.json")
        self.assertEqual(response.status_code, 200)
        return response.json()

    def api_path(self, schema, suffix):
        base = schema.get("basePath", "").rstrip("/")
        full_path = "/api/" + suffix
        return schema["paths"][full_path.removeprefix(base)]

    def test_schema_is_valid_and_has_all_endpoints(self):
        schema = self.schema()
        validate_spec(schema)
        base = schema.get("basePath", "").rstrip("/")
        paths = {base + path for path in schema["paths"]}
        self.assertTrue(
            {
                "/api/users/register/",
                "/api/token/",
                "/api/token/refresh/",
                "/api/habits/",
                "/api/habits/{id}/",
                "/api/habits/public/",
                "/api/telegram/link/",
                "/api/telegram/connection/",
            }.issubset(paths)
        )
        self.assertEqual(
            schema["securityDefinitions"]["Bearer"]["name"], "Authorization"
        )

    def test_telegram_and_registration_contract(self):
        schema = self.schema()
        link = self.api_path(schema, "telegram/link/")["post"]
        self.assertFalse(
            any(param["in"] == "body" for param in link.get("parameters", []))
        )
        self.assertTrue(
            {"201", "400", "401", "503"}.issubset(link["responses"])
        )
        response_ref = link["responses"]["201"]["schema"]["$ref"].split("/")[
            -1
        ]
        self.assertEqual(
            set(schema["definitions"][response_ref]["properties"]),
            {"url", "expires_at"},
        )
        register = self.api_path(schema, "users/register/")["post"]
        self.assertEqual(register["security"], [])
        response_ref = register["responses"]["201"]["schema"]["$ref"].split(
            "/"
        )[-1]
        self.assertNotIn(
            "password", schema["definitions"][response_ref]["properties"]
        )
        login = self.api_path(schema, "token/")["post"]
        self.assertEqual(login["security"], [])
        response_ref = login["responses"]["200"]["schema"]["$ref"].split("/")[
            -1
        ]
        self.assertEqual(
            set(schema["definitions"][response_ref]["properties"]),
            {"access", "refresh"},
        )
        self.assertNotIn(
            "schema",
            self.api_path(schema, "telegram/connection/")["delete"][
                "responses"
            ]["204"],
        )

    def test_public_list_pagination_and_private_fields(self):
        schema = self.schema()
        public = self.api_path(schema, "habits/public/")["get"]
        self.assertEqual(
            {parameter["name"] for parameter in public.get("parameters", [])},
            {"limit", "offset"},
        )
        paginated = public["responses"]["200"]["schema"]["properties"]
        self.assertTrue(
            {"count", "next", "previous", "results"}.issubset(paginated)
        )
        ref = paginated["results"]["items"]["$ref"].split("/")[-1]
        fields = schema["definitions"][ref]["properties"]
        self.assertNotIn("owner", fields)
        self.assertNotIn("related_habit", fields)
        self.assertNotIn("next_reminder_at", fields)

    def test_both_lists_document_limit_offset_bounds(self):
        schema = self.schema()
        for path in ("habits/", "habits/public/"):
            parameters = {
                item["name"]: item
                for item in self.api_path(schema, path)["get"]["parameters"]
            }
            self.assertEqual(set(parameters), {"limit", "offset"})
            self.assertEqual(parameters["limit"]["type"], "integer")
            self.assertEqual(parameters["limit"]["default"], 5)
            self.assertEqual(parameters["limit"]["minimum"], 1)
            self.assertEqual(parameters["limit"]["maximum"], 5)
            self.assertEqual(parameters["offset"]["type"], "integer")
            self.assertEqual(parameters["offset"]["default"], 0)
            self.assertEqual(parameters["offset"]["minimum"], 0)

    def test_swagger_redoc_and_yaml_are_available(self):
        for path, marker in (
            ("/swagger/", b"swagger-ui"),
            ("/redoc/", b"redoc"),
        ):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200)
            self.assertIn(marker, response.content)
        self.assertEqual(self.client.get("/swagger.yaml").status_code, 200)
        self.assertTrue(
            finders.find("drf-yasg/swagger-ui-dist/swagger-ui-bundle.js")
        )
        self.assertTrue(finders.find("drf-yasg/redoc/redoc.min.js"))


class SwaggerRequestContractTests(APITestCase):
    """Выполняет документированные запросы с настоящей JWT-аутентификацией."""

    def setUp(self):
        from copy import deepcopy

        self.network = patch(
            "requests.sessions.Session.request",
            side_effect=AssertionError("Сеть запрещена в тестах"),
        )
        self.network.start()
        self.addCleanup(self.network.stop)
        response = self.client.get("/swagger.json", HTTP_HOST="127.0.0.1:8001")
        self.assertEqual(response.status_code, 200)
        self.schema = response.json()
        self.definitions = deepcopy(self.schema["definitions"])
        self.assertEqual(self.schema["host"], "127.0.0.1:8001")
        self.assertEqual(self.schema["security"], [{"Bearer": []}])

    def operation(self, path, method):
        base = self.schema.get("basePath", "").rstrip("/")
        return self.schema["paths"][path.removeprefix(base)][method]

    def assert_documented_response(self, response, path, method, status_code):
        from copy import deepcopy

        from jsonschema import Draft4Validator, FormatChecker

        self.assertEqual(response.status_code, status_code, response.content)
        documented = self.operation(path, method)["responses"][
            str(status_code)
        ]
        if "schema" not in documented:
            if status_code == 204:
                self.assertEqual(response.content, b"")
            return
        schema = deepcopy(documented["schema"])
        schema["definitions"] = self.definitions

        def convert_nullable(node):
            # OpenAPI 2.0 использует x-nullable вместо JSON Schema type: null.
            if isinstance(node, dict):
                if node.get("x-nullable") and isinstance(
                    node.get("type"), str
                ):
                    node["type"] = [node["type"], "null"]
                for value in node.values():
                    convert_nullable(value)
            elif isinstance(node, list):
                for value in node:
                    convert_nullable(value)

        convert_nullable(schema)
        Draft4Validator(schema, format_checker=FormatChecker()).validate(
            response.json()
        )

    def login(self):
        payload = {
            "email": "contract@example.com",
            "password": "Long-secret-723!",
        }
        response = self.client.post(
            "/api/users/register/",
            {**payload, "timezone": "Europe/Moscow"},
            format="json",
        )
        self.assert_documented_response(
            response, "/api/users/register/", "post", 201
        )
        self.assertNotIn("password", response.json())
        response = self.client.post("/api/token/", payload, format="json")
        self.assert_documented_response(response, "/api/token/", "post", 200)
        refresh = self.client.post(
            "/api/token/refresh/",
            {"refresh": response.json()["refresh"]},
            format="json",
        )
        self.assert_documented_response(
            refresh, "/api/token/refresh/", "post", 200
        )
        self.client.credentials(
            HTTP_AUTHORIZATION="Bearer " + refresh.json()["access"]
        )

    def test_patch_schema_matches_partial_update(self):
        self.login()
        created = self.client.post(
            "/api/habits/",
            {
                "place": "Дома",
                "time": "09:00:00",
                "action": "Читать",
                "duration": 60,
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201)
        response = self.client.patch(
            f"/api/habits/{created.json()['id']}/",
            {"action": "Разминка"},
            format="json",
        )
        self.assert_documented_response(
            response, "/api/habits/{id}/", "patch", 200
        )
        body = next(
            parameter
            for parameter in self.operation("/api/habits/{id}/", "patch")[
                "parameters"
            ]
            if parameter["in"] == "body"
        )
        definition = self.schema["definitions"][
            body["schema"]["$ref"].split("/")[-1]
        ]
        self.assertEqual(definition.get("required", []), [])

    def test_habit_time_example_is_accepted_by_api(self):
        self.login()
        field = self.schema["definitions"]["Habit"]["properties"]["time"]
        self.assertIn("example", field)
        response = self.client.post(
            "/api/habits/",
            {
                "place": "Дома",
                "time": field["example"],
                "action": "Читать",
                "duration": 60,
            },
            format="json",
        )
        self.assert_documented_response(response, "/api/habits/", "post", 201)

    def test_full_habit_crud_from_documented_routes(self):
        self.login()
        data = {
            "place": "Дома",
            "time": "09:00:00",
            "action": "Читать",
            "duration": 60,
        }
        response = self.client.post("/api/habits/", data, format="json")
        self.assert_documented_response(response, "/api/habits/", "post", 201)
        habit_id = response.json()["id"]
        url = f"/api/habits/{habit_id}/"
        self.assert_documented_response(
            self.client.get(url), "/api/habits/{id}/", "get", 200
        )
        self.assert_documented_response(
            self.client.get("/api/habits/"), "/api/habits/", "get", 200
        )
        self.assert_documented_response(
            self.client.get("/api/habits/public/"),
            "/api/habits/public/",
            "get",
            200,
        )
        self.assert_documented_response(
            self.client.put(url, {**data, "duration": 90}, format="json"),
            "/api/habits/{id}/",
            "put",
            200,
        )
        self.assert_documented_response(
            self.client.delete(url), "/api/habits/{id}/", "delete", 204
        )
        self.assertEqual(self.client.get(url).status_code, 404)

    @patch("notifications.telegram.requests.post")
    def test_telegram_link_uses_real_service_and_http_contract(self, post):
        from unittest.mock import Mock

        from django.conf import settings

        from notifications.models import TelegramLinkToken

        self.login()
        post.return_value = Mock(status_code=200)
        post.return_value.json.return_value = {
            "ok": True,
            "result": {
                "id": 42,
                "is_bot": True,
                "first_name": "Тест",
                "username": "habit_test_bot",
            },
        }
        response = self.client.post("/api/telegram/link/")
        self.assert_documented_response(
            response, "/api/telegram/link/", "post", 201
        )
        post.assert_called_once_with(
            f"https://api.telegram.org/bot{settings.TG_SECRET_KEY}/getMe",
            json={},
            timeout=(5, 15),
            allow_redirects=False,
        )
        self.assertTrue(
            response.json()["url"].startswith(
                "https://t.me/habit_test_bot?start="
            )
        )
        self.assertEqual(TelegramLinkToken.objects.count(), 1)
        self.assert_documented_response(
            self.client.get("/api/telegram/connection/"),
            "/api/telegram/connection/",
            "get",
            200,
        )
        self.assert_documented_response(
            self.client.delete("/api/telegram/connection/"),
            "/api/telegram/connection/",
            "delete",
            204,
        )

    @patch("notifications.telegram.requests.post")
    def test_external_failures_become_documented_503_without_token_leaks(
        self, post
    ):
        from unittest.mock import Mock

        import requests
        from django.conf import settings

        from notifications.models import TelegramLinkToken

        self.login()
        for status_code in (400, 401, 403, 429, 502):
            with self.subTest(status=status_code):
                post.return_value = Mock(status_code=status_code)
                post.return_value.json.return_value = {
                    "ok": False,
                    "error_code": status_code,
                    "description": "SECRET_PROVIDER_TEXT",
                }
                response = self.client.post("/api/telegram/link/")
                self.assert_documented_response(
                    response, "/api/telegram/link/", "post", 503
                )
                self.assertNotIn(
                    "SECRET_PROVIDER_TEXT", response.content.decode()
                )
                self.assertNotIn(
                    settings.TG_SECRET_KEY, response.content.decode()
                )
        post.side_effect = requests.Timeout("SECRET_PROVIDER_TEXT")
        self.assert_documented_response(
            self.client.post("/api/telegram/link/"),
            "/api/telegram/link/",
            "post",
            503,
        )
        self.assertFalse(TelegramLinkToken.objects.exists())
