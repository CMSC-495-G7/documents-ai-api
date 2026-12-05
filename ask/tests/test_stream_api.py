import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase, override_settings

from ask.models import Answer, Conversation
from ask.tests.factories import make_chunk, make_ready_document, vector
from core.llm import LLMError
from users.tests.factories import auth_header, make_user
from users.tokens import create_access_token


class StreamingAskTests(TransactionTestCase):
    def setUp(self):
        self.user = make_user()
        self.user.workspace.answer_provider = "gemini"
        self.user.workspace.save(update_fields=["answer_provider"])
        self.conversation = Conversation.objects.create(user=self.user, workspace=self.user.workspace)
        document = make_ready_document(self.user.workspace, title="Handbook")
        make_chunk(document, text="Employees have leave.", page=2)

    def ask(self, conversation_id=None):
        token = create_access_token(self.user)
        return self.client.post(
            "/api/ask/stream",
            data=json.dumps({"question": "What is the policy?", "conversation_id": conversation_id}),
            content_type="application/json",
            headers=auth_header(token),
        )

    def read_events(self, response):
        body = b"".join(response.streaming_content).decode("utf-8")
        events = []
        for block in body.strip().split("\n\n"):
            name, data = block.split("\n", 1)
            events.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
        return events

    @patch("core.llm.stream_answer", side_effect=lambda *args: (part for part in ["Answer [1]."]))
    @patch("core.llm.embed", return_value=[vector(0)])
    def test_answer_preferences_reach_both_stream_providers(self, embed, stream):
        self.user.workspace.answer_length = "detailed"
        for provider in ("openai", "gemini"):
            with self.subTest(provider=provider):
                self.user.workspace.answer_provider = provider
                self.user.workspace.save(update_fields=["answer_provider", "answer_length"])
                self.read_events(self.ask(self.conversation.id))
                instructions = stream.call_args.args[1]
                self.assertIn("Provide a detailed answer", instructions)
                self.assertIn("only the numbered document excerpts", instructions)
                self.assertEqual(stream.call_args.args[2], provider)

    @patch("core.llm.stream_answer", side_effect=lambda *args: (part for part in ["Answer [1]."]))
    @patch("core.llm.embed", return_value=[vector(0)])
    def test_workspace_passage_limit_applies_to_stream(self, embed, stream):
        self.user.workspace.max_context_chunks = 6
        self.user.workspace.save(update_fields=["max_context_chunks"])
        document = make_ready_document(self.user.workspace, title="More sources")
        for page in range(1, 8):
            make_chunk(document, page=page, order=page)
        events = self.read_events(self.ask(self.conversation.id))
        self.assertEqual(len(events[-1][1]["citations"]), 6)

    @patch("core.llm.embed", side_effect=LLMError("private provider detail"))
    def test_retrieval_failure_returns_502_without_saving(self, embed):
        response = self.ask(self.conversation.id)

        self.assertEqual(response.status_code, 502)
        self.assertNotIn("private", response.content.decode())
        self.assertFalse(Answer.objects.exists())

    def test_whitespace_question_is_rejected_without_saving(self):
        token = create_access_token(self.user)
        response = self.client.post(
            "/api/ask/stream",
            data=json.dumps({"question": "   ", "conversation_id": self.conversation.id}),
            content_type="application/json",
            headers=auth_header(token),
        )

        self.assertEqual(response.status_code, 422)
        self.assertFalse(Answer.objects.exists())

    @patch("core.llm.stream_answer", side_effect=lambda *args: (part for part in ["Hello ", "world [1]."]))
    @patch("core.llm.embed", return_value=[vector(0)])
    def test_streams_and_saves_gemini_answer_with_citation(self, embed, stream):
        response = self.ask(self.conversation.id)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/event-stream")
        events = self.read_events(response)
        self.assertEqual([name for name, _ in events], ["delta", "delta", "done"])
        self.assertEqual(events[-1][1]["answer"], "Hello world [1].")
        self.assertEqual(events[-1][1]["citations"][0]["document_title"], "Handbook")
        self.assertEqual(Answer.objects.get(pk=events[-1][1]["id"]).conversation, self.conversation)
        self.assertEqual(stream.call_args.args[2], "gemini")

    @override_settings(LLM_PROVIDER="openai", GEMINI_API_KEY="test-key")
    @patch("core.llm.openai.OpenAI")
    @patch("core.llm.embed", return_value=[vector(0)])
    def test_gemini_adapter_streams_through_endpoint(self, embed, client_class):
        provider_stream = MagicMock()
        provider_stream.__iter__.return_value = iter([
            SimpleNamespace(choices=[SimpleNamespace(
                delta=SimpleNamespace(content="Leave [1]."), finish_reason=None
            )]),
            SimpleNamespace(choices=[SimpleNamespace(
                delta=SimpleNamespace(content=None), finish_reason="stop"
            )]),
        ])
        client_class.return_value.chat.completions.create.return_value = provider_stream

        events = self.read_events(self.ask(self.conversation.id))

        self.assertEqual([name for name, _ in events], ["delta", "done"])
        self.assertEqual(events[-1][1]["answer"], "Leave [1].")
        self.assertEqual(events[-1][1]["citations"][0]["document_title"], "Handbook")
        self.assertEqual(Answer.objects.get(pk=events[-1][1]["id"]).conversation, self.conversation)
        self.assertTrue(client_class.return_value.chat.completions.create.call_args.kwargs["stream"])
        provider_stream.close.assert_called_once()

    @patch("core.llm.embed", return_value=[vector(0)])
    def test_provider_failure_after_partial_text_does_not_save(self, embed):
        def failing_stream(*args):
            yield "Partial"
            raise LLMError("secret provider detail")

        with patch("core.llm.stream_answer", side_effect=failing_stream):
            events = self.read_events(self.ask(self.conversation.id))

        self.assertEqual([name for name, _ in events], ["delta", "error"])
        self.assertNotIn("secret", events[-1][1]["detail"])
        self.assertFalse(Answer.objects.exists())

    @patch("ask.api.AskOut.model_validate", side_effect=ValueError("serialization failed"))
    @patch("core.llm.embed", return_value=[vector(0)])
    def test_serialization_failure_does_not_save_answer(self, embed, serialize):
        with patch("core.llm.stream_answer", side_effect=lambda *args: (part for part in ["Answer"])):
            events = self.read_events(self.ask(self.conversation.id))

        self.assertEqual([name for name, _ in events], ["delta", "error"])
        self.assertFalse(Answer.objects.exists())

    @patch("core.llm.embed", return_value=[vector(0)])
    def test_closing_early_closes_provider_and_does_not_save(self, embed):
        closed = []

        def provider_stream(*args):
            try:
                yield "Partial"
                yield "More"
            finally:
                closed.append(True)

        with patch("core.llm.stream_answer", side_effect=provider_stream):
            response = self.ask(self.conversation.id)
            content = iter(response.streaming_content)
            self.assertIn(b"Partial", next(content))
            response.close()

        self.assertEqual(closed, [True])
        self.assertFalse(Answer.objects.exists())

    def test_other_users_conversation_is_rejected(self):
        other = make_user(email="other@example.com", workspace=self.user.workspace)
        conversation = Conversation.objects.create(user=other, workspace=other.workspace)

        response = self.ask(conversation.id)

        self.assertEqual(response.status_code, 404)
        self.assertFalse(Answer.objects.exists())

    @override_settings(LLM_PROVIDER="openai", OPENAI_API_KEY="sk-test")
    @patch("core.llm.openai.OpenAI")
    @patch("core.llm.embed", return_value=[vector(0)])
    def test_openai_adapter_streams_through_endpoint(self, embed, client_class):
        self.user.workspace.answer_provider = "openai"
        self.user.workspace.save(update_fields=["answer_provider"])

        provider_stream = MagicMock()
        provider_stream.__iter__.return_value = iter([
            SimpleNamespace(type="response.output_text.delta", delta="Leave [1]."),
            SimpleNamespace(type="response.completed"),
        ])

        client = client_class.return_value.with_options.return_value
        client.responses.create.return_value = provider_stream

        events = self.read_events(self.ask(self.conversation.id))

        self.assertEqual([name for name, _ in events], ["delta", "done"])
        self.assertEqual(events[-1][1]["answer"], "Leave [1].")
        self.assertEqual(
            events[-1][1]["citations"][0]["document_title"],
            "Handbook",
        )
        self.assertEqual(Answer.objects.get(pk=events[-1][1]["id"]).conversation, self.conversation)
        self.assertTrue(client.responses.create.call_args.kwargs["stream"])
        provider_stream.close.assert_called_once()
