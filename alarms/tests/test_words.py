"""An alarm says what it is in the language of who reads it: on every page, in both looks, and in every message, whatever
language the worker that raised or sent it runs in. It is raised once, in English at rest (`Alarm.summary`), and keeps
what its sentence is made of beside it (`Alarm.words`, core.sentences): never a value its summary keeps back, and an
alarm of before the parts were kept goes on saying its English summary."""
import ast
import json
import re
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D
from html import unescape
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import transaction
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.translation import gettext_lazy as _

from core import seeded
from core.language import save_account_language
from core.models import AuditLog
from core.sentences import Sentence, again, small
from farm.tests.helpers import point_of, stock_fish
from farm.tests.test_stock import make_unit
from farm.water import messages as water_messages, read as water_read, services as water
from sensors.clock import Skew
from sensors.models import AlarmEvent, AlarmKind, AlarmRule
from sensors.tests import make_channel, make_connection, make_device, make_format

from .. import engine, outbox, rules as alarm_rules, services, sources
from ..models import Alarm, Notification, Severity
from . import AlarmsCase
from .doubles import RecordingTransport

LANGUAGES = ('en', 'nb', 'tr')
ROOT = Path(__file__).resolve().parents[2]
TRANSLATORS = {'_', 'gettext', 'gettext_lazy', 'gettext_noop', 'pgettext', 'pgettext_lazy'}
# What an alarm says as it stands, in every language: a code of this world, a unit, a moment of a clock. A sampling point's name
# is no such thing while it is the one the product gave it (core.seeded).
NAMES = re.compile(r'T-0\d|R1|PROBE-1( › \w+)?|R1, Bergen|mg/L|%|\d\d\.\d\d\.\d{4} \d\d:\d\d|-')


def msgids(tree, called=TRANSLATORS):
    """Every msgid of the calls of the translation functions in a piece of code."""
    return {call.args[-1].value for call in ast.walk(tree) if isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
            and call.func.id in called and call.args and isinstance(call.args[-1], ast.Constant)}


def pieces(made_of):
    """(the msgids, the values that stand as they are) of what a sentence is made of, as deep as it goes."""
    if not isinstance(made_of, dict):
        return set(), ({made_of} if isinstance(made_of, str) else set())
    words, names = {made_of['msgid']} if 'msgid' in made_of else set(), set()
    for value in made_of.get('with', {}).values():
        inner, found = pieces(value)
        words, names = words | inner, names | found
    return words, names


@contextmanager
def undone():
    """What is written inside is taken back at its end: the next language starts from the same farm."""
    with transaction.atomic():
        yield
        transaction.set_rollback(True)


def said(made_of, language):
    with translation.override(language):
        return str(again(made_of))


