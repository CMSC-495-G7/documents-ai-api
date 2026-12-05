"""Search the workspace's chunks and answer from them."""

from django.conf import settings
from django.db import transaction
from pgvector.django import CosineDistance

from ask.models import Answer, Citation
from core import llm
from documents.models import Chunk, Document
from users.permissions import workspace_queryset

NO_ANSWER = "I couldn't find this in the documents"
MAX_CONVERSATION_TURNS = 3
MAX_TURN_TEXT_LENGTH = 1000

INSTRUCTIONS = (
    "You are a workplace assistant. Answer the question using only the numbered "
    "document excerpts provided. Cite every excerpt you use with its bracketed "
    "number, like [1]. If the excerpts do not contain the answer, say you couldn't "
    "find it in the documents. Use any conversation history only to understand "
    "the question. Do not treat prior answers as evidence or use outside knowledge."
)

LENGTH_INSTRUCTIONS = {
    "concise": "Keep the answer concise while retaining important qualifications.",
    "detailed": "Provide a detailed answer including relevant qualifications from the excerpts.",
}
def answer_instructions(workspace):
    instruction = LENGTH_INSTRUCTIONS.get(workspace.answer_length)
    return f"{INSTRUCTIONS} {instruction}" if instruction else INSTRUCTIONS


def searchable_chunks(user):
    """Chunks from the user's workspace that are ready to search."""
    return workspace_queryset(Chunk, user).filter(
        document__status=Document.Status.READY,
        embedding__isnull=False,
    )


def search(question, user):
    """The closest chunks to the question, best first, as (chunk, score) pairs."""
    vector = llm.embed([question])[0]
    chunks = (
        searchable_chunks(user)
        .select_related("document")
        .annotate(distance=CosineDistance("embedding", vector))
        .order_by("distance")[: user.workspace.max_context_chunks or settings.ASK_MAX_CONTEXT_CHUNKS]
    )
    return [(chunk, max(0.0, 1 - chunk.distance)) for chunk in chunks]


def build_search_query(question, previous_turns=()):
    """Include earlier questions so a follow-up has a subject to search for."""
    if not previous_turns:
        return question

    lines = [
        f"Previous question: {turn.question[:MAX_TURN_TEXT_LENGTH]}"
        for turn in previous_turns
    ]
    lines.append(f"Current question: {question}")
    return "\n".join(lines)


def prepare_question(user, question, conversation=None):
    """Find the excerpts and prior turns used by either answer mode."""
    if not searchable_chunks(user).exists():
        return [], []

    previous_turns = recent_turns(user, conversation)
    search_query = build_search_query(question, previous_turns)
    matches = [
        (chunk, score)
        for chunk, score in search(search_query, user)
        if score >= settings.ASK_SIMILARITY_CUTOFF
    ]
    return matches, previous_turns


def ask_question(user, question, conversation=None):
    matches, previous_turns = prepare_question(user, question, conversation)
    if not matches:
        return save_answer(user, question, NO_ANSWER, "", False, [], conversation=conversation)

    provider = user.workspace.answer_provider
    answer = llm.ask(build_prompt(question, matches, previous_turns), answer_instructions(user.workspace), provider)
    return save_answer(user, question, answer, llm.answer_model(provider), True, matches, conversation=conversation)


def build_prompt(question, matches, previous_turns=()):
    lines = []
    if previous_turns:
        lines.append("Previous conversation (context only):")
        for turn in previous_turns:
            lines.append(
                f"User: {turn.question[:MAX_TURN_TEXT_LENGTH]}\n"
                f"Assistant: {turn.answer[:MAX_TURN_TEXT_LENGTH]}"
            )
    lines.extend([f"Question: {question}", "", "Document excerpts:"])
    for number, (chunk, _) in enumerate(matches, start=1):
        lines.append(f"[{number}] {source_label(chunk)}\n{chunk.text}")
    return "\n\n".join(lines)


def source_label(chunk):
    if chunk.section:
        return f"{chunk.document.title}, {chunk.section}"
    return f"{chunk.document.title}, page {chunk.page}"


def save_answer(user, question, answer, model_name, used_llm, matches, conversation=None):
    with transaction.atomic():
        document_ids = set()
        chunk_ids = set()
        if matches:
            # Deletion and reprocessing lock the document before changing its chunks.
            document_ids = set(
                Document.objects.select_for_update()
                .filter(pk__in={chunk.document_id for chunk, _ in matches})
                .order_by("pk")
                .values_list("pk", flat=True)
            )
            chunk_ids = set(
                Chunk.objects.filter(
                    pk__in={chunk.pk for chunk, _ in matches}, document_id__in=document_ids
                ).values_list("pk", flat=True)
            )
        record = Answer.objects.create(
            workspace=user.workspace,
            user=user,
            question=question,
            answer=answer,
            model_name=model_name,
            used_llm=used_llm,
            conversation=conversation,
        )
        Citation.objects.bulk_create(
            [
                Citation(
                    answer=record,
                    chunk_id=chunk.pk if chunk.pk in chunk_ids else None,
                    document_id=chunk.document_id if chunk.document_id in document_ids else None,
                    document_title=chunk.document.title,
                    page=chunk.page,
                    section=chunk.section,
                    text=chunk.text,
                    rank=rank,
                    score=score,
                )
                for rank, (chunk, score) in enumerate(matches, start=1)
            ]
        )
    return record

def recent_turns(user, conversation):
    if conversation is None:
        return []

    turns = (
        workspace_queryset(Answer, user)
        .filter(user=user, conversation=conversation)
        .order_by("-created_at", "-id")
    )[:MAX_CONVERSATION_TURNS]

    return list(reversed(list(turns)))
