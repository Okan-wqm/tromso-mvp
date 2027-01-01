"""A date or a moment is typed and shown the European way in every language (owner rule): 06.11.2026 and 06.11.2026 09:19,
day first, the 24-hour clock (config/formats/<language>/formats.py), ISO read too; never the browser's own date box, which
says it in the browser's language (11/06/2026 09:19 AM). Every form's date field takes the shared inputs
(core.widgets.DayInput, ClockInput, MomentInput) and reads 06.11.2026 and 06.11.2026 09:19; every list's date filter the shared
reading (core.dates.read_day)."""
import ast
import html
import importlib
import inspect
import pkgutil
import re
import textwrap
from datetime import date, datetime, time, timedelta, timezone as dt_timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

from django import forms
from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import models
from django.test import SimpleTestCase, TestCase
from django.utils import translation

from .dates import day_name, moment_name, read_day, read_time
from .models import AuditLog
from .testing import is_test_module
from .widgets import ClockInput, DayInput, MomentInput

DAY, MOMENT = date(2026, 10, 26), datetime(2026, 10, 26, 21, 4)
SHOWN = {language: ('26.10.2026', '26.10.2026 21:04') for language in ('en', 'nb', 'tr')}


def all_subclasses(cls):
    for sub in cls.__subclasses__():
        yield sub
        yield from all_subclasses(sub)


class Form(forms.Form):
    day = forms.DateField(widget=DayInput)
    moment = forms.DateTimeField(widget=MomentInput)
    clock = forms.TimeField(required=False)


