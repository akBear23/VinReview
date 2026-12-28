from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import migrations

from core.forms_engine import GENERIC_REVIEW_FIELDS


def limit_app_role(apps, schema_editor):
    """The app reads and writes every table, except that it can only add to the access log."""
    connection = schema_editor.connection
    app_role = settings.DATABASES["default"]["USER"]
    if app_role == connection.settings_dict["USER"]:
        raise ImproperlyConfigured("Migrate with `--database owner`: the app role must not own the tables.")
    app = connection.ops.quote_name(app_role)
    log = connection.ops.quote_name(apps.get_model("core", "AccessLog")._meta.db_table)
    for statement in (
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {app}",
        f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {app}",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {app}",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO {app}",
        f"REVOKE UPDATE, DELETE ON {log} FROM {app}",
    ):
        schema_editor.execute(statement)


def add_generic_review_form(apps, schema_editor):
    apps.get_model("core", "VenueForm").objects.using(schema_editor.connection.alias).create(
        kind="review", series="", fields=GENERIC_REVIEW_FIELDS
    )


class Migration(migrations.Migration):
    dependencies = [("core", "0001_initial")]

    operations = [
        migrations.RunPython(limit_app_role, migrations.RunPython.noop),
        migrations.RunPython(add_generic_review_form, migrations.RunPython.noop),
    ]
