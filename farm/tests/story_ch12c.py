"""Chapter 12c of the behaviour catalogue's story (docs/behaviour/12c-experiments-confidentiality.md), on top of chapters 0
to 12b (farm.tests.story_ch12b.TasksMessagesStory): a confidential diet trial on North, from its draft to its running
amendments (the design, the seeded deal of its tanks, a copy refused a booked tank, the start that seals the days already
passed, the overview and its endpoint, bFCR, from the weighings of day 0, its deviations, the raw data), and the seal
walked for real, with a sealed cell in the farm: what its team, an overseer of its tanks, a grantee of its water and then
of its data, the platform admin and an outsider each see on every page that touches its tanks. The tasks, messages and log rows chapter 12b left as read gaps (12b-G4, G7,
G12) are walked here. Every step goes through the real pages; every number is worked out by hand beside it."""
import json
from datetime import date, datetime, timedelta, timezone as dt_timezone
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core import mail
from django.urls import reverse

from core.access import areas
from core.testing import delete_confirmed
from core.tests_e2e_story import _route_names, _saved, flashed, form_on, link_in, perm_ids, user_data
from experiments.tests.world import page_text

from .story_ch04_05 import _sent
from .story_ch12b import TasksMessagesStory, nobody_else

UTC = dt_timezone.utc
NIGHT_PASSWORD = 'Natt-vakt-2026!'
# The experiment's own words, the story's canaries (as experiments/tests/world.py's XQZ): whoever may not read the trial
# never meets its number, its name or its care instructions on a page. A tank's code is no canary: a record of the tank
# from before its cell stays the farm's own (README, Confidentiality) and names it to everyone.
CODE, NAME = 'E-2026-001', 'Test diet trial'
CARE = 'Test: gloves and a foot bath before TT-02 and TT-03'
HYPOTHESIS = 'Test: the copied table grows the fish as well as the original'


def reads(*left_out):
    """Read on every area of the role matrix (config/access.py), but those of the apps `left_out`."""
    return [area.perm('view') for area in areas()
            if 'view' in area.actions and area.perm('view').split('.')[0] not in left_out]


def said_on(page):
    """A page's text without its random tokens, with the new look's rows (the island's props, their words unescaped)."""
    return page_text(page) + str((page.context or {}).get('props', ''))


def canaries(test, said, where, absent=(CODE, NAME, CARE)):
    """Asserts none of the trial's words is in `said` (a response, or its text)."""
    text = said if isinstance(said, str) else said_on(said)
    for word in absent:
        test.assertNotIn(word, text, where)


def sealed_from(test, team, outsider, address, needle, where, query=None):
    """Asserts `needle` (what the seal removes: a sealed tank's code, a task at it, the trial's number) is on `address` as
    the team's browser reads it and not as the outsider's, the same page in the same look and language: an outsider's
    check that the team's positive keeps from passing vacuously."""
    test.assertIn(needle, said_on(team.get(address, query or {})), f'{where}, the team')
    test.assertNotIn(needle, said_on(outsider.get(address, query or {})), f'{where}, the outsider')


