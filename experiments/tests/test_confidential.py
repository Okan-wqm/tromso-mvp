"""A sealed experiment does not exist for the people who may not see it: the route walk.

Every route of the project (its URL patterns, the admin's aside), every method a page answers, as people who are not in
X's team and hold no share of it: HR, an unrelated researcher, a student, staff who may read every farm page. Each route
that takes a record is tried with the id of every record of X and on its cells (world.sealed_ids) and with an id no
record has: the two answers are the same, and neither carries the canary. Each list is read plain and with every filter
set to a sealed record and a search for the canary. A POST to a sealed record changes nothing and writes no log row.
X's course takes its medicine from the farm's store (world.build_sealed_medicine): the taking's operation is X's, tried
as any of its records; the store's item and lot it is drawn from are the farm's, read by everyone, and looked into for
the canary (OPEN_RECORDS).

The non-interference test reads every list as an outsider before X exists (world B) and after (world A): the pages are
the same, so nothing on them (a count, a total, a choice, a tile) tells that X is there. Its world has a feed plan with
rows (world.build_feed), whose file and feed-at-a-site pages and files it reads too: X eating nothing changes no byte of
them; X eating changes the feed plan's kilos and its one anonymous line, as the owner decided (KILOS_ONLY), and nothing
else. Its world has the farm's medicine cabinet too (world.build_medicine_store): X's course taking from it changes what
the locations list says a location holds now (HELD_ONLY), and nothing else."""
import csv
import html
import io
import json
import re
import uuid
from dataclasses import dataclass
from datetime import timedelta
from functools import cache
from itertools import product
from unittest import mock

from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.test import Client, TestCase, override_settings
from django.urls import URLResolver, get_resolver, reverse
from django.urls.converters import IntConverter, UUIDConverter
from django.utils import timezone

from core import sealing
from core.crud import Resource
from core.models import AuditLog
from core.testing import CLOCK, one_moment
from farm.models import Site

from . import world

RANDOM_UUID = str(uuid.UUID(int=0xFEED))
RANDOM_INT = '987654321'
# Query parameters the lists filter by: each is set to a sealed record of the kind it names.
FILTERS = {'unit': 'farm.Tank', 'tank': 'farm.Tank', 'units': 'farm.Tank', 'system': 'farm.System',
           'point': 'farm.SamplingPoint', 'batch': 'farm.Batch', 'channel': 'sensors.Channel',
           'experiment': 'experiments.Experiment', 'task': 'tasks.Task', 'event': 'farm.HealthEvent',
           'treatment': 'farm.Treatment', 'loaded': 'farm.Tank'}
