"""A sealed experiment does not exist for the people who may not see it: the route walk.

Every route of the project (its URL patterns, the admin's aside), every method a page answers, as people who are not in
X's team and hold no share of it: HR, an unrelated researcher, a student, staff who may read every farm page. Each route
that takes a record is tried with the id of every record of X and on its cells (world.sealed_ids) and with an id no
record has: the two answers are the same, and neither carries the canary. Each list is read plain and with every filter
set to a sealed record and a search for the canary. A POST to a sealed record changes nothing and writes no log row.

The non-interference test reads every list as an outsider before X exists (world B) and after (world A): the pages are
the same, so nothing on them (a count, a total, a choice, a tile) tells that X is there. Its world has a feed plan with
rows (world.build_feed), whose file and feed-at-a-site pages and files it reads too: X eating nothing changes no byte of
them; X eating changes the feed plan's kilos and its one anonymous line, as the owner decided (KILOS_ONLY), and nothing
else."""
import csv
import io
import json
import re
import uuid
from dataclasses import dataclass
from functools import cache
from itertools import product
from unittest import mock

from django.core.serializers.json import DjangoJSONEncoder
from django.test import Client, TestCase
from django.urls import URLResolver, get_resolver, reverse
from django.urls.converters import IntConverter, UUIDConverter
from django.utils import timezone

from core.crud import Resource
from core.models import AuditLog
from core.testing import CLOCK

from . import world

RANDOM_UUID = str(uuid.UUID(int=0xFEED))
RANDOM_INT = '987654321'
# Query parameters the lists filter by: each is set to a sealed record of the kind it names.
FILTERS = {'unit': 'farm.Tank', 'tank': 'farm.Tank', 'units': 'farm.Tank', 'system': 'farm.System',
           'point': 'farm.SamplingPoint', 'batch': 'farm.Batch', 'channel': 'sensors.Channel',
           'experiment': 'experiments.Experiment', 'task': 'tasks.Task', 'event': 'farm.HealthEvent',
           'treatment': 'farm.Treatment', 'loaded': 'farm.Tank'}
# Arguments that name a record of another kind than the route's tab (an experiment's placement).
ARGUMENTS = {'placement': 'experiments.ReplicateUnit'}
# The record the `pk` of a route outside a tab names. A route in neither list is tried with every sealed record.
ROUTE_RECORDS = {
    **{f'farm:stock_{kind}': 'farm.Tank' for kind in ('mortality', 'weighing', 'transfer', 'grading', 'cull', 'harvest',
                                                      'delivery', 'escape')},
    'farm:stock_void': 'farm.StockOperation', 'farm:stock_batch': 'farm.Batch', 'farm:feeding_record': 'farm.Tank',
    'farm:feeding_void': 'farm.FeedingRecord', 'farm:water_unit_chart': 'farm.Tank',
    'farm:water_system_chart': 'farm.System', 'farm:water_void': 'farm.WaterMeasurement',
    'farm:treatment_last_day': 'farm.Treatment', 'farm:treatment_void': 'farm.Treatment',
    'farm:healthevent_void': 'farm.HealthEvent', 'farm:lice_void': 'farm.LiceCount',
    **{f'tasks:task_{verb}': 'tasks.Task' for verb in ('start', 'complete', 'cancel', 'reopen', 'tick', 'note')},
    # Records X has none of: a document, a conversation, the store, a report, a person's leave and punch, a credential,
    # an alarm event, a dead letter, a table of the database viewer (the platform admin's only).
    **{name: None for name in (
        'password_reset_confirm', 'knowledge:document_file', 'knowledge:document_text', 'knowledge:entry_review',
        'messaging:conversation', 'messaging:post', 'messaging:poll', 'messaging:members', 'messaging:add_members',
        'messaging:remove_member', 'messaging:set_role', 'messaging:leave', 'messaging:delete_message', 'inventory:void',
        'inventory:item', 'inventory:lot', 'reports:report_submit', 'reports:report_correct', 'reports:report_export',
        'reports:report_print', 'reports:duty_undo', 'reports:due_reopen', 'hr:punch', 'hr:leaverequest_approve',
        'hr:leaverequest_reject', 'hr:leaverequest_cancel', 'hr:production_punch',
        'hr:production_leaverequest_approve', 'hr:production_leaverequest_reject', 'hr:production_leaverequest_cancel',
        'sensors:credential_rotate', 'sensors:alarm_event_acknowledge', 'sensors:dead_letter_resolve',
        'core:database_table', 'core:database_export', 'core:recorded')},
}
# The search typed into every list: the canary in lower case, so the box echoing it is not a finding while a record
# found by it (searches ignore case) is.
SEARCH = world.CANARY.lower()
# What else is new on every answer: a form's sending key and the Expires header. The clock stands still while two worlds
# are compared (`still`), so a time shown on a page and the monitoring screen's change token are compared as they are:
# the token moves only with what the person may read (review F9).
FRESH = [re.compile(rb'(name="entry_key" value=")[^"]+'), re.compile(rb'("name": "entry_key", "value": ")[^"]+'),
         re.compile(rb'(Expires: )[^\n]+')]


