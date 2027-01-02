"""The product's own words in the activity log's names and lines, said in the reader's language.

The log is English at rest. A choice, a sentence made by `core.sentences.say` and a warning keep what they are made of or are known
by their own words; a record's name ("Harvest · T-01 · B-2026-001 · 2026-10-26") and a line of the product's ("T-01 · B-1: -100
fish, weighed 5.2 kg") are plain text, in which a person's words (a code, a feed's name, a note) stand beside the product's. So
each kind of name says here at which place a word of the product's stands and which words those are (`NAMES`), and each kind of
line which of its clauses are the product's (`LINES`), as msgids with their places. What is not one of them is shown as it was
written. Who wrote which value, and how its dates and numbers are said, is core.logwords', which asks here for the words; its
numbers are the reader's already when a clause is looked for.

core/tests_log_said.py holds the lists to the records' own names: what a name says in a language is what the record itself says."""
import functools
import re
from dataclasses import dataclass, field

from django.apps import apps
from django.db.models import Q
from django.utils import dates, formats
from django.utils.functional import Promise
from django.utils.translation import gettext, gettext_lazy as _, gettext_noop, ngettext

from .dates import read_iso
from .find import fold, matches, matching
from .text import capfirst, lower

NUMBER = r'\d[\d.,\xa0\u202f]*'
DAY = r'\d\d\.\d\d\.\d{4}'


# ---- the names of records --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Name:
    """How the name of a kind of record is put together: its parts stand between `by`, and at a place counted from the front or
    the end stands one of the words given: a choice's ('farm.StockOperation.kind'), a label, or what a function makes of the
    part (None: it is no word of the product's). `whole`: a function of the whole name instead."""
    places: dict = field(default_factory=dict)
    by: str = ' · '
    whole: object = None


def _week_or_month(text):
    """A report's period (reports.periods.Period.label): "Week 45 of 2026", "November 2026"."""
    if found := re.fullmatch(r'Week (\d+) of (\d{4})', text):
        return gettext('Week %(week)d of %(year)d') % {'week': int(found[1]), 'year': int(found[2])}
    if found := re.fullmatch(r'(\w+) (\d{4})', text):
        month = _months().get(found[1])
        first = month and read_iso(f'{found[2]}-{month:02d}-01')
        return first and formats.date_format(first, 'YEAR_MONTH_FORMAT')
    return None


@functools.cache
def _months():
    from .audit import source_language
    with source_language():
        return {str(name): number for number, name in dates.MONTHS.items()}


def _level(text):
    return re.sub(r'^level(?= \d+$)', lambda _found: gettext('level'), text) if re.fullmatch(r'level \d+', text) else None


def _control_rule(text):
    found = re.fullmatch(r'(.+) · from (\d+) fish', text)
    return found and gettext('%(form)s · from %(fish)s fish') % {
        'form': _word('farm.HealthControlRule.production_form', found[1]), 'fish': found[2]}


def _mortality_limit(text):
    found = re.fullmatch(r'(.+) · from (.+ g)', text)
    return found and gettext('%(fish)s · from %(weight)s') % {
        'fish': _word('farm.MortalityLimit.target', found[1]), 'weight': found[2]}


def _lice_rule(text):
    found = re.fullmatch(r'(.+?) · (.+) · weeks (\d+)–(\d+)', text)
    return found and gettext('%(kind)s · %(place)s · weeks %(first)s–%(last)s') % {
        'kind': _word('farm.LiceRule.kind', found[1]), 'place': _word('farm.LiceRule.area', found[2]),
        'first': found[3], 'last': found[4]}


def _point(text):
    """A sampling point, "T-01 › Middle": the name of one the product made is in every language (core.seeded)."""
    from farm.models import SamplingPoint

    from . import seeded
    owner, sign, said = text.rpartition(' › ')
    return owner + sign + seeded.words(SamplingPoint, 'name', said) if sign else None


def _template(text):
    """A card template: one the product ships has its name in every language (monitoring.cards.builtin)."""
    from monitoring.cards.builtin import BUILTINS
    return gettext(text) if text in {row[0] for row in BUILTINS.values()} else None