class DateInputTests(SimpleTestCase):
    def test_a_date_and_a_moment_are_shown_and_read_the_european_way_in_every_language_and_iso_too(self):
        for language, (day, moment) in SHOWN.items():
            with self.subTest(language=language), translation.override(language):
                html = str(Form(initial={'day': DAY, 'moment': MOMENT}))
                self.assertIn(f'value="{day}"', html)
                self.assertIn(f'value="{moment}"', html)
                self.assertNotRegex(html, r'type="(date|datetime-local)"')
                for typed in ({'day': day, 'moment': moment}, {'day': '2026-10-26', 'moment': '2026-10-26 21:04'}):
                    form = Form(typed)
                    self.assertTrue(form.is_valid(), form.errors)
                    self.assertEqual((form.cleaned_data['day'], form.cleaned_data['moment'].replace(tzinfo=None)),
                                     (DAY, MOMENT))
                self.assertEqual((read_day(day), read_day('2026-10-26'), read_day('nonsense'), read_day('')),
                                 (DAY, DAY, None, None))

    def test_a_day_an_address_carries_as_iso_is_shown_the_european_way_and_a_moment_never_gets_a_silent_midnight(self):
        """UI-12: "New" opened from a roster or a plan has ?date=2026-10-26, and the box said so."""
        for given, shown in (({'day': '2026-10-26', 'moment': '2026-10-26T21:04'}, SHOWN['en']),
                             ({'day': '2026-13-45', 'moment': '2026-10-26'}, ('2026-13-45', '26.10.2026')),
                             ({'day': '26.10.2026', 'moment': '26.10.2026 21:04'}, SHOWN['en'])):
            form = Form(initial=given)
            for name, text in zip(('day', 'moment'), shown):
                with self.subTest(given=given[name]):
                    self.assertIn(f'value="{text}"', str(form[name]))

    def test_a_record_is_named_with_the_day_the_european_way(self):
        """UI-12: 33 records were named with an ISO date, between dates written dd.mm.yyyy."""
        stored = datetime(2026, 10, 26, 21, 4, 9, tzinfo=dt_timezone.utc)
        for language in SHOWN:
            with self.subTest(language=language), translation.override(language):
                self.assertEqual((day_name(DAY), day_name('2026-10-26'), day_name(None)), ('26.10.2026', '26.10.2026', ''))
                self.assertEqual(moment_name(MOMENT), '26.10.2026 21:04')                      # a wall clock's
                self.assertEqual(moment_name(stored), '26.10.2026 22:04')                      # UTC: the company's clock
                self.assertEqual(moment_name(stored, seconds=True), '26.10.2026 22:04:09')
                self.assertEqual(moment_name(stored.astimezone(dt_timezone(timedelta(hours=3)))), '27.10.2026 00:04')
        for model in apps.get_models():
            if model.__module__.startswith('django.') or model._meta.object_name == 'RowVersion':     # a row's key
                continue
            tree = ast.parse(textwrap.dedent(inspect.getsource(model.__str__)))
            with self.subTest(model=model._meta.label):
                self.assertNotRegex(ast.unparse(tree), r'isoformat|%Y-%m-%d', 'core.dates.day_name writes a date in a name')
                for node in ast.walk(tree):
                    if isinstance(node, ast.FormattedValue) and isinstance(node.value, ast.Attribute):
                        field = node.value.attr
                        self.assertFalse(field in {each.name for each in model._meta.get_fields()}
                                         and isinstance(model._meta.get_field(field), models.DateField), field)

    def test_the_log_is_stored_with_iso_dates_and_shown_the_european_way(self):
        for stored, shown in (('2026-10-26', '26.10.2026'), ('2026-10-26T21:04:00+01:00', '26.10.2026 21:04:00 +01:00'),
                              ('Away 2026-10-26–2026-11-02', 'Away 2026-10-26–2026-11-02'), (12.5, 12.5), (None, None)):
            with self.subTest(stored=stored):
                self.assertEqual(AuditLog(changes={'Date': [None, stored]}).shown_changes(), [('Date', None, shown)])
        for kind, stored, shown in (
                ('feeding record', 'Feeding · T-01 · 2026-10-26 · 12 kg', 'Feeding · T-01 · 26.10.2026 · 12 kg'),
                ('water sample', 'Water sample · T-01 › Middle · 2026-10-26 21:04', 'Water sample · T-01 › Middle · 26.10.2026 21:04'),
                ('treatment', 'Treatment · T-01 · Lusalaks · 2026-10-26–2026-11-02', 'Treatment · T-01 · Lusalaks · 26.10.2026–02.11.2026'),
                ('feed', 'Old system export 2026-10-26', 'Old system export 2026-10-26'),          # a person's own words
                ('batch', 'B-2026-10-26', 'B-2026-10-26'), ('stock operation', 'Feeding · 2026-10-26', 'Feeding · 26.10.2026')):
            with self.subTest(stored=stored):
                entry = AuditLog(entity_type=kind, entity_label=stored)
                self.assertEqual((entry.shown_label(), entry.entity_label), (shown, stored))

    def test_every_forms_date_field_reads_and_shows_the_european_way(self):
        """Every form of the project (every module of every app walked, the forms read from the classes, no instance
        needed): a date field reads 06.11.2026 and shows it so, a date-and-time field 06.11.2026 09:19, through the
        shared inputs."""
        apps = ('core', 'farm', 'hr', 'reports', 'tasks', 'inventory', 'experiments', 'knowledge', 'sensors', 'monitoring',
                'messaging')
        for app in apps:                                       # every module of every app, as a form may live anywhere
            package = importlib.import_module(app)
            for info in pkgutil.walk_packages(package.__path__, f'{app}.'):
                if not re.search(r'\.(tests?\w*|test_\w+|migrations|management)(\.|$)', info.name):
                    importlib.import_module(info.name)
        found = 0
        with translation.override('en'):
            for form in all_subclasses(forms.BaseForm):
                if form.__module__.split('.')[0] not in apps:          # the project's forms, not Django's own
                    continue
                for name, field in getattr(form, 'base_fields', {}).items():
                    if not isinstance(field, (forms.DateField, forms.DateTimeField)):
                        continue
                    if field.widget.is_hidden:                     # the day a dialog was opened on: nobody types or reads it
                        continue
                    found += 1
                    where = f'{form.__module__}.{form.__name__}.{name}'
                    moment = isinstance(field, forms.DateTimeField)
                    self.assertIsInstance(field.widget, MomentInput if moment else DayInput, where)
                    typed = '06.11.2026 09:19' if moment else '06.11.2026'
                    value = field.to_python(typed)
                    self.assertEqual((value.year, value.month, value.day), (2026, 11, 6), where)
                    self.assertIn(f'value="{typed}"', field.widget.render(name, value), where)
        self.assertGreater(found, 20)
        times = [(f'{form.__module__}.{form.__name__}.{name}', field) for form in all_subclasses(forms.BaseForm)
                 if form.__module__.split('.')[0] in apps for name, field in getattr(form, 'base_fields', {}).items()
                 if isinstance(field, forms.TimeField) and not field.widget.is_hidden]
        for where, field in times:
            self.assertIsInstance(field.widget, ClockInput, where)
            drawn = field.widget.render('at', field.to_python('21.04'))
            self.assertIn('type="text"', drawn, where)
            self.assertIn('value="21:04"', drawn, where)
        self.assertGreater(len(times), 8)

    def test_a_time_box_says_the_24_hour_clock_and_loses_no_second_it_is_given(self):
        for given, shown in ((time(7, 5), '07:05'), (time(7, 5, 30), '07:05:30'), ('7.5x', '7.5x')):
            self.assertInHTML(f'<input type="text" name="at" value="{shown}" placeholder="07:30" autocomplete="off" '
                              'data-date-input="time">', ClockInput().render('at', given))

    def test_no_page_or_form_has_a_browser_date_box(self):
        found = []
        for path in sorted(Path(settings.BASE_DIR).rglob('*')):
            relative = path.relative_to(settings.BASE_DIR)
            if path.suffix not in ('.html', '.py') or any(part in ('migrations', 'node_modules', '.build')
                                                          for part in relative.parts) or is_test_module(relative):
                continue
            for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
                if re.search(r'''attrs=\{'type': '(date|time|datetime-local)'|type="(date|time|datetime-local)"''', line):
                    found.append(f'{path.relative_to(settings.BASE_DIR).as_posix()}:{number}')
        self.assertEqual(found, [])


