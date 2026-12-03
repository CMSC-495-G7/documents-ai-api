from django.test import TransactionTestCase

from ask.models import Answer, Citation, Conversation
from ask.tests.test_migrations import migrate, migrate_to_latest
from users.tests.factories import make_user


class ConversationMigrationTests(TransactionTestCase):
    def setUp(self):
        apps = migrate([("ask", "0006_conversation_answer_conversation")])
        self.addCleanup(migrate_to_latest)
        user = make_user()
        OldAnswer = apps.get_model("ask", "Answer")
        OldConversation = apps.get_model("ask", "Conversation")
        OldCitation = apps.get_model("ask", "Citation")

        legacy = OldAnswer.objects.create(
            user_id=user.pk, workspace_id=user.workspace_id, question="Question", answer="Answer"
        )
        OldCitation.objects.create(
            answer_id=legacy.pk,
            document_title="Handbook",
            text="Original citation",
            rank=1,
            score=0.9,
        )
        orphan = OldAnswer.objects.create(
            user_id=None, workspace_id=user.workspace_id, question="Old question", answer="Answer"
        )
        existing = OldConversation.objects.create(user_id=user.pk, workspace_id=user.workspace_id)
        linked = OldAnswer.objects.create(
            user_id=user.pk,
            workspace_id=user.workspace_id,
            conversation_id=existing.pk,
            question="Already linked",
            answer="Answer",
        )
        self.legacy_id = legacy.pk
        self.legacy_time = legacy.created_at
        self.orphan_id = orphan.pk
        self.linked_id = linked.pk
        self.existing_id = existing.pk
        self.user_id = user.pk
        self.workspace_id = user.workspace_id
        migrate_to_latest()

    def test_existing_answers_get_their_own_conversations(self):
        legacy = Answer.objects.get(pk=self.legacy_id)
        orphan = Answer.objects.get(pk=self.orphan_id)
        linked = Answer.objects.get(pk=self.linked_id)

        self.assertEqual(legacy.conversation.user_id, self.user_id)
        self.assertEqual(legacy.conversation.workspace_id, self.workspace_id)
        self.assertEqual(legacy.conversation.created_at, self.legacy_time)
        self.assertIsNone(orphan.conversation.user_id)
        self.assertNotEqual(legacy.conversation_id, orphan.conversation_id)
        self.assertEqual(linked.conversation_id, self.existing_id)
        self.assertEqual(Conversation.objects.count(), 3)
        self.assertEqual(Citation.objects.get(answer_id=legacy.pk).text, "Original citation")
