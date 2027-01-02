"""Who wrote a word of the activity log: the one place that says it, for the values no field is behind and for the names of
the entries. What a person typed is shown as they typed it, always; only what the product itself wrote, in English with an ISO
date and a point before the decimals, is shown the way the reader's language writes dates and numbers.

Which of the two a value is, is known and never guessed from how it looks: "1.250 kg, 2026-11-11" is a reason somebody
typed, or a count the store wrote. A value with a field behind its label is its field's (core.audit.spoken). A label without
one stands in one of the lists below, and a new one that stands in none fails in every test run (`Undecided`: core.audit.decided asks
it of every entry written), so it is decided when it is written and not fallen into. An entry of before
holds its label alone, so the label is enough. A label no list knows (one a version of before wrote) is as typed.

A sentence of the product has a person's words inside it (a feed's name, a lot's number, a note, a reason). So a list's own
pattern says where its dates and numbers stand, each a group of it, and nothing else of the sentence is touched (the product's
words in a name or a line are then said in the reader's language: core.logsaid); a warning or a
question a person went on past is known by its own words (`ASKED`), and its numbers by the names the code gives them. Its days
are dd.mm.yyyy already, and it keeps the decimals it was said with: the log says what the person was shown."""
import functools
import re

from . import logsaid, numbers
from .dates import iso_said

# ---- the parts the product writes -------------------------------------------------------------------------------------
_CLOCK = r'[ T]\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?: ?(?:[+-]\d\d:\d\d|Z))?'
DAY = rf'(\d{{4}}-\d\d-\d\d(?:{_CLOCK})?)'
NUMBER = r'(\d+(?:,\d{3})*(?:\.\d+)?)'
SIGNED = r'(-?\d+(?:\.\d+)?)'
SHOWN_DAY = r'\d\d\.\d\d\.\d{4}'
# What the store counts in and a price's currency; held against the code by core/tests_log_numbers.py.
UNIT = r'(?:kg|L|units)'
CURRENCY = '[A-Z]{3}'

# ---- a person's own words: as typed ------------------------------------------------------------------------------------
TYPED = {
    'Reason', 'Reason for voiding', 'Reason for lifting', 'Reason it left', 'Reason it ended', 'Why', 'Why it is closed',
    'Why it is corrected', 'Why it is switched off', 'Instruction', 'Carried out by', 'Mattilsynet’s permission',
    'Receipt or reference', 'Note', 'Checklist', 'Contacts', 'Channel name', 'Stored file', 'Copy of the prescription',
    # the product's frame around a person's words: "Placed by hand: <why>", "Cold (8); 2 replicates"
    'Allocation', 'Design',
}

# ---- the product's words with no ISO date and no number of it to turn: names, codes, counts, choices ---------------------
AS_SAID = {
    'Count correction far above the book acknowledged', 'Not ready when filed', 'Open questions acknowledged', 'Warnings',
    'Paperwork warnings acknowledged', 'Moved although a listed disease is suspected or confirmed',
    'Moved although an infectious disease is open in the unit',
    'Closed days left as they are', 'What', 'What was out of step',
    # names and places
    'Bound to', 'Location', 'Site', 'Slaughter facility', 'Systems', 'Units', 'Units of reduced capacity', 'Members', 'Owners',
    'Users', 'Do not see it', 'Recipient', 'Sent to', 'Link sent to', 'Copied from', 'Placement', 'Alarm rule', 'Device', 'App',
    'Time zone', 'Treatments', 'Resistance suspicions', 'Layout',
    # whether a course goes on where its fish were moved (farm/health/courses.py): its days as shown, and who said they go on
    'Course under way',
    # choices, counts and other whole values
    'Status', 'Type', 'Kind', 'Severity', 'Channel', 'Level', 'Duty', 'Report', 'Language', 'Permissions', 'Who may read it',
    'Invitation', 'Changed', 'Changed in the document', 'Erased on request', 'Secret', 'Resolved', 'Through', 'Year',
    'It was entered wrongly', 'Moved on', 'Happened at', 'Delay', 'Content hash', 'Filed before the period ended',
    'Rows repaired', 'Probe days written', 'Probe days that count', 'Messages lost, acknowledged up to',
    'Acknowledged before', 'Fresh for (seconds)',
}
# "Bound to (PH)": a device's move names each channel it moved.
AS_SAID_STARTS = ('Bound to (',)

