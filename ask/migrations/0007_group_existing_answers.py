from django.db import migrations


def group_existing_answers(apps, schema_editor):
    Answer = apps.get_model("ask", "Answer")
    Conversation = apps.get_model("ask", "Conversation")
    database = schema_editor.connection.alias

    answers = Answer.objects.using(database).filter(conversation__isnull=True)
    for answer in answers.iterator():
        conversation = Conversation.objects.using(database).create(
            workspace_id=answer.workspace_id,
            user_id=answer.user_id,
        )
        Conversation.objects.using(database).filter(pk=conversation.pk).update(
            created_at=answer.created_at
        )
        Answer.objects.using(database).filter(pk=answer.pk).update(conversation_id=conversation.pk)


class Migration(migrations.Migration):
    dependencies = [("ask", "0006_conversation_answer_conversation")]

    operations = [migrations.RunPython(group_existing_answers, migrations.RunPython.noop)]
