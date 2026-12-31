"""What every report's computation shares: the result it returns, the identity the authority knows a site and a
unit by, how numbers are written into the content, and the fingerprint of the rows read.

A computation reads the records through the farm's own reads (farm/stock/read.py, farm/feeding/read.py) and never
recomputes a stock figure its own way. It returns the content (JSON-ready: codes and ids, never translated words;
decimals as text), what keeps it from being ready (problems) and what the person should know (warnings), both in the
reader's language and never frozen, and the scope it read, for the fingerprint."""
import copy
import hashlib
import json
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import EmptyResultSet
from django.db import connection, models
from django.db.models import Case, Value, When
from django.db.models.functions import Cast, Concat
from django.utils.translation import gettext as _, gettext_lazy, ngettext

from core import sealing
from farm import organisation
from farm.stock.dates import shown_date

FORMAT_VERSION = 1


@dataclass
class Result:
    """A report's computation: `content` is what is filed (and frozen when it is); `problems` keep it from being
    ready; `warnings` are worth a look; `scope` is [(label, queryset of rows read)] for the fingerprint."""
    content: dict
    problems: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    scope: list = field(default_factory=list)
    questions: list = field(default_factory=list)     # the numbers of the open questions (reports.OpenQuestion) it rests on
    # {(unit key, index in its stock): the ids of the feedings} of each count of feeding days outside the feeding table
    # in the content (basis.outside_days): what a draft says to a reader is judged by (`said_to`); never in the content
    outside: dict = field(default_factory=dict)

    @property
    def ready(self):
        return not self.problems


class OutsideWarning(str):
    """A warning that a batch's projected biomass counted feeding days outside the feeding table (8-G1): as a text,
    the system's words with the count (what the computation says, a legal figure read as the system); to a reader, its
    words through farm.feeding.read.counts_shown (`said_to`: the count only with the feeding right and none of
    `feedings` hidden from them; REVIEW-2 of core-fixes-4+5, the bf41752f check: the screen follows the person, the
    filed basis stays the system's)."""

    def __new__(cls, days, feedings):
        text = ngettext(
            'A batch’s projected biomass counts %(days)s feeding day in water outside the feeding table at the '
            'table’s nearest temperature.',
            'A batch’s projected biomass counts %(days)s feeding days in water outside the feeding table at the '
            'table’s nearest temperature.', days) % {'days': days}
        made = super().__new__(cls, text)
        made.days, made.feedings = days, frozenset(feedings)
        return made

    def said_to(self, user):
        from farm.feeding.read import counts_shown
        [counted] = counts_shown(user, self.feedings)
        return str(self) if counted else NOT_COUNTED_WARNING


def said_to(result, user):
    """The content of a DRAFT as `user` may read it (core-fixes-6a-2 B7, REVIEW-1 of core-fixes-6a L6): a count of feeding
    days outside the feeding table (basis.outside_days) is said as True ("Yes" on the page) to a reader who may not read
    every feeding it counts (farm.feeding.read.counts_shown, the one rule of every such count), as the warning says it
    without its number. A copy: what is computed, and filed, stays the system's (`result.content`). A filed report's
    content is its snapshot, the system's for everyone (the bf41752f call)."""
    if not result.outside:
        return result.content
    from farm.feeding.read import counts_shown
    keys = list(result.outside)
    shown = counts_shown(user, *(result.outside[key] for key in keys))
    if all(shown):
        return result.content
    content = copy.deepcopy(result.content)
    for (unit_key, index), counted in zip(keys, shown):
        if not counted:
            content['units'][unit_key]['stock'][index]['basis']['outside_days'] = True
    return content


NOT_COUNTED_WARNING = gettext_lazy('A batch’s projected biomass counts feed given in water outside the feeding '
                                   'table at the table’s nearest temperature.')


def note(problems, message):
    """Adds a problem or a warning once: a species without a code is named once, not once per unit."""
    if message not in problems:
        problems.append(message)


def text(value, places):
    """A decimal as the content keeps it: text with `places` decimals (half up), so it compares exactly; None stays
    None."""
    if value is None:
        return None
    return str(Decimal(value).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))


