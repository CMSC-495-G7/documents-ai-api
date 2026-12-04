from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import openai
from django.test import SimpleTestCase, override_settings

from core.llm import FakeProvider, GeminiProvider, LLMError, OpenAIProvider, stream_answer


class FakeStreamTests(SimpleTestCase):
    def test_stream_chunks_reassemble_to_the_fake_answer(self):
        provider = FakeProvider()
        prompt = "Where can I find the café policy?"

        chunks = list(provider.stream_answer(prompt, "Be brief."))

        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(0 < len(chunk) <= 10 for chunk in chunks))
        self.assertEqual("".join(chunks), provider.ask(prompt, "Be brief."))

    @override_settings(LLM_PROVIDER="fake")
    def test_dispatcher_streams_for_both_provider_settings(self):
        for provider in ("openai", "gemini"):
            with self.subTest(provider=provider):
                self.assertEqual(
                    "".join(stream_answer("Question", provider=provider)),
                    "Fake answer to: Question",
                )


@override_settings(OPENAI_API_KEY="sk-test", CHAT_MODEL="gpt-test")
@patch("core.llm.openai.OpenAI")
class OpenAIStreamTests(SimpleTestCase):
    def stream_for(self, client_class, events):
        stream = MagicMock()
        stream.__iter__.return_value = iter(events)
        client_class.return_value.with_options.return_value.responses.create.return_value = stream
        return stream

    def test_yields_deltas_and_closes_the_provider_stream(self, client_class):
        stream = self.stream_for(client_class, [
            SimpleNamespace(type="response.output_text.delta", delta="Hello "),
            SimpleNamespace(type="response.output_text.delta", delta="world"),
            SimpleNamespace(type="response.completed"),
        ])

        chunks = list(OpenAIProvider().stream_answer("Question", "Instructions"))

        self.assertEqual(chunks, ["Hello ", "world"])
        client_class.return_value.with_options.return_value.responses.create.assert_called_once_with(
            model="gpt-test", input="Question", stream=True, instructions="Instructions"
        )
        stream.close.assert_called_once()

    def test_incomplete_stream_raises_and_closes(self, client_class):
        stream = self.stream_for(client_class, [
            SimpleNamespace(type="response.output_text.delta", delta="Partial"),
            SimpleNamespace(type="response.incomplete"),
        ])

        with self.assertRaises(LLMError):
            list(OpenAIProvider().stream_answer("Question"))
        stream.close.assert_called_once()

    def test_missing_completion_or_empty_answer_is_an_error(self, client_class):
        for events in (
                [SimpleNamespace(type="response.output_text.delta", delta="Partial")],
                [SimpleNamespace(type="response.completed")],
        ):
            with self.subTest(events=events):
                self.stream_for(client_class, events)
                with self.assertRaises(LLMError):
                    list(OpenAIProvider().stream_answer("Question"))

    def test_closing_the_generator_closes_the_provider_stream(self, client_class):
        stream = self.stream_for(client_class, [
            SimpleNamespace(type="response.output_text.delta", delta="First"),
            SimpleNamespace(type="response.output_text.delta", delta="Second"),
        ])
        answer = OpenAIProvider().stream_answer("Question")

        self.assertEqual(next(answer), "First")
        answer.close()
        stream.close.assert_called_once()


@override_settings(GEMINI_API_KEY="gm-test", GEMINI_CHAT_MODEL="gemini-test")
@patch("core.llm.openai.OpenAI")
class GeminiStreamTests(SimpleTestCase):
    def stream_for(self, client_class, events):
        stream = MagicMock()
        stream.__iter__.return_value = iter(events)
        client_class.return_value.chat.completions.create.return_value = stream
        return stream

    def event(self, text=None, finish_reason=None):
        return SimpleNamespace(choices=[
            SimpleNamespace(delta=SimpleNamespace(content=text), finish_reason=finish_reason)
        ])

    def test_yields_text_and_closes_on_completion(self, client_class):
        stream = self.stream_for(client_class, [
            self.event("Hello "),
            self.event("world"),
            self.event(finish_reason="stop"),
        ])

        chunks = list(GeminiProvider().stream_answer("Question", "Instructions"))

        self.assertEqual(chunks, ["Hello ", "world"])
        client_class.return_value.chat.completions.create.assert_called_once_with(
            model="gemini-test",
            messages=[
                {"role": "system", "content": "Instructions"},
                {"role": "user", "content": "Question"},
            ],
            stream=True,
        )
        stream.close.assert_called_once()

    def test_skips_events_without_choices_and_keeps_streaming(self, client_class):
        stream = self.stream_for(client_class, [
            SimpleNamespace(choices=[]),
            self.event("Answer"),
            self.event(finish_reason="stop"),
        ])

        self.assertEqual(list(GeminiProvider().stream_answer("Question")), ["Answer"])
        stream.close.assert_called_once()

    def test_incomplete_and_empty_streams_fail(self, client_class):
        for events in (
                [self.event("Partial", finish_reason="length")],
                [self.event("Partial")],
                [self.event(finish_reason="stop")],
        ):
            with self.subTest(events=events):
                stream = self.stream_for(client_class, events)
                with self.assertRaises(LLMError):
                    list(GeminiProvider().stream_answer("Question"))
                stream.close.assert_called_once()

    def test_closing_generator_closes_provider_stream(self, client_class):
        stream = self.stream_for(client_class, [self.event("First"), self.event("Second")])
        answer = GeminiProvider().stream_answer("Question")

        self.assertEqual(next(answer), "First")
        answer.close()
        stream.close.assert_called_once()

    def test_timeout_after_partial_text_is_sanitized_and_closes(self, client_class):
        def events():
            yield self.event("Partial")
            raise openai.APITimeoutError(request=httpx.Request("POST", "https://example.invalid"))

        stream = self.stream_for(client_class, events())
        answer = GeminiProvider().stream_answer("Question")

        self.assertEqual(next(answer), "Partial")
        with self.assertLogs("core.llm", "WARNING") as logs:
            with self.assertRaises(LLMError) as error:
                next(answer)
        self.assertNotIn("example.invalid", str(error.exception))
        self.assertNotIn("example.invalid", " ".join(logs.output))
        stream.close.assert_called_once()