# ---- one date or moment ------------------------------------------------------------------------------------------------
DAYS = {'Measured at', 'Opened at', 'Cleared at', 'Snoozed until', 'Ended at', 'Listened to until', 'Not before', 'Day',
        'First day', 'Last day', 'Stocked on', 'Done on', 'Period', 'The days counted give'}

# ---- one number -------------------------------------------------------------------------------------------------------
NUMBERS = {'Mean (°C)'}

# ---- another record's name ({label: its kind}; None: of the entry's own kind) -------------------------------------------
RECORDS = {'Entered again in place of': None, 'Recorded as': 'stock operation', 'Stock operation': 'stock operation',
           'Voided stock operation': 'stock operation', 'Operation': 'inventory operation', 'Treatment': 'treatment'}


def _patterns(*patterns):
    return tuple(re.compile(pattern, re.MULTILINE) for pattern in patterns)


_RULE = rf'{NUMBER} (?:degree-days?|days?)'
_WITH_MARGIN = rf'{_RULE}(?: \+ {NUMBER} % safety margin = {_RULE})?'

# ---- the product's own lines: where its dates and numbers stand --------------------------------------------------------
LINES = {
    # "TS-01 · Starter (F-1) · lot TL-1 (expires 2026-12-13): delivered +500 kg at 12.5 NOK, prescription 77"
    'Lines': _patterns(rf' · lot [^;]*?(?: \(expires {DAY}\))?: [a-z ]+ [+-]?{NUMBER} {UNIT}(?: at {NUMBER} {CURRENCY})?(?=[,;]|$)'),
    # "T-01 · B-2026-001: -100 fish at 250 g, large, weighed 25.2 kg", "...: weighed, average 250 g (30 fish, 7.5 kg)"
    'Stock lines': _patterns(rf': [+-]\d+ fish at {NUMBER} g(?=[,;]|$)', rf', weighed {NUMBER} kg(?=;|$)',
                             rf': weighed, average {NUMBER} g(?: \(\d+ fish, {NUMBER} kg\))?(?=[,;]|$)'),
    # "0–100 g: F-1, 4 meals, FCR 1.05, uneaten 2.5 %, mortality 0.5 % a month; 8 °C 1.1 %, 12 °C 1.3 %"
    'Feeding table': _patterns(rf'^{NUMBER}–(?:{NUMBER}|…) g: ', rf', FCR {NUMBER}(?=[,;])', rf', uneaten {NUMBER} %(?=[,;])',
                               rf', mortality {NUMBER} % a month(?=;)', rf'[;,] {SIGNED} °C {NUMBER} %(?=,|$)'),
    'Points': _patterns(rf'(?:^|; ){NUMBER} g {SIGNED} °C(?=;|$)'),
    'Calibrations': _patterns(rf'(?:^|; ){DAY} UTC: × {SIGNED} \+ {SIGNED}'),
    'Feed calibrations': _patterns(rf'(?:^|; ){NUMBER} mm[^;]*?: {NUMBER} g per shot, silo {NUMBER} kg(?=;| \(|$)'),
    'Reorder levels': _patterns(rf': {NUMBER} {UNIT}(?=;|$)'),
    # "Atlantic salmon: 150 degree-days + 20 % safety margin = 180 degree-days or 7 days, whichever ends later (SPC 2024)"
    'Withdrawal': _patterns(rf'(?:^|; )[^:;]+: {_WITH_MARGIN}(?: or {_WITH_MARGIN})?'
                            rf'(?:, whichever ends later)?(?: \(set by the vet: at least {_RULE}\))?',
                            rf', given at most {NUMBER} m'),
    # "Atlantic salmon (SAL): Smolt, 50–150 g (in fresh water)"
    'Suitable for': _patterns(rf'(?:^|; )[^:;]+: (?:[^;]*?, )?(?:{NUMBER}–{NUMBER}|from {NUMBER}|up to {NUMBER}) g(?=;| \(|$)'),
    'Sensitivity tests': _patterns(rf'(?:^|; ){DAY}(?= · )'),
    # "High R1: T-01, T-02 (2026-10-26 to 2026-11-02) (whole: S-1 (2026-10-26 to 2026-10-30))"
    'Places': _patterns(rf'(?:: |, )[^(),:]+ \({DAY} to {DAY}\)'),
    # "kari: water until 2027-03-31 (<why>)", "Ola Berg (Student, 2026-12-01 09:00+00:00 to 2027-03-31 22:00+00:00)"
    'Shares': _patterns(rf'(?:^|; )[^:;]+: [^:;(]+ until {DAY}(?= \()'),
    'Team': _patterns(rf'(?:^|; )[^;()]+ \([^;(),]+, (?:from |until )?{DAY}(?: to {DAY})?\)(?=;|$)'),
    'Limit removed': _patterns(rf'\) by \S+ {DAY}$'),
}

