"""Whoever suspects a listed disease tells Mattilsynet and records it (reports/notice.py; dyrehelseforskriften § 7: at once, the person
in charge and every other person), and until it is told the duty stands first on every overview of who works with the fish. The vet
review's finding 7: a PD suspected 43 days ago was on no overview, and the vet got a 403 from Reports."""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.urls import reverse
from django.utils import timezone

from config import attention
from config.company import overview as company_overview
from config.company_props import overview_props
from config.control import health as health_signs, stock as stock_signs
from core import roles
from core.models import AuditLog
from farm.health import notices
from farm.models import HealthEvent
from farm.tests.helpers import no_round_asked, role

from ..models import Report
from .helpers import day
from .test_notices import NoticeTestCase


class ToldCase(NoticeTestCase):
    """ISA suspected in M-01 on 20.10.2026; the vet has the ready role Fish health and nothing else."""

    def setUp(self):
        super().setUp()
        no_round_asked(self)
        roles.create([roles.ready_role('fish-health')])
        self.vet = self.person('vet', group=Group.objects.get(name='Fish health'))
        self.keeper = self.person('keeper', 'view_tank', 'view_stockoperation')
        self.url = f"{reverse('reports:notice')}?health_event={self.event.pk}"
        self.client.force_login(self.vet)

    def person(self, name, *codenames, group=None):
        person = get_user_model().objects.create_user(name, f'{name}@example.com', 'x')
        person.groups.add(group or role(f'{name} role', *codenames))
        return person

    def data(self, **overrides):
        form = self.client.get(self.url).context['form']
        given = {name: form[name].value() for name in form.fields}
        return {**{name: value.isoformat(timespec='minutes') if hasattr(value, 'isoformat') else str(value or '')
                   for name, value in given.items()}, 'channel': 'telephone', **overrides}

    def told(self, event=None):
        return notices.told_of(notices.told([event or self.event]), event or self.event)


class VetTests(ToldCase):
    def test_the_vet_records_the_call_and_the_event_is_told_of(self):
        self.assertEqual(self.client.get(reverse('reports:report_list')).status_code, 403)
        for look in ('classic', 'next'):
            self.assertContains(self.client.get(self.url, {'health_event': str(self.event.pk), 'ui': look}), 'Tell Mattilsynet first')
        answer = self.client.post(self.url, self.data(measures='M-01 kept apart'))
        self.assertEqual(answer.status_code, 302)
        report = Report.objects.get()
        self.assertEqual((report.kind, report.health_event, report.channel, report.submitted_by, report.measures),
                         ('disease', self.event, 'telephone', self.vet, 'M-01 kept apart'))
        self.assertIsNotNone(report.submitted_at)
        self.assertIsNotNone(self.told())
        self.assertEqual(notices.waiting(), [])
        self.assertEqual(AuditLog.objects.filter(entity_id=report.pk, user=self.vet).count(), 2)        # made, and filed

    def test_a_form_needs_its_receipt_the_time_it_was_found_and_who_to_reach(self):
        answer = self.client.post(self.url, self.data(channel='altinn', contact_email=''))
        self.assertEqual((answer.status_code, set(answer.context['form'].errors)), (422, {'found_at', 'contact_email', 'contact_phone'}))
        written = {'channel': 'altinn', 'found_at': '2026-10-20T08:00', 'contact_phone': '+47 98989898'}
        answer = self.client.post(self.url, self.data(**written))                # the e-mail: the person's own, filled in
        self.assertEqual((answer.status_code, list(answer.context['form'].errors)), (422, ['reference']))
        self.assertEqual(Report.objects.count(), 0, 'nothing is half written')
        answer = self.client.post(self.url, self.data(**written, reference='AR123'))
        self.assertEqual(answer.status_code, 302)
        self.assertEqual(Report.objects.get().reference, 'AR123')

    def test_a_time_ahead_or_before_the_event_is_refused(self):
        ahead = timezone.localtime(timezone.now() + timedelta(hours=30)).strftime('%Y-%m-%dT%H:%M')
        for at in (ahead, '2026-10-19T08:00'):
            answer = self.client.post(self.url, self.data(told_at=at))
            self.assertEqual((answer.status_code, list(answer.context['form'].errors)), (422, ['told_at']), at)

    def test_told_twice_is_one_notice_and_says_so(self):
        data = self.data()
        self.client.post(self.url, data)
        answer = self.client.post(self.url, data)
        self.assertEqual((answer.status_code, Report.objects.count()), (422, 1))
        self.assertIn('owes no notice any more', str(answer.context['form'].non_field_errors()))

    def test_another_diagnosis_is_told_as_a_correction(self):
        self.client.post(self.url, self.data())
        HealthEvent.objects.filter(pk=self.event.pk).update(diagnosis='pd')
        self.event.refresh_from_db()
        self.assertEqual(notices.waiting(), [self.event])
        self.assertEqual(self.client.post(self.url, self.data()).status_code, 302)
        first, second = Report.objects.order_by('submitted_at', 'created_at')
        self.assertEqual((second.corrects, notices.waiting()), (first, []))

    def test_a_draft_somebody_began_is_the_one_filed(self):
        self.client.force_login(self.user)
        _response, draft = self.notice()
        self.client.force_login(self.vet)
        self.assertEqual(self.client.post(self.url, self.data(what_happened='ISA suspected, told by phone')).status_code, 302)
        draft.refresh_from_db()
        self.assertEqual((Report.objects.count(), draft.what_happened, draft.submitted_by), (1, 'ISA suspected, told by phone', self.vet))

    def test_an_event_serious_for_the_welfare_is_a_welfare_notice(self):
        HealthEvent.objects.filter(pk=self.event.pk).update(diagnosis='', confirmation='', serious_welfare=True, kind='mortality')
        self.assertEqual(self.client.post(self.url, self.data()).status_code, 302)
        self.assertEqual((Report.objects.get().kind, notices.waiting()), ('welfare', []))

    def test_the_site_manager_files_it_too(self):
        """Where the vet is not at the site, who suspects it there can be its manager."""
        roles.create([roles.ready_role('site-manager')])
        manager = self.person('manager', group=Group.objects.get(name='Site manager'))
        self.assertEqual(attention.to_notify(manager)[0].url, self.url)
        self.client.force_login(manager)
        self.assertEqual(self.client.post(self.url, self.data()).status_code, 302)
        self.assertEqual((Report.objects.get().submitted_by, notices.waiting()), (manager, []))

    def test_who_has_not_the_right_gets_no_page(self):
        for person in (self.keeper, self.person('reader', 'view_healthevent')):
            self.client.force_login(person)
            self.assertEqual((self.client.get(self.url).status_code, self.client.post(self.url, {}).status_code), (403, 403))
        self.assertEqual(Report.objects.count(), 0)


