"""Every edit page, sent back as the page draws it, writes nothing (reviews R8-1, R9-1): no version stepped, no entry in the
activity log, whether the tab's own form writes the record or its service does (a person, a leave request, a punch, a
planned day). An edit sent again is judged by the record's entries since its form's version
(core.crud.own_changes_since): a step without an entry would make the person's own save read as someone else's.

The walk is found, not listed: every tab of core.crud.Resource.registry with an edit page and a versioned record in THE test
world (core/test_world.py, clock at MOMENT), the record its recorded fixtures edit (core.recorded_fixtures._first_record)
or, when the admin cannot open its edit page, the next; the tabs it does not reach (NOT_WALKED) and those whose first
record its form refuses (REFUSED_FIRST) are named, each with why, and both lists only shrink. What a page posts is read
off the page itself, as a browser sends its edit form (the form that carries the record's version): what is shown, the
ticked boxes, the chosen options, the hidden inputs, the rows drawn inside it."""
from html.parser import HTMLParser

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import NoReverseMatch, reverse

from core.crud import Resource
from core.models import AuditLog
from core.recorded_fixtures import _first_record
from core.test_world import MOMENT, world
from core.testing import FrozenClock


class Posted(HTMLParser):
    """What a browser sends of each form of a page: [[(name, value)] of its enabled controls], in the page's order."""

    def __init__(self):
        super().__init__()
        self.forms, self.sent, self.select, self.options, self.textarea = [], None, None, [], None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'form':
            self.sent = []
            self.forms.append(self.sent)
            return
        if 'disabled' in attrs or self.sent is None:
            return
        if tag == 'input' and attrs.get('name'):
            kind = (attrs.get('type') or 'text').lower()
            if kind in ('submit', 'button', 'image', 'reset', 'file'):
                return
            if kind in ('checkbox', 'radio') and 'checked' not in attrs:
                return
            self.sent.append((attrs['name'], attrs.get('value') or ('on' if kind in ('checkbox', 'radio') else '')))
        elif tag == 'select' and attrs.get('name'):
            self.select, self.options = attrs, []
        elif tag == 'option' and self.select is not None:
            self.options.append((attrs.get('value', ''), 'selected' in attrs))
        elif tag == 'textarea' and attrs.get('name'):
            self.textarea = [attrs['name'], '']

    def handle_data(self, data):
        if self.textarea is not None:
            self.textarea[1] += data

    def handle_endtag(self, tag):
        if tag == 'form':
            self.sent = None
        elif tag == 'select' and self.select is not None:
            chosen = [value for value, selected in self.options if selected]
            if not chosen and 'multiple' not in self.select and self.options:
                chosen = [self.options[0][0]]
            if self.sent is not None:
                self.sent += [(self.select['name'], value) for value in chosen]
            self.select = None
        elif tag == 'textarea' and self.textarea is not None:
            name, text = self.textarea
            if self.sent is not None:
                self.sent.append((name, text[1:] if text.startswith('\n') else text))
            self.textarea = None


def as_drawn(html):
    """{name: [values]} of what the page posts with its edit form: the form of the page that carries a version."""
    parser = Posted()
    parser.feed(html)
    form = next((each for each in parser.forms if any(name == 'version' for name, _value in each)), None)
    sent = {}
    for name, value in form or []:
        sent.setdefault(name, []).append(value)
    return sent


# The tabs the walk does not reach, each with why: the list only shrinks (a tab that becomes reachable must leave it, and a
# tab that drops out must be added here, in review: review R10-2).
NOT_WALKED = {
    'CardTemplateResource': "the test world's card templates are the built-in ones, which are copied, never changed",
    'HandlingPlanItemResource': 'the test world has no handling plan item',
    'HealthEventResource': 'the test world has no health event',
    'ProductionPlanResource': 'the test world has no production plan',
    'RecipientRuleResource': 'the test world has no rule on who is told of an alarm',
}
# The tabs whose first record its own form refuses as drawn, the next one walked instead, each with why: the list only
# shrinks too. A form that refuses its own drawn page is a finding, not a skip.
REFUSED_FIRST = {
    'LeaveRequestResource': "the test world's first request is decided: its page is told it can no longer be changed (R10-4)",
    'TaskResource': "the test world's task due today for nobody, made past the form, which asks for someone",
    'TaskSeriesResource': "the test world's paused series has nobody, made past the form, which asks for someone",
}
# The tabs whose first record the test world made past their form's rules, so no page could hold it as it is: passed
# over, the next walked, each with why; the list only shrinks too.
PAST_RULES_FIRST = {
    'FeedingProtocolResource': "the test world's protocol assigned while still a draft (an assigned protocol is never one)",
}
# How many tabs the walk sends a page back for: at least these (review R10-2).
WALKED_AT_LEAST = 46