# ---- the warnings and the questions a person went on past ---------------------------------------------------------------
GONE_PAST = {'Handling warnings acknowledged', 'Withdrawal warnings acknowledged', 'Warnings acknowledged', 'Limits gone past',
             'Unusual figures confirmed', 'Planned for more than expected in the unit', 'Late result',
             # said by the program itself: a harvest it found inside a withdrawal, and what the records knew of a treatment's effect
             'Found inside a medicine withdrawal', 'What the records said then', 'Withdrawal worked out',
             'Fed although the water said do not feed'}
_TICK = 'Tick the box below to go on anyway.'
_CAGE = '(akvakulturdriftsforskriften § 25; a slaughter cage is not bound by it). ' + _TICK
_MTB = '(MTB, akvakulturdriftsforskriften § 47). ' + _TICK
_FISH = 'Check the weight, the number of fish and the unit.'
_GRADED = 'Check the weights and the numbers of fish.'
_LATER = 'superseded by %(newer)s on %(newer_time)s'
# {the sentence as the code has it, its msgid: which of its places the product fills with an amount}: the others are names, places
# and days. A sentence that is not here, or was worded otherwise when it was said, stays as it was said. Held against the
# code's own sentences by core/tests_log_numbers.py.
ASKED = {
    # a fast too short (farm/handling/check.py), and how its degree-days were counted (farm/water/degree_days.py)
    'Last fed %(moment)s, %(fasted)s before %(day)s: the %(kind)s rule asks for %(asked)s.': 'fasted asked',
    'Fed on the day of the handling itself (%(at)s): no fast before %(day)s; the %(kind)s rule asks for %(asked)s.': 'asked',
    'The fish were last fed inside confidential work that is not shared with you: the %(kind)s rule asks for %(asked)s.': 'asked',
    '%(count)d day without a measured water temperature is counted at the assumed %(temperature)s °C (the species’ setting in '
    'Reference data).': 'temperature',
    '%(count)d days without a measured water temperature are counted at the assumed %(temperature)s °C (the species’ setting in '
    'Reference data).': 'temperature',
    # an amount of medicine far from its dose (farm/health/dose.py)
    'With this, %(amount)s of %(medicine)s is taken for the treatment: %(percent)s %% above the %(given)s its dose gives '
    '(%(basis)s; asked above %(limit)s %%). Check the quantity, the dose and their units.': 'amount percent given basis limit',
    '%(amount)s of %(medicine)s is %(percent)s %% above the %(given)s its dose gives (%(basis)s; asked above %(limit)s %%). '
    'Check the amount, the dose and their units.': 'amount percent given basis limit',
    '%(amount)s of %(medicine)s is %(percent)s %% below the %(given)s its dose gives (%(basis)s; asked above %(limit)s %%). '
    'Check the amount, the dose and their units.': 'amount percent given basis limit',
    # water that said do not feed (farm/feeding/meal_water.py)
    'Do not feed: %(label)s %(value)s, critical below %(bound)s (%(age)s ago).': 'value bound',
    'Do not feed: %(label)s %(value)s, critical above %(bound)s (%(age)s ago).': 'value bound',
    # a weight or a number of fish that looks typed wrong (farm/stock/unusual.py)
    '%(count)s fish is %(percent)s %% of the %(book)s fish of %(batch)s in %(unit)s on %(date)s (asked above %(limit)s %%). '
    'Check the number and the unit.': 'count percent book limit',
    'A sample of %(count)s fish is more than the %(book)s fish of %(batch)s in %(unit)s on %(date)s. Check the number of fish '
    'weighed and the unit.': 'count book',
    'A lot of %(count)s fish of %(batch)s was entered at %(grams)s g. The largest %(count)s of %(book)s fish that average '
    '%(mean)s g would average %(most)s g at most, where weights spread by %(limit)s %%. Check the weight and the number of '
    'fish of that lot.': 'count grams book mean most limit',
    **{f'{what} %(grams)s g {than} the %(expected)s g estimated for %(batch)s in %(unit)s on %(date)s (asked above %(limit)s '
       f'%%). {check}': 'grams percent expected limit'
       for what, join, check in (('An average of', 'is', _FISH),
                                 ('The graded fish and those that stay average', 'together,', _GRADED))
       for than in (f'{join} %(percent)s %% above', f'{join} %(percent)s %% below')},
    'The same is recorded already: %(operation)s of %(date)s, %(count)s fish, %(units)s, by %(name)s %(moment)s. If these are '
    'the same fish, do not save this.': 'count',
    # a water value far from the last one (farm/water/unusual.py), and a result that came late (farm/water/messages.py)
    '%(label)s %(value)s at %(point)s is more than %(limit)s from the last one: check the value, its unit and the point.':
        'value limit',
    '%(label)s %(value)s at %(point)s: the last one, of %(time)s, was %(last)s. A change of more than %(limit)s is asked about: '
    'check the value, its unit and the point.': 'value last limit',
    '%(label)s at %(point)s: %(value)s is below %(limit)s, under which a value is asked about: check the value and its unit.': 'value limit',
    'Is it %(value)s mg/L as CaCO₃, or %(value)s mmol/L (meq/L), which is %(converted)s mg/L?': 'value converted',
    f'Late result: %(status)s %(value)s at %(point)s on %(time)s, {_LATER}.': 'value newer',
    f'Earlier result: %(status)s %(value)s at %(point)s on %(time)s, {_LATER}.': 'value newer',
    f'Superseded result: %(status)s %(value)s at %(point)s on %(time)s, {_LATER}; whether it was entered late could not be '
    'checked.': 'value newer',
    'Result of %(time)s: %(status)s %(value)s at %(point)s, still counted until %(until)s; the analyser reads %(newer)s on '
    '%(newer_time)s.': 'value newer',
    # a limit of a unit, a system or a site (farm/stock/services.py)
    '%(unit)s would hold %(species)s of very different sizes on %(date)s: %(heavy_batch)s at %(heavy)s and %(light_batch)s at '
    '%(light)s, %(ratio)s times as heavy, above the limit of %(limit)s (Setup › Species). Tick the box below to put them '
    'together anyway.': 'heavy light ratio limit',
    '%(unit)s would hold an estimated %(kilos)s kg on %(date)s (%(anchor)s and the growth since), %(percent)s %% of its max '
    'biomass (%(max)s kg at %(density)s kg/m³). Tick the box below to stock it anyway.': 'kilos percent max density',
    '%(unit)s would hold %(kilos)s kg on %(date)s, %(percent)s %% of its max biomass (%(max)s kg at %(density)s kg/m³). Tick the '
    'box below to stock it anyway.': 'kilos percent max density',
    f'%(unit)s would hold an estimated %(density)s kg/m³ on %(date)s, above the %(max)s kg/m³ salmon and rainbow trout may stand '
    f'at in an open cage {_CAGE}': 'density max',
    f'%(unit)s would hold %(density)s kg/m³ on %(date)s, above the %(max)s kg/m³ salmon and rainbow trout may stand at in an '
    f'open cage {_CAGE}': 'density max',
    '%(unit)s would hold %(fish)s fish on %(date)s, above the %(most)s fish one unit at sea may hold '
    f'(akvakulturdriftsforskriften § 47a). {_TICK}': 'fish most',
    f'%(name)s would hold an estimated %(kilos)s kg on %(date)s, above the %(max)s kg its permits allow at any time {_MTB}':
        'kilos max',
    f'%(name)s would hold %(kilos)s kg on %(date)s, above the %(max)s kg its permits allow at any time {_MTB}': 'kilos max',
    f'System %(system)s would hold an estimated %(kilos)s kg on %(date)s, above its max biomass of %(max)s kg. {_TICK}':
        'kilos max',
    f'System %(system)s would hold %(kilos)s kg on %(date)s, above its max biomass of %(max)s kg. {_TICK}': 'kilos max',
    # a plan for more than the unit is expected to have (farm/harvest/enough.py)
    'The plan is for %(asked)s fish; %(unit)s is expected to have %(left)s fish of %(batch)s for it on %(date)s.': 'asked left',
    'The plan is for %(asked)s; %(unit)s is expected to have %(left)s of %(batch)s for it on %(date)s: %(fish)s fish at an '
    'estimated %(weight)s (%(measured)s).': 'asked left fish weight',
    'In the book now: %(book)s fish; planned to arrive: %(arriving)s; in the unit’s other open plans: %(leaving)s.':
        'book arriving leaving',
    # a harvest or a live delivery inside a withdrawal (farm/health/withdrawal.py)
    'Live delivery of %(date)s from %(unit)s (%(batch)s, %(fish)s fish to %(facility)s) lies inside this withdrawal (%(end)s): '
    'medicated fish sold alive may have been eaten.': 'fish',
    'Harvest of %(date)s from %(unit)s (%(batch)s, %(fish)s fish to %(facility)s) lies inside this withdrawal (%(end)s). It is '
    'recorded as “%(purpose)s”.': 'fish',
    'Harvest of %(date)s from %(unit)s (%(batch)s, %(fish)s fish to %(facility)s) lies inside this withdrawal (%(end)s): '
    'medicated fish may have gone to food.': 'fish',
    # the sea lice counted before and after a treatment (farm/health/effect.py)
    '%(unit)s: adult female lice per fish %(females)s on %(date)s, %(females_now)s on %(date_now)s; mobile lice %(mobile)s, '
    '%(mobile_now)s.': 'females females_now mobile mobile_now',
    '%(unit)s: %(females)s adult female and %(mobile)s mobile lice per fish on %(date)s; no count before it.': 'females mobile',
    '%(unit)s: %(females)s adult female and %(mobile)s mobile lice per fish on %(date)s; no count since it.': 'females mobile',
}