# Arguments that name a record of another kind than the route's tab (an experiment's placement), and those of a route with
# two (a unit's growth plan of a batch): every sealed record with every other was a thousand pairs, nearly all of kinds the
# route never reads.
ARGUMENTS = {'placement': 'experiments.ReplicateUnit', 'unit_pk': 'farm.Tank', 'batch_pk': 'farm.Batch'}
# The record the `pk` of a route outside a tab names. A route in neither list is tried with every sealed record.
ROUTE_RECORDS = {
    **{f'farm:stock_{kind}': 'farm.Tank' for kind in ('mortality', 'weighing', 'transfer', 'grading', 'cull', 'harvest',
                                                      'delivery', 'escape', 'count')},
    'farm:stock_void': 'farm.StockOperation', 'farm:stock_batch': 'farm.Batch', 'farm:feeding_record': 'farm.Tank',
    'farm:feeding_void': 'farm.FeedingRecord', 'farm:water_unit_chart': 'farm.Tank',
    'farm:water_void': 'farm.WaterMeasurement', 'farm:temperature_day_again': 'farm.ProbeDay',
    'farm:floor_lift': 'farm.WithdrawalFloor',
    'farm:treatment_last_day': 'farm.Treatment', 'farm:treatment_void': 'farm.Treatment',
    'farm:treatment_paperwork': 'farm.Treatment', 'inventory:take': 'farm.Treatment',
    'farm:healthevent_void': 'farm.HealthEvent', 'farm:lice_void': 'farm.LiceCount',
    # a taking for X's course (world.build_sealed_medicine): X's own operation in the store, voided only by its team
    'inventory:void': 'inventory.InventoryOperation',
    **{f'tasks:task_{verb}': 'tasks.Task' for verb in ('start', 'complete', 'cancel', 'reopen', 'tick', 'note')},
    # Records X has none of: a document, a conversation, the store's items and lots (the farm's: those X's taking is
    # drawn from are walked for the canary, OPEN_RECORDS), a report, a person's leave and punch, a credential, an alarm
    # event, a dead letter, a table of the database viewer (the platform admin's only), the feed plan's row.
    **{name: None for name in (
        'password_reset_confirm', 'knowledge:document_file', 'knowledge:document_text', 'knowledge:entry_review',
        'messaging:conversation', 'messaging:post', 'messaging:poll', 'messaging:members', 'messaging:add_members',
        'messaging:remove_member', 'messaging:set_role', 'messaging:leave', 'messaging:delete_message',
        'inventory:item', 'inventory:lot', 'reports:report_submit', 'reports:report_correct', 'reports:report_export',
        'reports:report_print', 'reports:duty_undo', 'reports:due_reopen', 'hr:punch', 'hr:leaverequest_approve',
        'hr:leaverequest_reject', 'hr:leaverequest_cancel', 'hr:production_punch',
        'hr:production_leaverequest_approve', 'hr:production_leaverequest_reject', 'hr:production_leaverequest_cancel',
        # a feed at a site, neither of them X's: what the page says of the plan is NonInterferenceTests' (`beside`)
        'inventory:feed_plan_line',
        'sensors:credential_rotate', 'sensors:alarm_event_acknowledge', 'sensors:dead_letter_resolve',
        'core:database_table', 'core:database_export', 'core:recorded',
        # the platform admin's only too, and what of a hidden trial they see: test_deleted_sealed
        'core:control_area', 'core:deleted_record')},
}
# The farm's records X's records lie on, which everyone reads (world.touched_ids): the store's item and lot X's taking
# is drawn from. Their pages show the taking as one anonymous amount (plan/medicine-stock/SPEC.md v2, 7.2): each is opened
# as the walk's person and looked into for the canary, never compared with an unknown id (it is there for everyone).
OPEN_RECORDS = {'inventory:item': 'inventory.InventoryItem', 'inventory:lot': 'inventory.InventoryLot'}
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