WINDOW_TEXT = 'from 01.01.1900 to 31.12.2100'


class DateWindowAndShapeTests(SimpleTestCase):
    """read_day owns the one window of dates a page reads (01.01.1900 to 31.12.2100) and the one shape (dd.mm.yyyy, or
    ISO): a slash, a two-digit year, a date outside the window is no date; a form says the shape it wants; a moment needs
    its time (never a silent 00:00)."""

    def test_read_day_reads_only_the_european_shape_and_iso_inside_the_window(self):
        for language in ('en', 'nb', 'tr'):
            with self.subTest(language=language), translation.override(language):
                self.assertEqual((read_day('06.11.2026'), read_day('2026-11-06'), read_day('01.01.1900'),
                                  read_day('31.12.2100')),
                                 (date(2026, 11, 6), date(2026, 11, 6), date(1900, 1, 1), date(2100, 12, 31)))
                for refused in ('11/06/2026', '6/11/2026', '06-11-2026', '06.11.26', '06.11.0026', '31.12.9999',
                                '01.01.0001', '31.12.1899', '01.01.2101', '31.02.2026',
                                '٠٦.١١.٢٠٢٦', '０６.１１.２０２６', 20261106, date(2026, 11, 6), ['06.11.2026']):
                    self.assertIsNone(read_day(refused), refused)          # other digits and anything not text too

    def test_a_form_refuses_another_shape_with_the_shape_it_wants_and_a_moment_without_its_time(self):
        for typed, error in (({'day': '11/06/2026', 'moment': '06.11.2026 09:19'},
                              {'day': ['Give the date as dd.mm.yyyy, e.g. 06.11.2026.']}),
                             ({'day': '06.11.26', 'moment': '06.11.2026 09:19'},
                              {'day': ['Give the date as dd.mm.yyyy, e.g. 06.11.2026.']}),
                             ({'day': '31.12.9999', 'moment': '06.11.2026 09:19'},
                              {'day': [f'Give a date {WINDOW_TEXT}.']}),
                             ({'day': '06.11.2026', 'moment': '06.11.2026'},
                              {'moment': ['Give the date and the time as dd.mm.yyyy HH:MM, e.g. 06.11.2026 09:19.']}),
                             ({'day': '06.11.2026', 'moment': '2026-11-06'},
                              {'moment': ['Give the date and the time as dd.mm.yyyy HH:MM, e.g. 06.11.2026 09:19.']}),
                             ({'day': '06.11.2026', 'moment': '01.01.0001 09:19'},
                              {'moment': [f'Give a date {WINDOW_TEXT}.']})):
            with self.subTest(typed=typed):
                self.assertEqual(Form(typed).errors, error)


