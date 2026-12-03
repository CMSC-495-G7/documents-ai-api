from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import openai
from django.test import SimpleTestCase, override_settings

from core.llm import LLMError, OpenAIProvider


@override_settings(OPENAI_API_KEY="sk-test", CHAT_MODEL="gpt-test")
@patch("core.llm.openai.OpenAI")
class OpenAIStreamErrorTests(SimpleTestCase):

    def test_timeout_after_partial_text(self, client_class):
        def events():
            yield SimpleNamespace(
                type="response.output_text.delta",
                delta="Partial answer",
            )
            request = httpx.Request("POST", "https://example.invalid")
            raise openai.APITimeoutError(request=request)

        stream = MagicMock()
        stream.__iter__.return_value = events()

        client = client_class.return_value.with_options.return_value
        client.responses.create.return_value = stream

        answer = OpenAIProvider().stream_answer("Question")
        self.assertEqual(next(answer), "Partial answer")
        with self.assertRaises(LLMError):
            next(answer)
        stream.close.assert_called_once()

    def test_refusal_after_partial_text_fails_and_closes(self, client_class):
        stream = MagicMock()
        stream.__iter__.return_value = iter([
            SimpleNamespace(type="response.output_text.delta", delta="Partial answer"),
            SimpleNamespace(type="response.refusal.delta", delta="Provider refusal detail"),
            SimpleNamespace(type="response.completed"),
        ])
        client = client_class.return_value.with_options.return_value
        client.responses.create.return_value = stream

        answer = OpenAIProvider().stream_answer("Question")
        self.assertEqual(next(answer), "Partial answer")
        with self.assertRaises(LLMError) as error:
            next(answer)
        self.assertNotIn("Provider refusal detail", str(error.exception))
        stream.close.assert_called_once()
