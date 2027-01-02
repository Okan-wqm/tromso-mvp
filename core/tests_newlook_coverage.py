"""The new look's coverage (COVERAGE.md C7): the class "a page without the new look" closed by one ratchet. The test walks
the application as the test admin in the new look (the `ui` cookie `next`) on THE test world (core/test_world.py, the
clock at MOMENT), from the home page through every link of every page (the rail's menu, each page's own links, the
addresses in its islands' props), and opens at most PER_STATE addresses of each route with the same names in its query
(a list, its filters, its drawer of a unit or a task are states of one route, each opened); then signed out, through the
sign-in frame's pages (SIGNED_OUT) from the sign-in page and the addresses only a mail or a form leads to. Every named route of the URLconf
outside Django's admin (its own look) ends in exactly one of these:

    new look      a page (200, HTML, with <main>) drawn by an island or as plates (`data-island`, `ui-plates`,
                  `ui-plate`, `ui-empty` in its <main>) on the new shell (`data-ui="next"`) at every address opened;
    not a page    a redirect, a file, a fragment without <main>, a refusal (403, 404, 405) at every address opened;
    GAPS          a page that still draws its classic body at one address at least: listed, with what closes it;
    RESTYLED      a classic template restyled in place for the new look (its UI_NEXT branches and [data-ui="next"] rules,
                  COVERAGE.md's NEXT-P): listed, with why it counts as the new look;
    UNREACHED     a route no link of the test world leads to (a POST action, a page opened from a record the world does
                  not have): listed, with why.

The three lists are exact: a gap closed must leave GAPS (the list only shrinks), a new page without the new look fails,
a route that becomes reachable leaves UNREACHED. On a failure the message prints what changed, ready to paste.

What is not held here: whether a classic `data-modal` link of a page could open the classic dialog in the new look. No
link does: frontend/components.ts does not set the dialog up in the new look (frontend/test/dialog-gate.browser.test.ts)."""
import re
from collections import defaultdict, deque
from html import unescape
from urllib.parse import parse_qsl, urljoin, urlsplit

from django.contrib.auth import get_user_model
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import Resolver404, URLResolver, get_resolver, resolve, reverse

from core.test_world import MOMENT, feeding_ops_world, harvest_ops_world, health_ops_world, sensors_world, world
from core.testing import FrozenClock, absent_names

PER_STATE = 2
HREF = re.compile(r'href="([/?][^"#]*)"')
ISLAND_PROPS = re.compile(r'<script id="island-[^"]+" type="application/json">(.*?)</script>', re.S)
ADDRESS_IN_PROPS = re.compile(r'"([/?][^"\s]*)"')
NEW_BODY = re.compile(r'data-island="|class="(?:[^"]*\s)?ui-(?:plates|plate|empty)[\s"]')
NEW_SHELL = re.compile(r'<html[^>]*\sdata-ui="next"')

# What closes each gap (COVERAGE.md's components): C2 a dialog island (the store's count, its two lists, a branch of its own).
# Branch 3 closed C4 (the read pages), C5 (the sign-in frame, walked signed out below) and C6 (the error pages,
# core/tests_newlook_auth.py: they are not routes); branch 2 the store's, Messages', Regulatory reports' and Sensors' dialogs
# and pages (C2, C3, C4 in those apps).
COUNT = ("own branch: multi-grid count (the book's lots with their read-only cells and the lots found: two lists in "
         'one dialog)')
DESIGNER = 'owner decision: port the card designer or accept it as a tool page'

GAPS = {
    'inventory:count': COUNT,
    'monitoring:cardtemplate_create': DESIGNER,
    'monitoring:cardtemplate_edit': DESIGNER,
}

RESTYLED = {
    'core:deleted': 'one server-drawn table for both looks, in the new class names (README, Control centre and Deleted records)',
    'farm:water_calculator': 'its UI_NEXT branches and the [data-ui="next"] .calc-* rules (NEXT-P)',
    'monitoring:monitor': 'monitor-next.css and the next cards (NEXT-P; the Big card and wall on wip/ui-big-card)',
}


