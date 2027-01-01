"""Deleted records (core.deleted): one line for each deletion with what went along, its filters, and the way back of each: brought back
with its children, under a new name when its own is taken, after its parent when that is deleted too; a voided record is entered again
instead. The restore itself: farm/tests/test_restore.py; a hidden trial: experiments/tests/test_deleted_sealed.py."""
from datetime import datetime, timedelta
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import transaction
from django.db.models import UniqueConstraint
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from core import dates, deleted, softdelete
from core.models import AuditLog
from core.text import capfirst
from farm.models import Equipment, EquipmentType, ProductionDepartment, Site, StockOperation, Supplier, System, Tank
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
        self.assertEqual(self.client.get(self.url(channel)).context['along'], [('Participants', 1, (), 0)])
        self.assertRedirects(self.client.post(self.url(channel)), LIST)
        self.assertEqual([member.user for member in Conversation.objects.get(pk=channel.pk).participants.all()], [self.admin])

    def test_one_whose_name_another_channel_took_asks_for_a_new_one(self):
        channel = messages.create_channel(self.admin, 'Hall A')
        messages.leave(self.admin, channel.pk)
        messages.create_channel(self.admin, 'HALL A')
        self.assertEqual([field['label'] for field in self.client.get(self.url(channel)).context['taken']], ['Channel name'])
        self.client.post(self.url(channel), {box(channel, 'name'): 'Hall A, before'})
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

    def test_one_that_went_with_another_is_found_under_its_own_kind_on_the_other_s_line(self):
        """The area's page counts three departments deleted: the two that went with their site were on no line of the list."""
        office = ProductionDepartment.objects.create(site=self.site, name='Office', code='OF')
        alone = self.gone(ProductionDepartment.objects.create(site=self.site, name='Shed', code='SH'))
        site = self.gone(self.site)
        rows = self.client.get(LIST, {'kind': 'production_departments'}).context['rows']
        self.assertEqual([(row.record, sorted(row.asked), row.more) for row in rows], [(site, [str(self.hall), str(office)], 0), (alone, [], 0)])
        self.assertContains(self.client.get(LIST, {'q': 'office'}), '2 records went along: Office (OF)')
        self.assertEqual([row.asked for row in self.client.get(LIST).context['rows']], [[], []])       # nothing asked for: the site's own line

    def test_a_page_of_the_list_is_never_empty_before_the_last(self):
        for number in range(2):
            self.gone(ProductionDepartment.objects.create(site=self.site, name=f'Shed {number}', code=f'SH{number}'))
        for number in range(3):
            site = Site.objects.create(name=f'Site {number}', code=f'S{number}')
            ProductionDepartment.objects.create(site=site, name='Hall', code=f'H{number}')
            self.gone(site)
        with mock.patch.object(deleted, 'PAGE_SIZE', 2):
            for asked in ({'kind': 'production_departments'}, {'area': 'facility'}, {'back': 'back'}, {'kind': 'production_departments', 'back': 'back'}):
                with self.subTest(asked=asked):
                    pages = [self.client.get(LIST, {**asked, 'page': number}) for number in (1, 2, 3)]
                    self.assertEqual([len(page.context['rows']) for page in pages], [2, 2, 1])
                    self.assertEqual(pages[0].context['page'].paginator.num_pages, 3)
            self.assertEqual(self.rows(kind='production_departments', back='again'), [])

    def test_a_record_leads_back_to_the_page_it_was_found_on(self):
        for number in range(3):
            self.gone(Supplier.objects.create(name=f'Feed {number}', code=f'FEED{number}', supplies=['feed']))
        with mock.patch.object(deleted, 'PAGE_SIZE', 2):
            shown = self.client.get(LIST, {'area': 'fish', 'page': 2})
        [row] = shown.context['rows']
        self.assertContains(shown, f'{self.url(row.record)}?area=fish&amp;page=2"')
        found = self.client.get(self.url(row.record), {'area': 'fish', 'page': 2})
        self.assertContains(found, f'href="{LIST}?area=fish&amp;page=2"')
        self.assertRedirects(self.client.post(f'{self.url(row.record)}?area=fish&page=2'), f'{LIST}?area=fish&page=2')

    def test_a_filter_that_finds_nothing_says_what_was_asked(self):
        """A person who deleted nothing stays chosen over an empty list, and a day that is none is said back."""
        self.gone(self.site)
        idle = get_user_model().objects.create_user('idle', 'idle@example.com', 'x')
        shown = self.client.get(LIST, {'user': str(idle.pk)})
        self.assertEqual(shown.context['rows'], [])
        self.assertContains(shown, f'<option value="{idle.pk}" selected>')
        self.assertContains(self.client.get(LIST, {'from': '31.02.2026'}), '31.02.2026')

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


