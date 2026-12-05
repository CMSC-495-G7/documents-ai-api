from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("users", "0002_workspace_answer_provider")]

    operations = [
        migrations.AddField(
            model_name="workspace",
            name="max_context_chunks",
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
    ]