class TimeTests(SimpleTestCase):
    """clock_time: the one reading of a time of day, of a time box, of a moment's time and of the dialogs' previews
    (read_time): HH:MM and what can only mean it; anything else is refused with the shape (FBK-7, FBK-8)."""
    SHAPE = 'Give the time as HH:MM on the 24-hour clock, e.g. 07:30.'
    MIDNIGHT = '24:00 is 00:00 of the next day: give it so. A time is HH:MM on the 24-hour clock, e.g. 07:30.'
    MOMENT = 'Give the date and the time as dd.mm.yyyy HH:MM, e.g. 06.11.2026 09:19.'

    def read(self, typed):
        """(the time box, the moment's box, a preview) for `typed`: a time each, or the words of the refusal."""
        form = Form({'day': '06.11.2026', 'moment': f'06.11.2026 {typed}', 'clock': typed})
        form.is_valid()
        moment = form.cleaned_data.get('moment')
        return (form.cleaned_data.get('clock') or ' '.join(form.errors.get('clock', [])),
                moment.time() if moment else ' '.join(form.errors['moment']), read_time(typed))

    def test_what_can_only_mean_one_time_is_read_as_it_everywhere(self):
        for typed, at in (('07:30', time(7, 30)), ('7:30', time(7, 30)), ('07.30', time(7, 30)), ('7.30', time(7, 30)),
                          ('0730', time(7, 30)), (' 23.59 ', time(23, 59)), ('0000', time(0)), ('00:00', time(0)),
                          ('07:30:15', time(7, 30, 15))):
            for language in ('en', 'nb', 'tr'):
                with self.subTest(typed=typed, language=language), translation.override(language):
                    self.assertEqual(self.read(typed), (at, at, at))

    def test_what_may_mean_two_or_none_is_refused_with_the_shape(self):
        for typed in ('7:5', '730', '7', '25:10', '12:60', '2400', '24.00', '7,30', '7:30 pm', '٠٧:٣٠', '07:30:15.123', 'noon'):
            with self.subTest(typed=typed):
                said = self.MIDNIGHT if typed in ('2400', '24.00') else None
                self.assertEqual(self.read(typed), (said or self.SHAPE, said or self.MOMENT, None))

    def test_a_moment_of_a_machine_keeps_its_offset(self):
        form = Form({'day': '06.11.2026', 'moment': '2026-11-06T09:19:30+01:00'})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['moment'], datetime(2026, 11, 6, 8, 19, 30, tzinfo=dt_timezone.utc))

    def test_a_day_the_calendar_does_not_have_is_told_so(self):
        said = 'There is no %s in the calendar. Give the day first, then the month: dd.mm.yyyy, e.g. 06.11.2026.'
        for typed in ('31.02.2027', '29.02.2027', '12.31.2027', '2027-02-30'):
            with self.subTest(typed=typed):
                self.assertEqual(Form({'day': typed, 'moment': f'{typed} 09:19'}).errors,
                                 {'day': [said % typed], 'moment': [said % typed]})
        self.assertEqual(Form({'day': '29.02.2028', 'moment': '29.02.2028 09:19'}).errors, {})


def _query_views(page, path):
    """The same page's other views its links name (?view=days, ?tab=movements): their filters are a view's own."""
    found = set()
    for href in re.findall(r'href="([^"]+)"', page):
        parts = urlsplit(html.unescape(href))
        if parts.path not in ('', path):
            continue
        keys = {key: value for key, value in parse_qsl(parts.query) if key in ('view', 'tab')}
        if keys:
            found.add(f'{path}?{urlencode(sorted(keys.items()))}')
    return found


