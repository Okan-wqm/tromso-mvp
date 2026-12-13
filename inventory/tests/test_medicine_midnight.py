"""A medicine lot's expiry across the midnight of its location's site (plan/medicine-stock/SPEC.md 2.3): a lot is usable
through its expiry date and expired from the next day, on the clock of the site of the location that holds it. A second
before the midnight that ends the expiry day the overview lists the lot as expiring; a second after it, as expired; on
the company's clock (Europe/Oslo) and on a site's own west of UTC (America/Los_Angeles)."""
from datetime import datetime, time, timedelta
from unittest import mock
from zoneinfo import ZoneInfo

from django.db import transaction

from core.testing import CLOCK
from farm.models import Medicine, Site
from farm.stock.dates import site_today

from .. import read, services
from ..models import StorageLocation
from .helpers import D, StoreTestCase

ZONES = ('Europe/Oslo', 'America/Los_Angeles')


class ExpiryAtMidnightTests(StoreTestCase):
    def test_a_lot_expiring_today_is_expiring_before_the_sites_midnight_and_expired_after_it(self):
        medicine = Medicine.objects.create(name='Test Florfenicol', kind='antibacterial', administration='bath',
                                           active_substance='florfenicol')
        for zone in ZONES:
            with self.subTest(zone=zone), transaction.atomic():
                Site.objects.filter(pk=self.bergen.pk).update(timezone=zone)
                bergen = Site.objects.get(pk=self.bergen.pk)
                cabinet = StorageLocation.objects.create(site=bergen, name='Medicine cabinet', code='MC-1',
                                                         kind='medicine_cabinet')
                today = site_today(bergen)
                services.receive(self.user, supplier=self.vet, day=today - timedelta(days=3), lines=[
                    (medicine, 'S1', today, cabinet, D('2.5'), None, '')], units={medicine: 'l'})
                midnight = datetime.combine(today + timedelta(days=1), time.min, tzinfo=ZoneInfo(zone))
                for seconds, expiring, expired in ((-1, ['S1'], []), (1, [], ['S1'])):
                    with mock.patch(CLOCK, return_value=midnight + timedelta(seconds=seconds)):
                        summary = read.overview()
                    self.assertEqual(([row.lot.number for row in summary.expiring],
                                      [row.lot.number for row in summary.expired]), (expiring, expired), seconds)
                transaction.set_rollback(True)
