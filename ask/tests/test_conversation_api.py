import json
from unittest.mock import patch

from django.test import TestCase

from ask.models import Answer, Citation, Conversation
from ask.services import ask_question, save_answer
from users.tests.factories import auth_header, make_user
from users.tokens import create_access_token


class ConversationDetailTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.conversation = Conversation.objects.create(
            user=self.user, workspace=self.user.workspace
        )

    def get_conversation(self, user):
        token = create_access_token(user)
        return self.client.get(
            f"/api/ask/conversations/{self.conversation.id}",
            headers=auth_header(token),
        )

    def test_returns_turns_in_order_with_citations(self):
        first = Answer.objects.create(
            workspace=self.user.workspace,
            user=self.user,
            conversation=self.conversation,
            question="First question",
            answer="First answer",
        )
        second = Answer.objects.create(
            workspace=self.user.workspace,
            user=self.user,
            conversation=self.conversation,
            question="Follow-up question",
            answer="Follow-up answer",
        )
        Citation.objects.create(
            answer=first,
            document_title="Handbook",
            page=1,
            text="A relevant excerpt.",
            rank=1,
            score=0.9,
        )

        response = self.get_conversation(self.user)

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["id"], self.conversation.id)
        self.assertEqual([answer["id"] for answer in data["answers"]], [first.id, second.id])
        self.assertEqual(data["answers"][0]["citations"][0]["document_title"], "Handbook")

    def test_another_user_in_workspace_cannot_open_conversation(self):
        other_user = make_user(email="other@example.com", workspace=self.user.workspace)
        self.assertEqual(self.get_conversation(other_user).status_code, 404)

    def test_user_in_another_workspace_cannot_open_conversation(self):
        other_user = make_user(email="other@example.com")
        self.assertEqual(self.get_conversation(other_user).status_code, 404)

    def test_response_with_no_answers(self):
        response = self.get_conversation(self.user)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(len(data["answers"]), 0)


class ConversationCreateTests(TestCase):
    def setUp(self):
        self.user = make_user()

    def test_creates_empty_conversation_for_authenticated_user(self):
        token = create_access_token(self.user)
        response = self.client.post(
            "/api/ask/conversations", headers=auth_header(token)
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        conversation = Conversation.objects.get(pk=data["id"])
        self.assertEqual(conversation.user, self.user)
        self.assertEqual(conversation.workspace, self.user.workspace)
        self.assertIn("created_at", data)
        self.assertEqual(data["answers"], [])

    def test_requires_authentication(self):
        response = self.client.post("/api/ask/conversations")

        self.assertEqual(response.status_code, 401)
        self.assertFalse(Conversation.objects.exists())


class ConversationListTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.token = create_access_token(self.user)

    def get_list(self):
        return self.client.get("/api/ask/conversations", headers=auth_header(self.token))

    def test_empty_history_returns_empty_list(self):
        response = self.get_list()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])

    def test_lists_own_conversations_with_first_question(self):
        older = Conversation.objects.create(user=self.user, workspace=self.user.workspace)
        Answer.objects.create(
            user=self.user, workspace=self.user.workspace, conversation=older,
            question="First question", answer="First answer",
        )
        Answer.objects.create(
            user=self.user, workspace=self.user.workspace, conversation=older,
            question="Follow-up", answer="Second answer",
        )
        empty = Conversation.objects.create(user=self.user, workspace=self.user.workspace)
        other = make_user(email="other@example.com", workspace=self.user.workspace)
        Conversation.objects.create(user=other, workspace=other.workspace)

        response = self.get_list()

        self.assertEqual(response.status_code, 200)
        self.assertEqual([item["id"] for item in response.json()], [empty.id, older.id])
        self.assertIsNone(response.json()[0]["question"])
        self.assertEqual(response.json()[1]["question"], "First question")

    def test_limits_history_to_twenty(self):
        conversations = [
            Conversation.objects.create(user=self.user, workspace=self.user.workspace)
            for _ in range(22)
        ]

        response = self.get_list()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [item["id"] for item in response.json()],
            [conversation.id for conversation in reversed(conversations[-20:])],
        )


class ConversationAnswerTests(TestCase):
    def test_save_answer_attaches_conversation(self):
        user = make_user()
        conversation = Conversation.objects.create(user=user, workspace=user.workspace)

        answer = save_answer(
            user, "Question", "Answer", "", False, [], conversation=conversation
        )

        answer.refresh_from_db()
        self.assertEqual(answer.conversation, conversation)

    def test_ask_without_documents_attaches_conversation(self):
        user = make_user()
        conversation = Conversation.objects.create(user=user, workspace=user.workspace)

        answer = ask_question(user, "Question", conversation=conversation)

        self.assertEqual(answer.conversation, conversation)

    @patch("ask.services.save_answer")
    @patch("ask.services.search")
    @patch("ask.services.searchable_chunks")
    def test_ask_without_matches_passes_conversation(self, searchable, search, save):
        user = make_user()
        conversation = Conversation.objects.create(user=user, workspace=user.workspace)
        searchable.return_value.exists.return_value = True
        search.return_value = []

        ask_question(user, "Question", conversation=conversation)

        self.assertEqual(save.call_args.kwargs["conversation"], conversation)

    @patch("ask.services.save_answer")
    @patch("ask.services.llm.ask", return_value="Answer")
    @patch("ask.services.build_prompt", return_value="Prompt")
    @patch("ask.services.search")
    @patch("ask.services.searchable_chunks")
    def test_ask_with_matches_passes_conversation(self, searchable, search, prompt, ask, save):
        user = make_user()
        conversation = Conversation.objects.create(user=user, workspace=user.workspace)
        searchable.return_value.exists.return_value = True
        search.return_value = [(object(), 1.0)]

        ask_question(user, "Question", conversation=conversation)

        self.assertEqual(save.call_args.kwargs["conversation"], conversation)


class ConversationAskEndpointTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.token = create_access_token(self.user)

    def ask_in_conversation(self, conversation_id):
        return self.client.post(
            "/api/ask",
            data=json.dumps({"question": "Question", "conversation_id": conversation_id}),
            content_type="application/json",
            headers=auth_header(self.token),
        )

    def test_answer_is_saved_in_owned_conversation(self):
        conversation = Conversation.objects.create(user=self.user, workspace=self.user.workspace)

        response = self.ask_in_conversation(conversation.id)

        self.assertEqual(response.status_code, 200)
        answer = Answer.objects.get(pk=response.json()["id"])
        self.assertEqual(answer.conversation, conversation)

    def test_another_users_conversation_is_rejected(self):
        other = make_user(email="other@example.com", workspace=self.user.workspace)
        conversation = Conversation.objects.create(user=other, workspace=other.workspace)

        response = self.ask_in_conversation(conversation.id)

        self.assertEqual(response.status_code, 404)
        self.assertFalse(Answer.objects.filter(user=self.user).exists())

    def test_missing_conversation_is_rejected(self):
        response = self.ask_in_conversation(999999)

        self.assertEqual(response.status_code, 404)
        self.assertFalse(Answer.objects.filter(user=self.user).exists())

