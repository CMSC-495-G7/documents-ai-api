from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("users", "0003_workspace_max_context_chunks")]

    operations = [
        migrations.AddField(
            model_name="workspace", name="answer_length",
            field=models.CharField(default="default", max_length=20),
        ),
        migrations.AddField(
            model_name="workspace", name="answer_format",
            field=models.CharField(default="default", max_length=20),
        ),
    ]
