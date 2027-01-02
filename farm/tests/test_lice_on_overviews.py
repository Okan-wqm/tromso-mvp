"""A site over the sea-lice limit says so where everyone looks (the vet's finding 12): on Production › Overview, on the company's
overview and in the Control centre, by the average and the limit of the Sea-lice counts page (farm.health.read.lice_over). Until now
only that page said it."""
from decimal import Decimal

from django.contrib.auth import get_user_model

from config import attention
from config.company import overview as company_overview
from config.control import CRITICAL, WARNING, health as health_signs

from ..health import services
from ..models import LiceRule, Site
from ..stock import services as stock_services
from .helpers import role
from .test_health import HealthTestCase


class LiceOnTheOverviewsTests(HealthTestCase):
    def setUp(self):
        super().setUp()
        self.admin = get_user_model().objects.create_superuser('boss', 'boss@example.com', 'x')
        Site.objects.filter(pk=self.bergen.pk).update(type=Site.Type.SEA_CAGE, latitude=Decimal('60.1'), longitude=Decimal('5.2'),
                                                      lice_area='south')
        self.bergen.refresh_from_db()

    def count(self, females, days_ago=1):
        return services.record_lice_count(self.user, unit=self.t1, day=self.day(days_ago), fish_counted=20, adult_females=females,
                                          mobile=0, attached=0)

    def signs(self):
        return [(sign.status, sign.text) for sign in health_signs(self.admin) if 'lice' in sign.text]

    def test_over_the_regulations_limit_is_critical_on_every_overview_until_a_count_below_it(self):
        self.assertEqual((attention.sea_lice(self.admin), self.signs()), ([], []))
        first = self.count(20, days_ago=2)                                     # 1.00 per fish: over in any week of the year
        [row] = attention.sea_lice(self.admin)
        self.assertEqual((row.status, row.title, row.head), ('critical', self.bergen.name, '1 site over the sea-lice limit'))
        self.assertRegex(row.text, r'^Week \d+, last counted \d\d\.\d\d\.\d{4}: 1\.00 adult female lice per fish, and it must be below 0\.[25]0 \(1 of 1 units counted\)\. '
                                   r'Bring the lice down at once, by slaughtering the fish if nothing else does it')
        self.assertEqual(row.url, f'/operations/health/lice/?site={self.bergen.pk}')
        self.assertIn(row, attention.asks(self.admin, [], '/'))
        self.assertIn(row, company_overview(self.admin)['urgent'])
        self.assertEqual(self.signs(), [(CRITICAL, '1 site over the sea-lice limit')])
        self.assertEqual(self.client.get('/production/', {'ui': 'next'}).status_code, 200)
        self.count(0)                                                          # the fish counted again, below the limit
        self.assertEqual((attention.sea_lice(self.admin), self.signs()), ([], []))
        services.void_lice_count(self.user, first, 'typed wrong')
        self.assertEqual(attention.sea_lice(self.admin), [])

    def test_over_the_sites_own_limit_warns_before_the_laws(self):
        LiceRule.objects.create(kind='limit', site=self.bergen, value=Decimal('0.1'), reference='Set by the farm')
        self.count(3)                                                                                      # 0.15
        [row] = attention.sea_lice(self.admin)
        self.assertEqual((row.status, row.head), ('warning', '1 site over its own sea-lice limit'))
        self.assertIn('0.15 adult female lice per fish, and it must be below 0.10', row.text)
        self.assertIn('This is the site’s own limit, before the regulation’s 0.', row.text)
        self.assertEqual(self.signs(), [(WARNING, '1 site over its own sea-lice limit')])

    def test_a_site_without_fish_now_and_a_site_on_land_are_not_said(self):
        self.count(20)
        Site.objects.filter(pk=self.bergen.pk).update(type=Site.Type.HATCHERY)
        self.assertEqual(attention.sea_lice(self.admin), [])
        Site.objects.filter(pk=self.bergen.pk).update(type=Site.Type.SEA_CAGE)
        self.assertEqual(len(attention.sea_lice(self.admin)), 1)
        stock_services.record_cull(self.user, unit=self.t1, batch=self.batch, day=self.day(0), count=2000, reason='sick', method='blow_bled')
        self.assertEqual(attention.sea_lice(self.admin), [])

    def test_it_is_said_to_who_may_read_the_counts(self):
        self.count(20)
        reader, other = (get_user_model().objects.create_user(name, f'{name}@example.com') for name in ('reader', 'other'))
        reader.groups.add(role('Counts', 'view_licecount'))
        self.assertEqual((len(attention.sea_lice(reader)), attention.sea_lice(other)), (1, []))
