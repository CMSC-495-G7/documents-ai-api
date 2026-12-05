import json
import logging
import time

from django.db.models import OuterRef, Subquery
from django.db import transaction
from django.http import StreamingHttpResponse
from ninja import Router
from ninja.errors import HttpError

from ask.models import Answer, Conversation
from ask.schemas import AskHistoryOut, AskIn, AskOut, AskSettingsIn, AskSettingsOut, ConversationOut, \
    ConversationHistoryOut
from ask.services import NO_ANSWER, answer_instructions, ask_question, build_prompt, prepare_question, save_answer
from core import llm
from users.permissions import IsAdmin, IsEmployeeOrAdmin, workspace_queryset
from users.schemas import ErrorOut

logger = logging.getLogger(__name__)

router = Router(tags=["Ask"])

UNAVAILABLE = "The answer service is unavailable. Please try again."

# The sidebar shows this many, newest first
HISTORY_LIMIT = 20


def answer_out(answer):
    """Same shape for a new answer and a saved one."""
    return {
        "id": answer.id,
        "question": answer.question,
        "answer": answer.answer,
        "model": answer.model_name,
        "citations": list(answer.citations.all()),
    }


@router.post(
    "",
    auth=IsEmployeeOrAdmin(),
    response={200: AskOut, 404: ErrorOut, 422: ErrorOut, 502: ErrorOut},
    description=(
        "Return a saved, cited answer. A conversation_id may be supplied for follow-up "
        "questions. The standalone ask flow is planned for deprecation; it remains "
        "supported; no removal date is specified."
    ),
)
def ask(request, payload: AskIn):
    conversation = None
    question = payload.question.strip()
    if not question:
        raise HttpError(422, "Ask a question.")

    started = time.monotonic()

    if payload.conversation_id is not None:
        conversation = (
            workspace_queryset(Conversation, request.auth)
            .filter(pk=payload.conversation_id, user=request.auth)
            .first()
        )
        if conversation is None:
            raise HttpError(404, "Conversation not found.")

    try:
        answer = ask_question(request.auth, question, conversation)
    except llm.LLMError:
        logger.warning("Answer failed after %.1f s", time.monotonic() - started)
        raise HttpError(502, UNAVAILABLE)
    seconds = time.monotonic() - started
    logger.info(
        "Answer %s: %.1f s (%s)",
        answer.id,
        seconds,
        answer.model_name or "no LLM",
    )

    return answer_out(answer)


@router.get("/history", auth=IsEmployeeOrAdmin(), response=list[AskHistoryOut])
def get_history(request):
    return workspace_queryset(Answer, request.auth).filter(user=request.auth).order_by(
        "-created_at", "-id"
    )[:HISTORY_LIMIT]


def stream_event(name, data):
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post(
    "/stream",
    auth=IsEmployeeOrAdmin(),
    response={422: ErrorOut, 404: ErrorOut, 502: ErrorOut},
    description=(
        "Stream a cited answer as server-sent events. Supply conversation_id to "
        "continue a conversation. Events are delta, done, and error; done contains "
        "the saved answer. Errors after streaming begins are sent as error events."
    ),
    openapi_extra={
        "responses": {
            "200": {
                "description": "Server-sent events with answer deltas and a final saved answer.",
                "content": {"text/event-stream": {"schema": {"type": "string"}}},
            }
        }
    },
)
def ask_stream(request, payload: AskIn):
    question = payload.question.strip()
    if not question:
        raise HttpError(422, "Ask a question.")

    user = request.auth
    conversation = None
    if payload.conversation_id is not None:
        conversation = (
            workspace_queryset(Conversation, user)
            .filter(pk=payload.conversation_id, user=user)
            .first()
        )
        if conversation is None:
            raise HttpError(404, "Conversation not found.")

    try:
        matches, previous_turns = prepare_question(user, question, conversation)
    except llm.LLMError:
        raise HttpError(502, UNAVAILABLE)

    provider = user.workspace.answer_provider

    def events():
        stream = None
        try:
            if matches:
                stream = llm.stream_answer(
                    build_prompt(question, matches, previous_turns), answer_instructions(user.workspace), provider
                )
                parts = []
                for part in stream:
                    parts.append(part)
                    yield stream_event("delta", {"text": part})
                text = "".join(parts)
                model = llm.answer_model(provider)
            else:
                text = NO_ANSWER
                model = ""
                yield stream_event("delta", {"text": text})

            with transaction.atomic():
                answer = save_answer(user, question, text, model, bool(matches), matches, conversation)
                result = AskOut.model_validate(answer_out(answer)).model_dump(mode="json")
            yield stream_event("done", result)
        except Exception as error:
            logger.warning("Answer stream failed: %s", llm.describe_error(error))
            yield stream_event("error", {"detail": UNAVAILABLE})
        finally:
            if stream is not None:
                stream.close()

    response = StreamingHttpResponse(events(), content_type="text/event-stream")
    response["Cache-Control"] = "no-cache"
    response["X-Accel-Buffering"] = "no"
    return response