def box(record, field):
    return f'new-{record._meta.db_table}-{record.pk}-{field}'


class TakenRuleTests(SimpleTestCase):
    def test_every_rule_of_what_is_unique_names_the_fields_that_mend_it(self):
        """`taken` reads the fields of a constraint whatever it is made of (fields, Lower('name'), F('site')): one shape it did not
        know answered a server error on the page of a department whose name was taken."""
        for model in deleted.kinds():
            for rule in model._meta.constraints:
                if isinstance(rule, UniqueConstraint):
                    with self.subTest(rule=rule.name):
                        for field in softdelete._mended_by(rule, model._meta):
                            self.assertFalse(field.is_relation or field.choices)


class WayBackTests(DeletedCase):
    def back(self, record, **given):
        return self.client.post(self.url(record), {box(record, name): value for name, value in given.items()}, follow=True)

    def taken(self, record):
        return [(field['of'], field['label'], field['value'], field['optional']) for field in self.client.get(self.url(record)).context['taken']]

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
        self.assertEqual(self.taken(site), [('', 'Site code', 'BG', False), ('', 'Site name', 'Bergen', False)])
        refused = self.back(site)
        self.assertContains(refused, 'Bergen (BG) was not brought back: Another site already uses this code.')
        self.assertTrue(Site.all_objects.get(pk=site.pk).is_deleted)
        self.assertContains(self.back(site, name=' Bergen  Old ', code='bg2'), 'Site “Bergen Old (BG2)” is back.')
        found = Site.objects.get(pk=site.pk)
        self.assertEqual((found.name, found.code), ('Bergen Old', 'BG2'))
        entry = AuditLog.objects.get(action='restore', entity_id=str(site.pk))
        self.assertEqual({tuple(change) for change in entry.changes.values()}, {('Bergen', 'Bergen Old'), ('BG', 'BG2')})    # as stored

    def test_a_name_that_is_one_of_its_place_s_only_is_asked_for_too(self):
        hall = self.gone(self.hall)
        ProductionDepartment.objects.create(site=self.site, name='hall', code='H2')
        self.assertEqual(self.taken(hall), [('', 'Name', 'Hall', False)])
        self.assertContains(self.back(hall), 'was not brought back')
        self.assertContains(self.back(hall, name='Old hall'), 'Production department “Old hall (HA)” is back.')

    def test_a_code_of_what_went_along_is_asked_for_by_its_record_and_changed_there(self):
        unit = make_unit('RV-01', self.hall)
        hall = self.gone(self.hall)
        make_unit('RV-01', ProductionDepartment.objects.create(site=self.site, name='New', code='NEW'))
        [(of, label, value, _optional)] = self.taken(hall)
        self.assertEqual((of, label, value), (f'{capfirst(unit._meta.verbose_name)} {unit}', 'Code', 'RV-01'))
        self.assertContains(self.back(hall), f'“{unit}”: ')
        self.client.post(self.url(hall), {box(unit, 'code'): 'rv-01b'})
        self.assertEqual(type(unit).objects.get(pk=unit.pk).code, 'RV-01B')
        self.assertTrue(ProductionDepartment.objects.filter(pk=hall.pk).exists())
        self.assertIn(['RV-01', 'RV-01B'], list(AuditLog.objects.get(action='restore', entity_id=str(unit.pk)).changes.values()))

    def test_a_number_that_need_not_be_given_may_be_left_empty(self):
        """The same supplier entered again: its organisation number is the new one's, and nobody invents another for the old."""
        old = self.gone(Supplier.objects.create(name='Feed AS', code='FEED', supplies=['feed'], organisation_number='NO999888777'))
        Supplier.objects.create(name='Feed', code='FEED2', supplies=['feed'], organisation_number='NO999888777')
        self.assertEqual(self.taken(old), [('', 'Organisation number', 'NO999888777', True)])
        self.assertContains(self.client.get(self.url(old)), 'It may be left empty.')
        self.back(old, organisation_number='')
        self.assertEqual(Supplier.objects.get(pk=old.pk).organisation_number, '')

    def test_a_locality_number_taken_is_asked_for(self):
        Site.objects.filter(pk=self.site.pk).update(lokalitetsnummer=12345)
        site = self.gone(Site.objects.get(pk=self.site.pk))
        other = Site.objects.create(name='Other', code='OT', lokalitetsnummer=12345)
        self.assertEqual([(value, optional) for _of, _label, value, optional in self.taken(site)], [(12345, True)])
        self.assertContains(self.back(site, lokalitetsnummer='12'), 'was not brought back')
        self.assertContains(self.back(site, lokalitetsnummer='23456'), 'is back.')
        self.assertEqual(Site.objects.get(pk=site.pk).lokalitetsnummer, 23456)
        again = self.gone(Site.objects.get(pk=site.pk))
        Site.objects.filter(pk=other.pk).update(lokalitetsnummer=23456)
        self.back(again, lokalitetsnummer='')
        self.assertIsNone(Site.objects.get(pk=site.pk).lokalitetsnummer)

    def test_what_no_new_value_mends_is_said_before_it_is_pressed(self):
        from hr.models import Holiday
        day = dates.company_today()
        holiday = self.gone(Holiday.objects.create(day=day, name='Midsummer', site=self.site))
        Holiday.objects.create(day=day, name='Midsummer', site=self.site)
        page = self.client.get(self.url(holiday))
        self.assertEqual((page.context['taken'], len(page.context['stopped'])), ([], 1))
        self.assertNotContains(page, 'method="post" class="ui-form-panel"')
        self.assertContains(self.back(holiday), page.context['stopped'][0])

    def test_only_a_taken_name_is_changed_on_the_way_back(self):
        site = self.gone(self.site)
        self.back(site, name='Another', description='Slipped in')
        found = Site.objects.get(pk=site.pk)
        self.assertEqual((found.name, found.description), ('Bergen', ''))

    def test_a_record_whose_parent_is_deleted_too_names_it(self):
        hall = self.gone(self.hall)
        site = self.gone(self.site)
        page = self.client.get(self.url(hall))
        self.assertContains(page, f'href="{self.url(site)}"')
        self.assertNotContains(page, 'method="post" class="ui-form-panel"')       # no button that is sure to be refused
        self.assertContains(self.back(hall), 'was not brought back')
        self.back(site)
        self.back(hall)
        self.assertTrue(ProductionDepartment.objects.filter(pk=hall.pk).exists())

    def said(self, record, **given):
        """What the page says when `record` is brought back with these new values."""
        shown = self.client.post(self.url(record), {box(record, name): value for name, value in given.items()}, follow=True)
        return ' '.join(str(each) for each in shown.context['messages'])

    def test_what_stayed_without_its_link_is_linked_again_and_the_page_says_so_before(self):
        """Review 2, V6: a department came back "as it was", and its systems were in none any more, unsaid."""
        ras, moved, gone = (System.objects.create(name=name, code=name, site=self.site, production_department=self.hall)
                            for name in ('RAS', 'MOVED', 'GONE'))
        hall = ProductionDepartment.objects.create(site=self.site, name='New', code='NEW')
        pump = Equipment.objects.create(name='Pump', code='P1', production_department=hall, equipment_type=EquipmentType.objects.first(),
                                        supplier=Supplier.objects.create(name='Pumps AS', code='PUMPS', supplies=['equipment']))
        supplier = self.gone(pump.supplier)
        self.assertIn('is back', self.said(supplier))
        self.assertEqual(Equipment.objects.get(pk=pump.pk).supplier, supplier)
        old = self.gone(self.hall)
        self.assertEqual(System.objects.filter(production_department__isnull=True).count(), 3)
        System.objects.filter(pk=moved.pk).update(production_department=hall)
        self.gone(gone)
        page = self.client.get(self.url(old))
        self.assertEqual(page.context['linked'], ['System RAS (RAS)'])
        self.assertContains(page, 'System RAS (RAS) is linked to it again, unless it was changed since.')
        said = self.said(old)
        self.assertEqual([System.all_objects.get(pk=each.pk).production_department for each in (ras, moved, gone)], [old, hall, None])
        self.assertIn('System “MOVED (MOVED)” keeps its production department “New (NEW)”, set after the delete.', said)
        self.assertIn('System “GONE (GONE)” is deleted: its production department is not put back.', said)
        self.assertEqual(AuditLog.objects.filter(entity_id=str(ras.pk)).order_by('-created_at').first().changes,
                         {'Production department': [None, 'Hall (HA)']})

    def test_a_guard_that_refuses_what_went_along_says_which_and_why_in_words(self):
        """Review 2, V9: the medicine withdrawal's guard answered in program text, and of a hall with forty units not which."""
        unit = make_unit('RV-01', self.hall)
        hall = self.gone(self.hall)
        with mock.patch('farm.health.withdrawal.held_reached', lambda *args, **kwargs: ['A medicine withdrawal holds batch B-1.']):
            self.assertEqual(self.said(hall), f'Hall (HA) was not brought back: Unit “{unit}”: A medicine withdrawal holds batch B-1.')
        self.assertTrue(ProductionDepartment.all_objects.get(pk=hall.pk).is_deleted)

    def test_a_rule_of_the_model_that_no_constraint_holds_asks_for_a_new_value_too(self):
        """Review 2, V8: a unit's number is unique on the whole site, the constraint holds it inside a department."""
        other = ProductionDepartment.objects.create(site=self.site, name='New', code='NEW')
        unit = make_unit('A-1', self.hall)
        Tank.objects.filter(pk=unit.pk).update(regulatory_unit_id='1')
        unit = self.gone(Tank.objects.get(pk=unit.pk))
        Tank.objects.filter(pk=make_unit('B-1', other).pk).update(regulatory_unit_id='1')
        [asked] = self.client.get(self.url(unit)).context['taken']
        self.assertEqual((asked['name'], asked['said'], asked['optional']), (
            box(unit, 'regulatory_unit_id'), 'Another unit of the site already has this regulatory unit ID.', True))
        self.assertIn('is back', self.said(unit, regulatory_unit_id='2'))
        self.assertEqual(Tank.objects.get(pk=unit.pk).regulatory_unit_id, '2')

    def test_a_value_may_be_left_empty_only_where_the_record_may_be_without_it(self):
        """Review 2, V10: a channel's name is empty for a direct conversation, never for a channel."""
        channel = messages.create_channel(self.admin, 'Hall A')
        messages.leave(self.admin, channel.pk)
        messages.create_channel(self.admin, 'HALL A')
        self.assertEqual([each['optional'] for each in self.client.get(self.url(channel)).context['taken']], [False])
        self.assertEqual(self.said(channel, name=' '), 'Hall A was not brought back: Channel name: This field cannot be blank.')

    def test_a_new_code_is_held_to_its_form_s_rules(self):
        """Review 2, V12: one letter was taken, and small letters were not."""
        unit = self.gone(make_unit('RV-01', self.hall))
        make_unit('RV-01', self.hall)
        supplier = self.gone(Supplier.objects.create(name='Feed AS', code='FEED', supplies=['feed']))
        Supplier.objects.create(name='Other', code='FEED', supplies=['feed'])
        self.assertIn('Code: Code must be at least 2 characters.', self.said(unit, code='x'))
        self.assertIn('is back', self.said(supplier, code='feed2'))
        self.assertEqual(Supplier.objects.get(pk=supplier.pk).code, 'FEED2')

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
        self.assertIn(voided, self.rows(back='again'))
        self.assertEqual(self.rows(back='again', kind='stock_operations', user=str(self.admin.pk)), [voided])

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
