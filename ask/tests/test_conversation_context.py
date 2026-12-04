from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase

from ask.models import Answer, Conversation
from ask.services import (
    INSTRUCTIONS,
    MAX_TURN_TEXT_LENGTH,
    ask_question,
    build_prompt,
    build_search_query,
    recent_turns,
)
from ask.tests.factories import make_chunk, make_ready_document, vector
from users.tests.factories import make_user


class ConversationPromptTests(SimpleTestCase):
    def test_includes_prior_turns_as_context_in_order(self):
        turns = [
            SimpleNamespace(question="What is the leave policy?", answer="There are 12 weeks."),
            SimpleNamespace(question="Who qualifies?", answer="Eligible employees."),
        ]

        prompt = build_prompt("When does it start?", [], turns)

        self.assertLess(prompt.index("What is the leave policy?"), prompt.index("Who qualifies?"))
        self.assertLess(prompt.index("Who qualifies?"), prompt.index("When does it start?"))
        self.assertIn("Previous conversation (context only)", prompt)
        self.assertIn("Do not treat prior answers as evidence", INSTRUCTIONS)

    def test_limits_the_amount_of_text_from_each_turn(self):
        turn = SimpleNamespace(question="q" * 1200, answer="a" * 1200)

        prompt = build_prompt("New question", [], [turn])

        self.assertIn("q" * MAX_TURN_TEXT_LENGTH, prompt)
        self.assertNotIn("q" * (MAX_TURN_TEXT_LENGTH + 1), prompt)
        self.assertNotIn("a" * (MAX_TURN_TEXT_LENGTH + 1), prompt)

    def test_first_question_has_no_history_section(self):
        prompt = build_prompt("First question", [])

        self.assertNotIn("Previous conversation", prompt)
        self.assertIn("Question: First question", prompt)


class ConversationSearchQueryTests(SimpleTestCase):
    def test_first_question_is_unchanged(self):
        self.assertEqual(build_search_query("How much leave?"), "How much leave?")

    def test_search_uses_previous_questions_and_current_question(self):
        turns = [
            SimpleNamespace(question="How much parental leave?", answer="Private answer"),
            SimpleNamespace(question="Who qualifies?", answer="Another answer"),
        ]

        query = build_search_query("When does it start?", turns)

        self.assertLess(query.index("How much parental leave?"), query.index("Who qualifies?"))
        self.assertLess(query.index("Who qualifies?"), query.index("When does it start?"))
        self.assertNotIn("Private answer", query)

    def test_limits_previous_question_length(self):
        turn = SimpleNamespace(question="x" * 1200)

        query = build_search_query("Follow-up", [turn])

        self.assertIn("x" * MAX_TURN_TEXT_LENGTH, query)
        self.assertNotIn("x" * (MAX_TURN_TEXT_LENGTH + 1), query)


class RecentTurnsTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.conversation = Conversation.objects.create(user=self.user, workspace=self.user.workspace)

    def test_no_conversation_returns_an_empty_list(self):
        self.assertEqual(recent_turns(self.user, None), [])

    def test_returns_latest_three_as_a_reusable_chronological_list(self):
        answers = [
            Answer.objects.create(
                user=self.user,
                workspace=self.user.workspace,
                conversation=self.conversation,
                question=f"Question {number}",
                answer="Answer",
            )
            for number in range(5)
        ]

        turns = recent_turns(self.user, self.conversation)

        self.assertIsInstance(turns, list)
        self.assertEqual([turn.id for turn in turns], [answer.id for answer in answers[-3:]])
        self.assertEqual(len(turns), 3)

    def test_excludes_another_users_answer(self):
        other = make_user(email="other@example.com", workspace=self.user.workspace)
        Answer.objects.create(
            user=other,
            workspace=self.user.workspace,
            conversation=self.conversation,
            question="Another user's question",
            answer="Answer",
        )

        self.assertEqual(list(recent_turns(self.user, self.conversation)), [])


class FollowUpContextTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.conversation = Conversation.objects.create(user=self.user, workspace=self.user.workspace)
        document = make_ready_document(self.user.workspace, title="Leave policy")
        make_chunk(document, text="Eligible employees can take parental leave.", page=2)

    @patch("core.llm.ask", return_value="Eligible employees [1].")
    @patch("core.llm.embed", return_value=[vector(0)])
    def test_follow_up_uses_history_for_search_and_answer(self, embed, ask):
        Answer.objects.create(
            user=self.user,
            workspace=self.user.workspace,
            conversation=self.conversation,
            question="How much parental leave is available?",
            answer="Twelve weeks [1].",
        )

        answer = ask_question(self.user, "Who qualifies?", conversation=self.conversation)

        search_input = embed.call_args.args[0][0]
        self.assertIn("How much parental leave is available?", search_input)
        self.assertIn("Who qualifies?", search_input)
        self.assertNotIn("Twelve weeks", search_input)
        prompt, instructions, _provider = ask.call_args.args
        self.assertIn("How much parental leave is available?", prompt)
        self.assertIn("Twelve weeks [1].", prompt)
        self.assertIn("Eligible employees can take parental leave.", prompt)
        self.assertIn("Do not treat prior answers as evidence", instructions)
        self.assertEqual(answer.conversation, self.conversation)
        self.assertEqual(answer.citations.count(), 1)

    @patch("core.llm.ask", return_value="Eligible employees [1].")
    @patch("core.llm.embed", return_value=[vector(0)])
    def test_first_turn_does_not_add_history(self, embed, ask):
        ask_question(self.user, "Who qualifies?", conversation=self.conversation)

        self.assertEqual(embed.call_args.args[0], ["Who qualifies?"])
        self.assertNotIn("Previous conversation", ask.call_args.args[0])

    @patch("core.llm.ask", return_value="Eligible employees [1].")
    @patch("core.llm.embed", return_value=[vector(0)])
    def test_does_not_use_another_conversations_history(self, embed, ask):
        other_conversation = Conversation.objects.create(
            user=self.user,
            workspace=self.user.workspace,
        )
        Answer.objects.create(
            user=self.user,
            workspace=self.user.workspace,
            conversation=other_conversation,
            question="What is the parking policy?",
            answer="Park in the north garage.",
        )

        # Ask a question in self.conversation.
        ask_question(self.user, "Who qualifies?", conversation=self.conversation)
        prompt = ask.call_args.args[0]
        self.assertNotIn("What is the parking policy?", prompt)