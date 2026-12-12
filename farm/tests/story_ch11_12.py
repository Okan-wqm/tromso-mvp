"""Chapters 11 and 12a of the behaviour catalogue's story (docs/behaviour/11-harvest-plans.md, 12a-reports.md), on top of
chapters 0 to 10 (farm.tests.story_ch09_10.WaterHealthStory): the fish leave the farm (the overdue transport, a slaughter
facility, a planned harvest, the harvest itself with the warnings it is asked about, what was harvested); then the
reports that read the book. Every step goes through the real pages; every number is worked out by hand beside it."""
from datetime import date, datetime, timezone as dt_timezone
from decimal import Decimal

from django.urls import reverse

from core.tests_e2e_story import _saved, flashed, form_on

from .story_ch04_05 import _sent
from .story_ch09_10 import WaterHealthStory

D = Decimal
UTC = dt_timezone.utc


class HarvestReportStory(WaterHealthStory):
    """The story through chapter 12a: chapters 0 to 10 (WaterHealthStory), then the harvest and the reports."""

    # =====================================================================================================================
    # Chapter 11: harvest plans, a slaughter facility, the harvest and what it is asked about, what was harvested
    # =====================================================================================================================
    def chapter_11(self):
        t, f = self.test, self.facts
        admin, tank, tt02, tt03, batch = f['admin'], f['tank'], f['tt02'], f['tt03'], f['batch']
        from core.models import AuditLog
        from farm.models import HandlingPlanItem, SlaughterFacility, StockOperation
        from farm.stock import read

        # Still Tuesday 15.12, 07:00 UTC (08:00 in Oslo), after chapter 10. Everyone signs in again first: the clock has
        # run a week since the owner's last sign-in, and a save sent on an ended session is lost (7-G9).
        self.sign_in_again()
        plans = reverse('farm:handlingplanitem_list')

        def plan_row(item):
            return next(row for row in admin.get(plans).context['objects'] if row['item'] == item)

        # 11.1 TT-02's transport to TT-03, planned in chapter 8 for 10.12, was never recorded: five days on, the plan is
        # overdue, and its row offers "Record transfer".
        transport = HandlingPlanItem.objects.get(kind='transport')
        row = plan_row(transport)
        t.assertEqual((row['status'], transport.unit, transport.destination_unit), ('overdue', tt02, tt03))
        t.assertTrue(row['record_url'])
        # Its fast ran to the day planned and stops there: today TT-02 has a ration again (11-G1).
        _response, _row, share = self.board(tt02)
        t.assertIsNotNone(share.ration_kg)
        # The dialog opened from the plan starts from it: the planned day (10.12, before today; 11-G2, decided: today) and
        # the leg to TT-03.
        page = admin.get(row['record_url'])
        sent = _sent(page, 'token')
        t.assertEqual((sent['date'], sent['rows-0-unit'], sent['plan_item']), ('10.12.2026', str(tt03.pk),
                                                                               str(transport.pk)))
        # It happens today: all 300 fish. TT-03's fish are held by the antibacterial to 21.12 (chapter 10); TT-02's are
        # not: the move puts held and free fish together, so the withdrawal guard asks first. Ticked, it goes; the
        # plan is done, planned against actual: 300 fish, 300 × 60 g = 18 kg of the book.
        moved = {**sent, 'date': '2026-12-15', 'rows-0-count': '300'}
        asked = admin.post(row['record_url'], moved)
        t.assertEqual(asked.status_code, 422)
        change = asked.context['form'].withdrawal_change
        t.assertEqual((bool(change.combined), change.released, change.harvested), (True, [], []))
        _saved(t, admin.post(row['record_url'], {**moved, 'withdrawal_ack': change.fingerprint}))
        row = plan_row(transport)
        t.assertEqual((row['status'], row['actual_count'], row['actual_kg']), ('done', 300, D(18)))
        found = read.stock_of([tt02, tt03])
        t.assertEqual((tt02.pk in found and found[tt02.pk].count, found[tt03.pk].count), (False, 500))

        # 11.2 A slaughter facility (Setup › Harvest and logistics), taking salmon. Its approval number is Mattilsynet's,
        # 1 to 6 letters or digits: "m-12" is refused; " m123 " is taken as M123.
        create = reverse('farm:slaughterfacility_create')
        facility = {**form_on(admin.get(create), 'name'), 'name': 'Test Slaughter AS', 'status': 'active',
                    'species': [str(f['salmon'].pk)]}
        t.assertEqual(admin.post(create, {**facility, 'approval_number': 'm-12'}).context['form'].errors[
            'approval_number'], ['1 to 6 letters or digits, as Mattilsynet gives it.'])
        _saved(t, admin.post(create, {**facility, 'approval_number': ' m123 '}))
        slaughter = SlaughterFacility.objects.get(name='Test Slaughter AS')
        t.assertEqual(slaughter.approval_number, 'M123')

        # 11.3 TT-01 is fed its morning meal from the board at 08:00. Then a harvest of 100 of its fish is planned for
        # Thursday 17.12 at Test Slaughter AS, 5.5 kg (100 × 55 g). The bath of chapter 10 holds them to about 28.12:
        # the plan's row says so, and the earliest suitable day is 29.12, the withdrawal's (the purge of the salmon's
        # 48 hours from this morning's meal, counted to the start of a harvest's day, is complete for a harvest on 18.12).
        _response, meal, _share = self.board(tank)
        operator = f['operator_browser']
        _saved(t, operator.post(meal['record_url'], _sent(operator.get(meal['record_url']), 'amount_kg')))
        plan_new = (f"{reverse('farm:handlingplanitem_create')}?kind=harvest&unit={tank.pk}&batch={batch.pk}")
        planned = {**form_on(admin.get(plan_new), 'date'), 'date': '2026-12-17', 'planned_count': '100',
                   'planned_kg': '5.5', 'facility': str(slaughter.pk)}
        _saved(t, admin.post(plan_new, planned))
        harvest_plan = HandlingPlanItem.objects.get(kind='harvest')
        row = plan_row(harvest_plan)
        t.assertEqual(row['status'], 'planned')
        t.assertEqual([str(block.until) for block in row['withdrawal'] or []], ['2026-12-29'])
        t.assertEqual((row['earliest'].day, row['earliest'].decides), (date(2026, 12, 29), 'withdrawal'))

        # 11.4 The harvest, recorded from the plan today, two days early. The dialog asks about two things in one box: the
        # medicine withdrawal ("Not suitable for harvest …") and the fast (fed on the day itself; the salmon's rule asks
        # for 48 hours). Ticked, the harvest goes: 100 fish weighed at 5.8 kg; the log entry is critical. A harvest for
        # food inside a withdrawal is to be refused (11-G4, decided); until then this harvest stands in for a destruction.
        # Nothing asks about harvesting 55 g fish: the story stands in, and no harvest weight is set (11-G3).
        record = plan_row(harvest_plan)['record_url']
        harvest = {**_sent(admin.get(record), 'token'), 'measured_weight_kg': '5.8'}
        t.assertEqual((harvest['date'], harvest['count'], harvest['facility']), ('15.12.2026', '100', str(slaughter.pk)))
        asked = admin.post(record, harvest)
        t.assertEqual(asked.status_code, 422)
        t.assertEqual(asked.context['form'].errors['handling_ack'], ['Tick the box to go on despite these warnings.'])
        said = asked.context['form'].handling.messages()
        t.assertTrue(any(each.startswith('Not suitable for harvest — medicine withdrawal of B-2026-001: harvest from '
                                         'about 29.12.2026.') for each in said), said)
        t.assertTrue(any(each.startswith('Fed on the day of the handling itself') for each in said), said)
        _saved(t, admin.post(record, {**harvest, 'handling_ack': asked.context['form'].handling.fingerprint}))
        operation = StockOperation.objects.get(kind='harvest')
        logged = self.entries('stock operation', AuditLog.Action.CREATE, entity_id=str(operation.pk)).get()
        t.assertEqual(logged.severity, 'critical')
        row = plan_row(harvest_plan)
        t.assertEqual((row['status'], row['actual_count'], row['actual_kg']), ('done', 100, D('5.8')))
        t.assertEqual(read.stock_of([tank])[tank.pk].count, 380)

        # 11.5 Harvested: the book against the scale. The 100 fish left the book at TT-01's average, 55 g: 5.5 kg; the
        # scale said 5.8: 0.3 kg more, 0.3 ÷ 5.5 = 5.45 % of the book.
        harvested = admin.get(reverse('farm:harvests'))
        grand = harvested.context['grand']
        t.assertEqual((grand.fish, grand.weighed_kg, grand.book_kg, grand.difference_kg, round(grand.difference_pct, 2)),
                      (100, D('5.8'), D('5.5'), D('0.3'), D('5.45')))

        # 11.6 Rights: the operator's role reaches neither Harvested nor the harvest plan.
        for name in ('farm:harvests', 'farm:handlingplanitem_list'):
            t.assertEqual(operator.get(reverse(name)).status_code, 403)

        f.update(slaughter=slaughter, harvest_plan=harvest_plan, harvest=operation)

    # =====================================================================================================================
    # Chapter 12a: the regulatory reports that read the book: what is due, a site set up, the planned-slaughter notice,
    # a listed disease
    # =====================================================================================================================
    def chapter_12(self):
        t, f = self.test, self.facts
        admin, north, tank, slaughter = f['admin'], f['north'], f['tank'], f['slaughter']
        from farm.models import HealthEvent
        from farm.tests.test_health import event_data
        from reports.models import Report

        # Still Tuesday 15.12, after chapter 11.
        reports = reverse('reports:report_list')

        # 12a.1 Nothing is set up for reports yet: every site that holds fish is listed as "not set up for reports" (no
        # reports-from date, no production form), never hidden. North holds salmon, the sea site its lumpfish.
        listed = admin.get(reports).context
        t.assertEqual({entry.site for entry in listed['not_set_up']}, {north, f['sea_site']})

        # 12a.2 North set up: food fish (matfisk), reports from 1 November. On land, food fish owe the yearly stock (the
        # year 2026 is not over yet, so nothing is due for it); a land site owes no sea-lice report, so none is due for
        # chapter 10's lice week at North (one started by hand is not refused: 12a-G7). The planned harvest of chapter 11
        # now owes Test Slaughter AS's planned-slaughter notice for week 51 (14-20.12): due by the earlier of Thursday of
        # the week before (10.12) and the day its fish start fasting (the 48 hours before 17.12: 15.12), but never before
        # the day the plan was agreed, read as the day it was entered (today, 15.12): 15.12, not overdue yet.
        edit = reverse('farm:site_edit', args=[north.pk])
        _saved(t, admin.post(edit, {**form_on(admin.get(edit), 'name'), 'production_form': 'matfisk',
                                    'reports_from': '2026-11-01'}))
        listed = admin.get(reports).context
        t.assertNotIn(north, {entry.site for entry in listed['not_set_up']})
        t.assertFalse([row for row in listed['due'] if row.kind == 'sea_lice'])
        (owed,) = [row for row in listed['due'] if row.kind == 'slaughter_planned']
        t.assertEqual((owed.place, owed.period.key, owed.deadline, owed.overdue),
                      (slaughter, '2026-W51', date(2026, 12, 15), False))

        # 12a.3 The notice started from its due row: a draft, computed from the harvest plan whenever it is shown. The
        # harvest recorded from the plan stays the plan's: 5.5 kg planned for Thursday at North, salmon, reported as a
        # whole number, 6 kg, though the fish left on Tuesday (12a-G3, decided: the harvest's day). It cannot be filed
        # yet: the facility has no company that files for it, and North has neither its organisation number nor its
        # lokalitetsnummer.
        start = f"{reverse('reports:report_create')}?{'&'.join(f'{key}={value}' for key, value in owed.start_query.items())}"
        _saved(t, admin.post(start, form_on(admin.get(start), 'contact_name')))
        notice = Report.objects.get(kind='slaughter_planned')
        shown = admin.get(reverse('reports:report_detail', args=[notice.pk])).context
        t.assertEqual(notice.period_start, date(2026, 12, 14))
        locality = shown['content']['localities'][str(north.pk)]
        t.assertEqual((shown['content']['facility']['approval_number'], locality['species']['SAL']['thursday']),
                      ('M123', 6))
        t.assertTrue(any('has no company that files for it' in problem for problem in shown['problems']),
                     shown['problems'])
        t.assertIn(f'{north} has no organisation number (Facility › Sites, its Reports tab).', shown['problems'])
        t.assertIn(f'{north} has no lokalitetsnummer (Facility › Sites).', shown['problems'])

        # 12a.3b A second harvest, of 50 of TT-01's fish, planned today for Tuesday 22.12 (week 52), 4.5 kg. Its notice is
        # due by Thursday of the week before, 17.12: earlier than the first day of its fast (20.12, the 48 hours before
        # 22.12) and later than the day it was agreed (today). Its draft says Tuesday 5 kg: 4.5 rounded half up (half to
        # even would say 4).
        plan_new = f"{reverse('farm:handlingplanitem_create')}?kind=harvest&unit={tank.pk}&batch={f['batch'].pk}"
        _saved(t, admin.post(plan_new, {**form_on(admin.get(plan_new), 'date'), 'date': '2026-12-22',
                                        'planned_count': '50', 'planned_kg': '4.5', 'facility': str(slaughter.pk)}))
        (later,) = [row for row in admin.get(reports).context['due'] if row.kind == 'slaughter_planned'
                    and row.period.key == '2026-W52']
        t.assertEqual((later.deadline, later.overdue), (date(2026, 12, 17), False))
        start = (f"{reverse('reports:report_create')}?"
                 f"{'&'.join(f'{key}={value}' for key, value in later.start_query.items())}")
        _saved(t, admin.post(start, form_on(admin.get(start), 'contact_name')))
        week52 = Report.objects.get(kind='slaughter_planned', period_start=date(2026, 12, 21))
        content = admin.get(reverse('reports:report_detail', args=[week52.pk])).context['content']
        t.assertEqual(content['localities'][str(north.pk)]['species']['SAL']['tuesday'], 5)

        # 12a.4 A listed disease: bacterial kidney disease (a disease of salmon in fresh water too) suspected in TT-01
        # today. It is notified to Mattilsynet at once, on suspicion: a disease notice is due for it, and the health events
        # list says "Notify Mattilsynet".
        create = reverse('farm:healthevent_create')
        _saved(t, admin.post(create, {**form_on(admin.get(create), 'date'), **event_data(
            north, units=[str(tank.pk)], date='2026-12-15', kind='vet_visit', diagnosis='bkd', confirmation='suspected',
            findings='Test: white nodules in the kidney')}))
        suspected = HealthEvent.objects.get(diagnosis='bkd')
        listed = admin.get(reports).context
        t.assertEqual([(row.kind, row.event) for row in listed['due'] if row.kind == 'disease'],
                      [('disease', suspected)])
        t.assertContains(admin.get(reverse('farm:healthevent_list')), 'Notify Mattilsynet')
        (owed,) = [row for row in listed['due'] if row.kind == 'disease']

        # 12a.5 The notice, started from its row and filed. It is not ready: it does not say when the disease was found,
        # and North lacks its two numbers. Recorded as filed through Altinn with no receipt, it is refused ("Give the
        # receipt …", checked before readiness); as phoned in at once, it is recorded all the same, with no receipt and
        # its problems kept in the log ("Not ready when filed"), frozen as it was shown, not late (a notice owed at once
        # has no deadline: 12a-G4). The notice is then no longer due, and the event no longer asks to notify Mattilsynet.
        start = f"{reverse('reports:report_create')}?{'&'.join(f'{key}={value}' for key, value in owed.start_query.items())}"
        _saved(t, admin.post(start, form_on(admin.get(start), 'contact_name')))
        notice = Report.objects.get(kind='disease')
        detail = reverse('reports:report_detail', args=[notice.pk])
        shown = admin.get(detail).context
        t.assertIn('Say when it was found.', shown['problems'])
        t.assertIn(f'{north} has no organisation number (Facility › Sites, its Reports tab).', shown['problems'])
        filing = form_on(admin.get(detail), 'content_sha256')
        submit = reverse('reports:report_submit', args=[notice.pk])
        refused = admin.post(submit, {**filing, 'channel': 'altinn', 'reference': ''}, follow=True)
        t.assertIn('Give the receipt or reference the authority gave.', ' '.join(flashed(refused)))
        filed = admin.post(submit, {**filing, 'channel': 'telephone', 'reference': ''}, follow=True)
        t.assertIn('Recorded as filed. What was filed is kept as it is.', flashed(filed))
        notice.refresh_from_db()
        t.assertEqual((notice.channel, notice.reference, notice.filed_late, notice.deadline_on),
                      ('telephone', '', False, None))
        t.assertEqual(notice.snapshot.content_sha256, filing['content_sha256'])
        # the filing's one entry, found by what it says
        (logged,) = [entry.changes['Not ready when filed'][1] for entry in self.entries('regulatory report',
                     entity_id=str(notice.pk)) if 'Not ready when filed' in (entry.changes or {})]
        t.assertIn('Say when it was found.', logged)
        listed = admin.get(reports).context
        t.assertFalse([row for row in listed['due'] if row.kind == 'disease'])
        t.assertNotContains(admin.get(reverse('farm:healthevent_list')), 'Notify Mattilsynet')

        # 12a.6 Rights: the operator's role does not reach the reports.
        t.assertEqual(f['operator_browser'].get(reports).status_code, 403)

        # 12a.7 Wednesday 16.12: the planned-slaughter notice of week 51, due 15.12 and still a draft, is overdue; week
        # 52's, due 17.12, is not.
        self.travel(datetime(2026, 12, 16, 7, 0, tzinfo=UTC))
        owed = {row.period.key: (row.deadline, row.overdue) for row in admin.get(reports).context['due']
                if row.kind == 'slaughter_planned'}
        t.assertEqual(owed, {'2026-W51': (date(2026, 12, 15), True), '2026-W52': (date(2026, 12, 17), False)})

        f.update(slaughter_notice=Report.objects.get(kind='slaughter_planned', period_start=date(2026, 12, 14)),
                 suspected=suspected, disease_notice=notice)
