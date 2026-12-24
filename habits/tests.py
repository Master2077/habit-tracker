from django.db import IntegrityError, transaction
from rest_framework.test import APIClient, APITestCase

from habits.models import Habit
from users.models import User


class HabitTests(APITestCase):
    def setUp(self):
        self.owner = User.objects.create_user("owner@example.com", "password")
        self.other = User.objects.create_user("other@example.com", "password")
        self.client.force_authenticate(self.owner)
        self.data = {
            "place": "Дом",
            "time": "09:00:00",
            "action": "Зарядка",
            "duration": 120,
        }

    def habit(self, **kwargs):
        return Habit.objects.create(**{
            "owner": self.owner,
            **self.data,
            **kwargs,
        })

    def url(self, habit):
        return f"/api/habits/{habit.pk}/"

    def test_owner_crud(self):
        response = self.client.post(
            "/api/habits/", {**self.data, "owner": self.other.pk}
        )
        self.assertEqual(response.status_code, 201)
        habit = Habit.objects.get(pk=response.data["id"])
        self.assertEqual(habit.owner, self.owner)
        self.assertEqual(habit.periodicity, 1)
        self.assertFalse(habit.is_public)
        self.assertEqual(self.client.get(self.url(habit)).status_code, 200)
        self.assertEqual(
            self.client.put(
                self.url(habit), {**self.data, "duration": 1}
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.patch(
                self.url(habit), {"owner": self.other.pk, "action": "Читать"}
            ).status_code,
            200,
        )
        habit.refresh_from_db()
        self.assertEqual(habit.owner, self.owner)
        self.assertEqual(habit.action, "Читать")
        self.assertEqual(self.client.delete(self.url(habit)).status_code, 204)

    def test_foreign_access_and_public_list(self):
        private = self.habit(owner=self.other)
        public = self.habit(owner=self.other, is_public=True)
        self.habit(is_public=True)
        for habit in (private, public):
            for method in ("get", "patch", "delete"):
                self.assertEqual(
                    getattr(self.client, method)(self.url(habit)).status_code,
                    404,
                )
        result = self.client.get("/api/habits/public/").data
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["results"][0]["id"], public.pk)
        self.assertNotIn("owner", result["results"][0])
        self.assertNotIn("related_habit", result["results"][0])
        self.assertEqual(self.client.get("/api/habits/").data["count"], 1)

    def test_anonymous_access(self):
        habit = self.habit()
        self.client = APIClient()
        for url in ("/api/habits/", "/api/habits/public/", self.url(habit)):
            self.assertEqual(self.client.get(url).status_code, 401)
        self.assertEqual(
            self.client.post("/api/habits/", self.data).status_code, 401
        )
        self.assertEqual(
            self.client.patch(
                self.url(habit), {"action": "Новое"}
            ).status_code,
            401,
        )
        self.assertEqual(self.client.delete(self.url(habit)).status_code, 401)

    def pagination_records(self):
        own = [self.habit(is_public=True) for _ in range(7)]
        public = [
            self.habit(owner=self.other, is_public=True) for _ in range(7)
        ]
        self.habit(owner=self.other, is_public=False)
        return (
            ("/api/habits/", [item.pk for item in own]),
            ("/api/habits/public/", [item.pk for item in public]),
        )

    def test_pagination_default_and_navigation(self):
        from urllib.parse import parse_qs, urlsplit

        for url, expected in self.pagination_records():
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                data = response.data
                self.assertEqual(
                    set(data), {"count", "next", "previous", "results"}
                )
                self.assertEqual(data["count"], 7)
                self.assertEqual(
                    [item["id"] for item in data["results"]], expected[:5]
                )
                self.assertIsNone(data["previous"])
                self.assertEqual(
                    parse_qs(urlsplit(data["next"]).query),
                    {"limit": ["5"], "offset": ["5"]},
                )
                last = self.client.get(data["next"]).data
                self.assertEqual(last["count"], 7)
                self.assertEqual(
                    [item["id"] for item in last["results"]], expected[5:]
                )
                self.assertIsNone(last["next"])
                first = self.client.get(last["previous"]).data
                self.assertEqual(
                    [item["id"] for item in first["results"]], expected[:5]
                )

    def test_custom_limit_offset_and_upper_bound(self):
        for url, expected in self.pagination_records():
            for limit, offset, effective_limit in (
                (1, 0, 1),
                (2, 5, 2),
                (100, 1, 5),
                (5, 7, 5),
                (5, 99, 5),
            ):
                with self.subTest(url=url, limit=limit, offset=offset):
                    response = self.client.get(
                        url, {"limit": limit, "offset": offset}
                    )
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.data["count"], 7)
                    self.assertEqual(
                        [item["id"] for item in response.data["results"]],
                        expected[offset : offset + effective_limit],
                    )

    def test_invalid_pagination_values_use_drf_defaults(self):
        for url, expected in self.pagination_records():
            for params, limit in (
                ({"limit": 0}, 5),
                ({"limit": -1}, 5),
                ({"limit": "abc"}, 5),
                ({"limit": 2, "offset": -1}, 2),
                ({"limit": 2, "offset": "abc"}, 2),
            ):
                with self.subTest(url=url, params=params):
                    response = self.client.get(url, params)
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.data["count"], 7)
                    self.assertEqual(
                        [item["id"] for item in response.data["results"]],
                        expected[:limit],
                    )

    def test_empty_paginated_lists(self):
        for url in ("/api/habits/", "/api/habits/public/"):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.data,
                {"count": 0, "next": None, "previous": None, "results": []},
            )

    def test_numeric_boundaries(self):
        for field, invalid in (
            ("duration", (0, 121)),
            ("periodicity", (0, 8)),
        ):
            for value in invalid:
                with self.subTest(field=field, value=value):
                    self.assertEqual(
                        self.client.post(
                            "/api/habits/", {**self.data, field: value}
                        ).status_code,
                        400,
                    )
        for duration in (1, 120):
            for periodicity in (1, 7):
                self.assertEqual(
                    self.client.post(
                        "/api/habits/",
                        {
                            **self.data,
                            "duration": duration,
                            "periodicity": periodicity,
                        },
                    ).status_code,
                    201,
                )

    def test_relationship_validation(self):
        pleasant = self.habit(is_pleasant=True)
        ordinary = self.habit()
        foreign = self.habit(owner=self.other, is_pleasant=True)
        for extra in (
            {"reward": "Кофе", "related_habit": pleasant.pk},
            {"is_pleasant": True, "reward": "Кофе"},
            {"is_pleasant": True, "related_habit": pleasant.pk},
            {"related_habit": ordinary.pk},
            {"related_habit": foreign.pk},
        ):
            with self.subTest(extra=extra):
                self.assertEqual(
                    self.client.post(
                        "/api/habits/", {**self.data, **extra}
                    ).status_code,
                    400,
                )
        self.assertEqual(
            self.client.patch(
                self.url(pleasant), {"related_habit": pleasant.pk}
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.post(
                "/api/habits/", {**self.data, "related_habit": pleasant.pk}
            ).status_code,
            201,
        )

    def test_patch_uses_saved_fields(self):
        pleasant = self.habit(is_pleasant=True)
        habit = self.habit(reward="Кофе")
        self.assertEqual(
            self.client.patch(
                self.url(habit), {"related_habit": pleasant.pk}
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.patch(
                self.url(habit), {"is_pleasant": True}
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.patch(
                self.url(habit), {"reward": "", "related_habit": pleasant.pk}
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.patch(self.url(habit), {"reward": "Чай"}).status_code,
            400,
        )
        self.assertEqual(
            self.client.patch(
                self.url(pleasant), {"is_pleasant": False}
            ).status_code,
            400,
        )

    def test_protected_delete_and_unlink(self):
        pleasant = self.habit(is_pleasant=True)
        habit = self.habit(related_habit=pleasant)
        self.assertEqual(
            self.client.delete(self.url(pleasant)).status_code, 400
        )
        self.assertTrue(Habit.objects.filter(pk=pleasant.pk).exists())
        self.assertEqual(
            self.client.patch(
                self.url(habit), {"related_habit": None}, format="json"
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.delete(self.url(pleasant)).status_code, 204
        )

    def test_database_constraints(self):
        pleasant = self.habit(is_pleasant=True)
        for extra in (
            {"duration": 0},
            {"duration": 121},
            {"periodicity": 0},
            {"periodicity": 8},
            {"is_pleasant": True, "reward": "Кофе"},
            {"is_pleasant": True, "related_habit": pleasant},
            {"reward": "Кофе", "related_habit": pleasant},
        ):
            with (
                self.subTest(extra=extra),
                self.assertRaises(IntegrityError),
                transaction.atomic(),
            ):
                self.habit(**extra)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Habit.objects.filter(pk=pleasant.pk).update(related_habit=pleasant)
