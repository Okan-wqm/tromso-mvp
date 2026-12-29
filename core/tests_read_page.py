"""The read page of every tab (core.crud.DetailView, core/readable.py; XCK-5) on THE test world (core/test_world.py, the
clock at its MOMENT): a person whose role only reads opens every tab's record, in both looks, and finds each field of its
form there; the list's title leads to it; what the log keeps private stays private; and whom to call at a site stands first
on the site's page and on the page of an alarm there."""
import html
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import translation

from alarms.models import Alarm, RecipientRule
from core import readable, sealing
from core.crud import Resource
from core.formpayload import kind_of
from core.test_world import MOMENT, world
from core.testing import FrozenClock
from farm.models import HandlingPlanItem, HealthEvent, ProductionPlan, Site, SiteContact
from farm.stock.read import fish_now
from farm.tests.helpers import role

LONG = 'MARK ' + 'long advice ' * 40 + 'END'         # longer than a list shows of it

# Tabs whose list does not lead to the read page: what a person reads there is already the record.
READ_ON_ITS_LIST = {
    'TaskResource': 'the list opens the task in its drawer, with everything it holds',
    'ShiftAssignmentResource': 'the schedule is a week of boxes, not rows of records',
    'SchedulingSettingsResource': 'the page is the one record',
    'PlatformSettingsResource': 'the page is the one record',
}


def said(page):
    """A page's text as a person reads it: entities as their characters, white space as one space."""
    return ' '.join(html.unescape(page.content.decode()).split())