class OverviewTests(ToldCase):
    def test_it_stands_first_on_every_overview_until_it_is_told(self):
        for person in (self.vet, get_user_model().objects.create_superuser('boss', 'boss@example.com', 'x')):
            [row] = attention.to_notify(person)
            self.assertEqual((row.status, row.title, row.head), ('critical', 'Fjord', '1 listed disease to notify Mattilsynet of'))
            self.assertIn('Infectious salmon anaemia (ISA)', row.text)
        self.assertEqual(attention.to_notify(self.vet)[0].url, self.url)
        self.assertEqual(company_overview(self.vet)['urgent'][0].kind, 'notice')
        tile = overview_props(self.vet, found=company_overview(self.vet))['today']['tiles'][0]
        self.assertEqual((tile['label'], tile['figure'], tile['status']), ('Notify Mattilsynet', '1', 'critical'))
        self.assertIn('critical', {sign.status for sign in health_signs(self.vet)})
        for look in ('classic', 'next'):
            self.assertContains(self.client.get(reverse('production_home'), {'ui': look}), 'Infectious salmon anaemia (ISA)')
        self.client.post(self.url, self.data())
        for person in (self.vet, self.keeper):
            self.assertEqual(attention.to_notify(person), [])

    def test_who_works_with_the_fish_alone_is_told_the_duty_and_not_the_disease(self):
        [row] = attention.to_notify(self.keeper)
        self.assertEqual((row.status, row.title, row.url), ('critical', 'Fjord', reverse('farm:production_units')))
        self.assertIn('whoever suspects a listed disease must notify it', row.text)
        self.assertNotIn('ISA', row.text)
        self.assertEqual([sign.text for sign in stock_signs(self.keeper)], ['1 listed disease to notify Mattilsynet of'])
        self.assertEqual(attention.to_notify(self.person('store', 'view_site')), [])

    def test_a_listed_disease_stands_before_a_welfare_event_and_the_oldest_first(self):
        other = HealthEvent.objects.create(site=self.sea, date=day(10, 1), kind='mortality', serious_welfare=True)
        older = HealthEvent.objects.create(site=self.sea, date=day(10, 2), kind='vet_visit', diagnosis='pd', confirmation='suspected')
        self.assertEqual([row.key for row in attention.to_notify(self.vet)],
                         [f'notice-{event.pk}' for event in (older, self.event, other)])