@dataclass(frozen=True)
class Route:
    name: str
    pattern: str
    converters: tuple      # (argument name, converter) in the order the pattern has them

    def path(self, values):
        path, rest, index = '', self.pattern, 0
        while '<' in rest:
            before, _, rest = rest.partition('<')
            _inner, _, rest = rest.partition('>')
            path += before + str(values[index])
            index += 1
        return '/' + path + rest


def routes(patterns=None, prefix='', namespace=''):
    """Every route of the project but the admin's."""
    found = []
    for item in get_resolver().url_patterns if patterns is None else patterns:
        if isinstance(item, URLResolver):
            if item.namespace == 'admin':
                continue
            inner = f'{namespace}:{item.namespace}' if namespace and item.namespace else item.namespace or namespace
            found += routes(item.url_patterns, prefix + str(item.pattern), inner)
            continue
        pattern = prefix + str(item.pattern)
        converters = getattr(item.pattern, 'converters', {})
        names = re.findall(r'<(?:[^:>]+:)?([^>]+)>', pattern)
        name = f'{namespace}:{item.name}' if namespace and item.name else (item.name or '')
        found.append(Route(name, pattern, tuple((arg, converters[arg]) for arg in names)))
    return found


@cache
def route_models():
    """{route name: model label} for the routes of a tab (core.crud.Resource), whose argument is one of its records."""
    found = {}
    for tab in Resource.registry:
        for route in tab.urls():
            if route.name:
                namespace = tab.namespace or tab.model._meta.app_label
                found[f'{namespace}:{route.name}'] = tab.model._meta.label
    return found


def content(response):
    """Everything the person receives: the body (a streamed one read out), the headers, a redirect's address."""
    body = b''.join(response.streaming_content) if response.streaming else response.content
    headers = '\n'.join(f'{key}: {value}' for key, value in response.headers.items()).encode()
    return body + b'\n' + headers


def normal(data, ids=()):
    """An answer with what differs between two renders of the same page taken out: the CSRF tokens, the
    Content-Security-Policy's nonce, what is new every answer or minute (FRESH), and the ids tried."""
    data = world.without_tokens(data)
    for fresh in FRESH:
        data = fresh.sub(rb'\1-', data)
    for value in ids:
        if len(str(value)) >= 6:          # a short number (an alarm's id 3) would be taken out of every other number
            data = data.replace(str(value).encode(), b'<id>')
    return data


class WalkCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)
        cls.sealed = world.sealed_ids(cls)

    def candidates(self, route, argument, converter):
        """The sealed ids a route's argument is tried with: the records of the kind it names (the route's own tab's for
        its `pk`), or any sealed record."""
        if argument in ARGUMENTS:
            model = ARGUMENTS[argument]
        elif route.name in ROUTE_RECORDS:
            model = ROUTE_RECORDS[route.name]
        else:
            model = route_models().get(route.name, '*')
        pools = list(self.sealed.values()) if model == '*' else [self.sealed.get(model, [])]
        wanted = int if isinstance(converter, IntConverter) else uuid.UUID if isinstance(converter, UUIDConverter) \
            else None
        if wanted is None:
            return []
        return [pk for pool in pools for pk in pool if isinstance(pk, wanted)]

    @staticmethod
    def random(converter):
        return RANDOM_INT if isinstance(converter, IntConverter) else RANDOM_UUID if isinstance(
            converter, UUIDConverter) else 'x'

    def answer(self, client, method, path, data=None):
        try:
            return getattr(client, method)(path, data or {})
        except Exception as error:    # a crash is a finding of its own: reported with the leaks
            return error

    # What the walk looks for and whether a sealed id must answer as an unknown one: an outsider meets neither X nor its
    # canary; a person holding Oversee meets X's farm facts but never its science, a grantee of X's water its shell but
    # never its design (they may open X: no comparison with an unknown id). Routes whose names start with `skip` are
    # not looked into for the canary (the regulatory reports name every unit by law, owner amendment C1).
    canary, compare, skip = world.CANARY, True, ()

    def walk(self, user, language='', look=''):
        """Every route as `user`, in `language` (their saved one) when given, in the new look (`look` 'next': the
        islands' props, core/listprops.py and the pages' own) when asked: [finding]."""
        if language:
            from core.models import Profile
            Profile.objects.update_or_create(user=user, defaults={'language': language})
        client = in_look(Client(), look)
        client.force_login(user)
        findings = []
        logged = AuditLog.objects.count()
        for route in routes():
            if not route.converters:
                queries = ['', '?q=' + SEARCH + '&' + '&'.join(
                    f'{key}={self.sealed[label][0]}' for key, label in FILTERS.items() if label in self.sealed)]
                for query in queries:
                    response = self.answer(client, 'get', route.path(()) + query)
                    findings += self.check(route, 'GET' + query[:1], response)
                continue
            pools = [self.candidates(route, arg, converter) for arg, converter in route.converters]
            randoms = [self.random(converter) for _arg, converter in route.converters]
            if not any(pools):
                continue
            unknown = {method: self.answer(client, method, route.path(randoms)) for method in ('get', 'post')}
            for values in product(*[pool or [randoms[index]] for index, pool in enumerate(pools)]):
                for method in ('get', 'post'):
                    response = self.answer(client, method, route.path(values))
                    findings += self.check(route, method.upper(), response, unknown[method], values, randoms)
        if AuditLog.objects.count() != logged:
            findings.append(f'{user}: {AuditLog.objects.count() - logged} log rows written by the walk')
        return findings

    def check(self, route, method, response, unknown=None, values=(), randoms=()):
        if isinstance(response, Exception):
            return [f'{route.name} {method} {values}: crashed {type(response).__name__}: {response}'[:300]]
        found = []
        data = content(response)
        # Looked for with the random tokens taken out: a CSRF token or a nonce can hold the three letters by chance.
        if self.canary.encode() in normal(data) and not (self.skip and route.name.startswith(self.skip)):
            data = normal(data)
            at = data.find(self.canary.encode())
            found.append(f'{route.name} {method} {response.status_code}: canary in '
                         f'…{data[max(0, at - 80):at + 40].decode(errors="replace")}…')
        if self.compare and unknown is not None and not isinstance(unknown, Exception):
            same = (response.status_code == unknown.status_code
                    and normal(data, values) == normal(content(unknown), randoms))
            if not same:
                found.append(f'{route.name} {method}: a sealed id answers {response.status_code}, an unknown one '
                             f'{unknown.status_code} (or another page)')
        return found

    def assertWalkClean(self, user, language='', look=''):
        findings = self.walk(user, language, look)
        self.assertFalse(findings, f'{len(findings)} findings as {user}:\n' + '\n'.join(findings[:150]))


def in_look(client, look):
    """`client` drawing every page in `look` ('next': the new look, kept by its cookie as a person's browser keeps it,
    core/ui.py; '': the classic look)."""
    if look:
        from core import ui
        client.cookies[ui.COOKIE] = look
    return client


