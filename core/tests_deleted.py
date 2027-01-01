"""Deleted records (core.deleted): one line for each deletion with what went along, its filters, and the way back of each: brought back
with its children, under a new name when its own is taken, after its parent when that is deleted too; a voided record is entered again
instead. The restore itself: farm/tests/test_restore.py; a hidden trial: experiments/tests/test_deleted_sealed.py."""
from datetime import datetime, timedelta
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import transaction
from django.test import TestCase
from django.urls import reverse

from core import dates, deleted, softdelete
from core.models import AuditLog
from farm.models import ProductionDepartment, Site, StockOperation, Supplier
from farm.stock import services as stock
from farm.tests.helpers import stock_fish
from farm.tests.test_stock import make_unit
from messaging import services as messages
from messaging.models import Conversation

LIST = reverse('core:deleted')


class DeletedCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        cls.site = Site.objects.create(name='Bergen', code='BG')
        cls.hall = ProductionDepartment.objects.create(site=cls.site, name='Hall', code='HA')

    def setUp(self):
        self.client.force_login(self.admin)

    def gone(self, record, by=None, at=None):
        with transaction.atomic():
            softdelete.execute(softdelete.plan_delete(record), by or self.admin)
        return type(record).all_objects.get(pk=record.pk)

    def rows(self, **asked):
        return [row.record for row in self.client.get(LIST, asked).context['rows']]

    def url(self, record):
        return reverse('core:deleted_record', args=[record._meta.db_table, record.pk])


class ChannelTests(DeletedCase):
    """A channel of Messages goes when its last member leaves it. The admin has no page of it (what people write is theirs), so this
    page is its only way back; the activity log calls it "channel", as it calls a sensor's."""

    def test_a_channel_its_last_member_left_is_found_by_its_name_and_comes_back_with_them(self):
        channel = messages.create_channel(self.admin, 'Hall A')
        messages.leave(self.admin, channel.pk)
        self.assertEqual([self.rows(**asked) for asked in ({}, {'q': 'hall a'}, {'q': 'hall b'}, {'back': 'back'}, {'area': 'messages'})],
                         [[channel], [channel], [], [channel], [channel]])
        self.assertContains(self.client.get(LIST), 'Hall A')
        self.assertRedirects(self.client.post(self.url(channel)), LIST)
        self.assertEqual([member.user for member in Conversation.objects.get(pk=channel.pk).participants.all()], [self.admin])

    def test_one_whose_name_another_channel_took_asks_for_a_new_one(self):
        channel = messages.create_channel(self.admin, 'Hall A')
        messages.leave(self.admin, channel.pk)
        messages.create_channel(self.admin, 'HALL A')
        self.assertEqual([field['name'] for field in self.client.get(self.url(channel)).context['taken']], ['name'])
        self.client.post(self.url(channel), {'new-name': 'Hall A, before'})
        self.assertEqual(Conversation.objects.get(pk=channel.pk).name, 'Hall A, before')


class ListTests(DeletedCase):
    def test_a_deletion_is_one_line_with_what_went_along_and_the_newest_comes_first(self):
        supplier = self.gone(Supplier.objects.create(name='Feed AS', code='FEED', supplies=['feed']))
        self.gone(self.site)
        page = self.client.get(LIST)
        self.assertEqual([(row.record, row.along, row.back) for row in page.context['rows']],
                         [(Site.all_objects.get(pk=self.site.pk), 1, True), (supplier, 0, True)])
        self.assertContains(page, '1 record went along')

    def test_what_was_deleted_on_its_own_before_has_a_line_of_its_own(self):
        hall = self.gone(self.hall)
        site = self.gone(self.site)
        self.assertEqual(self.rows(), [site, hall])

    def test_the_filters(self):
        other = get_user_model().objects.create_superuser('other', 'other@example.com', 'x')
        supplier = self.gone(Supplier.objects.create(name='Feed AS', code='FEED', supplies=['feed']), by=other)
        site = self.gone(self.site)
        today = dates.company_today()
        for asked, found in (({'q': 'feed'}, [supplier]), ({'q': 'bergen'}, [site]), ({'q': 'nothing'}, []),
                             ({'area': 'facility'}, [site]), ({'area': 'fish'}, [supplier]), ({'area': 'no'}, [site, supplier]),
                             ({'kind': 'suppliers'}, [supplier]), ({'area': 'facility', 'kind': 'suppliers'}, [site]),
                             ({'user': str(other.pk)}, [supplier]), ({'back': 'back'}, [site, supplier]), ({'back': 'again'}, []),
                             ({'from': dates.show_day(today)}, [site, supplier]),
                             ({'to': dates.show_day(today - timedelta(days=1))}, []),
                             ({'from': 'not a day'}, [site, supplier]), ({'user': 'x'}, [site, supplier])):
            with self.subTest(asked=asked):
                self.assertEqual(self.rows(**asked), found)

    def test_a_day_is_the_company_s_day(self):
        """A record deleted at 00:30 on the company's clock is of that day, whatever the day in UTC."""
        site = self.gone(self.site)
        zone = ZoneInfo('Europe/Oslo')
        moment = datetime(2026, 7, 2, 0, 30, tzinfo=zone)
        Site.all_objects.filter(pk=site.pk).update(deleted_at=moment)
        with mock.patch.object(dates, 'company_zone', lambda: zone):
            self.assertEqual([record.pk for record in self.rows(**{'from': '02.07.2026', 'to': '02.07.2026'})], [site.pk])
            self.assertEqual(self.rows(**{'to': '01.07.2026'}), [])

    def test_a_long_list_comes_in_pages_and_keeps_its_filters(self):
        for number in range(5):
            self.gone(Supplier.objects.create(name=f'Feed {number}', code=f'FEED{number}', supplies=['feed']))
        with mock.patch.object(deleted, 'PAGE_SIZE', 2):
            first, last = self.client.get(LIST, {'area': 'fish'}), self.client.get(LIST, {'area': 'fish', 'page': 3})
        self.assertEqual([len(page.context['rows']) for page in (first, last)], [2, 1])
        self.assertContains(first, '?area=fish&amp;page=2')

    def test_who_may_not_browse_the_database_opens_neither_page(self):
        site = self.gone(self.site)
        somebody = get_user_model().objects.create_user('somebody', 'somebody@example.com', 'x')
        somebody.user_permissions.add(Permission.objects.get(codename='change_site'))
        self.client.force_login(somebody)
        for answer in (self.client.get(LIST), self.client.get(self.url(site)), self.client.post(self.url(site))):
            self.assertEqual(answer.status_code, 403)
        self.assertTrue(Site.all_objects.get(pk=site.pk).is_deleted)