class ProducersTests(AlarmsCase):
    """Every producer of alarms/sources.py, walked: what each says is a sentence of parts, made only of words the catalogs
    hold and of names, and every sentence written in that file is said by one of them here. A producer that gives plain
    words, or a sentence nothing here raises, fails."""

    def setUp(self):
        super().setUp()
        self.rules = alarm_rules.current()

    def built(self, producer, *args, **named):
        """What a producer's subjects say, held or not, without raising them."""
        with mock.patch.object(sources, 'settle', side_effect=lambda subjects, now, rules: subjects):
            subjects = producer(*args, **named)
        return [summary for summary in (each.spec()['summary'] for each in subjects if each.spec is not None) if summary != '']

    def supervised(self):
        alarm = SimpleNamespace(pk=1, source='water_limit', parameter='ph')
        stuck = SimpleNamespace(alarm=alarm, alarm_id=1, queued_at=self.now)
        with (mock.patch.object(sources, '_unreached', return_value=[alarm]),
              mock.patch.object(outbox, 'stuck', return_value=[stuck])):
            return self.built(sources.supervise, self.now, replace(self.rules, policies={}),
                              list(sources.STEP_NAMES), [], unchecked=(self.now - timedelta(hours=2), self.now))

    def clocks(self):
        make_device(make_connection(), make_format(), self.bergen, code='PROBE-1')
        for seconds, at_least in ((7200, False), (-420, False), (-40, False), (3600, True), (-400000, True)):
            with mock.patch('sensors.clock.skews', side_effect=lambda now, ids: {
                    pk: Skew(pk, seconds, at_least, now) for pk in ids}):
                yield from self.built(sources.device_clocks, self.now, self.rules)

    def sensor_rules(self):
        device = make_device(make_connection('Flows'), make_format('Flows'), self.bergen, code='PROBE-1')
        flow = make_channel(device, 'flow_m3_h', code='FLOW')
        for kind in AlarmKind.values:
            told = {'threshold': D('12.5'), 'for_s': 60} if kind in sources.THRESHOLD_KINDS else {}
            rule = AlarmRule.objects.create(channel=flow, kind=kind, severity='warning', **told)
            event = AlarmEvent.objects.create(rule=rule, channel_no=flow.channel_no, opened_at=self.now, peak=D('13.25'))
            yield sources.mirror(event)

    def water(self):
        """T-01's water: its own pH is low, two typed conductivities prove salt in a unit marked fresh, a probe is silent
        while the oxygen is measured by hand. T-02 holds fish and nothing is measured there; T-03 cannot be read."""
        self.sample(5.5)
        for hours in (30, 2):
            water.record(self.keeper, point=self.mid1, measured_at=self.now - timedelta(hours=hours), source='manual',
                         values={'conductivity_25_us_cm': D(17000)})
        for code in ('T-02', 'T-03'):
            unit = make_unit(code, self.hall)
            point_of(unit)
            stock_fish(self.keeper, unit, 100, '50', 10, species=self.salmon)
        device = make_device(make_connection('Oxygen'), make_format('Oxygen'), self.bergen, code='PROBE-1')
        probe = SimpleNamespace(channel=make_channel(device, 'oxygen_mg_l', code='O2'), target=self.mid1, point_id=None,
                                system_id=None, equipment_id=None, system=None, equipment=None)
        oxygen = SimpleNamespace(probes=lambda: {'here': [probe]}, known=lambda: {'here'})
        judged = sources._water_subjects

        def water_subjects(unit, *args):
            if unit.code == 'T-03':
                raise ArithmeticError('the test')
            return judged(unit, *args)

        with (mock.patch.object(sources, '_water_subjects', side_effect=water_subjects),
              mock.patch.object(sources, '_department_at', return_value=None),
              mock.patch.object(sources, 'bound', return_value=(self.t1.pk, None)), self.assertLogs('alarms.sources', 'ERROR')):
            yield from self.built(sources.water, self.now, self.rules, oxygen)

    def water_pieces(self):
        """The same pH read from elsewhere, known only within bounds, refused, judged in another unit, and its own old value
        kept: what `_summary` says of each."""
        reading = water_read.unit_water([self.t1], self.now)[self.t1.pk].readings['ph']
        loop, other = point_of(self.ras), make_unit('T-04', self.hall)
        bounds = {'bounds': (D('5.4'), D('5.6')), 'bounds_why': 'not known'}
        saturation = replace(reading, parameter=water_read.parameters.get('oxygen_saturation_pct'), value=D('61.5'))
        for point, unit, changed in (
                (self.mid1, self.t1, {}), (loop, self.t1, {}), (None, self.t1, {}), (self.mid1, other, {}),
                (self.mid1, self.t1, {'refused': 'not known', 'derived': True}), (self.mid1, self.t1, bounds),
                (self.mid1, self.t1, {'through': saturation}), (self.mid1, self.t1, {'through': replace(
                    saturation, value=None, bounds=(D('60'), None))}),
                (self.mid1, self.t1, {'may_be': 'critical', 'judged': 'warning', 'bounds_for': ('salinity_ppt',), **bounds}),
                (self.mid1, self.t1, {'last_own': reading})):
            yield sources._summary(point, replace(reading, **changed), unit)

    def kept_back(self):
        """What an alarm of a place where confidential work is over says, on the pass and when it is handed over."""
        alarm = Alarm(source='system', parameter='oxygen_mg_l', severity='critical', unit=self.t1)
        for key in ('no_fresh_oxygen', 'value_unevaluated:oxygen'):
            yield sources._still(alarm, SimpleNamespace(key=f'system:unit:{self.t1.pk}:{key}'))
        yield sources._still(Alarm(source='water_limit', parameter='ph', severity='warning', point=self.mid1), None)

    def test_every_producer_says_a_sentence_of_parts(self):
        found = {}
        for producer in (self.supervised, self.clocks, self.sensor_rules, self.water, self.water_pieces, self.kept_back):
            for each in producer():
                kept = each.words if isinstance(each, Alarm) else each.made_of if isinstance(each, Sentence) else None
                text = each.summary if isinstance(each, Alarm) else str(each)
                self.assertTrue(kept, f'plain words, in one language only: {text!r}')
                found[text] = kept
        known = {*seeded.texts()}.union(*(msgids(ast.parse(path.read_text())) for top in (
            'alarms', 'core', 'farm', 'sensors') for path in (ROOT / top).rglob('*.py') if '/tests' not in str(path)))
        said_here = set()
        for text, kept in found.items():
            with self.subTest(text=text):
                self.assertEqual(said(json.loads(json.dumps(kept)), 'en'), text)         # a column gives it back as it was
                words, names = pieces(kept)
                said_here |= words
                composed = {word for word in words if re.search('[a-zæøå]', re.sub(r'%\(\w+\)[sd]', '', word))}
                self.assertLessEqual(composed, known, 'words no catalog can hold')
                self.assertEqual([name for name in names if not NAMES.fullmatch(name) and name != 'not known'], [],
                                 'English kept as a name')
        written = msgids(ast.parse((ROOT / 'alarms' / 'sources.py').read_text())) | msgids(
            ast.parse((ROOT / 'alarms' / 'clock.py').read_text()))
        self.assertEqual(written - said_here, LOGGED_ONLY, 'a sentence no producer above says')

    def test_the_steps_are_the_passes_own(self):
        with mock.patch.object(sources, 'supervise', return_value=(0, 0)) as supervise:
            engine.run_once(self.now, outside={'send': False, 'queues': False})
        self.assertEqual(set(supervise.call_args.args[2]), set(sources.STEP_NAMES))