class RouteWalkTests(WalkCase):
    def test_hr(self):
        self.assertWalkClean(self.hr)

    def test_an_unrelated_researcher(self):
        self.assertWalkClean(self.researcher)

    def test_a_student(self):
        self.assertWalkClean(self.student)

    def test_staff_who_read_every_farm_page(self):
        self.assertWalkClean(self.staff)

    def test_an_unrelated_researcher_in_norwegian_and_in_turkish(self):
        for language in ('nb', 'tr'):
            with self.subTest(language=language):
                self.assertWalkClean(self.researcher, language)

    def test_a_reader_of_the_regulatory_reports(self):
        reader = world.person('reports', *world.area_perms(actions=('view', 'add', 'change')))
        self.skip = ('reports:',)
        self.assertWalkClean(reader)

    def test_a_person_holding_oversee_never_meets_the_science(self):
        keeper = world.person('keeper', *world.area_perms(exclude_apps=('reports',)), 'experiments.oversee_experiment')
        self.canary, self.compare = world.SCIENCE, False
        self.assertWalkClean(keeper)

    def test_a_grantee_of_the_water_never_meets_the_design(self):
        from datetime import timedelta
        from django.utils import timezone
        from ..models import ExperimentShare
        ExperimentShare.objects.create(experiment=self.experiment, user=self.researcher, part='water', reason='Audit',
                                       valid_until=timezone.now() + timedelta(days=5))
        self.canary, self.compare = world.DESIGN, False
        self.assertWalkClean(self.researcher)


class NewLookWalkTests(WalkCase):
    """The same walk in the new look (`?ui=next`): its pages are drawn from props (core/listprops.py, the islands' and
    the pages' own builders), which must hold the seal as the classic pages do. The clock stands still: the new look's
    status strip shows the company's time, and a minute turning between a sealed id's answer and an unknown one's is
    not a finding."""

    def setUp(self):
        super().setUp()
        still = mock.patch(CLOCK, return_value=timezone.now())
        still.start()
        self.addCleanup(still.stop)

    def test_an_unrelated_researcher(self):
        self.assertWalkClean(self.researcher, look='next')

    def test_staff_who_read_every_farm_page(self):
        self.assertWalkClean(self.staff, look='next')

    def test_a_person_holding_oversee_never_meets_the_science(self):
        keeper = world.person('keeper', *world.area_perms(exclude_apps=('reports',)), 'experiments.oversee_experiment')
        self.canary, self.compare = world.SCIENCE, False
        self.assertWalkClean(keeper, look='next')


def where(before, after):
    """Where two answers first differ: the status, or the text around the first differing byte of each."""
    if not (isinstance(before, tuple) and isinstance(after, tuple)):
        return f'{before!r:.200} / {after!r:.200}'
    if before[0] != after[0]:
        return f'status {before[0]} / {after[0]}'
    first, second = before[1], after[1]
    at = next((index for index, (one, two) in enumerate(zip(first, second)) if one != two), min(len(first), len(second)))
    return (f'…{first[max(0, at - 120):at + 600].decode(errors="replace")}… / '
            f'…{second[max(0, at - 120):at + 600].decode(errors="replace")}…')


# The store's book counts every feeding, a sealed tank's too: feed drawn from the store is a stock figure, the same for
# everyone (review F5, the coordinator's decision), so the store's page tells that feed was fed.
STOCK_FIGURES = ('inventory:storage',)

