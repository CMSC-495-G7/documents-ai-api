"""
All LLM and embedding calls go through here.

Embeddings always use OpenAI. Answers use OpenAI or Gemini, picked per workspace.
LLM_PROVIDER=fake swaps every call for a fake one (tests, no key).
"""

import hashlib
import logging
import math
import re

import openai
from django.conf import settings

logger = logging.getLogger(__name__)

# Chunk.embedding has this many numbers. Changing it needs a migration.
EMBEDDING_DIMENSIONS = 1536


class LLMError(Exception):
    """The provider failed. The message is safe to show people."""


def describe_error(error):
    status = getattr(error, "status_code", None)
    name = type(error).__name__
    return f"{name} ({status})" if status else name


def embed(texts):
    """Returns one vector per text, in the same order. Sends them in batches."""
    provider = get_provider()
    batch_size = settings.EMBED_BATCH_SIZE
    vectors = []
    for start in range(0, len(texts), batch_size):
        batch = texts[start: start + batch_size]
        vectors.extend(provider.embed(batch))
    return vectors


def ask(prompt, instructions="", provider="openai"):
    """Sends one prompt and returns the answer text. provider is "openai" or "gemini"."""
    return get_answer_provider(provider).ask(prompt, instructions)


def stream_answer(prompt, instructions="", provider="openai"):
    """Yield answer text as it arrives from the selected provider."""
    yield from get_answer_provider(provider).stream_answer(prompt, instructions)


def get_provider():
    """The one used for embeddings."""
    name = settings.LLM_PROVIDER
    if name == "fake":
        return FakeProvider()
    if name == "openai":
        return OpenAIProvider()
    raise LLMError(f"Unknown LLM_PROVIDER: {name}")


# Who can write answers. The keys match Workspace.AnswerProvider.
ANSWER_PROVIDERS = {"openai": "OpenAI", "gemini": "Gemini"}


def get_answer_provider(name):
    if name not in ANSWER_PROVIDERS:
        raise LLMError(f"Unknown answer provider: {name}")
    if settings.LLM_PROVIDER == "fake":
        return FakeProvider()
    if name == "gemini":
        return GeminiProvider()
    return OpenAIProvider()


def has_key(name):
    """True if the server can use this answer provider."""
    if settings.LLM_PROVIDER == "fake":
        return True
    if name == "gemini":
        return bool(settings.GEMINI_API_KEY)
    return bool(settings.OPENAI_API_KEY)


def answer_model(name):
    """The model name we save with each answer."""
    if settings.LLM_PROVIDER == "fake":
        return "fake"
    if name == "gemini":
        return settings.GEMINI_CHAT_MODEL
    return settings.CHAT_MODEL


class FakeProvider:
    """For tests and for running without a key. No network."""

    def embed(self, texts):
        return [fake_vector(text) for text in texts]

    def ask(self, prompt, instructions=""):
        return f"Fake answer to: {prompt[:200]}"

    def stream_answer(self, prompt, instructions=""):
        answer = self.ask(prompt, instructions)
        chunk_size = 10

        for chunk_start in range(0, len(answer), chunk_size):
            yield answer[chunk_start: chunk_start + chunk_size]


def fake_vector(text):
    """Same text, same vector. Texts that share words get close vectors."""
    vector = [0.0] * EMBEDDING_DIMENSIONS
    for word in re.findall(r"\w+", text.lower()):
        # md5, not hash(), so the API and the worker get the same number
        spot = int(hashlib.md5(word.encode()).hexdigest(), 16) % EMBEDDING_DIMENSIONS
        vector[spot] += 1
    length = math.sqrt(sum(n * n for n in vector))
    if length == 0:
        vector[0] = 1.0
        return vector
    return [n / length for n in vector]


