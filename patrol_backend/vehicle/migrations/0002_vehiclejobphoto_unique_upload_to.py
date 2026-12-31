import vehicle.models
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("vehicle", "0001_initial"),
    ]

    operations = [
        migrations.AlterField(
            model_name="vehiclejobphoto",
            name="image",
            field=models.ImageField(upload_to=vehicle.models.vehicle_job_photo_upload_to),
        ),
    ]
