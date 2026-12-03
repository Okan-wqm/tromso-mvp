"""Every edit page, sent back as the page draws it, writes nothing (reviews R8-1, R9-1): no version stepped, no entry in the
activity log, whether the tab's own form writes the record or its service does (a person, a leave request, a punch, a
planned day). An edit sent again is judged by the record's entries since its form's version
(core.crud.own_changes_since): a step without an entry would make the person's own save read as someone else's.

The walk is found, not listed: every tab of core.crud.Resource.registry with an edit page and a versioned record in THE test
world (core/test_world.py, clock at MOMENT), the record its recorded fixtures edit (core.recorded_fixtures._first_record).
What a page posts is read off the fields as the page draws them (each widget's own markup, as a browser sends a form):
what is shown, the ticked boxes, the chosen options, a hidden copy of a first value where the field draws one."""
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
    """What a browser sends of some markup: [(name, value)] of its enabled controls."""

    def __init__(self):
        super().__init__()
        self.sent, self.select, self.options, self.textarea = [], None, [], None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if 'disabled' in attrs:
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
        if tag == 'select' and self.select is not None:
            chosen = [value for value, selected in self.options if selected]
            if not chosen and 'multiple' not in self.select and self.options:
                chosen = [self.options[0][0]]
            self.sent += [(self.select['name'], value) for value in chosen]
            self.select = None
        elif tag == 'textarea' and self.textarea is not None:
            name, text = self.textarea
            self.sent.append((name, text[1:] if text.startswith('\n') else text))
            self.textarea = None


def as_drawn(form):
    """{name: [values]} of what the page posts for `form`: each field as its widget draws it (with the hidden copy of its
    first value where it draws one)."""
    parser = Posted()
    for bound in form:
        parser.feed(str(bound))
    sent = {}
    for name, value in parser.sent:
        sent.setdefault(name, []).append(value)
    return sent


@override_settings(ALLOWED_HOSTS=['localhost', 'testserver'])
class NothingChangedWritesNothingTests(FrozenClock, TestCase):
    NOW = MOMENT

    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        world(cls.admin, Client())

    def edit_page(self, resource):
        """(record, url, page) of the first record of the tab whose edit page the admin opens (a request no longer
        pending, a person's own punch: not editable, the next one is tried), at the tab's own address or a mount's;
        (None, why, None) when none."""
        why = 'no versioned record'
        records = list(resource.queryset().order_by('pk')[:25])
        first = _first_record(resource)
        for record in ([first] if first is not None else []) + [each for each in records if each != first]:
            for mount in (None, *resource.mounts):
                try:
                    url = reverse(resource.url_name('edit', mount), args=[record.pk])
                except NoReverseMatch:
                    why = 'no edit address'
                    continue
                page = self.client.get(url)
                if page.status_code == 200 and page.context and 'form' in page.context:
                    return record, url, page
                why = f'edit page {page.status_code}'
        return None, why, None

    def test_every_edit_page_sent_back_as_drawn_steps_no_version_and_logs_nothing(self):
        self.client.force_login(self.admin)
        checked, wrong, skipped = [], [], {}
        for resource in Resource.registry:
            versioned = 'version' in {field.name for field in resource.model._meta.fields}
            if resource.form_class is None or not resource.allows('change') or not versioned:
                continue
            record, url, page = self.edit_page(resource)
            if record is None:
                skipped[resource.__name__] = url
                continue
            version, entries = record.version, AuditLog.objects.count()
            sent = self.client.post(url, as_drawn(page.context['form']))
            record.refresh_from_db()
            checked.append(resource.__name__)
            if sent.status_code != 302:
                errors = sent.context['form'].errors if sent.context and 'form' in sent.context else ''
                wrong.append(f'{resource.__name__}: refused ({sent.status_code}) {errors}')
            elif record.version != version or AuditLog.objects.count() != entries:
                wrong.append(f'{resource.__name__}: version {version} -> {record.version}, '
                             f'{AuditLog.objects.count() - entries} entries')
        self.assertEqual(wrong, [], ' | '.join([*wrong, f'skipped: {skipped}']))
        self.assertGreaterEqual(len(checked), 30, checked)
        # the tabs whose service writes the record are walked too (review R9-1)
        self.assertEqual({'EmployeeResource', 'LeaveRequestResource', 'AttendanceRecordResource',
                          'ShiftAssignmentResource'} - set(checked), set(), f'skipped: {skipped}')
