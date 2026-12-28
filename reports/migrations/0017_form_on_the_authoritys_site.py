# How a report was filed can be "The authority's own web form" (LAW-23): Fiskeridirektoratet's escape form is on its own site,
# not in Altinn. Every filed report keeps the way it was recorded with. The question Q7 asked where three reports are filed: two
# of them are answered by the authority's own pages (the monthly biomass through its API alone, the escape on its site, read
# 2026-12-28), so an open Q7 nobody has worded otherwise asks for what is left; one that was edited or answered is not touched.
# Reversing it is refused by the old constraint while a report was filed through the new way.

from django.db import migrations, models
from django.db.models import F

BEFORE = ('Monthly biomass, yearly stock of a land site and the escape notice (R20, R21, R24)',
          'Are the monthly biomass report, the land yearly stock and the escape notice still filed through Altinn, or through an API '
          'only? Where is the escape form now?')
AFTER = ('Yearly stock of a land site, and a site taken into use or emptied (R21)',
         'Are the yearly stock of a land site and the notices of a site taken into use or emptied filed through a form or through an '
         'API, and where?')


def word(before, after):
    def apply(apps, schema_editor):
        apps.get_model('reports', 'OpenQuestion').objects.filter(
            code='Q7', status='open', affects=before[0], question=before[1]).update(
            affects=after[0], question=after[1], version=F('version') + 1)
    return apply


class Migration(migrations.Migration):

    dependencies = [
        ('reports', '0016_question_answered_differently'),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='report',
            name='chk_regulatory_reports_channel',
        ),
        migrations.AlterField(
            model_name='report',
            name='channel',
            field=models.CharField(blank=True, choices=[('altinn', 'Altinn form'), ('form', 'The authority’s own web form'), ('api', 'Reporting API, from another system'), ('email', 'E-mail'), ('telephone', 'Telephone'), ('other', 'Other')], max_length=20, verbose_name='Filed through'),
        ),
        migrations.AddConstraint(
            model_name='report',
            constraint=models.CheckConstraint(condition=models.Q(('channel', ''), ('channel__in', ['altinn', 'form', 'api', 'email', 'telephone', 'other']), _connector='OR'), name='chk_regulatory_reports_channel'),
        ),
        migrations.RunPython(word(BEFORE, AFTER), word(AFTER, BEFORE)),
    ]
