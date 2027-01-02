"""The texts the product writes into the farm's own rows, by where (core/seeded.py: what becomes of them). Each is read from what
writes it: a migration's constants, or the code that makes the row. A new seed with words of its own is named here; until it is,
and until each of its texts has its Norwegian and Turkish, core/tests_seeded.py fails."""
from importlib import import_module

from django.conf import settings
from django.utils import translation


def _migration(app, name):
    return import_module(f'{app}.migrations.{name}')


def words():
    from farm.water.points import DEFAULTS
    from hr import norway

    weighed = _migration('farm', '0054_weight_source_and_step_rules')
    rules = _migration('farm', '0085_bim_guide_of_2022')
    deaths = _migration('farm', '0107_mortality_limits').LIMITS
    groups = _migration('hr', '0016_working_time_groups').SEEDS
    # (affects, question): the coverage review's twelve, one worded anew while it was open, and the six of the daily losses
    asked = [*((affects, question) for name in ('0009_open_questions_listed', '0015_loss_categories')
               for _code, _authority, affects, question in _migration('reports', name).QUESTIONS),
             _migration('reports', '0017_form_on_the_authoritys_site').AFTER]
    with translation.override(settings.LANGUAGE_CODE):
        holidays = norway.names()
    return {
        'farm.WeightSource': {'name': (weighed.NAME,), 'notes': (weighed.NOTES,)},
        'farm.HandlingRule': {'note': tuple(rules.of_2022(note) for note in rules.STARTING.values())},
        'farm.MortalityLimit': {'reference': tuple(limit[-1] for limit in deaths)},
        'farm.SamplingPoint': {'name': tuple({name: None for points in DEFAULTS.values() for _kind, name in points})},
        'hr.Holiday': {'name': holidays},
        'hr.WorkingTimeGroup': {name: tuple(group[name] for group in groups) for name in ('name', 'basis')},
        'reports.OpenQuestion': {'affects': tuple(affects for affects, _question in asked),
                                 'question': tuple(question for _affects, question in asked)},
    }
