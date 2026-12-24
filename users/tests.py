from rest_framework.test import APITestCase

from users.models import User


class RegistrationTests(APITestCase):
    def test_registration_and_login(self):
        response = self.client.post(
            "/api/users/register/",
            {
                "email": "Test@example.com",
                "password": "Long-secret-723!",
                "timezone": "Europe/Moscow",
                "is_staff": True,
            },
        )
        self.assertEqual(response.status_code, 201)
        self.assertNotIn("password", response.data)
        user = User.objects.get()
        self.assertFalse(user.is_staff)
        self.assertTrue(user.check_password("Long-secret-723!"))
        response = self.client.post(
            "/api/token/",
            {"email": "TEST@example.com", "password": "Long-secret-723!"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("access", response.data)
        refresh = self.client.post(
            "/api/token/refresh/", {"refresh": response.data["refresh"]}
        )
        self.assertEqual(refresh.status_code, 200)

    def test_invalid_registration(self):
        for extra in ({"password": "123"}, {"timezone": "Invalid/Zone"}):
            data = {
                "email": "a@example.com",
                "password": "Long-secret-723!",
                **extra,
            }
            self.assertEqual(
                self.client.post("/api/users/register/", data).status_code, 400
            )
        self.assertFalse(User.objects.exists())

    def test_duplicate_email(self):
        User.objects.create_user("a@example.com", "Long-secret-723!")
        response = self.client.post(
            "/api/users/register/",
            {"email": "A@example.com", "password": "Long-secret-723!"},
        )
        self.assertEqual(response.status_code, 400)

    def test_wrong_password_and_inactive_user(self):
        user = User.objects.create_user("a@example.com", "Long-secret-723!")
        self.assertEqual(
            self.client.post(
                "/api/token/", {"email": user.email, "password": "wrong"}
            ).status_code,
            401,
        )
        user.is_active = False
        user.save()
        self.assertEqual(
            self.client.post(
                "/api/token/",
                {"email": user.email, "password": "Long-secret-723!"},
            ).status_code,
            401,
        )