@override_settings(ALLOWED_HOSTS=['localhost', 'testserver'])
class ReadPageTests(FrozenClock, TestCase):
    NOW = MOMENT

    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        world(cls.admin, Client())
        cls.reader = get_user_model().objects.create_user('reader', password='x')
        # every Read, and Everyone: whose people's records a person reaches is HR's own scope, not the page's
        cls.reader.groups.add(role('Reads all', 'all_employee', *Permission.objects.filter(
            codename__startswith='view_').values_list('codename', flat=True)))
        cls.stranger = get_user_model().objects.create_user('stranger', password='x')
        # a record of each tab the test world has none of
        site, stocked = Site.objects.get(code='TSN'), min(fish_now('unit_id', 'batch_id'), key=str)
        cls.event = HealthEvent.objects.create(site=site, date=MOMENT.date() - timedelta(days=1), kind='observation',
                                               findings=LONG, recommendations=LONG)
        RecipientRule.objects.create(site=site, user=cls.reader)
        ProductionPlan.objects.create(batch_id=stocked['batch_id'], target_weight_g=4000)
        HandlingPlanItem.objects.create(kind='transport', date=MOMENT.date() + timedelta(days=3), unit_id=stocked['unit_id'],
                                        batch_id=stocked['batch_id'])

    def setUp(self):
        self.client.force_login(self.reader)

    def request(self, user):
        request = RequestFactory().get('/')
        request.user, request.session = user, {}
        return request

    def record(self, resource, user=None):
        """(a record of the tab the person reaches, the place it is served at): the record with the most rows in its lists
        (a site with contacts), at the first of the tab's places that shows the person one (a plan of the production's
        people under Production › Team)."""
        for mount in (None, *resource.mounts):
            request = self.request(user or self.reader)
            request.mount = mount
            with sealing.as_viewer(request.user):
                records = list(resource.visible(request).order_by('pk')[:50])
            if records:
                return max(records, key=lambda each: sum(
                    rows.rows(each).count() for rows in resource.row_lists if rows.applies_to(each))), mount
        raise AssertionError(f'{resource.__name__}: the test world has no record the reader reaches')

    def tabs(self):
        """(tab, a record of it, its place) for each tab with a read page made from its form."""
        for resource in Resource.registry:
            if resource.detail_template == Resource.detail_template and '.tests' not in resource.__module__:
                yield resource, *self.record(resource)

    def test_who_may_only_read_sees_every_field_of_every_tabs_record_in_both_looks_in_their_language(self):
        for resource, record, mount in self.tabs():
            url = reverse(resource.url_name('detail', mount), args=[record.pk])
            for look, language in (('classic', 'nb'), ('next', 'tr')):
                with self.subTest(tab=resource.__name__, look=look):
                    page = self.client.get(url, {'ui': look}, headers={'accept-language': language})
                    self.assertEqual(page.status_code, 200)
                    text = said(page)
                    self.assertIn(f'lang="{language}"', text)
                    with sealing.as_viewer(self.reader), translation.override(language):
                        form = resource.form(self.request(self.reader), instance=record)
                        labels = [str(bound.label) for tab in form.tab_list() for fieldset in tab['fieldsets']
                                  for bound in fieldset['fields'] if kind_of(bound.field.widget) not in readable.NOT_A_VALUE]
                    self.assertTrue(labels)
                    self.assertEqual([label for label in labels if f'<dt>{label}</dt>' not in text], [])
                    self.assertNotIn(reverse(resource.url_name('edit', mount), args=[record.pk]) + '"', text)
        self.client.force_login(self.stranger)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_a_value_nothing_works_with_says_information_only_beside_it(self):
        noted = {}
        for resource, record, mount in self.tabs():
            url = reverse(resource.url_name('detail', mount), args=[record.pk])
            for look in ('classic', 'next'):
                page = self.client.get(url, {'ui': look})
                facts = [fact for part in page.context['parts'] for block in part['blocks'] for fact in block.get('facts', ())]
                notes = [fact for fact in facts if fact['note']]
                with self.subTest(tab=resource.__name__, look=look):
                    self.assertEqual(said(page).count('<span class="muted">Information only</span>'), len(notes))
                    self.assertFalse([fact for fact in notes if fact['value']['empty']])
                noted[resource.__name__] = {fact['label'] for fact in notes}
        self.assertLessEqual({'Status'}, noted['SystemResource'])
        self.assertLessEqual({'Status'}, noted['EquipmentResource'])
        self.assertLessEqual({'Material'}, noted['TankResource'])
        self.assertLessEqual({'Protocol'}, noted['ChannelResource'])
        self.assertNotIn('Max biomass (kg)', noted['SystemResource'])       # a rule follows it

    def test_the_lists_title_leads_there_who_may_not_edit_and_to_the_form_who_may(self):
        for resource, record, mount in self.tabs():
            if resource.__name__ in READ_ON_ITS_LIST:
                continue
            for look in ('classic', 'next'):
                with self.subTest(tab=resource.__name__, look=look):
                    self.client.force_login(self.reader)
                    listed = said(self.client.get(reverse(resource.url_name('list', mount)), {'ui': look}))
                    prefix = reverse(resource.url_name('list', mount))
                    self.assertRegex(listed, rf'{prefix}[0-9a-f-]+/view/"')
                    self.assertNotRegex(listed, rf'{prefix}[0-9a-f-]+/"')
        self.client.force_login(self.admin)
        site = Site.objects.get(code='TSN')
        for look in ('classic', 'next'):
            self.assertIn(reverse('farm:site_edit', args=[site.pk]) + '"', said(self.client.get(
                reverse('farm:site_list'), {'ui': look})))
            # and the form leads to the page, the page to the form
            self.assertIn(reverse('farm:site_detail', args=[site.pk]), said(self.client.get(
                reverse('farm:site_edit', args=[site.pk]), {'ui': look})))
            self.assertIn(reverse('farm:site_edit', args=[site.pk]) + '"', said(self.client.get(
                reverse('farm:site_detail', args=[site.pk]), {'ui': look})))

    def test_a_persons_own_words_say_private_text_and_a_sites_contact_its_number(self):
        from hr.resources import ShiftAssignmentResource
        plan, mount = self.record(ShiftAssignmentResource)
        type(plan).objects.filter(pk=plan.pk).update(note='MARK own words')
        page = said(self.client.get(reverse(ShiftAssignmentResource.url_name('detail', mount), args=[plan.pk])))
        self.assertNotIn('MARK', page)
        self.assertIn('Private text', page)
        site = Site.objects.get(code='TSN')
        Site.objects.filter(pk=site.pk).update(site_manager='Test Manager', contact_phone='+47 900 00 001')
        SiteContact.objects.create(site=site, name='Test Night', role='Night guard', phone='900 00 002')
        for look in ('classic', 'next'):
            page = said(self.client.get(reverse('farm:site_detail', args=[site.pk]), {'ui': look}))
            for words in ('Test Manager', 'href="tel:+4790000001"', 'Test Night', 'Night guard', 'href="tel:90000002"'):
                self.assertIn(words, page)
            # first on the page, before the site's name and code
            self.assertLess(page.index('Test Manager'), page.index('<dt>Site code</dt>'))

    def test_an_alarms_page_says_whom_to_call_to_who_may_read_the_site(self):
        alarm = Alarm.objects.filter(site__isnull=False).first()
        SiteContact.objects.create(site=alarm.site, name='Test Night', phone='900 00 002')
        url = reverse('alarms:alarm_detail', args=[alarm.pk])
        for look in ('classic', 'next'):
            page = said(self.client.get(url, {'ui': look}))
            self.assertIn(f'Contacts at {Site.objects.get(pk=alarm.site_id).name}', page)
            self.assertIn('href="tel:90000002"', page)
        alarms_only = get_user_model().objects.create_user('alarms.only', password='x')
        alarms_only.groups.add(role('Reads alarms', 'view_alarm'))
        self.client.force_login(alarms_only)
        page = said(self.client.get(url))
        self.assertNotIn('Test Night', page)
        self.assertNotIn('Contacts at', page)

    def test_a_long_text_the_list_cuts_is_there_whole(self):
        page = said(self.client.get(reverse('farm:healthevent_detail', args=[self.event.pk])))
        self.assertEqual(page.count(LONG), 2)


class TelephoneTests(SimpleTestCase):
    def test_a_number_typed_for_people_is_called_and_words_are_not(self):
        for typed, called in (('+47 900 00 001', 'tel:+4790000001'), ('(900) 00-002', 'tel:90000002'), ('110', 'tel:110'),
                              ('900\u00a000\u00a0002', 'tel:90000002'), ('ring the office', None), ('900 00 002 ext. 4', None),
                              ('90 / 91', None), ('', None), ('٩٠٠٠٠', None)):
            with self.subTest(typed=typed):
                self.assertEqual(readable.telephone(typed), called)