def settings_for(workspace):
    providers = [
        {"id": name, "label": label, "available": llm.has_key(name)}
        for name, label in llm.ANSWER_PROVIDERS.items()
    ]
    return {
        "answer_provider": workspace.answer_provider,
        "providers": providers,
        "max_context_chunks": workspace.max_context_chunks,
        "answer_length": workspace.answer_length,
    }


@router.get(
    "/settings", auth=IsEmployeeOrAdmin(), response=AskSettingsOut,
    description="Return the answer provider, available providers, passage limit, and answer length.",
)
def get_settings(request):
    return settings_for(request.auth.workspace)


@router.patch(
    "/settings", auth=IsAdmin(), response={200: AskSettingsOut, 422: ErrorOut},
    description=(
        "Update one or more workspace settings. Admin only. Set max_context_chunks "
        "to null for the server default, or an integer from 1 to 10; answer_length "
        "may be default, concise, or detailed."
    ),
)
def update_settings(request, payload: AskSettingsIn):
    if not payload.model_fields_set:
        raise HttpError(422, "Provide a setting.")
    workspace = request.auth.workspace
    fields = []
    if "answer_provider" in payload.model_fields_set:
        provider = payload.answer_provider
        if provider not in llm.ANSWER_PROVIDERS:
            raise HttpError(422, "Pick OpenAI or Gemini.")
        if not llm.has_key(provider):
            raise HttpError(422, f"{llm.ANSWER_PROVIDERS[provider]} has no API key on the server.")
        workspace.answer_provider = provider
        fields.append("answer_provider")
    if "max_context_chunks" in payload.model_fields_set:
        workspace.max_context_chunks = payload.max_context_chunks
        fields.append("max_context_chunks")
    if "answer_length" in payload.model_fields_set:
        workspace.answer_length = payload.answer_length
        fields.append("answer_length")
    if fields:
        workspace.save(update_fields=fields)
    return settings_for(workspace)


@router.get(
    "/conversations",
    auth=IsEmployeeOrAdmin(),
    response=list[ConversationHistoryOut],
)
def list_conversations(request):
    first_question = (
        Answer.objects
        .filter(conversation_id=OuterRef("pk"))
        .order_by("created_at", "id")
        .values("question")[:1]
    )

    conversations = (
        workspace_queryset(Conversation, request.auth)
        .filter(user=request.auth)
        .order_by("-created_at", "-id")
        .annotate(question=Subquery(first_question))
    )[:HISTORY_LIMIT]

    return conversations


@router.get(
    "/conversations/{int:conversation_id}",
    auth=IsEmployeeOrAdmin(),
    response={200: ConversationOut, 404: ErrorOut},
)
def get_conversation(request, conversation_id: int):
    conversation = (
        workspace_queryset(Conversation, request.auth)
        .filter(pk=conversation_id, user=request.auth)
        .first()
    )
    if conversation is None:
        raise HttpError(404, "Conversation not found.")

    answers = conversation.answers.order_by("created_at", "id").prefetch_related("citations")
    return {
        "id": conversation.id,
        "created_at": conversation.created_at,
        "answers": [answer_out(answer) for answer in answers],
    }


@router.post(
    "/conversations",
    auth=IsEmployeeOrAdmin(),
    response=ConversationOut,
)
def create_conversation(request):
    conversation = Conversation.objects.create(
        user=request.auth,
        workspace=request.auth.workspace
    )
    return conversation


@router.get(
    "/{int:answer_id}",
    auth=IsEmployeeOrAdmin(),
    response={200: AskOut, 404: ErrorOut},
)
def get_answer(request, answer_id: int):
    answer = (
        workspace_queryset(Answer, request.auth)
        .filter(pk=answer_id, user=request.auth)
        .prefetch_related("citations")
        .first()
    )

    if answer is None:
        raise HttpError(404, "Answer not found.")

    return answer_out(answer)
