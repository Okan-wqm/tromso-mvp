"""The authority's loss categories, the category each cause recorded here is reported under, and the questions they leave
open (LAW-1): two tables, and the rows a farm starts with. The thirteen categories and every word of them are Mattilsynet's
page's ("Nye krav til rapportering av tap i oppdrett fra januar 2027", reviewed 09.11.2026, read 26.12.2026); their codes
are Fiskeridirektoratet's, behind a login, so they are empty. One row per cause of the lists of farm 0068; a cause has a
category only where the page itself names the case (`basis`: its words), else it is not placed. Adds tables and rows only:
no other row is read or written. Back, the tables and the questions go."""
import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

DISEASE = 'forårsaket av bakterier, virus, sopp, parasitter eller andre smittsomme mikroorganismer'
ENVIRONMENT = 'naturlig miljøpåvirkning, anleggsmiljø og forgiftninger'
INJURY = ('predatorer, håndteringsskader, ikke-medikamentell behandling, behandling med legemidler og bivirkninger av '
          'legemidler')
CATEGORIES = {
    'm-infection': ('mortality', 'Infeksjonssykdommer', f'sykdommer {DISEASE}.'),
    'm-environment': ('mortality', 'Miljøforhold', f'{ENVIRONMENT}.'),
    'm-injury': ('mortality', 'Skader og traumer', f'{INJURY}.'),
    'm-physiological': ('mortality', 'Fysiologiske årsaker',
                        'rogn- og yngeldødelighet, smoltifisering og manglende fysiologisk tilpasning.'),
    'm-other': ('mortality', 'Andre årsaker', 'svulster, mangelsykdommer eller lignende forhold.'),
    'c-infection': ('cull', 'Infeksjonssykdommer', f'avliving på grunn av sykdommer {DISEASE}.'),
    'c-prevention': ('cull', 'Smitteforebygging', 'klinisk frisk fisk som avlives av smitteforebyggende årsaker.'),
    'c-environment': ('cull', 'Miljøforhold', f'avliving på grunn av {ENVIRONMENT}.'),
    'c-injury': ('cull', 'Skader og traumer', f'avliving på grunn av {INJURY}.'),
    'c-physiological': ('cull', 'Fysiologiske årsaker',
                        'avliving på grunn av smoltifiseringsutfordringer eller manglende fysiologisk tilpasning.'),
    'c-other': ('cull', 'Andre årsaker', 'avliving på grunn av svulster, mangelsykdommer eller lignende forhold. '
                                         'Inkluderer også prøveuttak.'),
    'escape': ('escape', 'Rømming', 'hendelser der fisk unnslipper fra produksjonsenhet, behandlingsenhet eller '
                                    'transportenhet og kommer levende ut i vannet.'),
    'reject': ('reject', 'Utkast slakteri',
               'fisk som sorteres ut i slakteprosessen og ikke går til humant konsum.'),
}
# (recorded as, cause): (category, the page's words that name the case); None: the page does not name it.
CAUSES = {
    ('mortality', 'infection'): ('m-infection', f'sykdommer {DISEASE}'),
    ('mortality', 'water_quality'): ('m-environment', 'anleggsmiljø'),
    ('mortality', 'oxygen'): ('m-environment', 'naturlig miljøpåvirkning, anleggsmiljø'),
    ('mortality', 'temperature'): ('m-environment', 'naturlig miljøpåvirkning, anleggsmiljø'),
    ('mortality', 'ammonia'): ('m-environment', 'anleggsmiljø'),
    ('mortality', 'poisoning'): ('m-environment', 'forgiftninger'),
    ('mortality', 'handling'): ('m-injury', 'håndteringsskader'),
    ('mortality', 'predation'): ('m-injury', 'predatorer'),
    ('mortality', 'treatment'): ('m-injury', 'ikke-medikamentell behandling, behandling med legemidler og bivirkninger av '
                                             'legemidler'),
    ('mortality', 'injury'): ('m-injury', 'skader og traumer'),
    ('mortality', 'egg_fry'): ('m-physiological', 'rogn- og yngeldødelighet'),
    ('mortality', 'smoltification'): ('m-physiological', 'smoltifisering'),
    ('mortality', 'failed_adaptation'): ('m-physiological', 'manglende fysiologisk tilpasning'),
    ('mortality', 'deficiency'): ('m-other', 'mangelsykdommer'),
    ('mortality', 'tumour'): ('m-other', 'svulster'),
    **{('mortality', cause): None for cause in ('disease', 'stress', 'cannibalism', 'starvation', 'genetic', 'unknown',
                                                'other')},
    ('cull', 'infection'): ('c-infection', f'sykdommer {DISEASE}'),
    ('cull', 'infection_control'): ('c-prevention', 'klinisk frisk fisk som avlives av smitteforebyggende årsaker'),
    ('cull', 'environment'): ('c-environment', ENVIRONMENT),
    ('cull', 'injured'): ('c-injury', 'skader og traumer'),
    ('cull', 'treatment_harm'): ('c-injury', 'håndteringsskader, ikke-medikamentell behandling, behandling med '
                                             'legemidler og bivirkninger av legemidler'),
    ('cull', 'smoltification'): ('c-physiological', 'smoltifiseringsutfordringer'),
    ('cull', 'failed_adaptation'): ('c-physiological', 'manglende fysiologisk tilpasning'),
    ('cull', 'deficiency'): ('c-other', 'mangelsykdommer'),
    ('cull', 'tumour'): ('c-other', 'svulster'),
    ('cull', 'sampling'): ('c-other', 'inkluderer også prøveuttak'),
    **{('cull', reason): None for reason in ('small_size', 'deformed', 'sick', 'poor_growth', 'grading', 'quality',
                                             'other')},
    ('harvest', 'slaughter_reject'): ('reject', 'fisk som sorteres ut i slakteprosessen'),
    ('adjustment', 'escape'): ('escape', 'fisk unnslipper … og kommer levende ut i vannet'),
    **{('adjustment', reason): None for reason in ('count_correction', 'unaccounted_loss', 'other')},
}

