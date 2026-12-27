# An answered question says whether the answer is what the report does (HRP-C6): 'differs' is a new value. Every row keeps
# its status: 'answered' is now worded "Answered: as the report does", which is how it was treated (not asked at a filing).
# Reversing it is refused by the old constraint while a row says 'differs'.

from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('reports', '0014_snapshot_scope_version'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='openquestion',
            name='chk_open_questions_status',
        ),
        migrations.RemoveConstraint(
            model_name='openquestion',
            name='chk_open_questions_answer',
        ),
        migrations.AlterField(
            model_name='openquestion',
            name='status',
            field=models.CharField(choices=[('open', 'Open'), ('answered', 'Answered: as the report does'), ('differs', 'Answered: differently')], default='open', max_length=10, verbose_name='Status'),
        ),
        migrations.AddConstraint(
            model_name='openquestion',
            constraint=models.CheckConstraint(condition=models.Q(('status__in', ['open', 'answered', 'differs'])), name='chk_open_questions_status'),
        ),
        migrations.AddConstraint(
            model_name='openquestion',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('answer__gt', ''), ('answered_on__isnull', False), ('status__in', ('answered', 'differs'))), models.Q(('answered_on__isnull', True), ('status', 'open')), _connector='OR'), name='chk_open_questions_answer', violation_error_message='An answered question has its answer and the day it came; an open one has no answer day.'),
        ),
    ]