_TREATED = ('farm.Treatment.method', _('Not known whether any medicine was given'))
_EVENT = ('farm.HealthEvent.diagnosis', 'farm.HealthEvent.kind')
NAMES = {
    'stock operation': Name({0: ('farm.StockOperation.kind', _('Opening balance'), _('Escape'), _('Count correction'))}),
    'inventory operation': Name({0: ('inventory.InventoryOperation.kind',)}),
    'feeding record': Name({0: (_('Feeding'),)}),
    'treatment': Name({0: (_('Treatment'), _('Given before the fish came'), *_TREATED), 2: _TREATED}),
    'withdrawal floor': Name({0: (_('Treatment'), _('Given before the fish came')), 2: _TREATED}),
    'water sample': Name({0: (_('water sample'),), -2: (_point,)}),
    'sea-lice count': Name({0: (_('Sea-lice count'),)}),
    'health event': Name({0: (_('Health event'), *_EVENT), -2: _EVENT}),
    'planned harvest or transport': Name({0: ('farm.HandlingPlanItem.kind',)}),
    'handling rule': Name({0: ('farm.HandlingRule.kind',), 1: (_('every species'),)}),
    'health control rule': Name(whole=_control_rule),
    'mortality limit': Name(whole=_mortality_limit),
    'sea-lice limit': Name(whole=_lice_rule),
    'water limit': Name({1: ('farm.WaterLimit.parameter',), 2: ('farm.WaterLimit.water_type',), 3: ('farm.WaterLimit.stage',)}),
    'water freshness': Name({0: ('farm.WaterFreshness.parameter',)}),
    'regulatory report': Name({0: ('reports.Report.kind',), -1: (_week_or_month,)}),
    'closed report': Name({0: ('reports.DueClosure.kind',)}),
    'duty done': Name({0: ('reports.OutsideDutyDone.duty',)}),
    'alarm recipient rule': Name({1: (_('every site'),), 2: (_level,)}),
    'alarm severity rule': Name({0: ('alarms.SeverityPolicy.severity',)}),
    'alarm deadband': Name({0: ('alarms.ParameterDeadband.parameter',)}),
    'alarm rule': Name({0: ('sensors.AlarmRule.quantity',), 1: ('sensors.AlarmRule.kind',)}, by=': '),
    'card template rule': Name({0: (_('Every unit'), 'monitoring.CardTemplateAssignment.system_type',
                                    'monitoring.CardTemplateAssignment.kind'), 1: (_template,)}, by=': '),
    'pH window scale': Name({0: ('monitoring.PhWindowScale.water_type',)}),
    'platform settings': Name({0: (_('Platform settings'),)}),
    'scheduling settings': Name({0: (_('Shift planning settings'),)}),
}


@functools.cache
def _words(source):
    """{the English word, as it opens a name: its label} of a choice field ('app.Model.field') or of one label."""
    from .audit import source_language
    labels = ([source] if isinstance(source, Promise)
              else [label for _value, label in apps.get_model(source.rpartition('.')[0])._meta.get_field(source.rpartition('.')[2])
                    .flatchoices])
    with source_language():
        return {capfirst(str(label)) if isinstance(source, Promise) and source is _SAMPLE else str(label): label
                for label in labels if label}


# A sample's name opens with the model's own, which is written small.
_SAMPLE = NAMES['water sample'].places[0][0]


def _shown(source, word):
    """`word` in the reader's language when it is one of `source`'s, else None."""
    if callable(source) and not isinstance(source, Promise):
        return source(word)
    label = _words(source).get(word)
    return None if label is None else capfirst(str(label)) if source is _SAMPLE else str(label)


def _word(source, word):
    return _shown(source, word) or word


# A name of its day alone has no sign between: "Harvest 17.11.2026" (a stock or a store operation, a treatment).
_BEFORE_ITS_DAY = re.compile(rf'(.*?)((?: {DAY})?)', re.DOTALL)