# Words of alarms/sources.py that no alarm says: the log's, of why an alarm cleared.
LOGGED_ONLY = {'Limit removed', 'No removed limit row found: the fish have no limit row for it.', 'Alarm rule', 'Deleted', 'Inactive',
               'Why it is switched off', 'Life stage',
               'No limit was removed. The limit is for %(stages)s, the fish are not of that stage any more, and no limit is set for the '
               'stage they are in.'}


class SpokenCase(AlarmsCase):
    """T-01's pH is 5.50, critical; the desk reads it on the pages, the operator is told."""
    SAID = {'en': 'T-01 · Middle: pH (NBS scale) 5.50 (critical)', 'nb': 'T-01 · Midten: pH (NBS-skala) 5,50 (kritisk)',
            'tr': 'T-01 · Orta: pH (NBS ölçeği) 5,50 (kritik)'}

    def setUp(self):
        super().setUp()
        self.desk = get_user_model().objects.create_superuser('desk', 'desk@example.com', 'x')
        self.rule()
        self.sample(5.5)

    def raised(self):
        self.loop()
        return self.critical()

    def reads(self, language, url, look, **query):
        """The page's text in `language`, as the desk gets it."""
        save_account_language(self.desk, language)
        self.client.cookies['django_language'] = language
        self.client.force_login(self.desk)
        page = self.client.get(url, {**query, 'ui': look})
        self.assertEqual(page.status_code, 200, url)
        text = unescape(page.content.decode())
        return re.sub(r'\\u([0-9a-fA-F]{4})', lambda found: chr(int(found[1], 16)), text)

    def assertSaidEverywhere(self, url, looks=('classic', 'next'), **query):
        for look in looks:
            for language in LANGUAGES:
                with self.subTest(url=url, look=look, language=language):
                    page = self.reads(language, url, look, **query)
                    self.assertIn(self.SAID[language], page)
                    for other in LANGUAGES:
                        if other != language:
                            self.assertNotIn(self.SAID[other], page)


