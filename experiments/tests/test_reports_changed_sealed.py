"""A filed report whose records changed inside a sealed trial (reports/changed.py): the page says that a record changed, and of
whom, what, where and when nothing at all; the trial's team reads it as any other."""
import hashlib
import re
from datetime import datetime, time, timedelta, timezone as utc

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core import sealing
from farm.stock import services as stock_services
from reports import changed, compute
from reports.models import Report, ReportSnapshot

from ..models import Member
from . import world


class ReportOfASealedTrialTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)
        rights = (*world.area_perms(actions=('view', 'add', 'change', 'delete')), 'core.view_auditlog')
        cls.outsider = world.person('outsider', *rights)
        cls.member = world.person('member', *rights, *world.EXPERIMENT_RIGHTS)
        Member.objects.create(experiment=cls.experiment, user=cls.member)
        cls.report = Report.objects.create(kind='smolt', site=cls.site, period_start=cls.today.replace(day=1), channel='altinn',
                                           submitted_at=datetime.combine(cls.today, time(0), utc.utc) - timedelta(days=1),
                                           reference='AR-1', submitted_by=cls.boss)
        content = {'kind': 'smolt', 'units': {}}
        ReportSnapshot.objects.create(report=cls.report, format_version=compute.FORMAT_VERSION, content=content,
                                      content_sha256=compute.content_hash(content),
                                      sources_fingerprint=hashlib.sha256(b'x').hexdigest())
        stock_services.record_mortality(cls.boss, unit=cls.sealed_tanks[0], batch=cls.sealed_batch, day=cls.today, count=3,
                                        cause='disease')

    def said(self, user, look):
        self.client.force_login(user)
        page = self.client.get(reverse('reports:report_detail', args=[self.report.pk]), {'ui': look})
        self.assertEqual(page.status_code, 200)
        return page.context['changes'], re.search('What changed in its records since it was filed.*', world.page_text(page),
                                                  re.S).group()

    def test_an_outsider_is_told_a_number_and_the_team_the_record(self):
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                changes, words = self.said(self.outsider, look)
                self.assertEqual((changes.lines, changes.unseen), ((), 1))
                self.assertIn('1 record you may not see', words)
                self.assertNotIn('XQZ', words)
                self.assertNotIn('Mortality', words)
                changes, words = self.said(self.member, look)
                self.assertEqual(([line.how for line in changes.lines], changes.unseen), (['Created'], 0))
                self.assertIn('XQZ-1', words)

    def test_what_is_hidden_is_asked_once_however_many_records_changed(self):
        def asked():
            report = Report.objects.get(pk=self.report.pk)
            with sealing.as_viewer(self.outsider), CaptureQueriesContext(connection) as found:
                changes = changed.since_filed(report, self.outsider)
            return len(changes.lines), len(found)

        def die(count):
            stock_services.record_mortality(self.boss, unit=self.open_tank, batch=self.open_batch, day=self.today, count=count,
                                            cause='disease')
        die(1)
        asked()                                                   # the person's rights are read once
        one = asked()
        for count in (2, 3, 4):
            die(count)
        self.assertEqual((one[0], asked()), (1, (4, one[1])))