# Why a route is not reached by the walk.
POST = 'a POST action: no link leads to it (a GET answers 405, checked)'
FRAGMENT = 'a polled fragment or JSON for a page, not a page'
FILE = 'a file or CSV download'
FORGOTTEN = 'opened from a forgotten clock-out: the test world has none (hr/tests/test_clock_out_given.py opens it, both looks)'
RUNNING = "opened from a running experiment's Data tab: the test world has no placed tank (experiments/tests/test_amend.py)"
POST_BACK = 'a POST action whose GET goes back to a page (checked: a GET is never a page of its own)'
WAY_BACK = "no page: where the form of a task's record goes back to, on to another page (tasks/tests/test_record_of_a_task.py)"
UNREACHED = {
    'alarms:alarm_snooze_end': POST,
    'alarms:alarm_snooze': POST,
    'alarms:alarm_note': POST,
    'alarms:alarm_list_part': FRAGMENT,
    'alarms:alarm_watch_notice': FRAGMENT,
    'alarms:alarm_state': 'where the line of state leads a person who may not open Alarms: the walk’s person may (alarms/tests/test_deadman.py opens it)',
    'core:control_board': FRAGMENT,
    'core:database_export': FILE,
    'core:recorded': 'the link of the flash a create form sent twice is answered with (core.already): the walk sends no form twice',
    'core:set_language': POST_BACK,
    'core:set_theme': POST,
    'inventory:take': ('Take from the store, linked from a treatment whose medicine comes from the store: the test '
                       'world has none (its bath’s source is not recorded)'),
    'core:server_now': FRAGMENT,
    'core:menu_lines': FRAGMENT,
    'core:ui_strip': FRAGMENT,
    'experiments:experiment_release': RUNNING,
    'experiments:experiment_replace': RUNNING,
    'experiments:experiment_revoke': POST_BACK,
    'farm:floor_lift': ('linked from a treatment whose withdrawal a floor holds: the test world has none '
                        '(farm/tests/test_withdrawal_on_screen.py opens it in both looks)'),
    'farm:prescription_file': FILE,
    'farm:withdrawal_case': ('linked from a harvest or a live delivery found inside a withdrawal: the test world has none '
                             '(farm/tests/test_withdrawal_cases.py opens it in both looks)'),
    'farm:temperature_day_again': ('linked from a closed temperature day: the test world has none '
                                   '(farm/tests/test_withdrawal_on_screen.py opens it in both looks)'),
    'farm:water_calculator_results': FRAGMENT,
    'farm:water_unit_chart': FRAGMENT,
    'hr:clock_out_confirm': FORGOTTEN,
    'hr:clock_out_give': FORGOTTEN,
    'hr:leaverequest_shorten': POST,
    'hr:production_leaverequest_shorten': POST,
    'hr:production_clock_out_confirm': FORGOTTEN,
    'hr:production_clock_out_give': FORGOTTEN,
    'hr:production_punch': POST,
    'hr:production_today_board': FRAGMENT,
    'hr:punch': POST,
    'hr:today_board': FRAGMENT,
    'logout': POST,
    'messaging:add_members': POST,
    'messaging:inbox_list': FRAGMENT,
    'messaging:poll': FRAGMENT,
    'messaging:post': POST,
    'messaging:remove_member': POST,
    'messaging:set_role': POST,
    'messaging:title': FRAGMENT,
    'messaging:unread': FRAGMENT,
    'monitoring:cards': FRAGMENT,
    'monitoring:cardtemplate_preview': FRAGMENT,
    'monitoring:pane': FRAGMENT,
    'reports:due_reopen': POST,
    'reports:duty_undo': POST,
    'reports:report_correct': POST,
    'reports:report_submit': POST,
    'sensors:chart_csv': FILE,
    'sensors:dead_letter_payload': FILE,
    'sensors:device_listen': POST,
    'sensors:kept_loss_ack': POST,
    'sensors:live_part': FRAGMENT,
    'tasks:task_note': POST,
    'tasks:task_recorded': WAY_BACK,
    'tasks:task_reopen': POST,
    'tasks:task_start': POST,
    'tasks:task_tick': POST,
}



# Routes a page leads to only from a record or a state the walk's links do not reach on the test world (a report owed in
# a period, an annual duty, a store operation, a card template, a shift on the roster, a leave request under the HR mount):
# opened by address, as seeds of the walk, so their look is measured, not assumed. Each builds its address from the test
# world's records; a seed that finds none fails the test.
def _due_close():
    from urllib.parse import urlencode

    from reports import due
    row = next((row for row in due.due().rows if row.period), None)
    return row and f"{reverse('reports:due_close')}?{urlencode(row.start_query)}"