# The line at the top of every page says at once what was read of the units in the last seconds, else "Reading the alarms…" (core/ui.py
# `context`): with nothing kept two pages drawn some seconds apart are the same, and every reading of the alarms is a fresh one.
@override_settings(ATTENTION_CACHE_SECONDS=0)
class WalkCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)
        world.build_sealed_medicine(cls)
        world.build_sealed_withdrawal(cls)
        cls.sealed = world.sealed_ids(cls)
        cls.touched = world.touched_ids(cls)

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

    def walk(self, user, language='', look='', only=''):
        """Every route as `user` (those whose names start with `only`, when given), in `language` (their saved one)
        when given, in the new look (`look` 'next': the islands' props, core/listprops.py and the pages' own) when
        asked: [finding]."""
        if language:
            from core.models import Profile
            Profile.objects.update_or_create(user=user, defaults={'language': language})
        client = in_look(Client(), look)
        client.force_login(user)
        findings = []
        logged = AuditLog.objects.count()
        for route in routes():
            if not route.name.startswith(only):
                continue
            if route.name in OPEN_RECORDS:
                for pk in self.touched.get(OPEN_RECORDS[route.name], []):
                    response = self.answer(client, 'get', route.path([pk]))
                    findings += self.check(route, 'GET (the farm\'s)', response)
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
            with one_moment():      # every page says when it was drawn (core.templatetags.paper): two are compared at one moment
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

    def assertWalkClean(self, user, language='', look='', only=''):
        findings = self.walk(user, language, look, only)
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

    def test_a_store_keeper_on_the_stores_routes(self):
        # Every right of the store and Treatments: Read, outside X: the void of X's taking and Take from the store for
        # X's course answer as an unknown id does, and a POST voids or takes nothing (plan/medicine-stock/SPEC.md v2,
        # 5.15, 5.16, 7.2; M3). The walk's other people may not void, so their answer is refused before any record.
        rights = [perm for perm in world.area_perms(actions=('view', 'add', 'change', 'delete'))
                  if perm.startswith('inventory.')]
        keeper = world.person('storekeeper', *rights, 'farm.view_treatment')
        self.assertWalkClean(keeper, only='inventory:')

    def test_the_walk_tries_the_store_with_xs_taking(self):
        # the guard is not empty: the void is tried with X's taking, and the cabinet's lot and item are looked into
        void = next(route for route in routes() if route.name == 'inventory:void')
        self.assertEqual(self.candidates(void, *void.converters[0]), [self.taking.pk])
        self.assertEqual(self.touched, {'inventory.InventoryItem': [self.medicine_item.pk],
                                        'inventory.InventoryLot': [self.medicine_lot.pk]})

    def test_the_walk_tries_the_growth_plan_of_xs_batch_in_its_tank(self):
        # the pair the page would answer for its team is among those tried
        plan = next(route for route in routes() if route.name == 'farm:production_plan')
        tanks, batches = [self.candidates(plan, *converter) for converter in plan.converters]
        self.assertEqual((self.sealed_tanks[0].pk in tanks, self.sealed_batch.pk in batches), (True, True))
        self.assertLess(len(tanks) * len(batches), 20)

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
# confidential work is a stock figure, counted for everyone "as amounts in the site's need, stock run-out and order
# dates", the owner choosing a correct order day over hiding the amount, and shown to whoever is not in the work as one
# anonymous line of its kilos, with no detail. So on the feed plan's pages and files (KILOS_ONLY), and on no other
# answer, the work's eating may change these (reviews REVIEW-3, REVIEW-4):
#   - the need and the projected stock in kilos: a row's need today and to the horizon, a day's need and stock (the
#     cells' text), a chart's drawn values and the need it says in words, the file's need_kg and projected_stock_kg;
#     each must still read as kilos (`kilos`: a quantity or a dash, a number, the file's decimal), never a word, date or
#     count (F4-3);
#   - one anonymous line at most per list, of its fixed shape (`anonymous`): its kilos alone free (F4-2);
#   - the amount to order of a feed the work eats (ORDER; package 10, D6): a dash and that same line's words in its place,
#     fixed too, and no kilo: the amount would be right only for who can read all it is worked out from.
# What follows from the kilo sums alone is within the decision too: the day a feed runs out, its order-by day, so its
# status and the rows' order (and a row's last day eaten). The guard's world (world.build_feed) is built so that the
# work's kilos move none of these (5,000 kg on hand, every batch counted the same days), so here every other row, day,
# date, status, chip, sub-line, order, notice and word, and every other figure, reads the same. A world where the kilos
# do move a run-out or order-by day must allow those, never hide the kilos from them (an outsider would then order
# late): inventory/tests/test_feed_plan.py ConfidentialTests pins that side. Such an answer is compared through what it
# is drawn from (`Drawn`): the page's props and charts, which both looks' templates draw and nothing else
# (inventory/feed_plan.html, feed_plan_next.html), and its title; the file's rows.
KILOS_ONLY = ('inventory:feed_plan', 'inventory:feed_plan_line')
KILOS = (re.compile(r'\.cells\.(today|need|stock)\.text$'), re.compile(r'\.series\[\d+\]\.values\[\d+\]$'),
         re.compile(r'\.file\[\d+\]\.(need_kg|projected_stock_kg)$'))
KILOS_SAID = 'Need to the horizon'                          # the chart's words: [term, text]
# The amount to order with the work's feed in it (inventory/feed_plan_page.py order_cell, _file_rows): [(where, what it reads)].
ORDER = ((re.compile(r'\.cells\.order$'), {'text': '\u2013', 'href': None, 'strong': False, 'chip': None, 'chips': [],
                                            'sub': ['No amount: difference from confidential work.']}),
         (re.compile(r'\.file\[\d+\]\.(order_kg|order_arrives_on|order_covers_to|missing_before_it_arrives_kg)$'), ''),
         (re.compile(r'\.file\[\d+\]\.order_note$'), 'confidential_work'))
