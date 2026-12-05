from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('api', '0011_account_email')]

    operations = [
        migrations.AddField(
            model_name='accountemail',
            name='reset_selector',
            field=models.UUIDField(editable=False, null=True, unique=True),
        ),
        migrations.AddField(
            model_name='accountemail',
            name='reset_requested_at',
            field=models.DateTimeField(editable=False, null=True),
        ),
        migrations.AddConstraint(
            model_name='accountemail',
            constraint=models.CheckConstraint(
                check=models.Q(reset_selector__isnull=True) | models.Q(reset_requested_at__isnull=False),
                name='account_reset_selector_has_timestamp',
            ),
        ),
    ]
