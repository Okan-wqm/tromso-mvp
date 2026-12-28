"""A person's two actions on the closed probe days (`manage.py probe_days`, farm/water/services.py) as they are run (the
audit of 26.12.2026): the backfill works at all (WAT-V1: it failed outside a transaction, which every test had around
it), it asks about the loop neighbours whose temperature it writes too (WAT-V2), two corrections of one day at once
leave one (WAT-C1), and a refusal is said in words, never as a traceback (WAT-C2)."""
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TransactionTestCase
from django.utils import timezone

from ..health import withdrawal
from ..models import ProbeDay, ProductionDepartment, Site, System, Tank
from ..stock.dates import local_today
from ..water import services
from .helpers import may_record
from .test_degree_days_sources import SourcesCase
from .test_stock import make_unit


class BackfillRunsTests(TransactionTestCase):
    serialized_rollback = True      # the rows migrations write come back for later tests

    def test_the_backfill_opens_the_transaction_its_locks_need(self):
        get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        site = Site.objects.create(name='Bergen', code='BG', timezone='UTC')
        make_unit('T-50', ProductionDepartment.objects.create(site=site, name='Hall B', code='HB'))
        day, out = (timezone.now() - timedelta(days=3)).date().isoformat(), StringIO()
        call_command('probe_days', 'backfill', '--units', 'T-50', '--first', day, '--last', day, '--by', 'root',
                     '--reason', 'a probe since then', stdout=out)
        self.assertIn('0 probe day rows written', out.getvalue())


class LoopNeighbourTests(SourcesCase):
    """T-01 holds the treated fish; T-92 is another tank of its loop, whose probe is the loop's."""

    def setUp(self):
        super().setUp()
        ras = System.objects.create(name='RAS 9', code='R9', site=self.bergen,
                                    production_department=self.t1.production_department)
        Tank.objects.filter(pk=self.t1.pk).update(system=ras)
        self.t2 = make_unit('T-92', self.t1.production_department, system=ras)
        loop = self.channel('LOOP')
        self.bind(loop, ras)
        for days_ago in (5, 4, 3, 2, 1):
            self.readings(days_ago, '10', channel=loop)
        self.treat(self.medicine(degree_days=40), 6, 6)

    def test_a_backfill_named_for_one_tank_asks_about_the_fish_of_the_other(self):
        self.assertIsNone(self.held()[0].until)
        with self.assertRaises(withdrawal.WithdrawalChanged) as asked:
            services.backfill_probe_days(self.user, units=[self.t2], first=self.day(5), last=self.day(1), reason='x')
        self.assertEqual([warning.warning for warning in asked.exception.change.warnings], ['released'])
        self.assertEqual(ProbeDay.objects.count(), 0)


class CorrectionTests(SourcesCase):
    def setUp(self):
        super().setUp()
        self.probed('10', 3)
        self.job(3)
        self.probe_day = ProbeDay.objects.get(voided_at=None)

    def test_the_second_of_two_corrections_at_once_finds_it_voided(self):
        real, met = withdrawal.guarded_units, []

        def the_other_one_first(*args, **kwargs):
            if met:                                      # the other person's own guard is the real one
                return real(*args, **kwargs)
            met.append('the row was read; now the other person\'s goes through')
            met.append(services.correct_probe_day(self.user, ProbeDay.objects.get(pk=self.probe_day.pk), 'the other one'))
            try:
                return real(*args, **kwargs)
            finally:                                     # asked here: on one connection the refusal takes both back
                met.append(ProbeDay.objects.get(voided_at=None))

        with mock.patch.object(services.withdrawal, 'guarded_units', the_other_one_first):
            with self.assertRaises(ValidationError) as refused:
                services.correct_probe_day(self.user, self.probe_day, 'mine')
        self.assertEqual(refused.exception.messages, ['This probe day is already voided.'])
        self.assertEqual(met[2], met[1])
        self.assertNotEqual(met[1], self.probe_day)

    def test_a_refusal_is_said_in_words(self):
        may_record(self.user)
        today = local_today(self.t1).isoformat()
        ask = {'units': self.t1.code, 'first': today, 'last': today, 'by': self.user.username, 'reason': 'x'}

        def run(given):                                  # as typed on the command line
            call_command('probe_days', 'backfill', *(word for name, value in given.items() for word in (f'--{name}', value)),
                         stdout=StringIO())
        for given, said in ((ask, 'Only days that are over can be backfilled.'),
                            ({**ask, 'reason': ' '}, 'Say why the probe days are backfilled.'),
                            ({**ask, 'first': self.day(1).isoformat(), 'last': self.day(2).isoformat()},
                             'Name the units and a first and a last day.')):
            with self.subTest(said), self.assertRaisesMessage(CommandError, said):
                run(given)
        nobody = get_user_model().objects.create_user('nobody', 'nobody@example.com', 'x')
        with self.assertRaisesMessage(CommandError, 'does not have the right'):
            run({**ask, 'by': nobody.username})