# ---- the names the product gives its records ({kind of record: where the dates and the amounts stand}): every other name is a
# person's (a feed's, a unit's, a device's) and stays as typed -------------------------------------------------------------
_DAY_LAST = rf' · {DAY}$'
NAMES = {
    'feeding record': _patterns(rf' · {DAY} · {NUMBER} kg(?= · |$)', rf' (?:{DAY}|{SHOWN_DAY}) {NUMBER} kg$'),
    'treatment': _patterns(rf' · {DAY}–{DAY}$', _DAY_LAST),
    'withdrawal floor': _patterns(rf' · {DAY}–{DAY}(?= · [^·]+$)'),
    'lot': _patterns(rf'^[^·]+ · [^·]+ · {DAY}$'),           # a lot without an expiry date ends in its own number
    'probe day': _patterns(rf' · (?:{DAY}|{SHOWN_DAY}) · #\d+: {SIGNED} °C$'),
    **dict.fromkeys(('stock operation', 'inventory operation', 'water sample', 'sea-lice count', 'health event',
                     'planned harvest or transport', 'protocol assignment', 'profile assignment', 'probe day closing',
                     'closed report'), _patterns(_DAY_LAST)),
}


class Undecided(UserWarning):
    """An entry written under a label nobody has said anything about. An error in every test run (config.test_runner)."""