# Codes of their own (T, "tap"): a farm may have numbered a question of its own Q13.
QUESTIONS = [
    ('T1', 'Fiskeridirektoratet', 'Monthly biomass from January 2027: a loss whose cause is not in the categories (LAW-1)',
     'Which category takes a dead fish whose cause is unknown, or stress, starvation, cannibalism or a genetic cause? And a '
     'fish culled at grading because it is small, deformed or grows poorly?'),
    ('T2', 'Fiskeridirektoratet', 'Monthly biomass from January 2027: count corrections and unaccounted fish (LAW-1)',
     'Under tap, or elsewhere, does a farm report fish a recount or an emptied unit found missing (before: tellefeil and '
     'uforklarlig), and fish found above the book?'),
    ('T3', 'Fiskeridirektoratet', 'Monthly biomass: fish harvested and then destroyed or ensiled (HRP-3)',
     'Are whole batches slaughtered and then destroyed or ensiled “avliving” with their cause, or “utkast slakteri”? In the '
     'form before January 2027, are they “utkast” (antall kasserte fisk)?'),
    ('T4', 'Fiskeridirektoratet', 'Monthly biomass from January 2027: which form (LAW-1, D-12)',
     'From January 2027, is the earlier monthly form (stock, harvest, feed) still filed beside the daily losses and '
     'holdings, or do “tap” and “beholdning” replace it?'),
    ('T5', 'Fiskeridirektoratet', 'Monthly biomass from January 2027: land sites, hatcheries and cleaner fish (LAW-1)',
     'Do hatcheries and other land sites, and the cleaner fish of a sea site, report losses and holdings per day too?'),
    ('T6', 'Fiskeridirektoratet', 'Monthly biomass from January 2027: the average weight of a day (D-7)',
     'May the average weight of a day be the farm’s estimate from its feeding between two weighings, as the biomass at the '
     'month’s end is?'),
]


def seed(apps, schema_editor):
    Category, Placement = (apps.get_model('reports', name) for name in ('LossCategory', 'LossPlacement'))
    made = {key: Category.objects.create(kind=kind, name=name, words=words)
            for key, (kind, name, words) in CATEGORIES.items()}
    for (kind, cause), placed in CAUSES.items():
        category, basis = placed or (None, '')
        Placement.objects.create(kind=kind, cause=cause, category=made.get(category), basis=basis)
    Question = apps.get_model('reports', 'OpenQuestion')
    for code, authority, affects, question in QUESTIONS:
        if not Question.objects.filter(code=code, is_deleted=False).exists():
            Question.objects.create(code=code, authority=authority, affects=affects, question=question, status='open')