class ExperimentsStory(TasksMessagesStory):
    """The story through chapter 12c: chapters 0 to 12b (TasksMessagesStory), then experiments and confidentiality."""

    def chapter_12c(self):
        t, f = self.test, self.facts
        admin, lead_browser, reader_browser = f['admin'], f['lead_browser'], f['operator_browser']
        lead, reader, north, salmon = f['lead'], f['reader'], f['north'], f['salmon']
        tank, tt02, tt03, pond, batch = f['tank'], f['tt02'], f['tt03'], f['pond'], f['batch']
        protocol, copy, grower, medicated = f['protocol'], f['protocol_copy'], f['grower'], f['medicated']
        from core.models import AccessEvent, AuditLog
        from experiments import read as trial_read
        from experiments import sealing as experiments_sealing
        from experiments.models import Experiment, ExperimentGroup, ExperimentShare, ReplicateUnit
        from farm.models import FeedingRecord, ProtocolAssignment, StockOperation, WaterMeasurement
        from farm.stock import read as stock_read
        from messaging.models import Conversation
        from tasks.models import Task, TaskSeries
        from tasks.tests.test_series import series_data

        def role(name, *perms):
            """A role on the Roles page, its boxes ticked."""
            _saved(t, admin.post(reverse('core:group_create'), {'name': name, 'permissions': perm_ids(*perms)}))

        def give(person, *names):
            """Roles added to `person` on the Users page, the form as the page draws it."""
            edit = reverse('core:user_edit', args=[person.pk])
            data = form_on(admin.get(edit), 'username')
            held = data.get('groups', [])
            held = held if isinstance(held, list) else [held]
            _saved(t, admin.post(edit, {**data, 'groups': [*held, *(str(Group.objects.get(name=name).pk)
                                                                   for name in names)]}))

        def take(person, name):
            """A role taken from `person` on the Users page."""
            edit = reverse('core:user_edit', args=[person.pk])
            data = form_on(admin.get(edit), 'username')
            held = data.get('groups', [])
            held = held if isinstance(held, list) else [held]
            _saved(t, admin.post(edit, {**data, 'groups': [pk for pk in held
                                                           if pk != str(Group.objects.get(name=name).pk)]}))

        units = reverse('farm:production_units')
        records = reverse('farm:feeding_records')
        water = reverse('farm:water')
        tasks = reverse('tasks:task_list')
        log = reverse('core:activity_log')
        experiments = reverse('experiments:experiment_list')

        def unit_rows(browser, **query):
            """{unit: its row} of Production units as `browser`'s person reads it."""
            return {row['unit']: row for row in browser.get(units, query).context['rows']}

        def history(browser, unit):
            """[(operation, [the units of its lines])] of `unit`'s drawer, as `browser`'s person reads it."""
            return [(item['operation'], {line.unit for line in item['lines']})
                    for item in browser.get(units, {'unit': unit.pk}).context['history']]

        def feedings(browser, day, **query):
            return {row['record'] for row in browser.get(records, {'from': day, 'to': day, **query}).context['rows']}

        def samples(browser):
            return {row.sample for row in browser.get(water, {'view': 'history'}).context['history']}

        def open_tasks(browser, **query):
            return set(browser.get(tasks, {'view': 'open', **query}).context['objects'])

        def made_and_removed(browser):
            """How many of the oxygen round's task rows the activity log shows `browser`'s person: (made, removed)."""
            page = browser.get(log, {'type': 'task', 'q': 'Test TT-03 oxygen round'}).context['page']
            actions = [entry.action for entry in page]
            return actions.count(AuditLog.Action.CREATE), actions.count(AuditLog.Action.DELETE)

        # Still Wednesday 16.12, now 11:00 in Oslo (10:00 UTC), after chapter 12b.
        self.travel(datetime(2026, 12, 16, 10, 0, tzinfo=UTC))

        # 12c.1 Who reads what. The lead (chapter 0, Norwegian) takes English on her account menu, so this chapter reads
        # her pages in English; the Norwegian and Turkish pages are the looks test's. The choice is saved on her account.
        from core.models import Profile
        t.assertEqual(Profile.objects.get(user=lead).language, 'nb')
        t.assertEqual(lead_browser.post(reverse('core:set_language'), {'language': 'en', 'next': '/'}).status_code, 302)
        t.assertEqual(Profile.objects.get(user=lead).language, 'en')
        # Three roles on the Roles page: a researcher (Read on every area, and Experiments: Create, Edit, Delete) for the
        # lead; a farm reader (Read on every area but Experiments, and Water chemistry: Create) for the reader, so the
        # outsider reaches every farm page the trial's tanks are on; a night watch (Read on every area, and Experiments:
        # Oversee) for a new person who keeps the fish at night. Nobody in the story held Oversee before (it is given by
        # experiments 0005 on migrate only, to the roles that existed then: none in a fresh database).
        role('Test researcher', *reads(), 'experiments.add_experiment', 'experiments.change_experiment',
             'experiments.delete_experiment')
        role('Test farm reader', *reads('experiments'), 'farm.add_watermeasurement')
        role('Test night watch', *reads(), 'experiments.oversee_experiment')
        give(lead, 'Test researcher')
        give(reader, 'Test farm reader')
        # Her pages are English now (the Users page kept the language her account holds).
        t.assertEqual(Profile.objects.get(user=lead).language, 'en')
        t.assertContains(lead_browser.get(units), '<html lang="en"')
        # The night watch is a new person (Users page, invited, her password set through the mail's link, signed in), with
        # chapter 7's operator role too (Production units and Feeding records: Create).
        _saved(t, admin.post(reverse('core:user_create'), user_data(
            username='test.night', last_name='Night', email='test.night@example.com',
            groups=[Group.objects.get(name='Test operator').pk, Group.objects.get(name='Test night watch').pk])))
        night = get_user_model().objects.get(username='test.night')
        night_browser = self.client()
        opened = night_browser.get(link_in(mail.outbox[-1]), follow=True)
        night_browser.post(opened.redirect_chain[-1][0], {'new_password1': NIGHT_PASSWORD,
                                                          'new_password2': NIGHT_PASSWORD})
        night_browser = self.sign_in('test.night', NIGHT_PASSWORD)
        t.assertFalse(any(person.has_perm('experiments.oversee_experiment') for person in (
            get_user_model().objects.get(pk=lead.pk), get_user_model().objects.get(pk=reader.pk))))
        t.assertTrue(get_user_model().objects.get(pk=night.pk).has_perm('experiments.oversee_experiment'))
        # The reader cannot read experiments (403); the night watch can, and finds none yet.
        t.assertEqual(reader_browser.get(experiments).status_code, 403)
        t.assertEqual(list(night_browser.get(experiments).context['objects']), [])
        # The second diet: chapter 6's copy of Test grow-out (a draft, the same table), made active on its page.
        copy_edit = reverse('farm:feedingprotocol_edit', args=[copy.pk])
        _saved(t, admin.post(copy_edit, {**_sent(admin.get(copy_edit), 'name'), 'status': 'active'}))
        copy.refresh_from_db()
        t.assertEqual(copy.status, 'active')

        # 12c.2 A draft, its details and approval: one species, one site; day 0 Saturday 12.12, four days back (the
        # registration window is the farm's 45 days); 28 days, so the final weighing is 12.12 + 28 = 09.01.2027. Its
        # number is the site year's first, E-2026-001; it is sealed by default; its creator leads it.
        create = reverse('experiments:experiment_create')
        _saved(t, lead_browser.post(create, {
            **form_on(lead_browser.get(create), 'name'), 'name': NAME, 'species': str(salmon.pk), 'site': str(north.pk),
            'hypothesis': HYPOTHESIS, 'primary_endpoint': 'bfcr', 'starts_on': '2026-12-12', 'duration_days': '28',
            'approval_ref': 'Test FOTS 30881', 'approval_valid_until': '2027-06-30', 'on_call_phone': '+47 400 00 000',
            'care_instructions': CARE}))
        trial = Experiment.objects.get(name=NAME)
        t.assertEqual((trial.code, trial.status, trial.audience, trial.starts_on, trial.duration_days),
                      (CODE, 'draft', 'sealed', date(2026, 12, 12), 28))
        t.assertEqual(list(trial.members.values_list('user', 'role')), [(lead.pk, 'lead')])
        edit = reverse('experiments:experiment_edit', args=[trial.pk])
        detail = reverse('experiments:experiment_detail', args=[trial.pk])

        # 12c.3 Its design, two grids saved as a whole: the one diet factor a new experiment starts with, and two groups,
        # Control (Test grow-out) and Test (its copy), one replicate each. Two groups of one name are refused, nothing
        # saved.
        design_url = reverse('experiments:experiment_design', args=[trial.pk])
        grid = form_on(lead_browser.get(edit), 'factors-TOTAL_FORMS')
        t.assertEqual((grid['factors-TOTAL_FORMS'], grid['factors-0-name'], grid['factors-0-kind'],
                       grid['groups-TOTAL_FORMS']), ('1', 'Diet', 'diet', '0'))
        groups = {'groups-TOTAL_FORMS': '2', 'groups-INITIAL_FORMS': '0',
                  'groups-0-name': 'Control', 'groups-0-role': 'control', 'groups-0-replicates': '1',
                  'groups-0-diet_0': str(protocol.pk),
                  'groups-1-name': 'Test', 'groups-1-role': 'test', 'groups-1-replicates': '1',
                  'groups-1-diet_0': str(copy.pk)}
        twice = lead_browser.post(design_url, {**grid, **groups, 'groups-1-name': 'control'})
        t.assertEqual(twice.status_code, 422)
        t.assertIn('Two groups are called control.', twice.context['design_form'].non_field_errors())
        t.assertFalse(ExperimentGroup.objects.filter(experiment=trial).exists())
        _saved(t, lead_browser.post(design_url, {**grid, **groups}))
        t.assertEqual([(group.name, group.role, group.replicates.count(), group.levels.get().level.protocol)
                       for group in ExperimentGroup.objects.filter(experiment=trial).order_by('position')],
                      [('Control', 'control', 1, protocol), ('Test', 'test', 1, copy)])
        # One row on the experiment, "Design", in English.
        t.assertEqual(self.entries('experiment', AuditLog.Action.UPDATE, entity_id=str(trial.pk)).last().changes,
                      {'Design': [None, 'Factors: Diet (diet)\nControl (control group): Diet = Test grow-out; 1 replicate\n'
                                        'Test (test group): Diet = Test grow-out (copy); 1 replicate']})

        # 12c.4 Its tanks, dealt by the seeded method sha256_v1 from a pool of TT-02 and TT-03 (Test Loop 1), seed 2026:
        # SHA-256("2026:TT-03") = 7e1b2d4a… sorts before SHA-256("2026:TT-02") = ce40d3c1…, so TT-03 takes the first slot
        # (Control R1) and TT-02 the second (Test R1), each for the whole span. A pool of one tank for two replicates is
        # refused, nothing placed.
        places_url = reverse('experiments:experiment_places', args=[trial.pk])
        deal = {**form_on(lead_browser.get(edit), 'seed'), 'action': 'randomise', 'seed': '2026'}
        short = lead_browser.post(places_url, {**deal, 'pool': [f'tank:{tt03.pk}']})
        t.assertEqual(short.status_code, 422)
        t.assertIn('The pool has 1 items for 2 replicates: choose as many tanks or systems as there are replicates.',
                   short.context['places_form'].non_field_errors())
        t.assertFalse(ReplicateUnit.objects.filter(replicate__group__experiment=trial).exists())
        _saved(t, lead_browser.post(places_url, {**deal, 'pool': [f'tank:{tt02.pk}', f'tank:{tt03.pk}']}))
        t.assertEqual([(cell.group.name, cell.replicate.number, cell.unit, cell.first, cell.last)
                       for cell in trial_read.cells(trial)],
                      [('Control', 1, tt03, date(2026, 12, 12), date(2027, 1, 9)),
                       ('Test', 1, tt02, date(2026, 12, 12), date(2027, 1, 9))])
        trial.refresh_from_db()
        t.assertEqual((trial.allocation_method, trial.allocation_seed), ('sha256_v1', 2026))
        t.assertEqual(self.entries('experiment', AuditLog.Action.UPDATE, entity_id=str(trial.pk)).last().changes, {
            'Places': [None, 'Control R1: TT-03 (2026-12-12 to 2027-01-09)\nTest R1: TT-02 (2026-12-12 to 2027-01-09)'],
            'Allocation': [None, 'Randomised, seed 2026']})

        # 12c.5 A copy: the design (factors, levels, groups, empty replicates), never the tanks, the allocation or the team
        # but its copier, who leads it; the next number, E-2026-002. A draft reserves its tanks, so TT-03 is refused the
        # copy for days E-2026-001 holds it, said with those days and never with the experiment. The copy, a draft, is
        # deleted.
        copy_url = reverse('experiments:experiment_copy', args=[trial.pk])
        _saved(t, lead_browser.post(copy_url, {**form_on(lead_browser.get(copy_url), 'name'),
                                               'name': 'Test diet trial, repeat', 'starts_on': '2026-12-14'}))
        repeat = Experiment.objects.get(name='Test diet trial, repeat')
        t.assertEqual((repeat.code, repeat.copied_from, repeat.allocation_method, repeat.starts_on),
                      ('E-2026-002', trial, '', date(2026, 12, 14)))
        t.assertEqual(list(ExperimentGroup.objects.filter(experiment=repeat).order_by('position')
                           .values_list('name', flat=True)), ['Control', 'Test'])
        t.assertFalse(ReplicateUnit.objects.filter(replicate__group__experiment=repeat).exists())
        t.assertEqual(list(repeat.members.values_list('user', 'role')), [(lead.pk, 'lead')])
        hand = form_on(lead_browser.get(reverse('experiments:experiment_edit', args=[repeat.pk])), 'seed')
        taken = lead_browser.post(reverse('experiments:experiment_places', args=[repeat.pk]), {
            **hand, 'places-0-tanks': [str(tt03.pk)], 'note': 'Test: the same tank as before'})
        t.assertEqual(taken.status_code, 422)
        t.assertIn('TT-03 is booked by another experiment from 2026-12-12 to 2027-01-09.',
                   taken.context['places_form'].non_field_errors())
        t.assertFalse(ReplicateUnit.objects.filter(replicate__group__experiment=repeat).exists())
        delete_confirmed(lead_browser, reverse('experiments:experiment_delete', args=[repeat.pk]))
        t.assertTrue(Experiment.all_objects.get(pk=repeat.pk).is_deleted)

        # 12c.6 A draft seals nothing. The reader (the outsider) still sees TT-02 and TT-03, and chapter 10's medicated
        # feeding of TT-03 on 12.12 (0.050 kg of Test Medicated 3 mm), a day the draft books. She samples TT-03's water
        # (11:00, 10.6 °C, 9.10 mg/L). The owner plans a daily oxygen round at TT-03 for her from today: the save plans
        # 16.12 to 30.12 (today and the 14 days ahead), 15 tasks, each made by nobody; she sees them, and the log's 15
        # creation rows.
        t.assertTrue({tank, tt02, tt03} <= set(unit_rows(reader_browser)))
        fed = FeedingRecord.objects.get(unit=tt03, feed=medicated)
        t.assertEqual((fed.date, fed.amount_kg), (date(2026, 12, 12), D('0.050')))
        t.assertIn(fed, feedings(reader_browser, '2026-12-12'))
        sample_url = f"{reverse('farm:water_record')}?unit={tt03.pk}"
        _saved(t, reader_browser.post(sample_url, {**_sent(reader_browser.get(sample_url), 'measured_at'),
                                                   'temperature_c': '10.6', 'oxygen_mg_l': '9.10'}))
        sample = WaterMeasurement.objects.get(point__unit=tt03, created_by=reader)
        t.assertIn(sample, samples(reader_browser))
        _saved(t, admin.post(reverse('tasks:taskseries_create'), series_data(
            tt03, title='Test TT-03 oxygen round', category='water_quality', frequency='daily', interval='1',
            starts_on='2026-12-16', assignees=[reader.pk])))
        oxygen_round = TaskSeries.objects.get(title='Test TT-03 oxygen round')
        planned = set(Task.objects.filter(series=oxygen_round))
        t.assertEqual(sorted(task.due_date for task in planned)[::14], [date(2026, 12, 16), date(2026, 12, 30)])
        t.assertEqual(len(planned), 15)
        t.assertTrue(planned <= open_tasks(reader_browser, assignee='me'))
        t.assertEqual(made_and_removed(reader_browser), (15, 0))

        # 12c.7 Start. The dialog shows no error and five warnings, acknowledged by one box that carries their
        # fingerprint: the copy is not assigned yet (its table could still change); one replicate a group; Test Loop 1
        # holds tanks of both groups; neither tank was weighed on day 0 (no baseline of its feed conversion).
        start = reverse('experiments:experiment_start', args=[trial.pk])
        dialog = lead_browser.get(start)
        findings = dialog.context['findings']
        t.assertEqual(findings.errors, [])
        t.assertEqual(sorted(finding.code for finding in findings.warnings),
                      ['few_replicates', 'no_weighing', 'no_weighing', 'protocol_unassigned', 'system_confounding'])
        sent = {**form_on(dialog, 'version'), 'start_ack': findings.fingerprint}

        def unstarted():
            """A refused start left nothing: the draft, no diet row, no "Status" row in the log."""
            trial.refresh_from_db()
            t.assertEqual(trial.status, 'draft')
            t.assertFalse(ProtocolAssignment.objects.filter(unit__in=[tt02, tt03], valid_from=date(2026, 12, 12)).exists())
            t.assertFalse(any('Status' in entry.changes for entry in self.entries('experiment', entity_id=str(trial.pk))))
        # Day 0 has passed: starting seals the records of TT-02 and TT-03 since 12.12, so a person who holds Oversee does
        # it. The platform admin's account is not an overseer, whatever its roles; the lead does not hold it yet.
        refused = admin.post(start, sent)
        t.assertEqual(refused.status_code, 422)
        t.assertIn('Day 0 has passed: this seals the records of its tanks since then. The platform admin’s account is not '
                   'an overseer, whatever its roles: a person who holds Oversee does it.',
                   refused.context['form'].non_field_errors())
        unstarted()
        refused = lead_browser.post(start, sent)
        t.assertIn('Day 0 has passed: this seals the records of its tanks since then, so a person who holds Oversee does '
                   'it.', refused.context['form'].non_field_errors())
        unstarted()
        # Oversee for the lead (a role of its own); the warnings not acknowledged are asked; acknowledged, it starts.
        role('Test overseer', 'experiments.oversee_experiment')
        give(lead, 'Test overseer')
        asked = lead_browser.post(start, {**sent, 'start_ack': ''})
        t.assertIn('start_ack', asked.context['form'].errors)
        unstarted()
        _saved(t, lead_browser.post(start, sent))
        trial.refresh_from_db()
        t.assertEqual(trial.status, 'running')
        # The diet through the farm's own assignments: each group's protocol on its tank, unit by unit, from day 0 to the
        # last day, noted with the experiment's number and group (no link column on a farm table).
        t.assertEqual(sorted(ProtocolAssignment.objects.filter(unit__in=[tt02, tt03], valid_from=date(2026, 12, 12))
                             .values_list('unit__code', 'protocol__name', 'valid_until', 'notes')),
                      [('TT-02', 'Test grow-out (copy)', date(2027, 1, 9), f'{CODE} · Test'),
                       ('TT-03', 'Test grow-out', date(2027, 1, 9), f'{CODE} · Control')])
        started = self.entries('experiment', AuditLog.Action.UPDATE, entity_id=str(trial.pk)).last()
        t.assertEqual(started.changes['Status'], [{'msgid': 'Draft'}, {'msgid': 'Running'}])
        t.assertEqual(len(started.changes['Warnings acknowledged'][1].split('\n')), 5)
        # Oversee was the lead's to seal the days already passed; taken back, so what she reads from here on she reads
        # as the trial's team, never as an overseer.
        take(lead, 'Test overseer')
        t.assertFalse(get_user_model().objects.get(pk=lead.pk).has_perm('experiments.oversee_experiment'))

        # 12c.8 Who sees what, at 12:00 in Oslo. Today is inside both cells (12.12 to 09.01), so TT-02 and TT-03 are the
        # trial's: the team sees them with the chip of their replicate; the outsider does not see them at all; the night
        # watch (Oversee, outside the team) sees their fish as farm facts and a card, never the trial's number or name.
        self.travel(datetime(2026, 12, 16, 11, 0, tzinfo=UTC))
        # TT-03 is on the team's Production units and not on the outsider's; the overseer's carries no number or name of
        # the trial (the number is on the team's same page, its replicate's chip), and its care instructions (whoever
        # works its tanks reads them).
        sealed_from(t, lead_browser, reader_browser, units, 'TT-03', 'Production units')
        sealed_from(t, lead_browser, night_browser, units, CODE, 'Production units, the overseer')
        canaries(t, night_browser.get(units), 'the overseer’s Production units', absent=(CODE, NAME))
        t.assertContains(night_browser.get(units), CARE)
        team, outside, kept = unit_rows(lead_browser), unit_rows(reader_browser), unit_rows(night_browser)
        t.assertTrue({tt02, tt03} <= set(team))
        t.assertFalse({tt02, tt03} & set(outside))
        t.assertIn(tank, outside)
        t.assertEqual([str(chip.label) for chip in team[tt03]['placements']], [f'{CODE} · Control · R1'])
        # TT-03's 500 fish (200 graded in on 07.12, 300 moved in from TT-02 on 15.12) for the team and the overseer alike.
        t.assertEqual((team[tt03]['stock'].count, kept[tt03]['stock'].count, kept[tt03]['sealed']), (500, 500, False))
        (card,) = kept[tt03]['placements']
        t.assertEqual((str(card.label), card.title, card.notice, card.url),
                      ('Research trial', 'Lead: Test Lead · Approval Test FOTS 30881 valid until 30.06.2027 · on call '
                                         '+47 400 00 000 · 12.12.2026 to 09.01.2027', CARE, ''))
        # The experiment: the team's (200); for the night watch, who reads experiments, it does not exist (404, and none
        # on his list); the platform admin reads it for support (200, logged).
        t.assertEqual(lead_browser.get(detail).status_code, 200)
        t.assertEqual(list(lead_browser.get(experiments).context['objects']), [trial])
        t.assertEqual(night_browser.get(detail).status_code, 404)
        t.assertEqual(list(night_browser.get(experiments).context['objects']), [])
        t.assertEqual(admin.get(detail).status_code, 200)
        # A cell sealed over past days hides those days' rows: the medicated feeding of 12.12 (day 0) and the reader's
        # own sample of today are gone from her pages; the team and the overseer see both. TT-03's sample of 09.12
        # (chapter 9's 8.40 mg/L), before day 0, stays the farm's own for everyone.
        t.assertIn(fed, feedings(lead_browser, '2026-12-12'))
        t.assertIn(fed, feedings(night_browser, '2026-12-12'))
        t.assertNotIn(fed, feedings(reader_browser, '2026-12-12'))
        t.assertTrue({sample} <= samples(lead_browser) & samples(night_browser))
        t.assertNotIn(sample, samples(reader_browser))
        before = WaterMeasurement.objects.get(point__unit=tt03, oxygen_mg_l=D('8.40'))
        t.assertIn(before, samples(reader_browser))
        # The oxygen round's tasks are gone from the reader's Tasks, her own (12b-G7, the recurring variant, walked); the
        # team sees them; the log's creation rows of them are gone from her log too.
        t.assertTrue(planned <= open_tasks(lead_browser))
        t.assertFalse(planned & open_tasks(reader_browser, assignee='me'))
        t.assertEqual((made_and_removed(lead_browser), made_and_removed(reader_browser)), ((15, 0), (0, 0)))
        # A share of the data brings the systems with it (the closure): nobody can be granted a trial's data but not its
        # tanks; the water and the systems come without the data.
        t.assertEqual(experiments_sealing.granting('systems'), ['data', 'results', 'systems', 'water'])
        t.assertEqual(experiments_sealing.granting('data'), ['data', 'results'])
        # The overseer reads the farm's facts of the cells, the diet's assignment rows among them, and their notes carry
        # the experiment's number and its group (12c-G5): the activity log of the assignments.
        t.assertContains(night_browser.get(log, {'type': 'protocol assignment'}), f'{CODE} · Control')
        canaries(t, reader_browser.get(log, {'type': 'protocol assignment'}), 'the outsider’s log of the assignments')

        # 12c.9 The night watch at work, 12:15 in Oslo: 50 of TT-03's fish moved to the empty pond TP-01 (open, not in the
        # trial), for density: they leave at the share's book average, (15 000 + 18 000) g ÷ 500 = 66 g, 50 × 66 = 3.300
        # kg; TT-03 keeps 450 fish, 33.000 − 3.300 = 29.700 kg. No fast is asked: TT-03 was last fed on 12.12. An overseer
        # writes into the cell, as he may read it.
        self.travel(datetime(2026, 12, 16, 11, 15, tzinfo=UTC))
        move = reverse('farm:stock_transfer', args=[tt03.pk])
        data = {key: value for key, value in _sent(night_browser.get(move), 'token').items() if not key.startswith('rows-')}
        _saved(t, night_browser.post(move, {**data, 'rows-TOTAL_FORMS': '1', 'rows-INITIAL_FORMS': '0',
                                            'rows-MIN_NUM_FORMS': '1', 'rows-MAX_NUM_FORMS': '12',
                                            'rows-0-unit': str(pond.pk), 'rows-0-count': '50', 'reason': 'density'}))
        moved = StockOperation.objects.get(kind='transfer', date=date(2026, 12, 16))
        book = stock_read.stock_of([tt03, pond])
        t.assertEqual({unit.code: (book[unit.pk].count, book[unit.pk].biomass_kg) for unit in (tt03, pond)},
                      {'TT-03': (450, D('29.7')), 'TP-01': (50, D('3.3'))})
        # At 12:25 he feeds TT-03 0.120 kg of Test Grower 3 mm.
        self.travel(datetime(2026, 12, 16, 11, 25, tzinfo=UTC))
        meal = reverse('farm:feeding_record', args=[tt03.pk])
        _saved(t, night_browser.post(meal, {**_sent(night_browser.get(meal), 'amount_kg'), 'feed': str(grower.pk),
                                            'amount_kg': '0.120', 'meals': '1', 'time': '12:25'}))
        night_fed = FeedingRecord.objects.get(unit=tt03, date=date(2026, 12, 16))

        # 12c.10 What the outsider sees of it, at 12:40 in Oslo.
        self.travel(datetime(2026, 12, 16, 11, 40, tzinfo=UTC))
        team, outside = unit_rows(lead_browser), unit_rows(reader_browser)
        t.assertEqual(outside[pond]['stock'].count, 50)
        # The pond's fish were in TT-03 when chapter 10's florfenicol was given there, so they are held until 20.12
        # (harvest from 21.12): the same block for everyone, the outsider's naming no trial tank ("a restricted unit").
        (team_block,), (outside_block,) = team[pond]['withdrawal'], outside[pond]['withdrawal']
        t.assertEqual((team_block.batch, team_block.until, outside_block.batch, outside_block.until),
                      (batch, date(2026, 12, 21), batch, date(2026, 12, 21)))
        # What holds them: chapter 10's florfenicol, in feed on 12.12 in TT-03, 8 days, a course inside the cell. The team
        # reads it; to the outsider the block says neither the tank nor the course, its medicine, method or days, only
        # that it is confidential work (core-fixes-6a, farm.health.withdrawal.describe; 12c-G2's live half).
        for said in ('These fish were treated in TT-03.', 'Test Florfenicol, in feed from 12.12.2026',
                     'withdrawal 8 days'):
            t.assertIn(said, team_block.reason)
        t.assertEqual(outside_block.reason, 'These fish were treated in a restricted unit. What holds them is in '
                                            'confidential work that is not shared with you.')
        # The pond's history: the transfer, its line out of TT-03 hidden from the outsider; the team sees both.
        t.assertIn((moved, {pond, tt03}), history(lead_browser, pond))
        t.assertIn((moved, {pond}), history(reader_browser, pond))
        # TT-01's history names TT-03 to the outsider on chapter 7's grading of 07.12, a line before the cell: the farm's
        # own record of a tank before its trial, said to everyone (MVP-READY:274, routed to core-fixes-6; 12c-G6).
        grading = StockOperation.objects.get(kind='grading')
        t.assertIn((grading, {tank, tt03}), history(reader_browser, tank))
        # The store reads every feeding (5-G11): its Movements tab gives North's Test Grower 3 mm of today, 0.120 kg,
        # which is the trial tank's alone, while the feeding records that make it are none for the outsider: the figure
        # singles the hidden tank out (12c-G3, inherent to the owner's "only kilos" of 2026-12-03).
        storage = reverse('inventory:storage')
        drawn = [(row['site'], row['feed'], row['kilos']) for row in reader_browser.get(storage, {
            'tab': 'movements', 'kind': 'feeding', 'from': '2026-12-16', 'to': '2026-12-16'}).context['feeding_rows']]
        t.assertEqual(drawn, [(north, grower, D('0.120'))])
        t.assertEqual(feedings(lead_browser, '2026-12-16', site=north.pk), {night_fed})
        t.assertEqual(feedings(reader_browser, '2026-12-16', site=north.pk), set())
        # The feed plan of Test Grower 3 mm at North: the same need for both (the system's), the team's eaters naming
        # TT-03, the outsider's only TT-01 and TP-01, and one signed line for the rest (owner, 2026-12-03).
        line = reverse('inventory:feed_plan_line', args=[north.pk, grower.pk])
        team_line, outside_line = lead_browser.get(line).context['line'], reader_browser.get(line).context['line']
        t.assertEqual({eater.stay.unit for eater in team_line.eaters}, {tank, tt03, pond})
        t.assertEqual({eater.stay.unit for eater in outside_line.eaters}, {tank, pond})
        t.assertEqual(team_line.hidden_kg, 0)
        t.assertGreater(outside_line.hidden_kg, 0)
        t.assertEqual(outside_line.need_kg, team_line.need_kg)
        t.assertGreater(team_line.need_kg, 0)
        drawn_line = reader_browser.get(line, {'ui': 'next'})
        t.assertIn('Difference from confidential work', page_text(drawn_line) + str(drawn_line.context['props']))
        # The outsider's pages that touch the trial's tanks, each beside the team's: what the seal removes is on the
        # team's and not on hers (TT-03; the oxygen round, a task at it; the trial's number in the log). The pages that
        # name TT-03 to her by design (TT-01's history of 07.12, 12c-G6; the water history's sample of 09.12) or name no
        # unit (the feed plan, the store's movements) are read for the trial's words alone.
        oxygen = 'Test TT-03 oxygen round'
        for where, address, query, needle in (
                ('Production units', units, {}, 'TT-03'), ('the pond’s drawer', units, {'unit': pond.pk}, 'TT-03'),
                ('Meal board', reverse('farm:meal_board'), {}, 'TT-03'), ('Feeding records', records, {}, 'TT-03'),
                ('Water', water, {}, 'TT-03'), ('Tasks', tasks, {}, oxygen), ('Open tasks', tasks, {'view': 'open'}, oxygen),
                ('Recurring tasks', reverse('tasks:taskseries_list'), {}, oxygen), ('Feed plan line', line, {}, 'TT-03'),
                ('Activity log', log, {}, CODE),
                ('Protocol assignments', reverse('farm:protocolassignment_list'), {}, 'TT-03'),
                ('TT-01’s drawer', units, {'unit': tank.pk}, None), ('Water history', water, {'view': 'history'}, None),
                ('Feed plan', reverse('inventory:feed_plan'), {}, None),
                ('Storage movements', storage, {'tab': 'movements'}, None)):
            with t.subTest(outsider=where):
                page = reader_browser.get(address, query)
                t.assertEqual(page.status_code, 200, where)
                canaries(t, page, where)
                if needle is not None:
                    sealed_from(t, lead_browser, reader_browser, address, needle, where, query)

        # 12c.11 The team's read page. Overview: per replicate its tanks, the batches that were in them, the fish now, the
        # survival over its days; Control R1 (TT-03): 450 fish, 29.700 kg; survival from the 200 there at the end of
        # 12.12, none lost since (a move is no loss): 100 %; Test R1 (TT-02): no fish now, 300 there at the end of 12.12,
        # none lost: 100 %. No feed conversion yet, the trial's endpoint: neither tank was weighed on day 0 (the start
        # warned of it), so no window opens on 12.12.
        overview = lead_browser.get(detail, {'tab': 'overview'}).context
        t.assertEqual([(row.group.name, row.replicate.number, row.tanks, [each.code for each in row.batches], row.fish,
                        row.biomass_kg, row.survival) for row in overview['rows']],
                      [('Control', 1, [tt03], ['B-2026-001'], 450, D('29.7'), D(100)),
                       ('Test', 1, [tt02], ['B-2026-001'], 0, D(0), D(100))])
        t.assertEqual([(row.conversion.windows, row.conversion.biological, str(row.conversion.why_no_biological))
                       for row in overview['rows']], [([], None, 'Not weighed since the fish came in.')] * 2)
        # Deviations from the design, read from the farm's records on the days of the placements: the medicated feed of
        # 12.12 is on no band of Test grow-out (its 0.050 kg cut to one decimal, "0.0 kg", and "1 feedings": 12c-G4);
        # today's 50 fish moved out of the trial; chapter 11's 300 moved between the two replicates on 15.12.
        t.assertEqual([(each.code, each.text) for each in overview['deviations']], [
            ('feed_off_band', 'TT-03 was fed Test Medicated 3 mm (1 feedings, 0.0 kg), which is on no band of Test '
                              'grow-out.'),
            ('transfer', '50 fish were moved from TT-03 to TP-01 on 2026-12-16, and TP-01 is not a tank of the experiment.'),
            ('transfer', '300 fish were moved from TT-02 to TT-03 on 2026-12-15, between two replicates.')])
        # Data: per tank its days and the feeding records of them: TT-03 0.050 + 0.120 = 0.170 kg in 2; TT-02 none.
        t.assertEqual([(item['data'].cell.unit, item['data'].records, item['data'].kilos)
                       for item in lead_browser.get(detail, {'tab': 'data'}).context['tanks']],
                      [(tt03, 2, D('0.170')), (tt02, 0, D(0))])
        # The raw data, every value of its tanks on their days, one row each; the download is in the read log.
        raw = lead_browser.get(reverse('experiments:experiment_raw_data', args=[trial.pk]))
        t.assertEqual((raw.status_code, raw['Content-Type']), (200, 'text/csv; charset=utf-8'))
        text = raw.content.decode('utf-8-sig')
        t.assertIn('12.12.2026,08:00,Control,R1,TT-03,feeding,TM-3,amount_kg,0.050', text)
        t.assertIn('16.12.2026,12:25,Control,R1,TT-03,feeding,TG-3,amount_kg,0.120', text)
        t.assertTrue(AccessEvent.objects.filter(entity_id=str(trial.pk), kind='export', user_name='test.lead').exists())
        nobody_else(t, lead_browser.get(detail, {'tab': 'team'}), lead)

        # 12c.11b The endpoint, bFCR: the feed per kg of growth from the weighing of day 0 to the latest one (the feed of a
        # weighing's own day is the next window's: the fish are weighed before the day's meals). At 12:50 the night watch
        # enters the trial sheet's weighings on the tanks' stock dialogs (an overseer writes into the cells): on day 0,
        # 12.12, TT-03's 200 fish at 75 g and TT-02's 300 at 60 g, the book's averages then (graded in at 75 g on 07.12;
        # moved from TT-01 at its 60 g of 03.12), so no figure recorded so far moves; TT-02 again on 14.12, the last day
        # all its fish were there (chapter 11 moved them out on 15.12), at 60 g; TT-03 today, after the move and the 12:25
        # feeding: its 450 fish at 66.1 g, 450 × 66.1 = 29.745 kg.
        self.travel(datetime(2026, 12, 16, 11, 50, tzinfo=UTC))

        def enter_weighing(unit, day, grams):
            """A weighing of `unit`'s fish on `day` at an average of `grams` g, sent on its stock dialog by the night watch."""
            weighing = reverse('farm:stock_weighing', args=[unit.pk])
            return night_browser.post(weighing, {**_sent(night_browser.get(weighing), 'token'), 'date': day,
                                                 'sample_count': '', 'sample_weight_kg': '', 'avg_weight_g': grams})
        for unit, day, grams in ((tt03, '2026-12-12', '75'), (tt02, '2026-12-12', '60'), (tt02, '2026-12-14', '60'),
                                 (tt03, '2026-12-16', '66.1')):
            _saved(t, enter_weighing(unit, day, grams))
        book = stock_read.stock_of([tt03, pond])
        t.assertEqual({unit.code: (book[unit.pk].count, book[unit.pk].biomass_kg) for unit in (tt03, pond)},
                      {'TT-03': (450, D('29.745')), 'TP-01': (50, D('3.3'))})
        # Control R1 (TT-03), from 12.12 to today: the feed of 12.12 to 15.12, chapter 10's 0.050 kg (today's 0.120 kg is
        # the next window's); the growth 29.745 − 15.000 (day 0) + 3.300 (the 50 fish moved out, at 66 g: grown here) −
        # 18.000 (TT-02's 300 moved in on 15.12 at 60 g: not grown here) = 0.045 kg; bFCR 0.050 ÷ 0.045 = 1.11, and the
        # eFCR the same (no fish lost). Test R1 (TT-02), from 12.12 to 14.12: no feed and no growth, so no conversion, and
        # the page says why.
        control, test = lead_browser.get(detail, {'tab': 'overview'}).context['rows']
        t.assertEqual((control.fish, control.biomass_kg, control.conversion.feed_kg, control.conversion.gain_kg,
                       round(control.conversion.biological, 2), round(control.conversion.economic, 2)),
                      (450, D('29.745'), D('0.050'), D('0.045'), D('1.11'), D('1.11')))
        t.assertEqual((test.conversion.feed_kg, test.conversion.gain_kg, test.conversion.biological,
                       str(test.conversion.why_no_biological)),
                      (D(0), D(0), None, 'No feed recorded up to the last weighing.'))
        # The farm's own figures of TT-03's stay (Production units, its row and drawer): from its first measured point, the
        # fish graded in on 07.12 at 75 g, to today's weighing, the same 0.050 ÷ 0.045 = 1.11 (nothing was fed or moved
        # between 07.12 and 12.12), and the stay's feed so far, 0.050 + 0.120 = 0.170 kg. The team reads them; the
        # outsider has no row of TT-03, and its drawer opens nothing for her (no row selected).
        row = unit_rows(lead_browser, unit=tt03.pk)[tt03]
        (share,) = row['feeding'].shares
        t.assertEqual((row['selected'], share.batch, share.fed_kg, share.conversion.feed_kg, share.conversion.gain_kg,
                       round(share.conversion.biological, 2), round(row['feeding'].conversion.biological, 2)),
                      (True, batch, D('0.170'), D('0.050'), D('0.045'), D('1.11'), D('1.11')))
        drawn = reader_browser.get(units, {'unit': tt03.pk}).context['rows']
        t.assertTrue(drawn)
        t.assertFalse([row for row in drawn if row['unit'] == tt03 or row['selected']])

        # 12c.12 Shares, the lead's alone (the platform admin is refused the page, 403). The water, to the reader, until 90
        # days from the database's own today (a share's window is judged on its clock, experiments.sealing.live): its
        # systems come with it, so she sees TT-02 and TT-03 again, "In confidential work — fish data not shared", no fish;
        # the water sampled at TT-03 today; not the medicated feeding, not the oxygen round's tasks.
        sharing = reverse('experiments:experiment_sharing', args=[trial.pk])
        t.assertEqual(admin.get(sharing).status_code, 403)
        nobody_else(t, lead_browser.get(sharing), lead)
        # The database's own moment, read from it (the story's clock does not move it), on North's clock.
        from django.db import connection
        from farm.models.site import zone_of
        with connection.cursor() as cursor:
            cursor.execute('SELECT now()')
            (database_now,) = cursor.fetchone()
        until = (database_now.astimezone(zone_of(north)).date() + timedelta(days=90)).isoformat()
        share = {'person': str(reader.pk), 'role': '', 'until': until}
        _saved(t, lead_browser.post(sharing, {**share, 'parts': ['water'], 'reason': 'Test: the water lab reads it'}))
        # TT-03's row is hers now, without its fish or its stay's figures: no count, no feed, no bFCR, where the team's same
        # page reads 450 fish and 1.11.
        team, outside = unit_rows(lead_browser), unit_rows(reader_browser)
        t.assertEqual([(outside[unit]['sealed'], outside[unit]['stock'], outside[unit]['feeding']) for unit in (tt02, tt03)],
                      [(True, None, None), (True, None, None)])
        t.assertEqual((team[tt03]['sealed'], team[tt03]['stock'].count, round(team[tt03]['feeding'].conversion.biological, 2)),
                      (False, 450, D('1.11')))
        page = reader_browser.get(units)             # the new look by default: its rows are the island's props
        t.assertIn('In confidential work — fish data not shared', page_text(page) + str(page.context['props']))
        t.assertIn(sample, samples(reader_browser))
        t.assertNotIn(fed, feedings(reader_browser, '2026-12-12'))
        t.assertFalse(planned & open_tasks(reader_browser, assignee='me'))
        # The data too: its fish (450) and the stay's figures (the 0.050 kg of 12.12 is hers to read now: 1.11), the
        # medicated feeding, her oxygen round.
        _saved(t, lead_browser.post(sharing, {**share, 'parts': ['data'], 'reason': 'Test: the analyst reads it'}))
        outside = unit_rows(reader_browser)
        t.assertEqual((outside[tt03]['sealed'], outside[tt03]['stock'].count,
                       round(outside[tt03]['feeding'].conversion.biological, 2)), (False, 450, D('1.11')))
        t.assertIn(fed, feedings(reader_browser, '2026-12-12'))
        t.assertTrue(planned <= open_tasks(reader_browser, assignee='me'))
        # Without Experiments: Read she still cannot open the experiment (403): a share opens its tanks on the farm's pages.
        t.assertEqual(reader_browser.get(detail).status_code, 403)
        # Both revoked: from her next page she sees neither tank. Each share and revoke is one row on the experiment.
        for row in ExperimentShare.objects.filter(experiment=trial, revoked_at__isnull=True):
            _saved(t, lead_browser.post(reverse('experiments:experiment_revoke', args=[trial.pk, row.pk])))
        t.assertFalse({tt02, tt03} & set(unit_rows(reader_browser)))
        shared = [entry.changes['Shares'] for entry in self.entries('experiment', AuditLog.Action.UPDATE,
                                                                     entity_id=str(trial.pk)) if 'Shares' in entry.changes]
        t.assertEqual([(before is None, after is None) for before, after in shared],
                      [(True, False), (True, False), (False, True), (False, True)])
        t.assertTrue(shared[0][1].startswith('test.reader: water until '))

        # 12c.13 12b-G7, walked: the owner (who reads the cell, for support) gives a task at TT-03, due today, to the
        # reader, who holds Tasks: Read and is offered for it; nothing tells the owner she cannot see it, and she does
        # not: neither on her Tasks nor in its drawer.
        give_task = f"{reverse('tasks:task_create')}?place=unit:{tt03.pk}"
        page = admin.get(give_task)
        t.assertIn(reader, page.context['form'].fields['assignees'].queryset)
        given = admin.post(give_task, {**form_on(page, 'title'), 'title': 'Test weigh twenty fish in TT-03',
                                       'category': 'water_quality', 'priority': 'high', 'batch': '',
                                       'due_date': '2026-12-16', 'assignees': [str(reader.pk)]}, follow=True)
        t.assertEqual(flashed(given), ['Task “Test weigh twenty fish in TT-03” created.'])
        weigh = Task.objects.get(title='Test weigh twenty fish in TT-03')
        t.assertEqual(list(weigh.assignees.all()), [reader])
        t.assertIn(weigh, open_tasks(admin))
        t.assertNotIn(weigh, open_tasks(reader_browser, assignee='me'))
        # Its drawer, the same address: the team's opens it, hers opens none.
        t.assertEqual(lead_browser.get(tasks, {'task': weigh.pk}).context['drawer'], weigh)
        t.assertIsNone(reader_browser.get(tasks, {'task': weigh.pk}).context.get('drawer'))

        # 12c.14 12b-G12, walked: the owner pauses the oxygen round; its 15 untouched tasks from today on are removed for
        # good, each logged as deleted by her. Their creation rows were written before the cell existed, stamped with no
        # work, about rows that are gone: the outsider reads all 15 again (a task at TT-03 due inside the cell, for her),
        # and none of the removals; the team reads both.
        series_edit = reverse('tasks:taskseries_edit', args=[oxygen_round.pk])
        paused = form_on(admin.get(series_edit), 'title')
        paused.pop('is_active', None)
        _saved(t, admin.post(series_edit, paused))
        t.assertFalse(Task.all_objects.filter(series=oxygen_round).exists())
        t.assertEqual((made_and_removed(lead_browser), made_and_removed(reader_browser)), ((15, 15), (15, 0)))
        shown = [entry for entry in reader_browser.get(log, {'type': 'task', 'q': 'Test TT-03 oxygen round'})
                 .context['page'] if entry.action == AuditLog.Action.CREATE]
        t.assertIn('TT-03', json.dumps(shown[0].changes, ensure_ascii=False))

        # 12c.15 Private: the platform admin too is refused (404), and TT-03 leaves her Production units; sealed again,
        # she reads it for support. The lead's Who looked: the night watch's oversee reads (the cards) and the admin's
        # support reads.
        _saved(t, lead_browser.post(sharing, {'audience': 'private'}))
        trial.refresh_from_db()
        t.assertEqual(trial.audience, 'private')
        t.assertEqual(admin.get(detail).status_code, 404)
        t.assertNotIn(tt03, unit_rows(admin))
        _saved(t, lead_browser.post(sharing, {'audience': 'sealed'}))
        t.assertEqual(admin.get(detail).status_code, 200)
        t.assertIn(tt03, unit_rows(admin))
        looked = lead_browser.get(detail, {'tab': 'looked'})
        t.assertTrue({('test.night', 'oversee'), ('test.owner', 'support')}
                     <= {(event.user_name, event.kind) for event in looked.context['looked']})
        nobody_else(t, looked, lead)

        # 12c.16 Released: TT-02 (empty since 15.12) leaves the trial, its last day yesterday, with its reason; a day before
        # yesterday is refused, nothing changed. Its diet row ends the same day. From today TT-02 is the farm's again,
        # empty, for the outsider; its days in the cell keep their rows hidden: chapter 11's transfer out of it on 15.12.
        placement = ReplicateUnit.objects.get(replicate__group__experiment=trial, unit=tt02)
        release = reverse('experiments:experiment_release', args=[trial.pk, placement.pk])
        sent = form_on(lead_browser.get(release), 'reason')
        why = 'Test: its fish went to TT-03 on 15.12'
        early = lead_browser.post(release, {**sent, 'last_day': '2026-12-14', 'reason': why})
        t.assertIn('The days before yesterday keep what happened in them: a tank leaves yesterday at the earliest.',
                   early.context['form'].non_field_errors())
        placement.refresh_from_db()
        t.assertEqual(placement.until_on, date(2027, 1, 9))
        _saved(t, lead_browser.post(release, {**sent, 'last_day': '2026-12-15', 'reason': why}))
        placement.refresh_from_db()
        t.assertEqual((placement.until_on, placement.left_reason), (date(2026, 12, 15), why))
        t.assertEqual(ProtocolAssignment.objects.get(unit=tt02, valid_from=date(2026, 12, 12)).valid_until,
                      date(2026, 12, 15))
        outside = unit_rows(reader_browser)
        t.assertIn(tt02, outside)
        t.assertIsNone(outside[tt02]['stock'])
        t.assertNotIn(tt03, outside)
        transport = StockOperation.objects.get(kind='transfer', date=date(2026, 12, 15))
        t.assertIn(transport, [operation for operation, _lines in history(lead_browser, tt02)])
        t.assertNotIn(transport, [operation for operation, _lines in history(reader_browser, tt02)])
        # The night watch's weighings of TT-02 (12.12 and 14.12) are days of its cell too: on the team's history, not hers.
        weighings = set(StockOperation.objects.filter(kind='weighing', movements__unit=tt02,
                                                      date__in=[date(2026, 12, 12), date(2026, 12, 14)]))
        t.assertEqual(len(weighings), 2)
        t.assertTrue(weighings <= {operation for operation, _lines in history(lead_browser, tt02)})
        t.assertFalse(weighings & {operation for operation, _lines in history(reader_browser, tt02)})
        # A released tank's conversion runs to its last day, 15.12, and needs a weighing of that day: 14.12's is TT-02's
        # last, so Test R1 has none, and the page says why; Control R1 keeps its 1.11. A weighing of 15.12 entered now
        # comes after that day's move in the order of entry and finds no fish (12c-G7).
        control, test = lead_browser.get(detail, {'tab': 'overview'}).context['rows']
        t.assertEqual((round(control.conversion.biological, 2), test.conversion.biological, test.unmeasured),
                      (D('1.11'), None, 'TT-02 has no weighing on 2026-12-15, its last day: the feed conversion is read '
                                        'from the weighing of the first day to the weighing of the last.'))
        t.assertContains(enter_weighing(tt02, '2026-12-15', '60'),
                         'No fish of B-2026-001 are in TT-02 on 15.12.2026 to weigh.', status_code=422)

        # 12c.17 A started design is fixed: the details' hypothesis stays as registered whatever is sent; the notes
        # change. A started experiment is never deleted ("Close it instead"), and no page closes one (12c-G1).
        details = form_on(lead_browser.get(edit), 'hypothesis')
        _saved(t, lead_browser.post(edit, {**details, 'hypothesis': 'Test: another hypothesis',
                                           'notes': 'Test: TT-02 released on 16.12'}))
        trial.refresh_from_db()
        t.assertEqual((trial.hypothesis, trial.notes, trial.status), (HYPOTHESIS, 'Test: TT-02 released on 16.12', 'running'))
        delete = reverse('experiments:experiment_delete', args=[trial.pk])
        t.assertContains(lead_browser.get(delete), 'It has started: it is kept as a record. Close it instead.')
        delete_confirmed(lead_browser, delete)
        t.assertFalse(Experiment.all_objects.get(pk=trial.pk).is_deleted)
        t.assertEqual([name for name in _route_names() if name.startswith('experiments:') and 'close' in name], [])

        # 12c.18 12b-G4, walked: messages are not sealed. The lead writes to the reader that TT-03 runs E-2026-001; she
        # reads it (a person's free text, never narrowed by the seal).
        _saved(t, lead_browser.post(reverse('messaging:start'), {'person': str(reader.pk)}))
        talk = Conversation.objects.filter(kind='direct', participants__user=lead).get()
        said = f'Test: TT-03 runs {CODE} ({NAME}) until 09.01.2027'
        _saved(t, lead_browser.post(reverse('messaging:post', args=[talk.pk]), {'body': said}))
        t.assertContains(reader_browser.get(reverse('messaging:conversation', args=[talk.pk])), said)

        # No page of the chapter names anyone else by an address: the overseer's units, the reader's, the team's pages.
        nobody_else(t, night_browser.get(units), night)
        nobody_else(t, reader_browser.get(units), reader)
        nobody_else(t, lead_browser.get(detail), lead)

        f.update(trial=trial, night=night, night_browser=night_browser, oxygen_round=oxygen_round, weigh=weigh)
