from unittest.mock import patch

from django.db import OperationalError, connection
from django.test import SimpleTestCase, TestCase


class HealthTests(SimpleTestCase):
    def test_health_does_not_need_a_database(self):
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok", "service": "documents-ai-api"})

    def test_docs_and_openapi_are_available(self):
        self.assertEqual(self.client.get("/api/docs").status_code, 200)
        response = self.client.get("/api/openapi.json")
        self.assertEqual(response.status_code, 200)
        schema = response.json()
        self.assertIn("/api/ready", schema["paths"])
        self.assertNotIn("ingestion is not implemented", schema["info"]["description"])
        stream = schema["paths"]["/api/ask/stream"]["post"]
        self.assertIn("text/event-stream", stream["responses"]["200"]["content"])
        self.assertIn("502", stream["responses"])
        file = schema["paths"]["/api/documents/{document_id}/file"]["get"]
        self.assertIn("application/pdf", file["responses"]["200"]["content"])
        self.assertIn(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            file["responses"]["200"]["content"],
        )
        self.assertIn("404", file["responses"])
        settings = schema["components"]["schemas"]["AskSettingsIn"]["properties"]
        self.assertIn("max_context_chunks", settings)
        self.assertIn("answer_length", settings)

    @patch("core.api.connection")
    def test_database_outage_returns_503_without_leaking_details(self, database):
        database.cursor.side_effect = OperationalError("private connection details")
        response = self.client.get("/api/ready")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.json(),
            {"status": "error", "database": "unavailable", "pgvector": "unknown"},
        )

    @patch("core.api.connection")
    def test_missing_extension_returns_503(self, database):
        database.cursor.return_value.__enter__.return_value.fetchone.return_value = None
        response = self.client.get("/api/ready")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"status": "error", "database": "ok", "pgvector": "missing"})


class PostgresTests(TestCase):
    """Use real Postgres so migrations and vector operations are verified together."""

    def test_readiness_with_postgres_and_pgvector(self):
        response = self.client.get("/api/ready")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok", "database": "ok", "pgvector": "ok"})

    def test_vector_distance_operation(self):
        with connection.cursor() as cursor:
            cursor.execute("SELECT '[1,2,3]'::vector <-> '[1,2,6]'::vector")
            self.assertAlmostEqual(cursor.fetchone()[0], 3.0)
