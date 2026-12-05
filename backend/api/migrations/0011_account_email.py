import django.db.models.deletion
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import migrations, models
from django.db.models.functions import Lower


def copy_legacy_email(apps, schema_editor):
    user = apps.get_model(settings.AUTH_USER_MODEL)
    account_email = apps.get_model('api', 'AccountEmail')
    alias = schema_editor.connection.alias
    addresses = user.objects.using(alias).exclude(email='').values_list('pk', 'email')
    batch = []
    for user_id, legacy_email in addresses.iterator(chunk_size=1000):
        email = legacy_email.strip().lower()
        if len(email) > 254:
            continue
        try:
            validate_email(email)
        except ValidationError:
            continue  # Preserve invalid legacy contact data on the built-in user record.
        batch.append(account_email(user_id=user_id, pending_email=email))
        if len(batch) == 1000:
            account_email.objects.using(alias).bulk_create(batch)
            batch.clear()
    account_email.objects.using(alias).bulk_create(batch)


class Migration(migrations.Migration):
    dependencies = [
        ('api', '0010_job_soft_deletion'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='EmailActionLimit',
            fields=[
                ('key', models.CharField(max_length=64, primary_key=True, serialize=False)),
                ('expires_at', models.DateTimeField(db_index=True)),
                ('attempts', models.PositiveIntegerField(default=0)),
            ],
        ),
        migrations.CreateModel(
            name='AccountEmail',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('verified_email', models.EmailField(blank=True, max_length=254, null=True)),
                ('pending_email', models.EmailField(blank=True, max_length=254)),
                ('verification_digest', models.CharField(editable=False, max_length=64, null=True, unique=True)),
                ('verification_expires_at', models.DateTimeField(editable=False, null=True)),
                ('last_requested_at', models.DateTimeField(editable=False, null=True)),
                ('ownership_revision', models.PositiveBigIntegerField(default=0, editable=False)),
                ('verified_at', models.DateTimeField(editable=False, null=True)),
                ('user', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE,
                                            related_name='account_email', to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.AddConstraint(
            model_name='accountemail',
            constraint=models.UniqueConstraint(
                Lower('verified_email'), condition=models.Q(verified_email__isnull=False),
                name='account_verified_email_ci_unique',
            ),
        ),
        migrations.RunPython(copy_legacy_email, reverse_code=migrations.RunPython.noop),
    ]
