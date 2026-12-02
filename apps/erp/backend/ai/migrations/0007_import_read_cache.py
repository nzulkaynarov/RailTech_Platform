from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('ai', '0006_import_drafts_and_ai_policy'),
    ]

    operations = [
        migrations.CreateModel(
            name='ImportReadCache',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('file_sha256', models.CharField(max_length=64)),
                ('type_code', models.CharField(max_length=64)),
                ('rows', models.JSONField(default=list)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
            ],
            options={
                'constraints': [models.UniqueConstraint(fields=('file_sha256', 'type_code'), name='importreadcache_unique')],
            },
        ),
    ]