@functools.cache
def specifications():
    """{the label of a specification of the equipment catalogue: the types it is of ('number', 'date', 'text', ...)}: the
    catalogue says which of them a person types as they like."""
    from farm.equipment_types import TYPES      # a catalogue of the farm's, read when the first is asked for

    from .audit import source_language
    found = {}
    with source_language():
        for kind in TYPES:
            for field in kind['specification_schema']['fields']:
                found.setdefault(str(field['label']), set()).add(field['type'])
    return found


def _specification(entity_type, label):
    """What a specification of a piece of equipment holds, when `label` is one: {'number'}, {'date'}, {'text'}, ..."""
    return specifications().get(label, set()) if entity_type == 'equipment' else set()


def is_decided(entity_type, label):
    """Whether one of the lists says who wrote the values under `label`."""
    return (label in TYPED or label in AS_SAID or label in DAYS or label in NUMBERS or label in RECORDS or label in LINES
            or label in GONE_PAST or label.startswith(AS_SAID_STARTS) or bool(_specification(entity_type, label)))


def is_named_by_nobody(entity_type, entity_label):
    """Whether the name of an entry has an ISO date or an amount as a part of it, and its kind of record is not one of those
    the product names."""
    return entity_type not in NAMES and re.search(rf'(?:^| · )(?:{DAY}|\d+\.\d+ {UNIT})(?: · |$)', entity_label) is not None