# One quantity as the pages write it in English, signed or not (inventory's `quantity` and `delta`: "4,997.32 kg",
# "0.525 kg", "-1.5 kg", "+56.16 kg"), or a dash: one number by the amount rule (under a kilogram to three decimals,
# else two; no leading zero, so "01.12" or "12.2026" is no amount) and its unit, no other word or number (F4-3, F6-6);
# the file's decimal, at most seven figures before its point (20261209.000 is a date).
KILO_TEXT = re.compile(r'\u2013|[+\u2212-]?(?:0(?:\.\d{1,3})?|[1-9]\d{0,2}(?:,\d{3})*(?:\.\d{1,2})?) kg')
KILO_FILE = re.compile(r'-?(?:0|[1-9]\d{0,6})\.\d{3}')
# The anonymous line (inventory/feed_plan_page.py eaters_section), in the words the guard's person reads (English).
ANONYMOUS = (re.compile(r'\.sections\[\d+\]\.rows$'), 'confidential')
ANONYMOUS_UNIT = 'Difference from confidential work'
ANONYMOUS_SUB = ('The need here less the batches named above: what confidential work you may not read adds or takes '
                 'away.')
# A figure the chart draws is kilos: under 10,000 tonnes (an epoch, a date written as a number, is far beyond).
KILO_BOUND = 10_000_000

# THE LOCATIONS LIST'S ONE ALLOWANCE (plan/medicine-stock/SPEC.md v2, 7.2, 7.5; M3): what a location holds now, the cell
# named `held` ("On hand now") in both looks, is a stock figure: the store's book read as the system, which counts a
# taking for confidential work for everyone, as the Storage page's figures do (STOCK_FIGURES). On that list, and on no
# other answer, X's takings may change that cell's text, which must still read as quantities (HELD_TEXT), never a word,
# date or count; the lots it says under it, and every other byte of the list, read the same.
HELD_ONLY = ('inventory:storagelocation_list',)
# The cell in the classic look (inventory/location_list.html) and in the new look's props (inventory/resources.py),
# each with what reads its text as words.
HELD = ((re.compile(rb'(<td class="num" data-cell="held">)([^<]*)(<)'), lambda text: html.unescape(text.decode())),
        (re.compile(rb'("held": \{"text": ")([^"]*)(")'), lambda text: json.loads(b'"' + text + b'"')))
# The answer's length, which follows the cell's text.
HELD_LENGTH = re.compile(rb'(Content-Length: )\d+')
# What a location holds, as resources.held_text writes it in English: one quantity per unit by the amount rule (kg,
# L, things counted), joined by " · ", or a dash.
QUANTITY = r'(?:0|[1-9]\d{0,2}(?:,\d{3})*)(?:\.\d{1,3})? (?:kg|L|units)'
HELD_TEXT = re.compile(rf'\u2013|{QUANTITY}(?: \u00b7 {QUANTITY})*')


def held_masked(data):
    """`data` (an answer of the locations list) with the text of its `held` cells taken out, and with it the answer's
    length (the Content-Length header: the cells' text is free, so its length is), and those texts as words: (bytes,
    [text])."""
    said = []
    for pattern, words in HELD:
        def out(match, words=words):
            said.append(words(match.group(2)))
            return match.group(1) + b'-' + match.group(3)
        data = pattern.sub(out, data)
    return HELD_LENGTH.sub(rb'\1-', data), said


def held_apart(before, after):
    """Where two answers of the locations list differ beyond its allowance (HELD): ['before / after']."""
    if before[0] != after[0]:
        return [f'status {before[0]} / {after[0]}']
    (one, said_before), (two, said_after) = held_masked(before[1]), held_masked(after[1])
    found = [] if said_after else ['no "On hand now" cell found: the allowance names a cell the list does not have']
    found += [f'"On hand now" reads {text!r}, not quantities' for text in said_before + said_after
              if not HELD_TEXT.fullmatch(text)]
    if one != two:
        found.append(where((before[0], one), (after[0], two)))
    return found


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