def _date_filters(page):
    """The names of the dates the page's GET forms send back: the boxes a person types a date into ({% day_input %}) and
    the hidden dates the form carries (a week's Monday, ?week=, which a person can edit in the address too)."""
    names = []
    for form in re.findall(r'<form\b([^>]*)>(.*?)</form>', page, re.S):
        if 'method="get"' not in form[0].lower():
            continue
        for tag in re.findall(r'<input\b[^>]*>', form[1]):
            name, value = re.search(r'\bname="([^"]+)"', tag), re.search(r'\bvalue="([^"]*)"', tag)
            dated = value is not None and re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{2}\.[0-9]{2}\.[0-9]{4}', value[1])
            if name and name[1] not in names and ('data-date-input="day"' in tag or dated):
                names.append(name[1])
    return tuple(names)


class DateFilterTests(TestCase):
    """Every list's date filter reads through read_day: a date outside the window, or not a date, is said back to the
    person (the page still answers), never a server error. The pages are not a list written by hand: every line of the
    menu (core.navigation.entries) and the views its pages link to are opened, and every date box of their GET forms is
    tried, so a new filter is tried the day it is drawn. KNOWN is the set the hand list held: the walk must find it."""
    KNOWN = {('/activity/', ('from', 'to')), ('/operations/feeding/', ('from', 'to')),
             ('/operations/feeding/?view=days', ('from', 'to')), ('/operations/harvests/', ('from', 'to')),
             ('/operations/health/treatments/', ('from', 'to')), ('/operations/health/lice/', ('from', 'to')),
             ('/operations/harvest-plan/', ('from', 'to')), ('/operations/storage/?tab=movements', ('from', 'to')),
             ('/operations/tasks/', ('from', 'to')), ('/operations/water/?view=history', ('from', 'to')),
             ('/hr/time/attendance/', ('from', 'to')), ('/hr/schedule/', ('week',)), ('/hr/overview/', ('week',)),
             ('/production/team/schedule/', ('week',)), ('/production/team/overview/', ('week',)),
             ('/production/team/attendance/', ('from', 'to'))}

    def pages(self):
        from . import navigation
        found, seen = set(), set()
        todo = [entry.url() for entry in navigation.entries()]
        while todo:
            address = todo.pop()
            if address in seen:
                continue
            seen.add(address)
            response = self.client.get(address)
            if response.status_code != 200 or 'text/html' not in response.get('Content-Type', ''):
                continue
            page = response.content.decode()
            names = _date_filters(page)
            if names:
                found.add((address, names))
            todo.extend(_query_views(page, urlsplit(address).path) - seen)
        return found

    def test_every_filter_says_a_date_it_cannot_read_and_never_fails(self):
        self.client.force_login(get_user_model().objects.create_superuser('root', 'root@example.com', 'x'))
        pages = self.pages()
        derived = {(page, name) for page, names in pages for name in names}
        known = {(page, name) for page, names in self.KNOWN for name in names}
        self.assertEqual(sorted(known - derived), [])               # the walk finds every filter the hand list had
        for page, names in sorted(pages):
            for name in names:
                for typed in ('31.12.9999', '01.01.0001', '11/06/2026'):
                    address = f'{page}{"&" if "?" in page else "?"}{name}={typed}'
                    with self.subTest(address=address):
                        response = self.client.get(address)
                        self.assertEqual(response.status_code, 200)
                        self.assertContains(response, f'“{typed}” is not a date this page reads')
        self.assertContains(self.client.get(f'{min(pages)[0].partition("?")[0]}', {'from': '31.02.2027', 'to': '31.02.2027'}),
                            'There is no 31.02.2027 in the calendar.')