# ---- as the reader's language writes it --------------------------------------------------------------------------------
# A number of an amount: "87.0 h and 60 degree-days", "10 mg/kg × 1,250.5 kg of fish"; never a part of a date (01.12.2026).
_ANY_NUMBER = re.compile(rf'(?<![\w.,]){NUMBER}(?![.,]?\d)')


def _turned(patterns, text, as_written=False):
    """`text` with what every group of `patterns` holds (a date, a moment, a number, an amount with its unit: all of it the
    product's) said as the language says it, and every other letter as it is. `as_written`: with the decimals it was
    written with, as a line of the product says what the person was shown ("0.0 h before": LATE-43); else without the
    zeros a stored column fills them with (a name's "12.500 kg"). A whole number without a group stays."""
    def number(found):
        found = found[0]
        if not re.search('[.,]', found):
            return found
        return numbers.said(found.replace(',', ''), len(found.partition('.')[2]) if as_written else 0)

    def said(found):
        words, at = [], found.start()
        for group in range(1, found.re.groups + 1):
            if (part := found[group]) is not None:
                words += [text[at:found.start(group)],
                          iso_said(part) if re.fullmatch(DAY, part) else _ANY_NUMBER.sub(number, part)]
                at = found.end(group)
        return ''.join([*words, text[at:found.end()]])
    for pattern in patterns:
        text = pattern.sub(said, text)
    return text


@functools.cache
def _sentences():
    """The patterns of the sentences of ASKED, each amount a group. An amount starts with its digit; one that opens its sentence,
    or follows the name that does, is a number and its unit alone; whatever else stands in a sentence is the shortest text
    that fits."""
    found = []
    for sentence, amounts in ASKED.items():
        pattern = ''
        for place, words in re.findall(r'%\((\w+)\)[sd]|((?:%%|[^%])+)', sentence):
            if words:
                pattern += re.escape(words.replace('%%', '%'))
            elif place in amounts.split():
                pattern += r'(\d.*?)' if re.search(r'\w', pattern) else r'(?<![\w.,-])(\d\S*(?: \S+)?)'
            elif pattern:
                pattern += '.+?'
        found.append(re.compile(rf'{pattern}(?=\s|$)'))
    return tuple(found)


def asked(text):
    """The warnings and the questions of an entry, one or several in a row, with their amounts as the language writes them."""
    return _turned(_sentences(), text, as_written=True)


def day(value):
    """A value that is one date or moment."""
    return iso_said(value) if isinstance(value, str) else value


def clock(value):
    """A value that is one time of the day, "08:00:00": its seconds only where there are any, as its own page says it."""
    found = re.fullmatch(r'(\d\d:\d\d):00(?:\.0+)?', value) if isinstance(value, str) else None
    return found[1] if found else value


def number(value, decimals=0):
    """A value that is one decimal number, with the unit after it if it has one (an equipment's specification)."""
    found = None if isinstance(value, bool) or value is None else re.fullmatch(r'(-?\d+(?:\.\d+)?)( \S+)?', str(value))
    return f'{numbers.said(found[1], decimals)}{found[2] or ""}' if found else value


def name(entity_type, text):
    """The name of a record of the kind `entity_type` (its English name), the product's words in it in the reader's language."""
    return logsaid.name(entity_type, _turned(NAMES.get(entity_type, ()), text)) if isinstance(text, str) else text


def value(entity_type, label, stored):
    """A value under a label with no field behind it, by what the lists say of the label."""
    if label in LINES:
        return logsaid.line(label, _turned(LINES[label], stored, as_written=True)) if isinstance(stored, str) else stored
    if label in GONE_PAST:
        return asked(stored) if isinstance(stored, str) else stored
    if label in RECORDS:
        return name(RECORDS[label] or entity_type, stored)
    if label in DAYS or _specification(entity_type, label) == {'date'}:
        return day(stored)
    if label in NUMBERS or _specification(entity_type, label) == {'number'}:
        return number(stored)
    return stored
