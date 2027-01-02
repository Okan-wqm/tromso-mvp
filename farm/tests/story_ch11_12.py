"""Chapters 11 and 12a of the behaviour catalogue's story (docs/behaviour/11-harvest-plans.md, 12a-reports.md), on top of
chapters 0 to 10 (farm.tests.story_ch09_10.WaterHealthStory): the fish leave the farm (the overdue transport, a slaughter
facility, a planned harvest, the harvest itself with the warnings it is asked about, what was harvested); then the
reports that read the book; last, chapter 11's plans ahead (the production plans, the growth plan, the batch plan and
the feed plan). Every step goes through the real pages; every number is worked out by hand beside it."""
from datetime import date, datetime, timezone as dt_timezone
from decimal import Decimal

from django.urls import reverse

from core.tests_e2e_story import _saved, flashed, form_on

from reports.compute.slaughter import WEEKDAYS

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

        # Still Tuesday 15.12, 07:00 UTC (08:00 in Oslo), after chapter 10, whose 10.9 signed everyone in again this
        # morning (core-fixes-4's 7-G9: a session waits 8 hours, and a save sent on an ended session is lost).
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
        # The dialog opened from the plan starts from it: the leg to TT-03, on today, the planned day (10.12) named beside
        # it (11-G2).
        page = admin.get(row['record_url'])
        sent = _sent(page, 'token')
        t.assertEqual((sent['date'], sent['rows-0-unit'], sent['plan_item']), ('15.12.2026', str(tt03.pk),
                                                                               str(transport.pk)))
        t.assertEqual(str(page.context['form'].fields['date'].help_text), 'Planned for 10.12.2026.')
        # It happens today: all 300 fish. TT-03's fish are held by the antibacterial until 20.12 (harvest from 21.12; chapter 10); TT-02's are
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

        # 11.4 The harvest, recorded from the plan today, two days early. For food it is refused inside the bath's
        # withdrawal, whatever is ticked (11-G4, core-fixes-6): only fish destroyed or sent to ensilage may go. Recorded
        # as destroyed, the dialog asks about two things in one box: the medicine withdrawal ("Not suitable for harvest
        # …") and the fast (fed on the day itself; the salmon's rule asks for 48 hours). Ticked, the harvest goes: 100
        # fish weighed at 5.8 kg; the log entry is critical. Nothing asks about harvesting 55 g fish: the story stands in,
        # and no harvest weight is set (11-G3).
        record = plan_row(harvest_plan)['record_url']
        harvest = {**_sent(admin.get(record), 'token'), 'measured_weight_kg': '5.8'}
        t.assertEqual((harvest['date'], harvest['count'], harvest['facility'], harvest['purpose']),
                      ('15.12.2026', '100', str(slaughter.pk), 'food'))
        refused = admin.post(record, harvest)
        t.assertEqual(refused.status_code, 422)
        t.assertIn('purpose', refused.context['form'].errors, 'a harvest for food inside a withdrawal is refused')
        [said] = refused.context['form'].errors['purpose']
        t.assertTrue(said.startswith('These fish cannot be harvested for food: Not suitable for harvest — medicine '
                                     'withdrawal of B-2026-001: harvest from about 29.12.2026.'), said)
        harvest['purpose'], harvest['loss_reason'] = 'destruction', 'sick'          # and why: a loss is reported with it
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

        # 11.5 Harvests: the book against the scale. The 100 fish left the book at TT-01's average, 55 g: 5.5 kg; the
        # scale said 5.8: 0.3 kg more, 0.3 ÷ 5.5 = 5.45 % of the book. They were destroyed, so they are added up as not for
        # food, and no kilo of a harvest for food is shown (HRP-3).
        harvested = admin.get(reverse('farm:harvests'))
        t.assertIsNone(harvested.context['grand'])
        grand = harvested.context['grand_not_food']
        t.assertEqual((grand.fish, grand.weighed_kg, grand.book_kg, grand.difference_kg, round(grand.difference_pct, 2)),
                      (100, D('5.8'), D('5.5'), D('0.3'), D('5.45')))

        # 11.6 Rights: the operator's role reaches neither Harvests nor the harvest plan.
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
        from farm.models import HandlingPlanItem, HealthEvent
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
        # chapter 10's lice week at North (one started by hand is refused: 12a-G7). The harvest of chapter 11 owes no
        # planned-slaughter notice, though it was planned: its fish were destroyed, nothing was slaughtered to be eaten
        # (HRP-3). A harvest of 100 fish (5.5 kg) planned today for Thursday 17.12 owes Test Slaughter AS's notice for week
        # 51 (14-20.12): due by the earlier of Thursday of the week before (10.12) and the day its fish start fasting (the
        # 48 hours before 17.12: 15.12): 10.12. The plan was entered today, 15.12: the notice is late from the start, and
        # its row says why (LAW-5: § 9a has no exception for a slaughter agreed after the Thursday).
        edit = reverse('farm:site_edit', args=[north.pk])
        _saved(t, admin.post(edit, {**form_on(admin.get(edit), 'name'), 'production_form': 'matfisk',
                                    'reports_from': '2026-11-01'}))
        listed = admin.get(reports).context
        t.assertNotIn(north, {entry.site for entry in listed['not_set_up']})
        t.assertFalse([row for row in listed['due'] if row.kind in ('sea_lice', 'slaughter_planned')])
        # Its first fish came on 23.11, after its reports-from date: the site was taken into use, and nobody told (12a-G8).
        t.assertEqual([(row.kind, row.occurred_on, row.overdue) for row in listed['due']
                       if row.kind in ('site_in_use', 'site_emptied')], [('site_in_use', date(2026, 11, 23), True)])
        plan_new = f"{reverse('farm:handlingplanitem_create')}?kind=harvest&unit={tank.pk}&batch={f['batch'].pk}"
        _saved(t, admin.post(plan_new, {**form_on(admin.get(plan_new), 'date'), 'date': '2026-12-17',
                                        'planned_count': '100', 'planned_kg': '5.5', 'facility': str(slaughter.pk)}))
        thursday = HandlingPlanItem.objects.get(kind='harvest', operation__isnull=True)
        listed = admin.get(reports).context
        (owed,) = [row for row in listed['due'] if row.kind == 'slaughter_planned']
        t.assertEqual((owed.place, owed.period.key, owed.deadline, owed.overdue),
                      (slaughter, '2026-W51', date(2026, 12, 10), True))
        t.assertEqual(owed.note, 'TT-01 planned after the deadline of 10.12.2026: notify now, and expect Mattilsynet to ask why')

        # 12a.3 The notice started from its due row: a draft, computed from the harvest plan whenever it is shown: 5.5 kg
        # planned for Thursday at North, salmon, reported as a whole number, 6 kg. It holds nothing of the fish destroyed
        # on Tuesday, and says so, since a notice filed before would have had them. It cannot be filed yet: the facility has
        # no company that files for it, and North has neither its organisation number nor its
        # lokalitetsnummer.
        start = f"{reverse('reports:report_create')}?{'&'.join(f'{key}={value}' for key, value in owed.start_query.items())}"
        _saved(t, admin.post(start, form_on(admin.get(start), 'contact_name')))
        notice = Report.objects.get(kind='slaughter_planned')
        shown = admin.get(reverse('reports:report_detail', args=[notice.pk])).context
        t.assertEqual(notice.period_start, date(2026, 12, 14))
        locality = shown['content']['localities'][str(north.pk)]
        t.assertEqual((shown['content']['facility']['approval_number'], locality['species']['SAL']),
                      ('M123', {**dict.fromkeys(WEEKDAYS), 'thursday': 6}))
        t.assertEqual(shown['content']['items'], [str(thursday.pk)])
        t.assertIn('The fish of the planned harvest of TT-01 on 17.12.2026 did not go to food (destroyed or ensilage): it is '
                   'not in this report; correct the notice if it was filed.', shown['warnings'])
        t.assertTrue(any('has no company that files for it' in problem for problem in shown['problems']),
                     shown['problems'])
        t.assertIn(f'{north} has no organisation number (Facility › Sites, its Reports tab).', shown['problems'])
        t.assertIn(f'{north} has no lokalitetsnummer (Facility › Sites).', shown['problems'])

        # 12a.3b A second harvest, of 50 of TT-01's fish, planned today for Tuesday 22.12 (week 52), 4.5 kg. Its notice is
        # due by Thursday of the week before, 17.12: earlier than the first day of its fast (20.12, the 48 hours before
        # 22.12). Its draft says Tuesday 5 kg: 4.5 rounded half up (half to
        # even would say 4).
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
        # its problems kept in the log ("Not ready when filed"), frozen as it was shown, not late (owed at once, and
        # told within the day: 12a-G4). The notice is then no longer due, and the event no longer asks to notify Mattilsynet.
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
                      ('telephone', '', False, date(2026, 12, 15)))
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

        # 12a.7 Wednesday 16.12: the planned-slaughter notice of week 51, due 10.12 and still a draft, is overdue; week
        # 52's, due 17.12, is not.
        self.travel(datetime(2026, 12, 16, 7, 0, tzinfo=UTC))
        self.signs_in_again()                  # more than 8 hours since the last page (core-fixes-4's 7-G9)
        owed = {row.period.key: (row.deadline, row.overdue) for row in admin.get(reports).context['due']
                if row.kind == 'slaughter_planned'}
        t.assertEqual(owed, {'2026-W51': (date(2026, 12, 10), True), '2026-W52': (date(2026, 12, 17), False)})
        # Thursday's harvest is called off: week 51 owes nothing any more (its draft stays until a person deletes it, and says so),
        # and TT-01 fasts for Tuesday's alone.
        edit = reverse('farm:handlingplanitem_edit', args=[thursday.pk])
        _saved(t, admin.post(edit, {**form_on(admin.get(edit), 'date'), 'cancelled_reason': 'Test: inside the withdrawal'}))
        t.assertEqual([(row.period.key, str(row.note)) for row in admin.get(reports).context['due'] if row.kind == 'slaughter_planned'],
                      [('2026-W51', 'started by hand: the records do not say it is owed'), ('2026-W52', '')])

        f.update(slaughter_notice=Report.objects.get(kind='slaughter_planned', period_start=date(2026, 12, 14)),
                 suspected=suspected, disease_notice=notice)
        self.production_plans()

    # =====================================================================================================================
    # Chapter 11, walked last: the production plans, the growth plan, the batch plan and the feed plan (they read the
    # feeding projection, so their numbers are to be re-checked after core-fixes-4/5)
    # =====================================================================================================================
    def production_plans(self):
        """Chapter 11's plans ahead, walked on Wednesday 16.12 at 07:00 UTC (08:00 in Oslo), after chapter 12a, before any
        meal of the day: what is left of today's ration is then the whole of it, and the plan made in 12a.3b for 22.12
        asks its fast of TT-01."""
        t, f = self.test, self.facts
        admin, tank, tt03, batch, north = f['admin'], f['tank'], f['tt03'], f['batch'], f['north']
        from farm.models import ProductionPlan

        listed = reverse('farm:productionplan_list')

        def row_of(unit):
            return next(row for row in admin.get(listed).context['objects']
                        if row.get('unit') == unit and row['share'].batch == batch)

        # 11.7 TT-01's fish now. The estimate since the grading's 26.4 kg (480 fish at 55 g) grows by each meal × 95 %
        # eaten ÷ FCR 1.00 (the first band's, below its middle, 75 g): 0.094 (8.12) and 0.094 kg (11.12, 10.2: the
        # profile's 10.2 °C, as the 11.0 °C of 09.12 is past the 48 hours; core-fixes-5, 8-G10) make it (26 400 + 178.6)
        # g ÷ 480 = 55.37208 g. On 15.12 the day's stock lines come before its meals: the 100 fish harvested left at
        # 55.37208 g, and the morning's 0.094 kg (the board's 26.57860 kg × 1.42149 %, the profile's 10.21488 °C at that
        # weight, ÷ 4 meals = 0.0944529 kg, to the gram; it was 0.100 at the 11.0 °C held before core-fixes-5) grew the
        # 380 that stayed by 89.3 g: (380 × 55.37208 + 89.3) ÷ 380 = 55.6071 g (11-G7: one meal is under the 380's own
        # day's ration, 0.2991 kg, so it is counted theirs, farm/feeding/order.py). No target yet: the row plans
        # nothing ahead.
        row = row_of(tank)
        t.assertEqual((row['share'].count, round(row['forecast'].now_g, 4), row['plan'], row['forecast'].planned),
                      (380, D('55.6071'), None, False))
        # A target of 0 g is refused; 59 g is set for B-2026-001 (one per batch, for every unit it is in).
        create = f"{reverse('farm:productionplan_create')}?batch={batch.pk}"
        target = form_on(admin.get(create), 'target_weight_g')
        t.assertIn('target_weight_g', admin.post(create, {**target, 'target_weight_g': '0'}).context['form'].errors)
        _saved(t, admin.post(create, {**target, 'target_weight_g': '59'}))
        t.assertEqual(ProductionPlan.objects.get(batch=batch).target_weight_g, D(59))

        # 11.8 The plan ahead to 59 g. Today, 16.12, is planned too, what is left of its ration: nothing is fed yet, so the
        # board's whole ration, at the temperature profile already (the 11.0 °C measured on 09.12 is past the 48 hours;
        # core-fixes-5, 8-G10: it was held before), at the weight now: 10 + 4 × (w − 50) ÷ 100 °C = 10.22428 °C, the SFR
        # 1.2 + 0.4 × (T − 8) ÷ 4 % of it: 380 × 55.6071 g = 21.13069 kg × 1.42243 % = 0.3005689 kg, growing the fish by
        # 0.3005689 × 0.95 ÷ 380 = 0.7514 g, to 56.3585 g; and so on each day, 95 % eaten, FCR 1.00. 17.12: 10.2543 °C,
        # 57.1217 g; 18.12: 57.8969 g; 19.12: 58.6843 g. 20, 21 and 22.12 are the fast of the harvest planned for 22.12
        # (48 hours before its day, and the day itself): no feed, no growth. 23.12: 59.4841 g, the target reached. Feed to
        # it 0.3006 + 0.3053 + 0.3101 + 0.3150 + 0.2778 (330 fish: 50 leave on 22.12, 11-G6) = 1.5087 kg; FCR on feed given and economic FCR 1 ÷ 0.95 = 1.0526
        # (no deaths expected). Plan harvest offers 29.12, when the bath's withdrawal is over: 380 fish × 59 g = 22.420 kg.
        row = row_of(tank)
        forecast = row['forecast']
        t.assertEqual((forecast.day, round(forecast.curve.feed_kg, 4), round(forecast.curve.economic_fcr, 4),
                       round(forecast.curve.fcr_on_feed_given, 4)),
                      (date(2026, 12, 23), D('1.5087'), D('1.0526'), D('1.0526')))
        t.assertEqual(row['forecast_said']['lines'][0], 'target on 23.12.2026, on the temperature profile Test salmon water')
        t.assertEqual((row['prefill']['planned_count'], row['prefill']['planned_kg']), (380, D('22.420')))
        # the target is reached inside the bath's withdrawal: offered from the day the fish may be harvested (11-G5)
        t.assertIn('date=2026-12-29', row['plan_harvest_url'])
        # TT-03's fish of the batch are past 59 g already (200 at 75 g and 300 at 60 g in the book): target reached.
        t.assertTrue(row_of(tt03)['forecast_said']['reached_already'])
        # the feed plan's line under the list, for who may read the store
        t.assertContains(admin.get(listed), reverse('inventory:feed_plan'))

        # 11.9 The growth plan of B-2026-001 in TT-01: the same days, each with its weight and whether it fasts.
        grown = admin.get(reverse('farm:production_plan', args=[tank.pk, batch.pk])).context['plan'].forecast.curve
        t.assertEqual([(point.day.day, round(point.weight_g, 4), point.fasting) for point in grown.points], [
            (16, D('56.3585'), False), (17, D('57.1217'), False), (18, D('57.8969'), False), (19, D('58.6843'), False),
            (20, D('58.6843'), True), (21, D('58.6843'), True), (22, D('58.6843'), True), (23, D('59.4841'), False)])
        # today's temperature the profile's too, at the weight now (core-fixes-5: past the 48 hours, 11.0 °C no longer)
        t.assertEqual((round(grown.points[0].temperature_c, 4), round(grown.points[1].temperature_c, 4)),
                      (D('10.2243'), D('10.2543')))

        # 11.10 The batch plan: every unit B-2026-001 is in, TT-01 and TT-03.
        parts = admin.get(reverse('farm:batch_plan'), {'batch': batch.pk}).context['parts']
        t.assertEqual([part.unit for part in parts], [tank, tt03])

        # 11.11 The feed plan: Test Grower 3 mm at North. On hand 2090 kg at the end of chapter 5, less the feed since
        # (0.094 + 0.036 + 0.094 + 0.094; core-fixes-5's 48 hours, 11.7) = 2089.682 kg. TT-01 eats it to its target and the
        # 10 days' safety margin after it, 16.12 to 02.01: 5.0474 kg (the plan above, then 0.3250 … 0.3756 kg a day, to
        # 68.2256 g; 5.0706 kg before core-fixes-5); TT-03 eats it too
        # (its numbers read, not worked here). It does not run out within the plan, so there is no order-by day; the
        # delivery time is the mill's, 3 days. Warned: L-2599's 20 kg expired, and L-2612 (expiring 20.12) is mostly not
        # eaten before then.
        lines = admin.get(reverse('inventory:feed_plan')).context['lines']
        (line,) = [line for line in lines if line.site == north and line.feed == f['grower']]
        t.assertEqual((line.on_hand, line.runs_out, line.order_by, line.lead.days, line.status, line.expired_kg,
                       line.expiring[1]),
                      (D('2089.682'), None, None, 3, 'warning', D(20), date(2026, 12, 20)))
        # the 50 fish planned to leave on 22.12 are not fed after it (11-G6): 5.0474 less 50/380 of the 3.8165 kg from 23.12 on
        (eater,) = [each for each in line.eaters if each.stay.unit == tank]
        t.assertEqual((round(eater.kg, 4), eater.first, eater.last), (D('4.5452'), date(2026, 12, 16), date(2027, 1, 2)))
        t.assertEqual({each.stay.unit for each in line.eaters}, {tank, tt03})
        drill = reverse('inventory:feed_plan_line', args=[north.pk, f['grower'].pk])
        t.assertEqual(admin.get(drill).context['line'].on_hand, D('2089.682'))

        # 11.12 Rights: the operator's role does not reach the production plans. The same person, a store worker since
        # chapter 5, reads the feed plan, read with the Storage page's right; without the production plans' right it
        # names a batch only by "unit · batch" with its kilos and days, never its fish, weight or target (11-G8).
        operator = f['operator_browser']
        t.assertEqual((operator.get(listed).status_code, operator.get(reverse('inventory:feed_plan')).status_code),
                      (403, 200))
        f.update(production_plan=ProductionPlan.objects.get(batch=batch))