class ReadMomentTests(SimpleTestCase):
    """read_moment: the one reader of a moment typed into an address (?at=, a replay's start and end): the ISO the links
    write (2026-11-06T09:19) or the European way (06.11.2026 09:19), ASCII digits, inside the window of dates; a naive
    wall time, or None. Never an overflow further on (the calendar's ends on a site's clock)."""

    def test_what_it_reads_and_what_it_refuses(self):
        from .dates import read_moment
        self.assertEqual(read_moment('2026-11-06T09:19'), datetime(2026, 11, 6, 9, 19))
        self.assertEqual(read_moment(' 06.11.2026 09:19 '), datetime(2026, 11, 6, 9, 19))
        self.assertEqual(read_moment('1900-01-01T00:00'), datetime(1900, 1, 1))
        self.assertEqual(read_moment('2100-12-31T23:59'), datetime(2100, 12, 31, 23, 59))
        for typed in ('0001-01-01T00:30', '9999-12-31T23:59', '1899-12-31T23:59', '2101-01-01T00:00', '2026-13-01T00:00',
                      '2026-11-06T24:00', '2026-11-06T09:60', '2026-11-06', '2026-11-06T09:19:00', '06.11.26 09:19',
                      '２０２６-11-06T09:19', '', None, 20261106, ['2026-11-06T09:19']):
            with self.subTest(typed=typed):
                self.assertIsNone(read_moment(typed))


# The calls that turn text into a date or a time: only core/dates.py may make them (read_day, read_moment, the form
# fields' rules), so a page never parses what a person typed by another rule, window or error.
PARSERS = {'parse_date', 'parse_datetime', 'parse_time', 'parse_duration', 'strptime', 'fromisoformat', 'isoparse',
           'fromisocalendar'}
CONSTRUCTORS = {'date', 'datetime', 'time'}
APPS = ('config', 'core', 'experiments', 'farm', 'hr', 'inventory', 'knowledge', 'messaging', 'monitoring', 'reports',
        'sensors', 'tasks')


def _called(node):
    func = node.func
    return func.attr if isinstance(func, ast.Attribute) else getattr(func, 'id', '')


def _int_of_text(node):
    """`int(...)` or `map(int, ...)`: a number read from text (a constructor fed by it parses a date by hand)."""
    return isinstance(node, ast.Call) and (_called(node) == 'int' or (
        _called(node) == 'map' and node.args and isinstance(node.args[0], ast.Name) and node.args[0].id == 'int'))


def date_parsers_in(tree):
    """(line, what) of each way the code turns text into a date or a time: a parser by name, one reached through getattr
    (a name built at run time from text, `getattr(datetime, 'strp' + 'time')`; a name held in a variable is not seen),
    and a date, datetime or time built from `int(...)`
    or `*map(int, ...)` (a key split by hand). By name: not every spelling, the usual ones."""
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = _called(node)
        if name in PARSERS:
            found.append((node.lineno, name))
        elif name == 'getattr' and len(node.args) > 1 and not (
                isinstance(node.args[1], ast.Constant) and node.args[1].value not in PARSERS):
            texts = [part.value for part in ast.walk(node.args[1]) if isinstance(part, ast.Constant)
                     and isinstance(part.value, str)]
            if any(fragment in text for text in texts for fragment in ('strp', 'iso', 'parse')):
                found.append((node.lineno, 'getattr of a parser'))
        elif name in CONSTRUCTORS and any(_int_of_text(arg.value if isinstance(arg, ast.Starred) else arg)
                                          for arg in node.args):
            found.append((node.lineno, f'{name}(int(...)) by hand'))
    return found


def date_parsers_outside_core_dates():
    found = []
    for app in APPS:
        for path in Path(settings.BASE_DIR, app).rglob('*.py'):
            relative = path.relative_to(settings.BASE_DIR).as_posix()
            if relative == 'core/dates.py' or '/migrations/' in relative or is_test_module(relative):
                continue
            found += [f'{relative}:{line} {what}' for line, what in date_parsers_in(
                ast.parse(path.read_text(encoding='utf-8')))]
    return found


# The third cross-review's bypass probe (farm/zz_bypass.py): each line one way to parse a date by hand.
BYPASS = '''
import re, time as clock
from datetime import date, datetime
getattr(datetime, 'strp' + 'time')(text, '%Y-%m-%d')
date(*map(int, text.split('-')))
date(int(m[1]), int(m[2]), int(m[3]))
clock.strptime(text, '%Y-%m-%d')
'''