def name(kind, text):
    """The name of a record of `kind` with the product's words in it in the reader's language."""
    made = NAMES.get(kind)
    if made is None:
        return text
    if made.whole is not None:
        return made.whole(text) or text
    parts = text.split(made.by)
    for place, sources in made.places.items():
        if -len(parts) <= place < len(parts):
            word, day = _BEFORE_ITS_DAY.fullmatch(parts[place]).groups()
            parts[place] = next((said for source in sources if (said := _shown(source, word))), word) + day
    return made.by.join(parts)


def finding(query):
    """The condition "the entry's name, as its page shows it in this language, holds `query`" for the words of `NAMES`: one typed
    alone ("hasat") or with what follows it ("Hasat · T-01"). The stored text itself is core.find.matching's."""
    found = Q()
    for kind, made in NAMES.items():
        for source in {source for sources in made.places.values() for source in sources
                       if isinstance(source, (str, Promise))}:
            for english, label in _words(source).items():
                shown = _shown(source, english)
                if shown == english:
                    continue
                if matches(query, shown):
                    found |= Q(entity_type=kind, entity_label__contains=english)
                elif fold(shown) in fold(query):
                    at = fold(query).index(fold(shown))
                    found |= Q(entity_type=kind) & matching(f'{query[:at]}{english}{query[at + len(shown):]}', 'entity_label')
    return found


# ---- the lines the product writes -------------------------------------------------------------------------------------
def _choices(*sources):
    """A pattern of the words of some choices, longest first."""
    return '|'.join(re.escape(word) for word in sorted({word for source in sources for word in _words(source)}, key=len, reverse=True))


def _said(msgid, **said_by):
    """What a clause says: `msgid` in the reader's language with the clause's own groups in it, each through its function."""
    def say(found):
        return gettext(msgid) % {name: said_by[name](value) if name in said_by else value
                                 for name, value in found.groupdict().items() if value is not None}
    return say


def _store_line(found):
    """One line of a store operation (inventory.services.describe)."""
    line = gettext('lot %(lot)s') % {'lot': found['lot']}
    if found['day']:
        line += f" ({gettext('expires %(date)s') % {'date': found['day']}})"
    line += f": {lower(_word('inventory.InventoryLine.kind', capfirst(found['what'])))} {found['amount']} {_unit(found['unit'])}"
    if found['price']:
        line += ' ' + gettext('at %(price)s') % {'price': found['price']}
    if found['number']:
        line += ', ' + gettext('prescription %(number)s') % {'number': found['number']}
    if found['site']:
        line += ', ' + gettext('ordered for %(site)s') % {'site': found['site']}
    return line


def _unit(word):
    return _word('inventory.InventoryItem.unit', word)


def _meals(found):
    return ngettext('%(meals)s meal', '%(meals)s meals', int(found['meals'])) % {'meals': found['meals']}


_LENGTH = rf'{NUMBER} (?:degree-days?|days?)'
_MARGIN = rf'{_LENGTH}(?: \+ {NUMBER} % safety margin = {_LENGTH})?'


_LASTING = rf'(?:at most |at least |{NUMBER} to )?{NUMBER} (?:days?|minutes?)'


def _length(text):
    """"150 degree-days", "7 days" (farm.water.degree_days.degree_days_text, farm.health.withdrawal), "45 minutes"."""
    count, _space, unit = text.partition(' ')
    one = 1 if count == '1' else 2
    if unit.startswith('minute'):
        return ngettext('%(count)d minute', '%(count)d minutes', int(count)) % {'count': int(count)}
    if unit.startswith('degree'):
        return ngettext('%(count)s degree-day', '%(count)s degree-days', one) % {'count': count}
    return ngettext('%(count)d day', '%(count)d days', int(count)) % {'count': int(count)}


def _margin(text):
    found = re.fullmatch(rf'({_LENGTH}) \+ ({NUMBER}) % safety margin = ({_LENGTH})', text)
    return _length(text) if found is None else gettext('%(label)s + %(margin)s %% safety margin = %(used)s') % {
        'label': _length(found[1]), 'margin': found[2], 'used': _length(found[3])}