def _duty_done():
    from farm.models import Site
    from reports import duties
    duty = next(duty for duty in duties.DUTIES if duty.recordable)
    return f"{reverse('reports:duty_done')}?duty={duty.code}&site={Site.objects.get(code='TSN').pk}&year={MOMENT.year}"


def _first(model, route, **filters):
    found = model.objects.filter(**filters).order_by('pk').first()
    return found and reverse(route, args=[found.pk])


OFFICE = 'E-9001'                   # the test world's employee placed in an office department (hr_world)


def _seeds():
    from alarms.models import RecipientRule
    from hr.models import LeaveRequest, ShiftAssignment
    from hr.models.leave import LeaveStatus
    from inventory.models import InventoryOperation
    from monitoring.models import CardTemplate
    from sensors.models import AlarmRule
    return {
        'reports:due_close': _due_close(),
        'reports:duty_done': _duty_done(),
        'alarms:recipientrule_edit': _first(RecipientRule, 'alarms:recipientrule_edit'),
        'inventory:void': _first(InventoryOperation, 'inventory:void'),
        'monitoring:cardtemplate_edit': _first(CardTemplate, 'monitoring:cardtemplate_edit'),
        'sensors:alarmrule_edit': _first(AlarmRule, 'sensors:alarmrule_edit'),
        # the office employee's (Company › HR's realm, which the admin's team scope sees under the HR mount)
        'hr:shiftassignment_edit': _first(ShiftAssignment, 'hr:shiftassignment_edit', employee__employee_number=OFFICE),
        'hr:leaverequest_approve': _first(LeaveRequest, 'hr:leaverequest_approve', status=LeaveStatus.PENDING,
                                          employee__employee_number=OFFICE),
        'hr:leaverequest_reject': _first(LeaveRequest, 'hr:leaverequest_reject', status=LeaveStatus.PENDING,
                                         employee__employee_number=OFFICE),
        # seen by a signed-in person after every password change
        'password_change_done': reverse('password_change_done'),
    }


# The sign-in frame's pages (C5), walked signed out: the sign-in page, and the addresses a mail or a form leads to (the
# page after a reset is asked for, a working reset link, the page after a new password is saved).
SIGNED_OUT = {'login', 'password_reset', 'password_reset_done', 'password_reset_confirm', 'password_reset_complete'}


def _signed_out_seeds(person):
    from django.utils.encoding import force_bytes
    from django.utils.http import urlsafe_base64_encode

    from core import accountmail
    return {
        'password_reset_done': reverse('password_reset_done'),
        'password_reset_confirm': reverse('password_reset_confirm', args=[urlsafe_base64_encode(force_bytes(person.pk)),
                                                                          accountmail.tokens.make_token(person)]),
        'password_reset_complete': reverse('password_reset_complete'),
    }


# Pages only the new look has: the classic look leads to its own page of the same water (farm/water/views.py, system_page.py).
NEXT_ONLY = {'farm:tank_water', 'farm:system_water'}

# What a template names and may not find, each with why it is no mistake: everything else a page names and does not find fails
# the walk (core.testing.absent_names), for Django draws it as nothing.
ABSENT = {
    # A tab's row list is drawn once its record is saved (crud/_row_list.html asks `{% if rows %}`): a new record's form has none.
    'calibrations': 'the row list of a new probe or device', 'checklist': 'the row list of a new task',
    'points': 'the row list of a new temperature profile', 'reorder': 'the row list of a new storage location',
    'suitability': 'the row list of a new feed', 'team': 'the row list of a new experiment',
    'units': 'the row list of a new monitoring board', 'withdrawals': 'the row list of a new medicine',
    # What a shared part may be given, and draws only when it is.
    'at': 'a value of an earlier moment (farm/_water_value.html): the page of now gives none',
    'tick': "the capacity bar's mark (farm/_unit_capacity.html), asked for by the monitoring card alone",
    'in_batches': "the new look's line under the fish count (_production_overview.html)",
    'row.ns': "what keeps the ids of a unit's second card on a wall apart (monitoring/_card_fit.html)",
    'tile.href': 'a tile whose page this role does not open', 'tile.source': 'a tile with no source to name',
    'tile.sub': 'a tile with one line', 'tile.sub2': 'a tile with one line or two',
    'row.water.readings.oxygen_mg_l': 'a unit whose oxygen was never measured: farm/_water_face.html says so in words',
    'row.water.readings.temperature_c': 'a unit whose temperature was never measured: farm/_water_face.html says so in words',
    # What a template asks of an object that answers only sometimes.
    'form.only_batch': 'a feeding is of the unit, not of one batch: its form has none to say (farm/_operation_lines.html)',
    'document.hit_text': 'set by a search of the library alone (knowledge.read)',
    'field.field.widget.input_type': 'a widget that is no plain input (registration/_field.html asks for "password")',
}