class OneDateParserTests(SimpleTestCase):
    def test_the_guard_sees_the_probes_ways(self):
        self.assertEqual(sorted(line for line, _what in date_parsers_in(ast.parse(BYPASS))), [4, 5, 6, 7])
        fine = "getattr(record, 'site')\ndate(day.year, day.month, 1)\n"
        self.assertEqual(date_parsers_in(ast.parse(fine)), [])

    def test_no_code_but_core_dates_parses_a_date_or_a_time_from_text(self):
        self.assertEqual(date_parsers_outside_core_dates(), [])


def _writes_iso(node):
    return any(isinstance(part, ast.Attribute) and part.attr == 'isoformat'
               or isinstance(part, ast.Constant) and isinstance(part.value, str) and '%Y-%m-%d' in part.value
               for part in ast.walk(node))


def _own_nodes(scope):
    """The nodes of a function (its inner functions too), or of a module outside its functions."""
    todo = [scope]
    while todo:
        node = todo.pop()
        yield node
        todo += [child for child in ast.iter_child_nodes(node)
                 if not (isinstance(scope, ast.Module) and isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)))]


def iso_days_said_in(tree):
    """The lines where a day goes into a text as ISO: `_('... %(day)s') % {'day': day.isoformat()}`, the values made just
    before under a name (`values = {...}`, `values['day'] = ...`), and an error's `params=`. A text is whatever stands left
    of a `%` and is not a bare constant: a constant (never translated) is a key, an address or a line of a command."""
    found = set()
    for scope in [tree, *(node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)))]:
        nodes, made = list(_own_nodes(scope)), {}
        for node in nodes:
            for target in node.targets if isinstance(node, ast.Assign) else ():
                target = target.value if isinstance(target, ast.Subscript) else target
                if isinstance(target, ast.Name):
                    made.setdefault(target.id, []).append(node.value)
        for node in nodes:
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod) and not isinstance(node.left, ast.Constant):
                values = node.right
            elif isinstance(node, ast.keyword) and node.arg == 'params':
                values = node.value
            else:
                continue
            named = [value for part in ast.walk(values) if isinstance(part, ast.Name) for value in made.get(part.id, ())]
            if any(_writes_iso(value) for value in (values, *named)):
                found.add(values.lineno)
    return sorted(found)


ISO_SAID = '''
def said(row, day):
    raise ValidationError(_('It ends on %(day)s.') % {'day': day.isoformat()})
def named(row, day):
    values = {'tank': row.code}
    values['day'] = f'{day:%Y-%m-%d}'
    return (_('%(tank)s left on %(day)s.') if row.left else _('%(tank)s came on %(day)s.')) % values
def of_an_error(day):
    raise ValidationError(_('It ends on %(day)s.'), params={'day': day.strftime('%Y-%m-%d')})
'''


class DaysSaidTests(SimpleTestCase):
    """A sentence a person reads says a day as every page does, dd.mm.yyyy (date_format(day, 'DATE_FORMAT'), or day_name):
    16 sentences said "2026-12-28". A label or a value of the activity log is stored as ISO and turned round
    when it is shown (core.logwords); a sentence is not."""

    def test_the_guard_sees_each_way(self):
        self.assertEqual(iso_days_said_in(ast.parse(ISO_SAID)), [3, 7, 9])
        fine = ("def fine(day, row):\n    link = {'date': day.isoformat()}\n    label = f'{row} ({day.isoformat()})'\n"
                "    return _('It ends on %(day)s.') % {'day': day_name(day)}, link, label\n")
        self.assertEqual(iso_days_said_in(ast.parse(fine)), [])

    def test_no_sentence_says_a_day_as_iso(self):
        found = []
        for app in APPS:
            for path in sorted(Path(settings.BASE_DIR, app).rglob('*.py')):
                relative = path.relative_to(settings.BASE_DIR).as_posix()
                if relative == 'core/dates.py' or '/migrations/' in relative or '/management/' in relative or is_test_module(
                        relative):
                    continue
                found += [f'{relative}:{line}' for line in iso_days_said_in(ast.parse(path.read_text(encoding='utf-8')))]
        self.assertEqual(found, [])
