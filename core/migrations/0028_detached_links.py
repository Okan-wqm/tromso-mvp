"""The links a delete cleared that the restore of that delete puts back (core.models.DetachedLink, core.softdelete;
behaviour catalogue 2-G9: a unit's system)."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0027_entry_key_kept_index'),
    ]

    operations = [
        migrations.CreateModel(
            name='DetachedLink',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('entity_type', models.CharField(max_length=100)),
                ('entity_id', models.CharField(max_length=64)),
                ('link', models.CharField(max_length=100)),
                ('target_type', models.CharField(max_length=100)),
                ('target_id', models.CharField(max_length=64)),
                ('deleted_at', models.DateTimeField()),
            ],
            options={
                'db_table': 'core_detached_links',
                'default_permissions': (),
                'indexes': [models.Index(fields=['target_type', 'target_id', 'deleted_at'],
                                         name='detached_links_target_idx')],
            },
        ),
    ]