# Routes that answered a refusal (a 4xx but 405) or a server error (a 5xx) at a seed's address, each with why. A refusal
# or an error anywhere else (an address a page links to, a seed of a route not listed here) always fails: a broken link.
REFUSED = {
}


def refusal(what):
    """Whether what the walk met is a refusal or an error: a status of 400 to 599 but 405 (a POST action's answer)."""
    return what[:1] in ('4', '5') and what[:3].isdigit() and what[:3] != '405'


def _dummy(converter):
    """A value of a route's parameter for the 405 check (a POST-only view answers before it reads a record)."""
    return {'UUIDConverter': '00000000-0000-0000-0000-000000000000', 'IntConverter': 0}.get(type(converter).__name__, 'x')


def route_patterns(resolver=None, namespace='', converters=None):
    """{'namespace:name': its parameters' converters} of every named route of the URLconf outside Django's admin."""
    resolver, converters, found = resolver or get_resolver(), converters or {}, {}
    for pattern in resolver.url_patterns:
        here = {**converters, **pattern.pattern.converters}
        if isinstance(pattern, URLResolver):
            if pattern.namespace != 'admin':
                found.update(route_patterns(pattern, f'{namespace}{pattern.namespace}:' if pattern.namespace else namespace,
                                            here))
        elif pattern.name:
            found.setdefault(namespace + pattern.name, here)
    return found


def route_names():
    return iter(route_patterns())


def route_of(address):
    """The route name of a local address, or None (not ours, Django's admin, a static file)."""
    try:
        match = resolve(urlsplit(address).path)
    except Resolver404:
        return None
    return None if match.namespace.split(':')[0] == 'admin' else match.view_name


def addresses_in(html, address):
    """The local addresses a page at `address` leads to: its links and the addresses in its islands' props, a query of
    its own (`?task=…`: a drawer) read against the page's path."""
    found = [unescape(each) for each in HREF.findall(html)]
    for block in ISLAND_PROPS.findall(html):
        found += [each.replace('\\u0026', '&') for each in ADDRESS_IN_PROPS.findall(block)]
    found = [urljoin(address, each) if each.startswith('?') else each for each in found]
    return [each for each in found if not each.startswith(('/static/', '/media/'))
            and not any(key == 'ui' for key, _value in parse_qsl(urlsplit(each).query))]


def drawn_new(html):
    main = html[html.find('<main'):html.find('</main>')]
    return bool(NEW_SHELL.search(html)) and bool(NEW_BODY.search(main))


@override_settings(ALLOWED_HOSTS=['localhost', 'testserver'])
class WholeWorld(FrozenClock, TestCase):
    """The test world with every part filled, and its admin: what a walk of every page walks on (core/tests_nonsense.py walks it
    too)."""
    NOW = MOMENT

    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        world(cls.admin, Client())
        feeding_ops_world(cls.admin)
        health_ops_world(cls.admin)
        harvest_ops_world(cls.admin)
        sensors_world(cls.admin)
        # one alarm recipient rule, so its list leads to its edit and delete pages
        from alarms.models import RecipientRule
        from django.contrib.auth.models import Group
        RecipientRule.objects.create(role=Group.objects.get(name='Test role'), created_by=cls.admin)
        # both sites set up for reports from a month back, so reports are owed (Regulatory reports' Close without filing)
        from datetime import timedelta

        from farm.models import Site
        Site.objects.update(production_form='matfisk', reports_from=MOMENT.date() - timedelta(days=30))
        # the office employee's pending leave and planned shift: the HR mount's own decision and roster pages
        from hr.models import Employee, LeaveRequest, LeaveType, Shift, ShiftAssignment
        office = Employee.objects.get(employee_number=OFFICE)
        LeaveRequest.objects.create(employee=office, leave_type=LeaveType.objects.get(code='TAL'),
                                    first_day=MOMENT.date() + timedelta(days=20), last_day=MOMENT.date() + timedelta(days=21),
                                    reason='A test reason.')
        ShiftAssignment.objects.create(employee=office, day=MOMENT.date(), shift=Shift.objects.get(code='TD'))
        # a card template of the farm's own (a copy of a built-in one): its edit and delete pages
        from monitoring.models import CardTemplate
        from monitoring.services import copy_template
        copy_template(cls.admin, CardTemplate.objects.filter(is_builtin=True).order_by('pk').first())


