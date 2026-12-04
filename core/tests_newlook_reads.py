"""The read pages in the new look (COVERAGE.md branch 3, C4) on THE test world (core/test_world.py, the clock at its
MOMENT): a tab's read page (templates/crud/detail.html: a library document, a knowledge entry, a report, a person and a
leave request under Company › HR and under Production › Team, an experiment on each of its parts) and the read pages of
their own (an alarm, a document's text, Platform settings), each drawn as plates (core/templatetags/readpage.py) on the new
shell, opening no classic dialog, saying everything its classic page says (core.pagesays) in English, Norwegian and
Turkish; each kept for the browser test (frontend/test/prodrest.pages.ts, `read-*`)."""
import re
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.template import Context, Template
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from core.test_world import MOMENT, world
from core.testing import FrozenClock, LookPages

LANGUAGES = ('en', 'nb', 'tr')
OFFICE = 'E-9001'                   # the test world's employee placed in an office department (hr_world)


@override_settings(ALLOWED_HOSTS=['localhost', 'testserver'])
class ReadPagesNextTests(FrozenClock, LookPages, TestCase):
    NOW = MOMENT

    @classmethod
    def setUpTestData(cls):
        cls.signed_in = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        world(cls.signed_in, Client())
        # a pending leave of the office employee and of a production employee: their read pages under Company › HR and
        # under Production › Team offer Approve and Reject (their own pages in the new look)
        from hr.models import Employee, LeaveRequest, LeaveType
        cls.team_member = next(employee for employee in Employee.objects.exclude(employee_number=OFFICE).order_by('pk')
                               if cls.production_reads(employee))
        cls.leave, cls.team_leave = (LeaveRequest.objects.create(
            employee=employee, leave_type=LeaveType.objects.get(code='TAL'),
            first_day=MOMENT.date() + timedelta(days=20), last_day=MOMENT.date() + timedelta(days=21),
            reason='A test reason.') for employee in (Employee.objects.get(employee_number=OFFICE), cls.team_member))

    @classmethod
    def production_reads(cls, employee):
        """Whether Production › Team reads `employee` (its scope: the production departments' people)."""
        client = Client()
        client.force_login(cls.signed_in)
        return client.get(reverse('hr:production_employee_detail', args=[employee.pk])).status_code == 200

    def setUp(self):
        self.client.force_login(self.signed_in)

    def addresses(self):
        """{key: (address, query)} of every read page this branch draws, from the test world's records."""
        from alarms.models import Alarm
        from core.models import PlatformSettings
        from experiments.models import Experiment
        from hr.models import Employee
        from knowledge.models import Document, KnowledgeEntry
        from reports.models import Report
        found = {
            'document': Document.objects.order_by('pk').first(),
            'entry': KnowledgeEntry.objects.order_by('pk').first(),
            'report': Report.objects.order_by('pk').first(),
            'employee': Employee.objects.get(employee_number=OFFICE),
            'experiment': Experiment.objects.order_by('pk').first(),
            'alarm': Alarm.objects.order_by('pk').first(),
            'text': Document.objects.exclude(page_count=None).order_by('pk').first(),
            'settings': PlatformSettings.objects.first(),
        }
        self.assertEqual([key for key, record in found.items() if record is None], [], 'the test world has each record')
        return {
            'document': (reverse('knowledge:document_detail', args=[found['document'].pk]), {}),
            'entry': (reverse('knowledge:knowledgeentry_detail', args=[found['entry'].pk]), {}),
            'report': (reverse('reports:report_detail', args=[found['report'].pk]), {}),
            'employee': (reverse('hr:employee_detail', args=[found['employee'].pk]), {}),
            'team-employee': (reverse('hr:production_employee_detail', args=[self.team_member.pk]), {}),
            'leave': (reverse('hr:leaverequest_detail', args=[self.leave.pk]), {}),
            'team-leave': (reverse('hr:production_leaverequest_detail', args=[self.team_leave.pk]), {}),
            'experiment': (reverse('experiments:experiment_detail', args=[found['experiment'].pk]), {}),
            'experiment-data': (reverse('experiments:experiment_detail', args=[found['experiment'].pk]), {'tab': 'data'}),
            'experiment-team': (reverse('experiments:experiment_detail', args=[found['experiment'].pk]), {'tab': 'team'}),
            'alarm': (reverse('alarms:alarm_detail', args=[found['alarm'].pk]), {}),
            'text': (reverse('knowledge:document_text', args=[found['text'].pk]), {}),
            'settings': (reverse('core:platformsettings_list'), {}),
        }

    def test_every_read_page_says_everything_its_classic_page_says_in_three_languages(self):
        for key, (address, query) in self.addresses().items():
            for language in LANGUAGES:
                with self.subTest(page=key, language=language):
                    main = self.assert_page_says_all(address, query, language, keep=f'read-{key}-{language}')
                    self.assertIn('class="ui-plates"' if key != 'text' else 'ui-plate', main)

    def test_a_tab_read_page_offers_its_edit_and_delete_in_the_head_as_pages(self):
        """crud/detail.html in the new look: All …, Delete and Edit in the page's head, each its own page, never the
        classic dialog; the classic page keeps them under its parts, in the dialog."""
        address, _query = self.addresses()['document']
        old, new = self.look_pages(address)
        head = new[new.index('class="page-head'):new.index('</div>', new.index('ui-head-actions'))]
        self.assertIn('data-variant="primary" href="', head)
        self.assertRegex(head, r'href="[^"]+/delete/"')
        self.assertNotIn('data-modal', head)
        self.assertRegex(old, r'class="form-actions detail-actions">\s*<a class="button button-ghost" href="[^"]+" '
                              r'data-modal-close>')

    def test_a_team_lead_reads_a_leave_request_without_its_reason_in_either_look(self):
        """Review 1, R1-3: the read page as a lead of the person's department reads it, not as the platform admin: the
        same facts in both looks, the reason (the person's and Everyone's only) in neither, and no Edit or Delete the lead
        may not use."""
        from farm.models import ProductionDepartment
        from hr.tests.helpers_people import LEAD_PERMS
        from farm.tests.helpers import role
        lead = get_user_model().objects.create_user('team.lead', 'lead@example.com', 'x')
        lead.groups.add(role('Team lead role', *LEAD_PERMS, 'view_leaverequest'))
        department = self.team_member.postings.filter(production_department__isnull=False).first().production_department
        ProductionDepartment.objects.filter(pk=department.pk).update(manager=lead)
        self.signed_in = lead
        self.client.force_login(lead)
        for language in LANGUAGES:
            with self.subTest(language=language):
                main = self.assert_page_says_all(reverse('hr:production_leaverequest_detail', args=[self.team_leave.pk]),
                                                 language=language)
                self.assertNotIn('A test reason.', main)
                old, new = self.look_pages(reverse('hr:production_leaverequest_detail', args=[self.team_leave.pk]))
                self.assertNotIn('A test reason.', old)
                self.assertNotIn('/delete/', new[new.index('class="page-head'):new.index('class="ui-plates"')])

    def test_a_document_searched_says_where_its_words_are_on_a_plate_of_its_own(self):
        from knowledge.models import Document
        document = Document.objects.exclude(page_count=None).order_by('pk').first()
        main = self.assert_page_says_all(reverse('knowledge:document_detail', args=[document.pk]), {'q': 'zzqq'})
        self.assertIn('data-span="12"', main)