def kilos(value):
    """A value the allowance lets differ reads as kilos (review REVIEW-4 F4-3): a quantity or a dash, a number, the
    file's decimal."""
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return abs(value) < KILO_BOUND
    return isinstance(value, str) and bool(KILO_TEXT.fullmatch(value) or KILO_FILE.fullmatch(value))


def anonymous(rows, path):
    """The anonymous lines of a list with X (rows keyed `confidential`): at most one, of its fixed shape, the unit's
    words and its one sub-line, a dash for its days (and for its fish, weight and target, shown with the production
    plans' right), only its kilos free (review REVIEW-4 F4-2); on a phone every cell with a dash waits in its fold-out
    (`later`), and no cell that says something: [finding]."""
    from core import listprops as L
    from farm.templatetags.stock import DASH
    if len(rows) > 1:
        return [f'{path}: {len(rows)} anonymous lines, one at most']
    found = []
    for row in rows:
        cells = row.get('cells') if isinstance(row.get('cells'), dict) else {}
        kg = (cells.get('kg') or {}).get('text')
        dashes = ('until', 'eats') + (('fish', 'weight', 'target') if 'fish' in cells else ())
        shape = json.loads(json.dumps(L.row(ANONYMOUS[1], {
            'unit': L.cell(ANONYMOUS_UNIT, strong=True, sub=[ANONYMOUS_SUB]),
            **{name: L.cell(DASH) for name in dashes}, 'kg': L.cell(kg, strong=True)})))
        if {key: value for key, value in row.items() if key != 'later'} != shape or set(row.get('later', ())) != set(dashes):
            found.append(f'{path}: the anonymous line is not its fixed shape: {row!r:.800}')
        if not kilos(kg) or kg == DASH:
            found.append(f'{path}: the kilos of the anonymous line read {kg!r}')
    return found


def apart(before, after, path=''):
    """Every place `after` (the answer with X) differs from `before` (without) beyond the feed plan's allowance (KILOS,
    KILOS_SAID, ANONYMOUS, ORDER): ['path: before / after']."""
    if any(after == said and rule.search(path) for rule, said in ORDER):
        return []
    if any(rule.search(path) for rule in KILOS):
        return [] if kilos(before) and kilos(after) else [f'{path}: not kilos: {before!r:.200} / {after!r:.200}']
    if isinstance(before, dict) and isinstance(after, dict):
        found = [f'{path}: keys {sorted(set(before) ^ set(after))}'] if set(before) != set(after) else []
        for key in sorted(set(before) & set(after)):
            found += apart(before[key], after[key], f'{path}.{key}')
        return found
    if isinstance(before, list) and isinstance(after, list):
        found = []
        rows, key = ANONYMOUS
        if rows.search(path):
            lone = [row for row in after if isinstance(row, dict) and row.get('key') == key]
            found += anonymous(lone, path)
            after = [row for row in after if not any(row is each for each in lone)]
        if len(before) != len(after):
            return found + [f'{path}: {len(before)} items / {len(after)}: {before!r:.600} / {after!r:.600}']
        for index, (one, two) in enumerate(zip(before, after)):
            if path.endswith('.said') and one[:1] == two[:1] == [KILOS_SAID]:
                if not (kilos(one[1]) and kilos(two[1])):
                    found.append(f'{path}[{index}]: not kilos: {one!r:.200} / {two!r:.200}')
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