class NewLookCoverageTests(WholeWorld):
    def walk(self):
        """{route: [(address, what it was: 'new', 'classic' or the status of what is not a page)]}, walked breadth first
        from the home page and the seeds as the test admin, then signed out from the sign-in page and the signed-out seeds
        through the sign-in frame's pages only (SIGNED_OUT); the seeds kept for the REFUSED check: a refusal is admitted at
        a listed seed only."""
        self.seeds, self.absent = _seeds(), {}
        self.client.force_login(self.admin)
        seeds = self.seeds
        self.assertEqual([route for route, address in seeds.items() if not address], [], 'a seed found no record')
        opened = self.walk_from(self.client, ['/', *seeds.values()])
        signed_out = _signed_out_seeds(self.admin)
        self.seeds = {**seeds, **signed_out}
        for route, found in self.walk_from(Client(), [reverse('login'), *signed_out.values()], SIGNED_OUT).items():
            opened[route] += found
        return opened

    def walk_from(self, client, start, only=None):
        """The walk from `start` with `client`, through the routes `only` names (None: every route)."""
        opened, states, queue, seen = defaultdict(list), defaultdict(int), deque(start), set(start)
        while queue:
            address = queue.popleft()
            route = route_of(address)
            state = (route, tuple(sorted({key for key, _value in parse_qsl(urlsplit(address).query, keep_blank_values=True)})))
            if route is None or states[state] >= PER_STATE or (only is not None and route not in only):
                continue
            states[state] += 1
            client.cookies['ui'] = 'next'
            try:
                with absent_names() as absent:
                    answer = client.get(address)
                self.absent.update({each: f'{address} ({why})' for each, why in absent.items() if each not in self.absent})
            except Exception as error:   # a server error: said with its address, the walk goes on
                opened[route].append((address, f'server error {type(error).__name__}: {error}'))
                continue
            if answer.status_code in (301, 302, 303, 307, 308):
                led, what = [answer['Location']], f'redirect {answer.status_code}'
            elif answer.status_code == 200 and 'html' in answer.get('Content-Type', '') and '<main' in (
                    html := answer.content.decode()):
                led, what = addresses_in(html, address), 'new' if drawn_new(html) else 'classic'
            else:
                led, what = [], f'{answer.status_code} {answer.get("Content-Type", "")}'.strip()
            opened[route].append((address, what))
            for each in led:
                if each.startswith('/') and each not in seen:
                    seen.add(each)
                    queue.append(each)
        return opened

    def classic(self, addresses):
        """One address of every route again in the classic look, still the one a person has until they choose: what it names and
        does not find goes into `absent`; what does not answer a page is returned in words."""
        problems = []
        self.client.cookies['ui'] = 'classic'
        for address in addresses:
            try:
                with absent_names() as absent:
                    answer = self.client.get(address)
            except Exception as error:
                problems.append(f'server error in the classic look at {address}: {type(error).__name__}: {error}')
                continue
            self.absent.update({each: f'{address}, classic ({why})' for each, why in absent.items() if each not in self.absent})
            if answer.status_code != 200:
                problems.append(f'{address} answers {answer.status_code} in the classic look')
        return problems

    def test_every_route_is_in_the_new_look_or_listed(self):
        opened = self.walk()
        seeds = self.seeds
        routes = set(route_names())
        classic = {route: next(address for address, what in found if what == 'classic')
                   for route, found in opened.items() if any(what == 'classic' for _address, what in found)}
        unreached = routes - set(opened)
        problems = [f'server error at {address}: {what}' for found in opened.values() for address, what in found
                    if what.startswith('server error')]

        def differ(name, listed, found, why):
            if set(listed) != set(found):
                problems.append(f'{name}: {why}\n  newly found (add, with its reason):\n' + ''.join(
                    f"    '{route}': '',  # {found[route] if isinstance(found, dict) else ''}\n"
                    for route in sorted(set(found) - set(listed)))
                    + '  no longer found (remove):\n' + ''.join(f"    '{route}'\n" for route in sorted(set(listed) - set(found))))
        gaps = {route: address for route, address in classic.items() if route not in RESTYLED}
        differ('GAPS', GAPS, gaps, 'pages that draw their classic body in the new look')
        differ('RESTYLED', RESTYLED, {route: address for route, address in classic.items() if route in RESTYLED},
               'restyled classic pages still drawn classic')
        differ('UNREACHED', UNREACHED, {route: '' for route in unreached}, 'routes no link of the test world leads to')
        problems += self.classic(next(address for address, what in found if what in ('new', 'classic'))
                                 for route, found in opened.items()
                                 if route not in SIGNED_OUT | NEXT_ONLY and any(what in ('new', 'classic') for _address, what in found))
        differ('ABSENT', ABSENT, self.absent, 'names a template asks for and does not find, drawn as nothing')
        refused = {route: next(address for address, what in found if refusal(what))
                   for route, found in opened.items() if any(refusal(what) for _address, what in found)}
        differ('REFUSED', REFUSED, refused, 'routes that answered a refusal (4xx but 405) or a 5xx: a broken link unless listed')
        problems += [f'{route} refused at {address}, which is not its seed: a broken link'
                     for route, found in opened.items() if route in REFUSED
                     for address, what in found if refusal(what) and address != seeds.get(route)]
        patterns = route_patterns()
        for route in sorted(route for route, why in UNREACHED.items() if why == POST):
            address = reverse(route, kwargs={name: _dummy(converter) for name, converter in patterns[route].items()})
            answer = self.client.get(address)
            if answer.status_code != 405:
                problems.append(f'{route} is listed as a POST action, but a GET of {address} answers {answer.status_code}')
        for route in sorted(route for route, why in UNREACHED.items() if why == POST_BACK):
            address = reverse(route, kwargs={name: _dummy(converter) for name, converter in patterns[route].items()})
            answer = self.client.get(address)
            if answer.status_code == 200:
                problems.append(f'{route} is listed as a POST action, but a GET of {address} answers a page')
        self.assertFalse(set(GAPS) & set(UNREACHED) or set(RESTYLED) & set(UNREACHED) or set(GAPS) & set(RESTYLED),
                         'a route is in two lists')
        self.assertFalse((set(GAPS) | set(RESTYLED) | set(UNREACHED)) - routes, 'a listed route the URLconf does not have')
        self.assertTrue(all(str(why).strip() for why in (*GAPS.values(), *RESTYLED.values(), *UNREACHED.values(),
                                                         *REFUSED.values())),
                        'every listed route says why')
        new = sorted(route for route, found in opened.items() if all(what == 'new' for _address, what in found))
        if problems:
            not_pages = sorted(f'{route}: {found}' for route, found in opened.items()
                               if not any(what in ('new', 'classic') for _address, what in found))
            self.fail(f'{len(routes)} routes, {len(new)} in the new look, {len(classic)} classic, {len(unreached)} '
                      f'unreached\n' + '\n'.join(problems) + '\nnot pages (for the record):\n  ' + '\n  '.join(not_pages))


class RefusalRuleTests(SimpleTestCase):
    """What the walk counts as a refusal or an error, which fails it unless listed (review D2-5): every 4xx but 405 (a POST
    action's answer to a GET) and every 5xx; never a page, a redirect or a server error said by its exception."""

    def test_a_4xx_but_405_and_a_5xx_are_refusals(self):
        for what in ('400 text/html', '403 text/html', '404 text/html', '429 text/plain', '500 text/html', '503 '):
            self.assertTrue(refusal(what), what)
        for what in ('405 text/html', 'redirect 302', 'new', 'classic', '200 application/json',
                     'server error AttributeError: x'):
            self.assertFalse(refusal(what), what)
