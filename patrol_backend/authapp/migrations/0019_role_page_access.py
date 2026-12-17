from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("authapp", "0018_authloginsession"),
    ]

    operations = [
        migrations.AddField(
            model_name="role",
            name="page_access",
            field=models.JSONField(
                blank=True,
                default=dict,
                help_text="Optional page, tab, and action permission map. Empty {} means legacy mode.",
            ),
        ),
    ]