def _stated(found):
    """The dose and the length a withdrawal's product text is stated for (farm.health.product_text.text_of)."""
    said = []
    if found['dose']:
        said.append(gettext('at most %(dose)s') % {
            'dose': f"{found['dose']} {_word('farm.MedicineWithdrawal.dose_unit', found['unit'])}"})
    if found['length']:
        bound, count = re.fullmatch(rf'(at most |at least |{NUMBER} to )?(.*)', found['length']).groups()
        length = _length(count)
        if bound in ('at most ', 'at least '):
            length = (gettext('at most %(length)s') if bound == 'at most ' else gettext('at least %(length)s')) % {'length': length}
        elif bound:
            length = gettext('%(least)s to %(length)s') % {'least': bound.partition(' ')[0], 'length': length}
        said.append(gettext('for %(length)s') % {'length': length})
    return ' '.join(said)


def _withdrawal(found):
    """A withdrawal's rule (farm.health.withdrawal.Rule.text) and where it is from (farm.resources.medicine)."""
    rule = _margin(found['first'])
    if found['second']:
        rule = gettext('%(degrees)s or %(days)s, whichever ends later') % {'degrees': rule, 'days': _margin(found['second'])}
    if found['least']:
        rule = gettext('%(rule)s (set by the vet: at least %(least)s)') % {'rule': rule, 'least': _length(found['least'])}
    elif found['vet']:
        rule = gettext('%(rule)s (set by the vet)') % {'rule': rule}
    if found['product']:
        rule = gettext('%(withdrawal)s, from the product text') % {'withdrawal': rule}
    stated = _stated(found)
    return gettext('%(withdrawal)s, given %(dose)s') % {'withdrawal': rule, 'dose': stated} if stated else rule


_END, _MORE = r'(?=;|$)', r'(?=[,;]|$)'
_MOMENT = rf'{DAY}(?: \d\d:\d\d(?: ?[+-]\d\d:\d\d)?)?'