# THE FEED PLAN'S ONE ALLOWANCE, the owner's decision of 2026-12-03 (plan/MVP-READY.md, OQ-3 / FP1-1): the feed of
# confidential work is a stock figure, kept in every total and chart of the feed plan, and shown to whoever is not in
# the work as one anonymous line of its kilos, with no detail ("only kilos"). So on the feed plan's pages and files
# (KILOS_ONLY), and on no other answer, X's eating may change these and nothing else (review REVIEW-3):
#   - the need and the projected stock in kilos: a row's need today and to the horizon, a day's need and stock (the
#     cells' text), a chart's drawn values and the need it says in words, the file's need_kg and projected_stock_kg;
#   - the anonymous line (the eaters' row keyed `confidential`, inventory/feed_plan_page.py eaters_section).
# Every row, day, date, status, chip, sub-line, order, notice and word, and every other figure, reads the same. Such an
# answer is compared through what it is drawn from (`Drawn`): the page's props and charts, which both looks' templates
# draw and nothing else (inventory/feed_plan.html, feed_plan_next.html), and its title; the file's rows.
KILOS_ONLY = ('inventory:feed_plan', 'inventory:feed_plan_line')
KILOS = (re.compile(r'\.cells\.(today|need|stock)\.text$'), re.compile(r'\.series\[\d+\]\.values\[\d+\]$'),
         re.compile(r'\.file\[\d+\]\.(need_kg|projected_stock_kg)$'))
KILOS_SAID = 'Need to the horizon'                          # the chart's words: [term, text]
ANONYMOUS = (re.compile(r'\.sections\[\d+\]\.rows$'), 'confidential')


@dataclass(frozen=True)
class Drawn:
    """A feed plan's answer: its status, its bytes (`normal`) and what it is drawn from (`drawn_of`)."""
    status: int
    data: bytes
    drawn: object

    def bytes(self):
        return self.status, self.data


def drawn_of(response):
    """What a feed plan's answer is drawn from, as plain data: the file's rows, or the page's title, props and charts
    (the form's CSRF token, new on every answer, taken out); None for an answer that is neither."""
    if response.get('Content-Type', '').startswith('text/csv'):
        return {'file': list(csv.DictReader(io.StringIO(response.content.decode())))}
    if response.context is None:
        return None
    found = {}
    for key in ('title', 'eyebrow', 'group', 'props', 'charts'):
        try:
            found[key] = response.context[key]
        except KeyError:
            found[key] = None
    found = json.loads(json.dumps(found, cls=DjangoJSONEncoder))
    if isinstance(found['props'], dict) and 'csrfToken' in found['props']:
        found['props']['csrfToken'] = '-'
    return found


def apart(before, after, path=''):
    """Every place `after` (the answer with X) differs from `before` (without) beyond the feed plan's allowance (KILOS,
    KILOS_SAID, ANONYMOUS): ['path: before / after']."""
    if any(rule.search(path) for rule in KILOS):
        return []
    if isinstance(before, dict) and isinstance(after, dict):
        found = [f'{path}: keys {sorted(set(before) ^ set(after))}'] if set(before) != set(after) else []
        for key in sorted(set(before) & set(after)):
            found += apart(before[key], after[key], f'{path}.{key}')
        return found
    if isinstance(before, list) and isinstance(after, list):
        rows, key = ANONYMOUS
        if rows.search(path):
            after = [row for row in after if not (isinstance(row, dict) and row.get('key') == key)]
        if len(before) != len(after):
            return [f'{path}: {len(before)} items / {len(after)}: {before!r:.600} / {after!r:.600}']
        found = []
        for index, (one, two) in enumerate(zip(before, after)):
            if path.endswith('.said') and one[:1] == two[:1] == [KILOS_SAID]:
                continue
            found += apart(one, two, f'{path}[{index}]')
        return found
    return [] if before == after else [f'{path}: {before!r:.300} / {after!r:.300}']


def kilos_apart(before, after):
    """Where two feed plan answers differ beyond its allowance: [] when their bytes are the same; else what they are
    drawn from must differ, and only as KILOS allows."""
    if before.bytes() == after.bytes():
        return []
    if before.status != after.status or before.drawn is None or after.drawn is None or before.drawn == after.drawn:
        return [where(before.bytes(), after.bytes())]
    return apart(before.drawn, after.drawn)


