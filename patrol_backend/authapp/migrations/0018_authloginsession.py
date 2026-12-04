# Generated manually for Auth Login Sessions (Option B)

import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("authapp", "0017_user_consent_submitted_on_user_is_consent_submitted"),
        ("audit", "0001_approach1_api_audit_logger"),
    ]

    operations = [
        migrations.CreateModel(
            name="AuthLoginSession",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                (
                    "employee_code",
                    models.CharField(blank=True, default="", max_length=64),
                ),
                ("email", models.CharField(blank=True, default="", max_length=255)),
                ("name", models.CharField(blank=True, default="", max_length=255)),
                ("role", models.CharField(blank=True, default="", max_length=32)),
                ("logged_in_at", models.DateTimeField()),
                ("logged_out_at", models.DateTimeField(blank=True, null=True)),
                (
                    "end_reason",
                    models.CharField(
                        blank=True,
                        choices=[
                            ("manual_logout", "Manual logout"),
                            ("token_expire", "Token expire"),
                            ("client_teardown", "Client teardown"),
                            ("superseded", "Superseded"),
                            ("expired_unclosed", "Expired unclosed"),
                            ("unknown", "Unknown"),
                        ],
                        default="",
                        max_length=32,
                    ),
                ),
                (
                    "client_type",
                    models.CharField(blank=True, default="", max_length=16),
                ),
                (
                    "device_id",
                    models.CharField(blank=True, default="", max_length=255),
                ),
                ("platform", models.CharField(blank=True, default="", max_length=32)),
                (
                    "app_version",
                    models.CharField(blank=True, default="", max_length=64),
                ),
                (
                    "ip_address",
                    models.GenericIPAddressField(blank=True, null=True),
                ),
                (
                    "refresh_jti",
                    models.CharField(blank=True, db_index=True, default="", max_length=64),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "user",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="auth_login_sessions",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "user_device",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="auth_login_sessions",
                        to="audit.userdevice",
                    ),
                ),
            ],
            options={
                "db_table": "auth_sessions",
                "ordering": ["-logged_in_at"],
            },
        ),
        migrations.AddIndex(
            model_name="authloginsession",
            index=models.Index(
                fields=["user", "logged_in_at"],
                name="auth_sess_user_login_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="authloginsession",
            index=models.Index(
                fields=["employee_code", "logged_in_at"],
                name="auth_sess_emp_login_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="authloginsession",
            index=models.Index(
                fields=["user", "device_id", "logged_out_at"],
                name="auth_sess_open_lookup_idx",
            ),
        ),
    ]