@functools.cache
def _lines():
    """{a label of core.logwords.LINES: its clauses, (pattern, what it says)}, in the order they are looked for."""
    from farm.models.stock import REASONS
    reasons = {}
    from .audit import source_language
    with source_language():
        for choices in REASONS.values():
            reasons.update({str(label): label for _value, label in choices.choices})
    reason = '|'.join(re.escape(word) for word in sorted(reasons, key=len, reverse=True))
    span = (rf'(?P<first>{_MOMENT}) to (?P<last>{_MOMENT})(?=\))', _said(gettext_noop('%(first)s to %(last)s')))
    return {label: tuple((re.compile(pattern, re.MULTILINE), say) for pattern, say in clauses) for label, clauses in {
        'Stock lines': (
            (rf'(?<=: )(?P<count>[+-]\d+) fish at (?P<grams>{NUMBER}) g{_MORE}', _said(gettext_noop('%(count)s fish at %(grams)s g'))),
            (rf'(?<=: )(?P<count>[+-]\d+) fish{_MORE}', _said(gettext_noop('%(count)s fish'))),
            (rf'(?<=: )weighed, average (?P<grams>{NUMBER}) g \((?P<count>\d+) fish, (?P<kilos>{NUMBER}) kg\)'
             rf'(?:, by (?P<source>[^;]+))?{_END}', _weighed),
            (rf'(?<=: )weighed, average (?P<grams>{NUMBER}) g(?:, by (?P<source>[^;]+))?{_END}', _weighed),
            (rf'(?<=, )(?P<word>{reason})(?=, weighed {NUMBER} kg|;|$)',
             lambda found: str(reasons[found['word']])),
            (rf'(?<=, )weighed (?P<kilos>{NUMBER}) kg{_END}', _said(gettext_noop('weighed %(kilos)s kg')))),
        'Lines': ((rf'(?<= · )lot (?P<lot>[^;]*?)(?: \(expires (?P<day>{DAY})\))?: '
                   rf'(?P<what>{lower(_choices("inventory.InventoryLine.kind"), "en")}) (?P<amount>[+-]?{NUMBER}) '
                   rf'(?P<unit>{_choices("inventory.InventoryItem.unit")})(?: at (?P<price>{NUMBER} [A-Z]{{3}}))?'
                   rf'(?:, prescription (?P<number>[^;]*?))?(?:, ordered for (?P<site>[^;]*))?{_END}', _store_line),),
        'Feeding table': (
            (rf'(?<=, )(?P<meals>\d+) meals{_MORE}', _meals),
            (rf'(?<=, )uneaten (?P<percent>{NUMBER}) %{_MORE}', _said(gettext_noop('uneaten %(percent)s %%'))),
            (rf'(?<=, )mortality (?P<percent>{NUMBER}) % a month(?=;)', _said(gettext_noop('mortality %(percent)s %% a month'))),
            (rf'(?<=[;,] )(?P<degrees>-?{NUMBER}) °C (?P<percent>{NUMBER}) %(?=,|$)',
             _said(gettext_noop('%(degrees)s °C %(percent)s %%')))),
        'Feed calibrations': ((rf'(?:(?<=^)|(?<=; ))(?P<size>{NUMBER} mm[^;]*?): (?P<grams>{NUMBER}) g per shot, silo '
                               rf'(?P<silo>{NUMBER}) kg(?=;| \(|$)',
                               _said(gettext_noop('%(size)s: %(grams)s g per shot, silo %(silo)s kg'))),),
        'Reorder levels': ((rf'(?<=: )(?P<count>{NUMBER}) units{_END}', lambda found: f"{found['count']} {_unit('units')}"),),
        'Withdrawal': (
            (r'(?:(?<=^)|(?<=; ))Every species(?=: )', lambda found: gettext('Every species')),
            (rf'(?<=: )(?P<first>{_MARGIN})(?: or (?P<second>{_MARGIN}), whichever ends later)?'
             rf'(?P<vet> \(set by the vet(?:: at least (?P<least>{_LENGTH}))?\))?(?P<product>, from the product text)?'
             rf'(?:, given (?=at most |for )(?:at most (?P<dose>{NUMBER}) (?P<unit>{_choices("farm.MedicineWithdrawal.dose_unit")}))? ?'
             rf'(?:for (?P<length>{_LASTING}))?)?(?=;| \(|$)',
             _withdrawal)),
        'Suitable for': (
            (rf'(?<=: )(?P<stage>{_choices("farm.FeedSuitability.growth_stage")})(?=[,;]| \(|$)',
             lambda found: _word('farm.FeedSuitability.growth_stage', found['stage'])),
            (rf'(?<=, )from (?P<weight>{NUMBER}) g(?=;| \(|$)', _said('from %(weight)s g')),
            (rf'(?<=, )up to (?P<weight>{NUMBER}) g(?=;| \(|$)', _said('up to %(weight)s g'))),
        'Places': (span,),
        'Team': (
            (rf'(?<= \()(?P<role>{_choices("experiments.Member.role")})(?=, (?:from |until )?{DAY}|\)(?:;|$))',
             lambda found: _word('experiments.Member.role', found['role'])),
            (rf'(?<=, )from (?P<date>{_MOMENT})(?=\))', _said('from %(date)s')),
            (rf'(?<=, )until (?P<date>{_MOMENT})(?=\))', _said('until %(date)s')),
            span),
    }.items()}


def _weighed(found):
    """A weighing's line (farm.stock.services)."""
    line = gettext('weighed, average %(grams)s g') % {'grams': found['grams']}
    sample = found.groupdict()
    if 'count' in sample:
        line += f" ({gettext('%(count)s fish, %(kilos)s kg') % {'count': found['count'], 'kilos': found['kilos']}})"
    return line + (', ' + gettext('by %(source)s') % {'source': found['source']} if found['source'] else '')


def line(label, text):
    """A line of the product's under `label`, its numbers and dates in the reader's writing already, with the product's clauses in
    the reader's language."""
    for pattern, say in _lines().get(label, ()):
        text = pattern.sub(say, text)
    return text
