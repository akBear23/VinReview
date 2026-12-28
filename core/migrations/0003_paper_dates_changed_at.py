from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("core", "0002_app_role_and_generic_form")]

    operations = [
        migrations.AddField("paper", "dates_changed_at", models.DateTimeField(null=True)),
        # Invitation keys ended in the schedule number, which said who was invited before a date change.
        # The new column says that now. Without this, open invitations would be emailed a second time.
        migrations.RunSQL(
            "UPDATE core_emaillog SET dedup_key = regexp_replace(dedup_key, ':r[0-9]+$', '') "
            "WHERE kind = 'invite' AND sent_at IS NOT NULL",
            migrations.RunSQL.noop,
        ),
    ]