class NonInterferenceTests(TestCase):
    """What an outsider reads on every list is the same before X exists and after: on the feed plan's pages and files
    too (review REVIEW-3), whose world has rows (world.build_feed)."""

    def answer(self, client, name, path):
        try:
            response = client.get(path)
        except Exception as error:
            return repr(error).encode()
        if name in KILOS_ONLY:
            return Drawn(response.status_code, normal(content(response)), drawn_of(response))
        return response.status_code, normal(content(response))

    def beside(self):
        """What the guard reads besides the lists: the feed plan's file, and the page and file of each of its rows (a
        feed at a site), the rows of world B (world.build_feed)."""
        found = [('inventory:feed_plan', reverse('inventory:feed_plan') + '?format=csv')]
        for feed in (self.plan_feed, self.spare_feed):
            page = reverse('inventory:feed_plan_line', args=[self.site.pk, feed.pk])
            found += [('inventory:feed_plan_line', page), ('inventory:feed_plan_line', page + '?format=csv')]
        return found

    def lists(self, user, look=''):
        client = in_look(Client(), look)
        client.force_login(user)
        pages = {}
        for route in routes():
            if route.converters:
                continue
            pages[route.name] = self.answer(client, route.name, route.path(()))
        for name, path in self.beside():
            pages[f'{name} {path}'] = self.answer(client, name, path)
        return pages

    def read(self):
        looks = ('', 'next')                        # the classic look and the new one (`?ui=next`)
        return {f'{look}:{name}': page for look in looks for name, page in self.lists(self.researcher, look).items()}

    def differences(self, without, with_x, kilos=False):
        """Every answer `with_x` gives otherwise than `without`, all its places for a feed plan's answer: beside
        STOCK_FIGURES, the same bytes, or, with `kilos`, the feed plan's allowance (KILOS)."""
        found = []
        for name in sorted(without):
            if name.partition(':')[2] in STOCK_FIGURES:
                continue
            before, after = without[name], with_x.get(name)
            if isinstance(before, Drawn) and isinstance(after, Drawn):
                places = kilos_apart(before, after) if kilos else (
                    [] if before.bytes() == after.bytes() else [where(before.bytes(), after.bytes())])
                found += [f'{name}: {place}' for place in places]
            elif before != after:
                found.append(f'{name}: {where(before, after)}')
        return found

    def test_every_list_reads_the_same_with_and_without_x(self):
        from inventory import feed_plan
        still = mock.patch(CLOCK, return_value=timezone.now())
        still.start()
        self.addCleanup(still.stop)
        world.build_open(self)
        world.build_feed(self)
        without = self.read()
        rows = without[':inventory:feed_plan'].drawn['props']['table']['rows']
        self.assertEqual(len(rows), 2, 'the feed plan has its two rows')
        # X, its batches without a protocol: their plans stop today and eat nothing, so no kilo of X is anywhere and
        # every answer reads the same byte for byte, the feed plan's too.
        world.build_sealed(self, mixed=False)       # (a mixed batch's open line is the open tank's history: shown)
        stopped = self.read()
        with self.subTest('X eating nothing'):
            found = self.differences(without, stopped)
            self.assertFalse(found, f'{len(found)} differences with X eating nothing:\n' + '\n'.join(found))
        # X's first tank eats the plan feed, its second's plan still stops: only the feed plan's kilos differ (KILOS).
        world.build_sealed_feed(self)
        eating = self.read()
        stays = {stay.batch.pk: stay for stay in feed_plan.need().stays}
        self.assertTrue(stays[self.second_batch.pk].why, 'a sealed batch not counted to its horizon')
        self.assertTrue(list(stays[self.sealed_batch.pk].days()), 'a sealed batch eating')
        drill = reverse('inventory:feed_plan_line', args=[self.site.pk, self.plan_feed.pk])
        drill = eating[f':inventory:feed_plan_line {drill}'].drawn['props']['sections']
        self.assertIn('confidential', [row['key'] for section in drill for row in section['rows']], 'the anonymous line')
        with self.subTest('X eating'):
            found = self.differences(without, eating, kilos=True)
            self.assertFalse(found, f'{len(found)} differences with X eating:\n' + '\n'.join(found))