class PlateTagTests(SimpleTestCase):
    """core/templatetags/readpage.py: a part of a read page is the classic detail section it always was in the classic
    look and a plate of the page's grid in the new one; a notice the classic notice or a ui-notice of its tone."""

    def render(self, source, **context):
        return Template('{% load readpage %}' + source).render(Context(context))

    def test_a_plate_is_the_classic_section_in_the_classic_look(self):
        said = self.render('{% plate title %}<p>x</p>{% endplate %}{% plate %}y{% endplate %}', title='Facts <b>', UI_NEXT=False)
        self.assertEqual(said, '<section class="detail-section"><h2 class="section-title">Facts &lt;b&gt;</h2><p>x</p>'
                               '</section><section class="detail-section">y</section>')

    def test_a_plate_in_the_new_look_has_its_head_its_body_and_its_span(self):
        said = self.render('{% plate title span=12 %}<p>x</p>{% endplate %}{% plate %}y{% endplate %}', title='Facts',
                           UI_NEXT=True)
        self.assertEqual(said, '<section class="ui-plate" data-span="12" aria-labelledby="plate-1"><div class="ui-plate-head">'
                               '<h2 id="plate-1">Facts</h2></div><div class="ui-plate-body"><p>x</p></div></section>'
                               '<section class="ui-plate" data-span="6"><div class="ui-plate-body">y</div></section>')

    def test_a_plate_in_an_included_template_keeps_the_page_s_ids_apart(self):
        """Review 1, N5: the head ids count over the whole page, an included template's plates too."""
        from django.template import engines
        engine = engines['django'].engine
        part = engine.from_string('{% load readpage %}{% plate "Inside" %}x{% endplate %}')
        page = engine.from_string('{% load readpage %}{% plate "Outside" %}y{% endplate %}{% include part %}'
                                  '{% plate "Again" %}z{% endplate %}')
        said = page.render(Context({'UI_NEXT': True, 'part': part}))
        self.assertEqual(re.findall(r'<h2 id="(plate-\d+)">', said), ['plate-1', 'plate-2', 'plate-3'])

    def test_a_span_the_grid_has_not_is_refused(self):
        from django.template import TemplateSyntaxError
        with self.assertRaises(TemplateSyntaxError):
            self.render('{% plate "x" span=5 %}y{% endplate %}', UI_NEXT=True)

    def test_a_notice_keeps_its_classic_element_and_takes_the_tone_in_the_new_look(self):
        source = '{% notice "critical" role="alert" as="p" %}Stop{% endnotice %}{% notice "info" %}Note{% endnotice %}'
        self.assertEqual(self.render(source, UI_NEXT=False),
                         '<p class="notice notice-error" role="alert">Stop</p><div class="notice">Note</div>')
        new = self.render(source, UI_NEXT=True)
        self.assertRegex(new, r'^<div class="ui-notice" data-tone="critical" role="alert"><svg class="icon"[^>]*>.*</svg>\s*'
                              r'<div class="ui-notice-body">Stop</div></div><div class="ui-notice"><svg')
        with self.assertRaises(Exception):
            self.render('{% notice "loud" %}x{% endnotice %}', UI_NEXT=True)


class ReadPageTemplateTests(SimpleTestCase):
    """The class "a read page whose parts stay classic in the new look" closed where a read page is written: every tab's
    read page (Resource.detail_template, extending crud/detail.html, whose new look is the ui-plates grid) draws each of its
    parts with {% plate %}, never a classic detail section of its own, which the coverage walk would see inside the grid
    and count as the new look."""

    def test_every_read_page_template_draws_its_parts_as_plates(self):
        from pathlib import Path

        from django.conf import settings

        from django.urls import get_resolver

        from core.crud import Resource
        get_resolver().url_patterns          # every app's tabs declared (their resources imported by the URLconf)
        templates = sorted({resource.detail_template for resource in Resource.registry if resource.detail_template})
        self.assertGreaterEqual(len(templates), 6)
        for name in templates:
            with self.subTest(template=name):
                source = (Path(settings.BASE_DIR) / 'templates' / name).read_text(encoding='utf-8')
                self.assertIn('{% extends "crud/detail.html" %}', source)
                self.assertIn('{% plate', source)
                self.assertNotIn('detail-section', source)