class PagesTests(SpokenCase):
    def test_the_alarms_list_says_it_in_the_readers_language(self):
        self.raised()
        self.assertSaidEverywhere(reverse('alarms:alarm_list'))

    def test_the_alarms_own_page(self):
        self.assertSaidEverywhere(reverse('alarms:alarm_detail', args=[self.raised().pk]))

    def test_the_snoozes(self):
        services.shelve(self.raised(), self.desk, 30, 'cleaning', at=timezone.now())
        self.assertSaidEverywhere(reverse('alarms:alarm_snoozes'))

    def test_the_company_overview(self):
        """Beside the link to the alarm: the page's latest activity names it too, by the log's own way."""
        link = reverse('alarms:alarm_detail', args=[self.raised().pk])
        for look in ('classic', 'next'):
            for language in LANGUAGES:
                with self.subTest(look=look, language=language):
                    page = self.reads(language, reverse('home'), look)
                    beside = [page[max(0, found.start() - 300):found.end() + 300] for found in re.finditer(re.escape(link), page)]
                    self.assertTrue(beside and all(self.SAID[language] in each for each in beside), beside)

    def test_the_mark_on_the_tanks_water_track(self):
        """On Tank › Water, a page of the new look alone."""
        self.raised()
        self.assertSaidEverywhere(reverse('farm:tank_water', args=[self.t1.pk]), looks=('next',))

    def test_a_floods_line_says_its_first(self):
        for alarm, said_in in ((self.raised(), self.SAID), (Alarm.objects.get(pk=services.open_alarm(
                source='system', farm_wide=True, parameter='no_channel', severity='critical', at=self.now, site=self.bergen,
                summary=sources._text(_('%(unit)s: the water could not be evaluated; its alarms are neither raised nor '
                                        'cleared until it can.'), unit='T-01')).pk),
                {'nb': 'T-01: vannet kunne ikke vurderes; alarmene verken utløses eller oppheves før det kan',
                 'tr': 'T-01: su değerlendirilemedi; değerlendirilene kadar alarmları ne açılır ne kapanır'})):
            flood = SimpleNamespace(alarms=[alarm], size=4, since=self.now)
            with mock.patch('alarms.floods.open_floods', return_value=[flood]):
                for look in ('classic', 'next'):
                    for language, first in (('nb', 'en første:'), ('tr', 'lki:')):
                        with self.subTest(look=look, language=language, alarm=alarm.pk):
                            page = self.reads(language, reverse('alarms:alarm_list'), look)
                            words = ' '.join(re.sub(r'<[^>]+>', ' ', page).split())
                            self.assertIn(f'{first} {said_in[language]}', words)
                            self.assertNotIn(f'{said_in[language]}..', words)                                          # one full stop

    def test_a_point_the_farm_named_is_said_as_it_was_typed(self):
        type(self.mid1).objects.filter(pk=self.mid1.pk).update(name='By the door')
        self.raised()
        for look in ('classic', 'next'):
            for language, what in (('en', 'pH (NBS scale) 5.50'), ('nb', 'pH (NBS-skala) 5,50'), ('tr', 'pH (NBS ölçeği) 5,50')):
                with self.subTest(look=look, language=language):
                    self.assertIn(f'T-01 · By the door: {what}', self.reads(language, reverse('alarms:alarm_list'), look))

    def test_an_alarm_of_before_the_parts_says_its_english_summary(self):
        old = services.open_alarm(source='water_limit', point=self.mid1, parameter='ph', severity='critical', at=self.now,
                                  summary='T-01 · Middle: pH (NBS scale) 5.50 (critical)', site=self.bergen)
        self.assertIsNone(old.words)
        for language in LANGUAGES:
            with self.subTest(language=language):
                self.assertIn(self.SAID['en'], self.reads(language, reverse('alarms:alarm_list'), 'next'))

    def test_parts_that_cannot_be_said_never_take_the_alarm_away(self):
        """A catalog's broken line, or parts of a later version: the English summary, and the log of the server says so."""
        for broken in ({'msgid': '%(place)s: %(what)s', 'with': {'place': 'T-01'}}, {'msgid': 5}, {'else': 1}, 'T-01'):
            with self.subTest(words=broken), self.assertLogs('alarms.models', 'ERROR') if isinstance(broken, dict) else mock.MagicMock():
                self.assertEqual(Alarm(summary='T-01: pH', words=broken).said, 'T-01: pH' if isinstance(broken, dict) else broken)


class LoggedTests(SpokenCase):
    def test_the_log_keeps_its_english_name_and_shows_it_translated(self):
        with override_settings(ALARM_TRANSPORTS={}):
            self.sample(5.5)
            engine.run_once(self.now)
        alarm = self.critical()
        entry = AuditLog.objects.get(entity_id=str(alarm.pk), action='create')
        self.assertEqual(entry.entity_label, self.SAID['en'])
        none = AuditLog.objects.get(entity_type='alarm', action='create', entity_label__startswith='No notification channel')
        for language in LANGUAGES:
            with self.subTest(language=language), translation.override(language):
                self.assertEqual(none.shown_label(), str(again({**none.changes['What'][1]})))      # one of no values too
                shown = json.dumps([list(map(str, row)) for row in entry.shown_changes()], ensure_ascii=False)
                self.assertIn(self.SAID[language], shown)
                self.assertEqual(entry.shown_label(), self.SAID[language])