def unseed(apps, schema_editor):
    questions = apps.get_model('reports', 'OpenQuestion').objects
    questions.filter(code__in=[row[0] for row in QUESTIONS], created_by__isnull=True).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('reports', '0014_snapshot_scope_version'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='LossCategory',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='Created at')),
                ('updated_at', models.DateTimeField(auto_now=True, verbose_name='Updated at')),
                ('version', models.PositiveIntegerField(default=1, verbose_name='Version')),
                ('is_deleted', models.BooleanField(db_index=True, default=False, verbose_name='Deleted')),
                ('deleted_at', models.DateTimeField(blank=True, null=True, verbose_name='Deleted at')),
                ('kind', models.CharField(choices=[('mortality', 'Died by themselves (dødelighet)'), ('cull',
                    'Killed (avliving)'), ('escape', 'Escaped (rømming)'), ('reject',
                    'Sorted out at slaughter (utkast slakteri)')], max_length=10, verbose_name='Kind of loss')),
                ('name', models.CharField(max_length=100, verbose_name='Name')),
                ('words', models.CharField(blank=True, max_length=500, verbose_name='What belongs to it')),
                ('official_code', models.CharField(blank=True, max_length=50, verbose_name='The authority’s code')),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                    related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Created by')),
                ('deleted_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                    related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Deleted by')),
                ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                    related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Updated by')),
            ],
            options={
                'verbose_name': 'loss category',
                'verbose_name_plural': 'loss categories',
                'db_table': 'regulatory_loss_categories',
                'ordering': ['kind', 'name'],
            },
        ),
        migrations.CreateModel(
            name='LossPlacement',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='Created at')),
                ('updated_at', models.DateTimeField(auto_now=True, verbose_name='Updated at')),
                ('version', models.PositiveIntegerField(default=1, verbose_name='Version')),
                ('is_deleted', models.BooleanField(db_index=True, default=False, verbose_name='Deleted')),
                ('deleted_at', models.DateTimeField(blank=True, null=True, verbose_name='Deleted at')),
                ('kind', models.CharField(choices=[('mortality', 'Died'), ('cull', 'Culled'), ('harvest',
                    'Harvested'), ('adjustment', 'Count adjusted')], max_length=10, verbose_name='Recorded as')),
                ('cause', models.CharField(max_length=20, verbose_name='Cause')),
                ('basis', models.CharField(blank=True, max_length=500, verbose_name='Why this category')),
                ('category', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                    related_name='causes', to='reports.losscategory', verbose_name='The authority’s category')),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                    related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Created by')),
                ('deleted_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                    related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Deleted by')),
                ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                    related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Updated by')),
            ],
            options={
                'verbose_name': 'cause of loss',
                'verbose_name_plural': 'causes of loss',
                'db_table': 'regulatory_loss_placements',
                'ordering': ['kind', 'cause'],
            },
        ),
        migrations.AddConstraint(
            model_name='losscategory',
            constraint=models.UniqueConstraint(condition=models.Q(('is_deleted', False)), fields=('kind', 'name'),
                name='uq_loss_categories_live',
                violation_error_message='This kind of loss has a category of this name already.'),
        ),
        migrations.AddConstraint(
            model_name='losscategory',
            constraint=models.CheckConstraint(condition=models.Q(('kind__in', ['mortality', 'cull', 'escape',
                'reject'])), name='chk_loss_categories_kind'),
        ),
        migrations.AddConstraint(
            model_name='lossplacement',
            constraint=models.UniqueConstraint(condition=models.Q(('is_deleted', False)), fields=('kind', 'cause'),
                name='uq_loss_placements_live', violation_error_message='This cause has a row already.'),
        ),
        migrations.AddConstraint(
            model_name='lossplacement',
            constraint=models.CheckConstraint(condition=models.Q(('kind__in', ['mortality', 'cull', 'harvest',
                'adjustment'])), name='chk_loss_placements_kind'),
        ),
        migrations.RunPython(seed, unseed),
    ]