@override_settings(ATTENTION_CACHE_SECONDS=0)        # as the walk's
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
        """What the guard reads besides the lists: the feed plan's files, and the page and files of each of its rows (a
        feed at a site), the rows of world B (world.build_feed)."""
        found = [('inventory:feed_plan', reverse('inventory:feed_plan') + f'?format={form}') for form in ('csv', 'excel')]
        for feed in (self.plan_feed, self.spare_feed):
            page = reverse('inventory:feed_plan_line', args=[self.site.pk, feed.pk])
            found += [('inventory:feed_plan_line', page + query) for query in ('', '?format=csv', '?format=excel')]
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
            if name.partition(':')[2] in HELD_ONLY and isinstance(before, tuple) and isinstance(after, tuple):
                found += [f'{name}: {place}' for place in held_apart(before, after)]
            elif isinstance(before, Drawn) and isinstance(after, Drawn):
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
        world.build_medicine_store(self)            # the farm's medicine cabinet, its delivery read before X
        # a site whose health controls are counted against a number: X's fish and a vet's visit to X would move both
        Site.objects.filter(pk=self.site.pk).update(production_form='stamfisk')
        without = self.read()
        rows = without[':inventory:feed_plan'].drawn['props']['table']['rows']
        self.assertEqual(len(rows), 2, 'the feed plan has its two rows')
        # X, its batches without a protocol: their plans stop today and eat nothing, so no kilo of X is anywhere and
        # every answer reads the same byte for byte, the feed plan's too. X's course takes 0.4 kg from the farm's
        # cabinet: what the locations list says the cabinet holds now is the one thing that moves (HELD_ONLY).
        world.build_sealed(self, mixed=False)       # (a mixed batch's open line is the open tank's history: shown)
        world.build_sealed_taking(self)
        world.build_sealed_visit(self)
        stopped = self.read()
        with self.subTest('X eating nothing'):
            found = self.differences(without, stopped)
            self.assertFalse(found, f'{len(found)} differences with X eating nothing:\n' + '\n'.join(found))
        for look in ('', 'next'):                   # the allowance is used: the taking is counted for everyone
            held = [held_masked(answer[1])[1] for answer in (without[f'{look}:{HELD_ONLY[0]}'],
                                                              stopped[f'{look}:{HELD_ONLY[0]}'])]
            with self.subTest('the taking counted in On hand now', look=look):
                self.assertEqual((sorted(held[0]), sorted(held[1])),
                                 (['2 kg', '5,800 kg'], ['1.6 kg', '5,800 kg']))
        # X's first tank eats the plan feed, its second's plan still stops: only the feed plan's kilos differ (KILOS).
        world.build_sealed_feed(self)
        eating = self.read()
        stays = {stay.batch.pk: stay for stay in feed_plan.need().stays}
        self.assertTrue(stays[self.second_batch.pk].why, 'a sealed batch not counted to its horizon')
        self.assertTrue(list(stays[self.sealed_batch.pk].days()), 'a sealed batch eating')
        drill = reverse('inventory:feed_plan_line', args=[self.site.pk, self.plan_feed.pk])
        drill = eating[f':inventory:feed_plan_line {drill}'].drawn['props']['sections']
        self.assertIn('confidential', [row['key'] for section in drill for row in section['rows']], 'the anonymous line')
        amounts = [answers[':inventory:feed_plan'].drawn['props']['table']['rows'] for answers in (without, eating)]
        self.assertEqual([[row['cells']['order']['text'] for row in rows if row['cells']['order']['sub']] for rows in amounts],
                         [['0\xa0kg'], ['\u2013']], 'an amount without X, and none with it')
        with self.subTest('X eating'):
            found = self.differences(without, eating, kilos=True)
            self.assertFalse(found, f'{len(found)} differences with X eating:\n' + '\n'.join(found))

    def feed_plan_answers(self, user=None):
        """The feed plan's answers alone, in both looks, as `user` (the guard's outsider when none) reads them: its
        page, its file and the page and file of each of its rows."""
        found = {}
        for look in ('', 'next'):
            client = in_look(Client(), look)
            client.force_login(user or self.researcher)
            for name, path in [('inventory:feed_plan', reverse('inventory:feed_plan')), *self.beside()]:
                found[f'{look}:{name} {path}'] = self.answer(client, name, path)
        return found

    def kilos_only(self, without, with_x):
        """The feed plan's answers with X differ from those without it by the allowance alone (KILOS_ONLY), and none
        carries the canary: [finding]."""
        found = self.differences(without, with_x, kilos=True)
        return found + [f'{name}: the canary' for name, answer in sorted(with_x.items())
                        if world.CANARY.encode() in (answer.data if isinstance(answer, Drawn) else answer)]

    def test_work_booked_to_start_ahead_is_kilos_only_on_the_feed_plan(self):
        # Reviews REVIEW-4 F4-1 and REVIEW-5 F5-1, F5-3: tanks T-09 and T-08, fed by the open protocol until the day
        # before day 0 (world.build_ahead_tanks), are the same farm with and without the trial Y that books them from
        # day 0 with a diet of its own (world.build_booked_ahead). Today they are no cell: every page shows them, the
        # feed plan too, as the person's own reading projects them (no protocol they may see from day 0: their plans
        # stop there). Y's diet feeds T-09 from day 0 and stops T-08 there, its fish outside the diet's band. Whoever is
        # not in Y reads Y's kilos in the totals and the one anonymous line, never its diet, the diet's band or the
        # stop's reason (the canary is on the diet's name).
        from farm.models import Tank
        from inventory import feed_plan
        still = mock.patch(CLOCK, return_value=timezone.now())
        still.start()
        self.addCleanup(still.stop)
        world.build_open(self)
        world.build_feed(self)
        world.build_ahead_tanks(self)
        without = self.feed_plan_answers()
        world.build_booked_ahead(self)
        ahead = self.feed_plan_answers()
        stays = {stay.unit.pk: stay for stay in feed_plan.need().stays}
        nine, eight = (stays[tank.pk] for tank in self.ahead_tanks)
        self.assertGreaterEqual(max(day for day, _feed, _kg in nine.days()), self.ahead_day0, 'T-09 eats on Y days')
        self.assertIn(world.CANARY, eight.why, 'T-08 stops on day 0 on the diet, as the system reads it')
        with sealing.as_viewer(self.researcher):
            self.assertEqual(Tank.objects.filter(pk__in=[tank.pk for tank in self.ahead_tanks]).count(), 2)
        found = self.kilos_only(without, ahead)
        self.assertFalse(found, f'{len(found)} differences with work booked ahead:\n' + '\n'.join(found))
        # Y's kilos are counted for the outsider (review REVIEW-5 F5-4): their total is the lead's, and the anonymous
        # line is on the feed's page
        drill = reverse('inventory:feed_plan_line', args=[self.site.pk, self.plan_feed.pk])
        lead = in_look(Client(), 'next')
        lead.force_login(self.lead)
        named = lead.get(drill).context['props']
        outsider = ahead[f'next:inventory:feed_plan_line {drill}'].drawn['props']
        self.assertEqual(outsider['sections'][0]['rows'][0]['cells']['need'],
                         named['sections'][0]['rows'][0]['cells']['need'])
        self.assertIn('confidential', [row['key'] for row in outsider['sections'][1]['rows']])
        self.assertIn(f'T-09 · {self.ahead_batches[0].code}', str(named))

    def standing_answers(self, user=None):
        """What `user` (the outsider when none) reads in both looks of build_standing's tank and its tables: every list, and
        the pages and dialogs of the tank, its batch and its two rows."""
        tank, batch = self.standing_tank.pk, self.standing_batch.pk
        start = (self.today - timedelta(days=30)).isoformat()
        paths = [(name, reverse(name, args=args) + query) for name, args, query in (
            ('farm:production_plan', [tank, batch], ''), ('farm:production_plan', [tank, batch], f'?from={start}'),
            ('farm:batch_plan', [], f'?batch={batch}'), ('farm:stock_batch', [batch], ''), ('farm:feeding_record', [tank], ''),
            *((f'farm:{model}_{page}', [row.pk], '') for page in ('detail', 'edit', 'delete') for model, row in (
                ('protocolassignment', self.standing_row), ('temperatureprofileassignment', self.standing_profile_row))),
            ('farm:feedingprotocol_detail', [self.protocol.pk], ''), ('farm:temperatureprofile_detail', [self.profile.pk], ''),
            ('farm:tank_detail', [tank], ''))]
        found = {}
        for look in ('', 'next'):
            client = in_look(Client(), look)
            client.force_login(user or self.researcher)
            for name, path in paths:
                found[f'{look}:{name} {path}'] = self.answer(client, name, path)
            found.update({f'{look}:{name}': page for name, page in self.lists(user or self.researcher, look).items()})
        return found

    def test_a_trial_without_a_diet_takes_no_table_from_an_open_tank(self):
        # EXP-LATE-1: a tank fed by the farm's own open-ended table is booked by a confidential trial that has no diet.
        # Before its day 0 and after its last day the tank is open, and who is not in the trial reads of it, on every
        # page that shows a ration, a table or a plan, what they would read without the trial. Their table was hidden
        # from them whole: "No protocol is assigned", no ration on the meal board, for fish they feed.
        still = mock.patch(CLOCK, return_value=timezone.now())
        still.start()
        self.addCleanup(still.stop)
        world.build_open(self)
        world.build_feed(self)
        world.build_standing(self)
        without = self.standing_answers()
        board = without[':farm:meal_board'][1].decode()
        self.assertIn('T-07', board)
        for when, first, last in (('booked ahead', 3, 30), ('ended', -20, -5)):
            with self.subTest(when), transaction.atomic():
                world.build_standing_trial(self, self.today + timedelta(days=first), self.today + timedelta(days=last))
                with_z = told = self.standing_answers()
                if when == 'ended':
                    # The water of its days is not theirs: the pages that read back over them say so (farm/water/unshown.py), or
                    # the hours would pass for a dead probe. Beside those words they read the same.
                    self.assertIn(b'Not shown: confidential work', with_z[':farm:water'][1])
                    with mock.patch('farm.water.unshown.times', return_value=[]):
                        with_z = self.standing_answers()
                found = self.differences(without, with_z)
                self.assertFalse(found, f'{len(found)} differences with a trial {when}:\n' + '\n'.join(found))
                met = [name for name, answer in sorted(told.items())
                       if world.CANARY.encode() in (answer.data if isinstance(answer, Drawn) else answer[1])]
                self.assertFalse(met, 'the canary')
                transaction.set_rollback(True)

    def test_a_share_of_the_water_or_the_systems_alone_reads_the_feed_plan_as_kilos(self):
        # Review REVIEW-5 F5-2: X's lead shares one part of X: its water with one person, its systems with another.
        # Either shows them X's tanks but not the fish stocked into them inside X's cell, their feed or their
        # temperature: the feed plan reads every part as the person through the same sealed managers as every other
        # page, so for both X's need is kilos only. Fish already in a tank before its cell began are not shown to such a
        # holder either (review REVIEW-6 F6-7, since sealing-hotfix: farm.stock.read `withheld`, the tank's own seal
        # read for part data; pinned by inventory.tests.test_feed_plan), on the feed plan as on Production units.
        from datetime import timedelta
        from farm.models import Tank
        from ..models import ExperimentShare
        still = mock.patch(CLOCK, return_value=timezone.now())
        still.start()
        self.addCleanup(still.stop)
        world.build_open(self)
        world.build_feed(self)
        readers = {part: world.person(f'{part}-share', *world.area_perms(exclude_apps=('reports',)),
                                      *world.EXPERIMENT_RIGHTS) for part in ('water', 'systems')}
        without = {part: self.feed_plan_answers(user) for part, user in readers.items()}
        world.build_sealed(self, mixed=False)
        world.build_sealed_feed(self)
        for part, user in readers.items():
            ExperimentShare.objects.create(experiment=self.experiment, user=user, part=part, reason='Audit',
                                           valid_until=timezone.now() + timedelta(days=5))
        for part, user in readers.items():
            with self.subTest(part):
                with sealing.as_viewer(user):
                    self.assertTrue(Tank.objects.filter(pk=self.sealed_tanks[0].pk).exists(), 'the share shows it')
                found = self.kilos_only(without[part], self.feed_plan_answers(user))
                self.assertFalse(found, f'{len(found)} differences with a {part} share:\n' + '\n'.join(found))