def whole(value):
    """A number as a whole number (the authorities' kilos are integers), half up; None stays None."""
    if value is None:
        return None
    return int(Decimal(value).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def unit_number(unit):
    """The unit's number in the reports: its regulatory unit ID, else its code (the authority asks that it matches
    the operations journal)."""
    return unit.regulatory_unit_id or unit.code


def taken_over(lines, units, batches, warnings):
    """The warning of every opening balance among a period's lines (farm/stock/services.py record_opening_balance): fish
    the farm already had when it started using the platform are stock, never fish stocked, and the report says where they
    came into the book. `units` and `batches` by id."""
    from farm.models import OpeningBalance
    openings = OpeningBalance.all_objects.in_bulk({line.operation_id for line in lines if line.opening})
    for line in lines:
        if line.opening:
            note(warnings, _('%(fish)d fish of %(batch)s in unit %(unit)s were taken over on %(date)s (an opening balance, '
                             'from %(document)s): they are counted as stock the farm already had, not as fish stocked.') % {
                'fish': line.count, 'batch': batches[line.batch_id].code, 'unit': unit_number(units[line.unit_id]),
                'date': shown_date(line.date), 'document': openings[line.operation_id].document})


def identity(site, problems):
    """The site as the authority knows it; what is missing goes into `problems`."""
    number = site.organisation_number            # nine digits or empty: the database holds it
    if not number:
        note(problems, _('%(site)s has no organisation number (Facility › Sites, its Reports tab).') % {'site': site})
    else:
        number_fits(number, _('Correct it on %(site)s (Facility › Sites, its Reports tab).') % {'site': site}, problems)
    if site.lokalitetsnummer is None:
        note(problems, _('%(site)s has no lokalitetsnummer (Facility › Sites).') % {'site': site})
    return {'organisation_number': number or None, 'lokalitetsnummer': site.lokalitetsnummer,
            'site': site.name, 'site_code': site.code}


def number_fits(number, where, problems):
    """An organisation number stored before its check digit was asked (LAW-24) keeps the report from being filed under a
    number nobody has; `where`: the sentence that says where to correct it."""
    if not organisation.fits(number):
        note(problems, f'{organisation.wrong(number)} {where}')


def species_code(species, problems):
    """A species' official code (FAO ASFIS, as the reports ask); missing goes into `problems`."""
    if not species.official_code:
        note(problems, _('%(species)s has no official code (Setup › Reference data › Species).') % {
            'species': species})
    return species.official_code or None


def year_class(batch, problems):
    """The batch's year class (D-14: entered per batch, no default); missing goes into `problems`, once per batch."""
    found = getattr(batch, 'year_class', None)
    if found is None:
        note(problems, _('Batch %(batch)s has no year class (Operations › Production units).') % {'batch': batch.code})
    return found


def fingerprint(scope):
    """A hash of what the scope's querysets return now: each row's id, version and deleted flag where it has them.
    Re-run on read, it changes when a row the report read is voided, edited or added (a backdated record), or when
    a unit moves (OUR-05)."""
    digest = hashlib.sha256()
    with sealing.system('the regulatory report'):              # every row, whoever asks (as compute reads them)
        for label, rows in scope:
            names = [name for name in ('id', 'version', 'is_deleted') if _has(rows.model, name)]
            for row in sorted(rows.values_list(*names), key=str):
                digest.update(f'{label}:{row}\n'.encode())
    return digest.hexdigest()


def fingerprints(scopes):
    """[the `fingerprint` of each of the `scopes`], worked out by the database in one statement: a report reads its site's
    whole ledger, and nothing of it is fetched to find that it is as it was. One with rows of a table without an id is
    taken by `fingerprint`."""
    found, parts = [], []
    with sealing.system('the regulatory report'):
        for index, scope in enumerate(scopes):
            plain = all(_has(rows.model, 'id') for _label, rows in scope)
            found.append(hashlib.sha256().hexdigest() if plain else fingerprint(scope))
            parts += [_as_text(index, part, label, rows) for part, (label, rows) in enumerate(scope)] if plain else []
        try:
            sql, params = parts[0].union(*parts[1:], all=True).order_by().query.sql_with_params() if parts else ('', ())
        except EmptyResultSet:                                 # none of them can have a row
            sql = ''
        if sql:
            with connection.cursor() as cursor:
                cursor.execute(f"""SELECT said.scope, encode(sha256(convert_to(
                    string_agg(said.line, '' ORDER BY said.part, said.line COLLATE "C"), 'UTF8')), 'hex')
                    FROM ({sql}) AS said(scope, part, line) GROUP BY said.scope""", params)
                for index, digest in cursor.fetchall():
                    found[index] = digest
    return found


def _as_text(index, part, label, rows):
    """The rows as the lines `fingerprint` takes them in, written by the database: "units:(UUID('…'), 3, False)\\n"."""
    uuid = isinstance(rows.model._meta.get_field('id'), models.UUIDField)
    said = [Value(f"{label}:(UUID('" if uuid else f'{label}:('), Cast('id', models.TextField()), Value("')" if uuid else '')]
    more = [Cast('version', models.TextField())] if _has(rows.model, 'version') else []
    if _has(rows.model, 'is_deleted'):
        more.append(Case(When(is_deleted=True, then=Value('True')), default=Value('False')))
    for value in more:
        said += [Value(', '), value]
    said.append(Value(')\n' if more else ',)\n'))                                    # a tuple of one
    return rows.order_by().annotate(_scope=Value(index), _part=Value(part), _line=Concat(
        *said, output_field=models.TextField())).values_list('_scope', '_part', '_line')


def _has(model, name):
    return any(field.attname == name or field.name == name for field in model._meta.concrete_fields)


def content_hash(content):
    """The content's SHA-256, over its JSON with sorted keys: the hash the filing's log entry carries."""
    return hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def flatten(value, path=''):
    """{path: leaf} of a content, for comparing two: dicts by key, lists by position."""
    if isinstance(value, dict):
        found = {}
        for key, item in value.items():
            found.update(flatten(item, f'{path}/{key}'))
        return found
    if isinstance(value, list):
        found = {}
        for index, item in enumerate(value):
            found.update(flatten(item, f'{path}/{index}'))
        return found if value else {path: []}
    return {path: value}