class WayBackTests(DeletedCase):
    def back(self, record, **given):
        return self.client.post(self.url(record), given, follow=True)

    def test_a_record_comes_back_with_what_went_along_and_the_log_says_who(self):
        site = self.gone(self.site)
        page = self.client.get(self.url(site))
        self.assertContains(page, 'Hall (HA)')
        self.assertContains(page, 'It comes back as it was, with what went along.')
        self.assertContains(self.back(site), 'Site “Bergen (BG)” is back.')
        self.assertTrue(Site.objects.filter(pk=site.pk).exists() and ProductionDepartment.objects.filter(pk=self.hall.pk).exists())
        self.assertEqual(AuditLog.objects.filter(action='restore', user=self.admin).count(), 2)
        self.assertEqual(self.client.get(self.url(site)).status_code, 404)      # no longer deleted
        self.assertEqual(self.client.post(self.url(site)).status_code, 404)     # and not brought back twice

    def test_a_name_taken_meanwhile_asks_for_a_new_one(self):
        site = self.gone(self.site)
        Site.objects.create(name='bergen', code='BG')
        page = self.client.get(self.url(site))
        self.assertEqual([(each['name'], each['value']) for each in page.context['taken']], [('code', 'BG'), ('name', 'Bergen')])
        refused = self.back(site)
        self.assertContains(refused, 'was not brought back')
        self.assertTrue(Site.all_objects.get(pk=site.pk).is_deleted)
        self.assertContains(self.back(site, **{'new-name': ' Bergen  Old ', 'new-code': 'BG2'}), 'Site “Bergen Old (BG2)” is back.')
        found = Site.objects.get(pk=site.pk)
        self.assertEqual((found.name, found.code), ('Bergen Old', 'BG2'))
        entry = AuditLog.objects.get(action='restore', entity_id=str(site.pk))
        self.assertEqual({tuple(change) for change in entry.changes.values()}, {('Bergen', 'Bergen Old'), ('BG', 'BG2')})

    def test_only_a_taken_name_is_changed_on_the_way_back(self):
        site = self.gone(self.site)
        self.back(site, **{'new-name': 'Another', 'new-description': 'Slipped in'})
        found = Site.objects.get(pk=site.pk)
        self.assertEqual((found.name, found.description), ('Bergen', ''))

    def test_a_record_whose_parent_is_deleted_too_names_it(self):
        hall = self.gone(self.hall)
        site = self.gone(self.site)
        page = self.client.get(self.url(hall))
        self.assertContains(page, f'href="{self.url(site)}"')
        self.assertContains(self.back(hall), 'was not brought back')
        self.back(site)
        self.back(hall)
        self.assertTrue(ProductionDepartment.objects.filter(pk=hall.pk).exists())

    def test_who_may_not_change_the_kind_reads_it_and_does_not_bring_it_back(self):
        site = self.gone(self.site)
        reader = get_user_model().objects.create_user('reader', 'reader@example.com', 'x')
        reader.user_permissions.add(Permission.objects.get(codename='browse_database'))
        self.client.force_login(reader)
        self.assertContains(self.client.get(self.url(site)), 'You may not change this kind of record')
        self.assertEqual(self.client.post(self.url(site)).status_code, 403)
        self.assertTrue(Site.all_objects.get(pk=site.pk).is_deleted)

    def test_a_voided_record_is_entered_again_and_never_brought_back(self):
        unit = make_unit('T-01', self.hall)
        stock_fish(self.admin, unit, 100, '50', days_ago=5)
        operation = StockOperation.objects.get()
        stock.void(self.admin, operation, 'Wrong tank')
        voided = StockOperation.all_objects.get(pk=operation.pk)
        row = next(row for row in self.client.get(LIST).context['rows'] if row.record == voided)
        self.assertEqual((row.back, row.reason), (False, 'Wrong tank'))
        self.assertContains(self.client.get(self.url(voided)), 'It does not come back')
        self.assertEqual(self.client.post(self.url(voided)).status_code, 403)
        self.assertEqual(self.rows(back='back'), [])

    def test_an_address_that_names_no_deleted_record_is_not_found(self):
        for url in (self.url(self.site), reverse('core:deleted_record', args=['sites', 'x']),
                    reverse('core:deleted_record', args=['no_such_table', '1']), reverse('core:deleted_record', args=['auth_user', '1'])):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 404)

    def test_every_kind_is_listed_and_its_way_back_is_the_data_map_s(self):
        from core.datamap import restorable
        from core.models import AuditedModel
        self.assertTrue(all(issubclass(model, AuditedModel) for model in deleted.kinds()))
        self.assertIn(Site, deleted.kinds())
        for model in deleted.kinds():
            if getattr(model, 'service_written', False):
                self.assertFalse(restorable(model), model._meta.label)