class OpenAIProvider:
    def __init__(self):
        if not settings.OPENAI_API_KEY:
            raise LLMError("OPENAI_API_KEY is not set.")
        # Embeddings keep the default retries, the worker can wait out a 429
        self.client = openai.OpenAI(
            api_key=settings.OPENAI_API_KEY,
            timeout=settings.LLM_TIMEOUT_SECONDS,
        )
        # Answers don't retry, someone is waiting for the 502
        self.answer_client = self.client.with_options(max_retries=0)

    def embed(self, texts):
        try:
            response = self.client.embeddings.create(
                model=settings.EMBEDDING_MODEL,
                input=texts,
                dimensions=EMBEDDING_DIMENSIONS,
            )
        except openai.OpenAIError as error:
            logger.warning("OpenAI embeddings failed: %s", describe_error(error))
            raise LLMError("The embedding service didn't answer. Try again later.") from error
        return [item.embedding for item in response.data]

    def ask(self, prompt, instructions=""):
        # Only send instructions when there are some
        extra = {"instructions": instructions} if instructions else {}
        try:
            response = self.answer_client.responses.create(
                model=settings.CHAT_MODEL, input=prompt, **extra
            )
        except openai.OpenAIError as error:
            logger.warning("OpenAI answer failed: %s", describe_error(error))
            raise LLMError("The AI service didn't answer. Try again later.") from error
        return response.output_text

    def stream_answer(self, prompt, instructions=""):
        extra = {"instructions": instructions} if instructions else {}
        stream = None
        completed = False
        has_text = False
        try:
            stream = self.answer_client.responses.create(
                model=settings.CHAT_MODEL, input=prompt, stream=True, **extra
            )
            for event in stream:
                if event.type == "response.output_text.delta":
                    text = event.delta
                    if text:
                        has_text = has_text or bool(text.strip())
                        yield text
                elif event.type == "response.completed":
                    completed = True
                elif event.type in {"response.failed", "response.incomplete", "error", "response.refusal.delta"}:
                    raise LLMError("The AI service didn't answer. Try again later.")
        except openai.OpenAIError as error:
            logger.warning("OpenAI answer stream failed: %s", describe_error(error))
            raise LLMError("The AI service didn't answer. Try again later.") from error
        finally:
            if stream is not None:
                stream.close()

        if not completed or not has_text:
            raise LLMError("The AI service didn't answer. Try again later.")


class GeminiProvider:
    """Answers only. Gemini has an OpenAI-compatible endpoint, so it's the same client."""

    def __init__(self):
        if not settings.GEMINI_API_KEY:
            raise LLMError("GEMINI_API_KEY is not set.")
        self.client = openai.OpenAI(
            api_key=settings.GEMINI_API_KEY,
            base_url=settings.GEMINI_BASE_URL,
            timeout=settings.LLM_TIMEOUT_SECONDS,
            max_retries=0,
        )

    def ask(self, prompt, instructions=""):
        messages = [{"role": "user", "content": prompt}]
        if instructions:
            messages.insert(0, {"role": "system", "content": instructions})
        try:
            response = self.client.chat.completions.create(
                model=settings.GEMINI_CHAT_MODEL, messages=messages
            )
        except openai.OpenAIError as error:
            logger.warning("Gemini answer failed: %s", describe_error(error))
            raise LLMError("The AI service didn't answer. Try again later.") from error
        choices = getattr(response, "choices", None)
        message = getattr(choices[0], "message", None) if choices else None
        content = getattr(message, "content", None)
        if not isinstance(content, str) or not content.strip():
            raise LLMError("The AI service didn't answer. Try again later.")
        return content

    def stream_answer(self, prompt, instructions=""):
        messages = [{"role": "user", "content": prompt}]
        if instructions:
            messages.insert(0, {"role": "system", "content": instructions})
        stream = None
        completed = False
        has_text = False
        try:
            stream = self.client.chat.completions.create(
                model=settings.GEMINI_CHAT_MODEL, messages=messages, stream=True
            )
            for event in stream:
                choices = getattr(event, "choices", None)
                if not choices:
                    continue
                choice = choices[0]
                delta = getattr(choice, "delta", None)
                text = getattr(delta, "content", None)
                if isinstance(text, str) and text:
                    has_text = has_text or bool(text.strip())
                    yield text
                finish_reason = getattr(choice, "finish_reason", None)
                if finish_reason == "stop":
                    completed = True
                elif finish_reason is not None:
                    raise LLMError("The AI service didn't answer. Try again later.")
        except openai.OpenAIError as error:
            logger.warning("Gemini answer stream failed: %s", describe_error(error))
            raise LLMError("The AI service didn't answer. Try again later.") from error
        finally:
            if stream is not None:
                stream.close()

        if not completed or not has_text:
            raise LLMError("The AI service didn't answer. Try again later.")