@override_settings(ALLOWED_HOSTS=['localhost', 'testserver'])
class NothingChangedWritesNothingTests(FrozenClock, TestCase):
    NOW = MOMENT

    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        world(cls.admin, Client())
        # the world's equipment has no system link, which its form requires: each linked to a system of its site, so the
        # walk sends its page back (its links are the case review R8-3 found)
        from farm.models import Equipment, EquipmentSystem, System
        for equipment in Equipment.objects.filter(system_links__isnull=True).select_related('production_department'):
            system = System.objects.filter(site_id=equipment.production_department.site_id).order_by('pk').first()
            if system is not None:
                EquipmentSystem.objects.create(equipment=equipment, system=system, is_primary=True)

    def edit_pages(self, resource):
        """(record, url, page) of each record of the tab whose edit page the admin opens (a request no longer pending, a
        person's own punch: not editable; a built-in is copied, never changed), at the tab's own address or a mount's,
        the record the recorded fixtures edit first; at the end (None, why, None)."""
        why = 'no versioned record'
        records = list(resource.queryset().order_by('pk')[:25])
        first = _first_record(resource)
        ordered = ([first] if first is not None else []) + [each for each in records if each != first]
        for record in ordered[1:] if resource.__name__ in PAST_RULES_FIRST else ordered:
            if getattr(record, 'is_builtin', False):
                why = 'built in: not edited'
                continue
            for mount in (None, *resource.mounts):
                try:
                    url = reverse(resource.url_name('edit', mount), args=[record.pk])
                except NoReverseMatch:
                    why = 'no edit address'
                    continue
                page = self.client.get(url)
                if page.status_code == 200 and page.context and 'form' in page.context:
                    yield record, url, page
                    break
                why = f'edit page {page.status_code}'
        yield None, why, None

    def test_every_edit_page_sent_back_as_drawn_steps_no_version_and_logs_nothing(self):
        self.client.force_login(self.admin)
        checked, wrong, skipped, refused_first = [], [], {}, set()
        for resource in Resource.registry:
            versioned = 'version' in {field.name for field in resource.model._meta.fields}
            if resource.form_class is None or not resource.allows('change') or not versioned:
                continue
            refused = None
            for record, url, page in self.edit_pages(resource):
                if record is None:
                    if refused is not None:            # no record of the tab its own form takes back as it is drawn
                        wrong.append(refused)
                    else:
                        skipped[resource.__name__] = url
                    break
                version, entries = record.version, AuditLog.objects.count()
                sent = self.client.post(url, as_drawn(page.content.decode()))
                record.refresh_from_db()
                if sent.status_code != 302:
                    errors = sent.context['form'].errors if sent.context and 'form' in sent.context else ''
                    refused = refused or f'{resource.__name__}: refused ({sent.status_code}) {errors}'
                    continue
                checked.append(resource.__name__)
                if refused is not None:
                    refused_first.add(resource.__name__)
                    if resource.__name__ not in REFUSED_FIRST:
                        wrong.append(refused)
                if record.version != version or AuditLog.objects.count() != entries:
                    entry = AuditLog.objects.order_by('-created_at').first()
                    wrong.append(f'{resource.__name__}: version {version} -> {record.version}, '
                                 f'{AuditLog.objects.count() - entries} entries {entry.changes if entry else ""}')
                break
        self.assertEqual(wrong, [], ' | '.join(wrong))
        self.assertEqual(skipped.keys(), NOT_WALKED.keys(), f'not walked: {skipped}')
        self.assertEqual(refused_first, set(REFUSED_FIRST), 'a first record refused, the next walked')
        self.assertGreaterEqual(len(checked), WALKED_AT_LEAST, len(checked))
        self.assertLessEqual(set(PAST_RULES_FIRST), set(checked), 'a tab passed over for its first record is walked')
        # the tabs whose service writes the record are walked too (review R9-1)
        self.assertEqual({'EmployeeResource', 'LeaveRequestResource', 'AttendanceRecordResource',
                          'ShiftAssignmentResource'} - set(checked), set())
