from django.test import TestCase, override_settings

from users.models import Workspace
from users.tests.factories import auth_header, make_admin, make_user, make_workspace
from users.tokens import create_access_token

BOTH_KEYS = {"LLM_PROVIDER": "openai", "OPENAI_API_KEY": "sk-test", "GEMINI_API_KEY": "gm-test"}


class AskSettingsTestCase(TestCase):
    def setUp(self):
        self.admin = make_admin()
        self.workspace = self.admin.workspace

    def get_settings(self, user=None):
        token = create_access_token(user or self.admin)
        return self.client.get("/api/ask/settings", headers=auth_header(token))

    def update_settings(self, provider, user=None):
        token = create_access_token(user or self.admin)
        return self.client.patch(
            "/api/ask/settings",
            {"answer_provider": provider},
            content_type="application/json",
            headers=auth_header(token),
        )


class GetSettingsTests(AskSettingsTestCase):
    @override_settings(**BOTH_KEYS)
    def test_openai_is_the_default(self):
        response = self.get_settings()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "answer_provider": "openai",
                "max_context_chunks": None,
                "answer_length": "default",
                "providers": [
                    {"id": "openai", "label": "OpenAI", "available": True},
                    {"id": "gemini", "label": "Gemini", "available": True},
                ],
            },
        )

    @override_settings(LLM_PROVIDER="openai", OPENAI_API_KEY="sk-test", GEMINI_API_KEY="")
    def test_provider_without_a_key_is_not_available(self):
        providers = self.get_settings().json()["providers"]
        self.assertEqual([p["available"] for p in providers], [True, False])

    def test_employees_can_read_it(self):
        self.assertEqual(self.get_settings(user=make_user()).status_code, 200)

    def test_no_token_gets_401(self):
        self.assertEqual(self.client.get("/api/ask/settings").status_code, 401)


@override_settings(**BOTH_KEYS)
class UpdateSettingsTests(AskSettingsTestCase):
    def test_admin_saves_answer_preferences_for_workspace(self):
        other = make_workspace(slug="other", name="Other")
        token = create_access_token(self.admin)
        response = self.client.patch(
            "/api/ask/settings",
            {"answer_length": "concise"},
            content_type="application/json", headers=auth_header(token),
        )
        self.assertEqual(response.status_code, 200)
        self.workspace.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(self.workspace.answer_length, "concise")
        self.assertEqual(other.answer_length, "default")

    def test_preferences_reject_invalid_values_and_employee_updates(self):
        for user, data, status in [
            (self.admin, {"answer_length": "huge"}, 422),
            (self.admin, {"answer_format": "paragraphs"}, 422),
            (make_user(), {"answer_length": "detailed"}, 403),
        ]:
            with self.subTest(data=data):
                response = self.client.patch(
                    "/api/ask/settings", data, content_type="application/json",
                    headers=auth_header(create_access_token(user)),
                )
                self.assertEqual(response.status_code, status)
        self.workspace.refresh_from_db()
        self.assertEqual(self.workspace.answer_length, "default")

    def update_passages(self, value, user=None):
        token = create_access_token(user or self.admin)
        return self.client.patch(
            "/api/ask/settings", {"max_context_chunks": value},
            content_type="application/json", headers=auth_header(token),
        )

    def test_admin_can_set_and_reset_passages_for_workspace(self):
        other = make_workspace(slug="sales", name="Sales")
        response = self.update_passages(6)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["max_context_chunks"], 6)
        self.workspace.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(self.workspace.max_context_chunks, 6)
        self.assertIsNone(other.max_context_chunks)
        self.assertEqual(self.update_passages(None).status_code, 200)
        self.workspace.refresh_from_db()
        self.assertIsNone(self.workspace.max_context_chunks)

    def test_employees_and_invalid_counts_cannot_change_passages(self):
        self.assertEqual(self.update_passages(6, user=make_user()).status_code, 403)
        for value in (0, 11, True, 1.5, "6"):
            with self.subTest(value=value):
                self.assertEqual(self.update_passages(value).status_code, 422)
        self.workspace.refresh_from_db()
        self.assertIsNone(self.workspace.max_context_chunks)

    def test_admin_switches_to_gemini(self):
        response = self.update_settings("gemini")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["answer_provider"], "gemini")
        self.workspace.refresh_from_db()
        self.assertEqual(self.workspace.answer_provider, "gemini")

    def test_only_changes_your_workspace(self):
        other = make_workspace(slug="sales", name="Sales")

        self.update_settings("gemini")

        other.refresh_from_db()
        self.assertEqual(other.answer_provider, Workspace.AnswerProvider.OPENAI)

    def test_employee_gets_403(self):
        response = self.update_settings("gemini", user=make_user())

        self.assertEqual(response.status_code, 403)
        self.workspace.refresh_from_db()
        self.assertEqual(self.workspace.answer_provider, "openai")

    def test_unknown_provider_gets_422(self):
        response = self.update_settings("carrier-pigeon")

        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json(), {"detail": "Pick OpenAI or Gemini."})

    @override_settings(GEMINI_API_KEY="")
    def test_provider_without_a_key_gets_422(self):
        response = self.update_settings("gemini")

        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json(), {"detail": "Gemini has no API key on the server."})
        self.workspace.refresh_from_db()
        self.assertEqual(self.workspace.answer_provider, "openai")
