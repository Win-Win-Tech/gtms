from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0021_alter_attendancecheckin_pa_status"),
    ]

    operations = [
        migrations.DeleteModel(
            name="GlobalAuditLog",
        ),
    ]