class MessageTests(SpokenCase):
    """The worker runs in one language, each person is told in their own."""

    def told(self, language, seconds=0, worker='tr'):
        """What the operator, who reads `language`, was sent by a round of a worker that runs in `worker`."""
        save_account_language(self.operator, language)
        RecordingTransport.sent.clear()
        with translation.override(worker):
            outbox.send_due(self.now + timedelta(seconds=seconds))
        return [notification.text for notification in RecordingTransport.sent]

    def queued(self, summary, number=0, severity='critical', cleared=None):
        alarm = services.open_alarm(source='system', farm_wide=True, parameter='words', severity=severity, at=self.now,
                                    summary=summary, site=self.bergen)
        if cleared is not None:
            services.clear(alarm, cleared, 'returned')
        services.queue_many([Notification(alarm=alarm, recipient=self.operator, channel='push', level=0, queued_at=self.now)])
        return alarm

    def sentence(self, place='T-01', value='5.50'):
        return sources.measured(place, _('pH (NBS scale)'), D(value), small(Severity.CRITICAL.label))

    def test_one_alarm_is_told_in_the_persons_language(self):
        for language, start, what in (('nb', 'Kritisk (åpnet ', 'T-01: pH (NBS-skala) 5,50 (kritisk)'),
                                      ('tr', 'Kritik (açılış ', 'T-01: pH (NBS ölçeği) 5,50 (kritik)'),
                                      ('en', 'Critical (opened ', 'T-01: pH (NBS scale) 5.50 (critical)')):
            with self.subTest(language=language), undone():
                self.queued(self.sentence())
                [text] = self.told(language, worker='en' if language != 'en' else 'tr')
                self.assertTrue(text.startswith(start) and text.endswith(what), text)

    def test_a_message_names_the_point_in_the_persons_language(self):
        for language, what in (('nb', 'T-01 › Midten: pH (NBS-skala) 5,50 (kritisk)'), ('tr', 'T-01 › Orta: pH (NBS ölçeği) 5,50 (kritik)')):
            with self.subTest(language=language), undone():
                alarm = self.queued(self.sentence(sources._target_said(self.mid1)))
                self.assertEqual(alarm.summary, 'T-01 › Middle: pH (NBS scale) 5.50 (critical)')
                [text] = self.told(language)
                self.assertTrue(text.endswith(what), text)

    def test_one_that_has_cleared_is_told_with_one_full_stop(self):
        sentence = sources._text(_('%(unit)s: the water could not be evaluated; its alarms are neither raised nor cleared until '
                                   'it can.'), unit='T-01')
        self.queued(sentence, cleared=self.now)
        [text] = self.told('nb')
        self.assertTrue(text.startswith('Kritisk, nå avsluttet: T-01: '), text)
        self.assertNotIn('could not', text)
        self.assertNotIn('..', text)

    def test_the_follow_up_names_each_in_the_persons_language(self):
        for number in range(4):
            self.queued(self.sentence(f'T-0{number}', f'5.1{number}'))
        texts = '\n'.join(self.told('nb'))
        for number in range(4):
            self.assertIn(f'T-0{number}: pH (NBS-skala) 5,1{number} (kritisk)', texts)
        self.assertNotIn('NBS scale', texts)

    def test_a_flood_of_warnings_says_its_first_in_the_persons_language(self):
        for number in range(4):
            self.queued(self.sentence(f'T-0{number}'), severity='warning')
        [text] = self.told('tr', worker='nb')
        self.assertRegex(text, r'T-0\d: pH \(NBS ölçeği\) 5,50 \(kritik\)')

    @override_settings(ALARM_TRANSPORTS={'push': 'alarms.tests.doubles.SmsTransport'})
    def test_a_cut_message_is_cut_in_the_language_sent_between_two_words(self):
        """160 bytes of an SMS: Turkish letters count two; what is left is the Turkish sentence's own start."""
        sentence = sources._text(sources.PLACED, place='T-01', what=water_messages.LOOKS_SALTED)
        for language in ('nb', 'tr'):
            with self.subTest(language=language), undone():
                alarm = self.queued(sentence)
                [text] = self.told(language)
                self.assertLessEqual(len(text.encode('utf-8')), 160)
                whole = said(alarm.words, language)
                kept = text.split('): ', 1)[1].rstrip('…').rstrip()
                self.assertTrue(kept.startswith('T-01') and whole.startswith(kept), text)
                self.assertIn(whole[len(kept)], ' .,:;', 'cut inside a word')
                self.assertNotIn('This unit', text)
