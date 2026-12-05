from django.db import migrations


def reset_bullet_format(apps, schema_editor):
    Workspace = apps.get_model("users", "Workspace")
    Workspace.objects.using(schema_editor.connection.alias).filter(
        answer_format="bullets"
    ).update(answer_format="default")


class Migration(migrations.Migration):
    dependencies = [("users", "0004_workspace_answer_preferences")]

    operations = [migrations.RunPython(reset_bullet_format, migrations.RunPython.noop)]
