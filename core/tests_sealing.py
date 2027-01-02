"""The seal's registry (core.sealing): every model whose rows lie on a unit or a system, or hang on a batch, a sampling
point, a sensor channel or binding, a stock operation, a health event, a task, a report or an experiment, says how it is
sealed (filtered by the cells, following its parent, or exempt with a written reason). A model added later with such a
link and no declaration fails here and in the system check, so no new table can read past the seal."""
from unittest import mock

from django.apps import apps
from django.db import models
from django.forms import BaseForm
from core.testing import is_test_module
from django.test import SimpleTestCase, TestCase
from django.test.utils import isolate_apps
from django.urls import get_resolver

from core import sealing
from farm.models import Tank

# The records a sealed cell reaches: a model with a link to one of these (directly or through other models) is keyed.
KEYED = ('farm.Tank', 'farm.System', 'farm.Batch', 'farm.SamplingPoint', 'farm.Equipment', 'farm.StockOperation',
         'farm.HealthEvent', 'sensors.Binding', 'sensors.Channel', 'tasks.Task', 'reports.Report',
         'experiments.Experiment')


class RegistryTests(SimpleTestCase):
    def test_every_keyed_model_declares_its_seal(self):
        """Django's own many-to-many tables too (review T4): a treatment's units are a treatment's rows."""
        self.assertEqual(sealing.undeclared(apps.get_models(include_auto_created=True)), [])
        self.assertIsNotNone(sealing.seal_of(apps.get_model('farm', 'Treatment').units.through))

    def test_the_keyed_records_are_the_ones_named(self):
        self.assertEqual(sorted(sealing.KEYED), sorted(KEYED))

    def test_every_filtered_model_is_filtered_by_each_of_its_managers(self):
        """A filtered model's managers (`objects` and `all_objects`) both carry the seal; only Django's base manager,
        which a link to one record follows, does not."""
        unsealed = [f'{seal.model._meta.label}.{manager.name}' for seal in sealing.registry() if seal.filters
                    and not seal.model._meta.auto_created
                    for manager in seal.model._meta.managers if not isinstance(manager, sealing.SealedMixin)]
        self.assertEqual(unsealed, [])

    def test_an_exempt_model_says_why(self):
        self.assertEqual([seal.model._meta.label for seal in sealing.registry()
                          if seal.mode == sealing.EXEMPT and len(seal.reason) < 20], [])

    @isolate_apps('core')
    def test_a_new_model_on_a_unit_without_a_declaration_fails_the_check(self):
        class Weighing(models.Model):
            unit = models.ForeignKey(Tank, on_delete=models.PROTECT)

        class WeighingNote(models.Model):
            weighing = models.ForeignKey(Weighing, on_delete=models.CASCADE)

        class Plain(models.Model):
            name = models.CharField(max_length=10)

        self.assertEqual(sealing.undeclared([Weighing, WeighingNote, Plain]),
                         ['core.Weighing', 'core.WeighingNote'])
        errors = sealing.check_registry(models=[Weighing])
        self.assertEqual([error.id for error in errors], ['core.E101'])


class DeclaredInTimeTests(SimpleTestCase):
    """SEC-5: a form's choices are made once, when its module is imported. Every app's seals are declared before anything
    imports a form (core.sealing.declare_every_app, first in core's ready), and a read before that is refused."""

    def test_a_model_read_before_its_seal_is_declared_is_refused(self):
        late = {label: seal for label, seal in sealing._registry.items() if label != 'farm.Tank'}
        with mock.patch.object(sealing, '_registry', late):
            for manager in (Tank.objects, Tank.all_objects):
                with self.assertRaisesMessage(sealing.NotDeclared, 'farm.Tank is read before its seal is declared'):
                    manager.all()
            apps.get_model('farm', 'Species').objects.all()              # no seal to wait for

    def test_every_forms_choices_of_a_sealed_model_carry_the_seal(self):
        get_resolver().url_patterns                                      # every page's module, and so its forms

        def below(form):
            for each in form.__subclasses__():
                yield each
                yield from below(each)

        asked, bare = 0, []
        for form in {*below(BaseForm)}:
            for name, field in getattr(form, 'base_fields', {}).items():
                rows = getattr(field, 'queryset', None)
                seal = None if rows is None else sealing.seal_of(rows.model)
                if seal is None or not seal.filters or rows.query.is_empty():
                    continue
                asked += 1
                if 'HiddenRows' not in repr(rows.query.where):
                    bare.append(f'{form.__module__}.{form.__name__}.{name}')
        self.assertGreater(asked, 20)
        self.assertEqual(sorted(bare), [])


class ViewerTests(SimpleTestCase):
    """Who is looking: a request's person, someone named by `as_viewer`, the system for a named reason, or nobody (a
    read of a sealed model then fails, it never shows everything)."""

    def setUp(self):
        sealing.leave_process_system()
        self.addCleanup(sealing.enter_process_system, 'tests')

    def test_nobody_looking_fails_closed(self):
        with self.assertRaises(sealing.NoViewer):
            sealing.viewer()

    def test_the_system_reads_everything_for_its_reason(self):
        with sealing.system('the delete plan'):
            self.assertIsNone(sealing.viewer())
            self.assertEqual(sealing.system_reason(), 'the delete plan')
        with self.assertRaises(sealing.NoViewer):
            sealing.viewer()

    def test_a_named_viewer_is_loaded_once(self):
        loads = []

        class Provider:
            @staticmethod
            def load(user):
                loads.append(user)
                return sealing.Viewer(user_id=user.pk, username='kari', team=frozenset({'x'}))

        previous = sealing.provider()
        sealing.register_provider(Provider)
        self.addCleanup(sealing.register_provider, previous)
        user = type('User', (), {'pk': 7, 'is_authenticated': True, 'is_superuser': False,
                                 'get_username': lambda self: 'kari'})()
        with sealing.as_viewer(user):
            first, second = sealing.viewer(), sealing.viewer()
        self.assertIs(first, second)
        self.assertEqual((len(loads), first.user_id, first.sees('water')), (1, 7, frozenset({'x'})))

    def test_an_anonymous_visitor_sees_nothing_sealed(self):
        from django.contrib.auth.models import AnonymousUser
        with sealing.as_viewer(AnonymousUser()):
            self.assertEqual(sealing.viewer(), sealing.NOBODY)

    def test_a_persons_reach_from_a_provider_that_reads_none_fails_closed(self):
        """REVIEW-6 F6-9: with a provider that reads no Reach, a person's Reach was "nothing hidden" (SEES_ALL), so a
        reader of it (a cache key, the change token, the activity log's and the versions' rule) showed everything while
        the seal's own reads hid rows. It refuses (NoReach), as a read with nobody looking does; the system sees all."""
        class Provider:
            @staticmethod
            def load(user):
                return sealing.Viewer(user_id=user.pk, username='kari')

        previous = sealing.provider()
        sealing.register_provider(Provider)
        self.addCleanup(sealing.register_provider, previous)
        user = type('User', (), {'pk': 7, 'is_authenticated': True, 'is_superuser': False,
                                 'get_username': lambda self: 'kari'})()
        for read in (sealing.reach, sealing.reach_key):
            with self.subTest(read=read.__name__), sealing.as_viewer(user):
                with self.assertRaises(RuntimeError) as refused:
                    read()
                self.assertEqual(type(refused.exception).__name__, 'NoReach')
        with sealing.system('a test: the system reads every row'):
            self.assertEqual(sealing.reach(), sealing.SEES_ALL)

    def test_management_commands_but_runserver_read_as_the_system(self):
        self.assertEqual(sealing.process_reason(['manage.py', 'migrate']), 'command migrate')
        self.assertEqual(sealing.process_reason(['manage.py', 'test', 'core']), 'command test')
        self.assertIsNone(sealing.process_reason(['manage.py', 'runserver']))
        self.assertIsNone(sealing.process_reason(['manage.py']))


class MiddlewareTests(SimpleTestCase):
    def setUp(self):
        sealing.leave_process_system()
        self.addCleanup(sealing.enter_process_system, 'tests')

    def test_a_request_and_its_streamed_answer_read_as_the_person(self):
        from django.contrib.auth.models import AnonymousUser
        from django.http import StreamingHttpResponse
        from django.test import RequestFactory
        seen = []

        def chunks():
            seen.append(sealing.viewer())
            yield b'row'

        def view(request):
            seen.append(sealing.viewer())
            return StreamingHttpResponse(chunks())

        request = RequestFactory().get('/')
        request.user = AnonymousUser()
        response = sealing.SealingMiddleware(view)(request)
        with self.assertRaises(sealing.NoViewer):
            sealing.viewer()                      # the request is over
        self.assertEqual(b''.join(response.streaming_content), b'row')
        self.assertEqual(seen, [sealing.NOBODY, sealing.NOBODY])

    def test_it_comes_after_authentication(self):
        from django.conf import settings
        order = settings.MIDDLEWARE
        self.assertGreater(order.index('core.sealing.SealingMiddleware'),
                           order.index('django.contrib.auth.middleware.AuthenticationMiddleware'))


class AccessLogTests(TestCase):
    def test_a_read_is_logged_for_the_viewer_and_the_log_is_append_only(self):
        from django.contrib.auth import get_user_model
        from django.db import DatabaseError, IntegrityError, transaction

        from core.models import AccessEvent
        user = get_user_model().objects.create_user('kari', 'kari@example.com', 'x')
        with sealing.system('a job'):
            self.assertIsNone(sealing.log_access('view', 'experiment', 'E1'))
        with sealing.as_viewer(user):
            event = sealing.log_access('export', 'experiment', 'E1', part='data', route='experiments:x')
        event.refresh_from_db()
        self.assertEqual((event.user_id, event.user_name, event.kind, event.entity_type, event.entity_id, event.part,
                          event.route), (user.pk, 'kari', 'export', 'experiment', 'E1', 'data', 'experiments:x'))
        for write in (lambda: AccessEvent.objects.filter(pk=event.pk).update(kind='view'),
                      lambda: AccessEvent.objects.filter(pk=event.pk).delete()):
            with self.assertRaises(DatabaseError), transaction.atomic():
                write()
        with self.assertRaises(IntegrityError), transaction.atomic():
            AccessEvent.objects.create(user_name='kari', kind='peek', entity_type='experiment', entity_id='E1')


# The places that read past the seal, each named by its call site (the file and the function it is in, review T3): a
# new use in a file already listed fails here as surely as one in a new file. Say why in the list, or read as the viewer.
# Reading as the system (`sealing.system(`, `reads_as_system`): a figure that must count everything, the delete plan,
# the booking check.
SYSTEM_CALLS = {
    'core/softdelete.py:plan_delete': 'the delete plan reaches every record its links reach; what the person may not '
                                      'see is counted, never named, and a delete that reaches it is refused to them',
    'core/softdelete.py:_count_kept': 'how many records keep their link, beside how many of them the person may see: only the '
                                      'second is said, and that some are hidden',
    'core/softdelete.py:comes_back': 'what a delete took along, to know whether some of it is hidden from the person: then the '
                                     'restore is refused to them, never named',
    'core/softdelete.py:linked_again': 'the links the delete kept, to say before the restore what gets its link back: a record the '
                                       'person may not see is never named, and the restore is refused to them',
    'core/softdelete.py:taken': 'the rule of what is unique counts every record, as the database does: that a code is taken is '
                                'said, as it is when a record is added with it, never by what',
    'core/softdelete.py:restore': 'the links the delete kept (DetachedLink): their records are found whoever restores, '
                                  'and a restore that would change one the person may not see is refused to them, '
                                  'never named',
    'experiments/read.py:booked': 'the booking check: a booking holds its tank whoever may read it, and is said with '
                                  'its days only',
    'experiments/services.py:copy': 'the design just copied, for the copy’s log entry, before anyone is in its team',
    'experiments/services.py:sealed_with_source': 'what a copy took from its source, compared to seal it in the copy’s log '
                                                  'with the source; nothing of it is shown',
    'experiments/read.py:system_booked_until': 'until when a system is booked, for the forms of a tank and of a system: the '
                                               'day alone, as the booking check says it',
    'experiments/read.py:_ration_off_diet': 'an experiment’s ration check: the tables its own tanks were fed by on its own days, '
                                            'of the fish the person reads there; another trial’s cell on the tank today hid them',
    'experiments/read.py:cards': 'the oversee card, which says only the trial, its lead, its approval, its days and '
                                 'its care instructions',
    'experiments/preflight.py:report': 'the report before confidentiality goes live: counts and names every experiment',
    'farm/health/cases.py:open_found': 'the cases of harvests found inside a medicine withdrawal: one is opened whoever’s write or '
                                       'check found it, sealed with its operation; only how many were new is said',
    'reports/compute/__init__.py:compute': 'a regulatory report counts every unit (a legal figure is never partial); '
                                           'who opens it is the right to read reports (owner amendment C1)',
    'reports/compute/__init__.py:_notice_owed': 'from when a notice is owed at once, over the fish of every unit, as the notice '
                                                'itself counts them',
    'reports/compute/common.py:fingerprint': 'the fingerprint of the rows a filed report read, as compute read them',
    'reports/compute/common.py:fingerprints': 'the same fingerprints of several reports, worked out by the database',
    'reports/changed.py:since_filed': 'which of the rows a filed report read changed since: one the person may not read is '
                                      'counted, never named',
    'reports/changed.py:_said': 'the same rows again: whether the log keeps an entry from the person, and the words of a change '
                                'it has none of, of rows they may read',
    'farm/health/courses.py:asked': 'the courses of the fish that are moved, whoever recorded them: each holds them where they come to; '
                                    'asked of the person who moves them, who reads the fish',
    'farm/health/courses.py:units_of': 'the units a course was given in, as stored: what a write about it locks the fish of; ids alone, '
                                     'shown to nobody',
    'farm/health/courses.py:carry': 'the withdrawal’s facts: what was said of a course at its fish’s moves goes with the one entered '
                                    'in its place, one the person may not see too',
    'farm/health/effect.py:carry': 'what was said of a treatment’s effect goes with the one entered in its place, which the person '
                                   'corrects; nothing of it is shown',
    'farm/health/prescriptions.py:carry': 'the copies of a treatment’s prescription go with the one entered in its place, by the person '
                                          'who corrects it; nothing of them is said',
    'farm/health/repeated.py:asked': 'the same substance given to the same fish, in whichever unit: of a course hidden from the person '
                                     'only that there was one is said',
    'farm/health/services.py:product_text_asked': 'the withdrawal’s facts: the species of the treated fish choose the product text’s '
                                                  'row; only the medicine’s own text and the course typed are said',
    'farm/health/withdrawal.py:Reader': 'the medicine withdrawal holds fish wherever they went, over every unit '
                                        '(reads_as_system on its reader); what is printed is read as the person',
    'farm/health/withdrawal.py:_as_stored': 'the withdrawal’s facts: the units a course was given in, whichever of them lies in a '
                                            'cell today; what is said of them is the person’s (of_treatments)',
    'farm/health/withdrawal.py:_harvest_lines': 'the withdrawal’s facts: the harvests of every unit',
    'farm/health/withdrawal.py:_reached': 'the withdrawal’s facts: where the treated fish went',
    'farm/health/withdrawal.py:_of_the_fish_now': 'the withdrawal’s facts: every fish on the farm now, for what holds a delete or a '
                                                  'restore (`held_reached`)',
    'farm/health/withdrawal.py:guarded_ceiling': 'the withdrawal guard’s ceiling over every unit',
    'farm/health/withdrawal.py:_lots': 'the withdrawal guard: the lots its warnings are about, as stored (a lot in a tank '
                                      'hidden today raised KeyError read as the person, REVIEW-1 of core-fixes-6a M3); '
                                      'what is said of them is said through the seal (`_shown`)',
    'farm/health/read.py:ever_given': 'whether any treatment names a medicine (one hidden from the person was given with it '
                                      'all the same): the medicine’s fields are fixed, no treatment is named',
    'farm/health/read.py:stopping_movements': 'a listed disease at a site binds whoever moves its fish; one hidden from the '
                                              'person is said without its name and day (`movement_warning`)',
    'farm/health/chitin.py:asked': 'the courses of a chitin synthesis inhibitor in the feed at a site (akvakulturdriftsforskriften '
                                   '§ 15a binds the site, whoever treated); one hidden from the person is said without its '
                                   'medicine and day',
    'farm/health/partial.py:asked': 'the cages of a site with salmonids no lice were counted in, or left out of a treatment: a duty '
                                    'of the site; a unit the person may not read is said as “units whose fish you may not see”',
    'farm/health/services.py:_carry_floors': 'the withdrawal’s facts: the floors of a treatment entered again in its place go on '
                                             'holding the fish, whoever may see them',
    'farm/health/lice_due.py:_hidden_counts': 'which units have a lice count hidden from the person: left out of the units that '
                                              'are said to wait for one',
    'farm/water/due.py:_hidden': 'which sampling points have a sample hidden from the person: left out of the places that are said to '
                                 'wait for one',
    'farm/health/sign.py:of_sites': 'what holds the fish of a site, wherever they were treated; what is told of it is only what '
                                    'the person may read (`_readable`)',
    'inventory/ordered.py:order_of': 'the store’s deliveries of a lot (a delivery is never hidden): what it was ordered for',
    'inventory/ordered.py:_used_before': 'whether a lot is left over from an earlier treatment; the day of one hidden from '
                                         'the person is not said (`asked`)',
    'inventory/ordered.py:asked': 'the site of the treatment the caller holds, for the site its medicine was ordered for',
    'inventory/ordered.py:leftovers': 'the store’s book: a lot no treatment uses any more, no treatment is named',
    'inventory/services.py:_log': 'the treatment a taking is for, as stored: the words the person went past are kept in the '
                                  'log under its seal (core.audit.sealed)',
    'inventory/read.py:_feeding': 'the store’s book: feed drawn per site and day is a stock figure, every feeding '
                                  'counts',
    'inventory/read.py:feeding_days': 'the store’s feeding per site, feed and day (its book and overview): a stock '
                                      'figure, every feeding counts',
    'inventory/read.py:_fed_before': 'whether a feed was given at a site before a day, for the feed not yet delivered',
    'inventory/read.py:undelivered': 'the store’s book, the feed not yet delivered',
    'inventory/feed_plan.py:need': 'the feed plan’s need: a stock figure, every batch in stock counts whoever looks '
                                   '(FP1-1); a batch in confidential work is shown to them as one anonymous total',
    'inventory/views.py:_feeding_days': 'the store’s feeding per site, feed and day, the same figure as the book',
    # the store's book and its own checks read every line, a taking for confidential work too (medicine stock SPEC 2.8a)
    'inventory/read.py:_counts': 'the store’s book: every count (a count is never hidden)',
    'inventory/read.py:_lines': 'the store’s book: every line, a taking for confidential work too (its quantity is a '
                                'stock figure, the same whoever looks)',
    'inventory/read.py:_last_counts': 'the store’s book: the last count of every location (a count is never hidden)',
    'inventory/read.py:_held': 'the store’s book: the locations an item was ever in, no line is named',
    'inventory/read.py:_arrived': 'the store’s book: the day a lot came (deliveries, counts and moves are never hidden)',
    'inventory/read.py:_once_held': 'the store’s book: the lots a location ever had, no line is named',
    'inventory/read.py:_all_takings_at': 'the takings of every work per day, location and lot: less the person’s, '
                                         'the one anonymous amount they are shown (SPEC 7.2)',
    'inventory/read.py:costs': 'the store’s stock value: every delivered line (a delivery is never hidden)',
    'inventory/integrity.py:problems': 'the store’s check, every row',
    'inventory/services.py:item_for': 'whether a medicine’s item has a live line before it is retired: a taking the '
                                      'person may not see holds the unit too',
    'inventory/services.py:_placed': 'whether a voided operation was already entered again, by anyone (M2): never a '
                                     'second entry in its place',
    'inventory/services.py:_taken_again_for': 'the voided taking’s draw and the works of its treatment and of the new '
                                              'one (M2): Enter again never crosses the seal',
    'inventory/services.py:void': 'whether a lot keeps a live line, a hidden taking too, before it is retired with its '
                                  'last voided one',
    'inventory/views.py:_movements': 'which voided operations were already entered again, by anyone (M2): no Enter '
                                     'again is offered for one',
    'inventory/takings.py:TakingsProvider.live_draw_days': 'the days of a treatment’s live takings, for its own void '
                                                           'and last day: one the person may not see still stops them',
    'tasks/advice.py:follow': 'the tasks made of a health event’s recommendation already: one at a place whoever writes the event does '
                              'not see would be made twice, or stay open after the event; none is named to them',
    'tasks/services.py:materialise': 'the days of a recurring task that have their task already: one moved to a place the '
                                     'person does not see still has its day (12b-G11); only the days are read',
    'tasks/services.py:withdraw': 'the planned tasks of a recurring task whose rule changes, each taken back: one hidden from '
                                  'whoever changes it would stay of the old rule beside the new one’s; none is named to them',
    'reports/due.py:due': 'the regulatory due list: a duty is owed whoever looks (a sealed tank’s notifiable '
                          'disease too)',
    'reports/due.py:due_of': 'the same due list for one site and a span of days (a site’s reports of a year)',
    'reports/due.py:no_longer_match': 'the due list’s duties that no longer match, over every unit',
    'alarms/sources.py:_unreached': 'the alarm system supervises itself: the critical alarms told to nobody (each an '
                                    'alarm of its own that names nothing of it)',
    'experiments/sealing.py:keepers_of': 'the alarms’ fallback: who keeps the fish of a sealed cell (its lead, the '
                                      'Oversee holders), asked by the alarm loop',
    'farm/stock/at_sea.py:too_early': 'the sites of the units a write puts fish into, to tell those at sea',
    'farm/stock/at_sea.py:closed': 'every unit of a site at sea, asked whether one is hidden from the person before a day of '
                                   'the site is said; none is named',
    'farm/stock/loops.py:limited': 'which units share a system\'s max biomass: the max is the loop\'s, whoever asks; no name or '
                                   'figure leaves it (what is said is asked of the person\'s managers: loops.loads, '
                                   'services._loop_questions)',
    'farm/stock/loops.py:permitted': 'which units share what a site\'s permits allow: the figure is the site\'s, whoever asks; no unit '
                                     'is named',
    'farm/stock/loops.py:over': 'every batch in the units of a system or a site: its kilos without some of its fish are a wrong '
                                'figure; the question names none of them to a person who may not read one '
                                '(services._loop_questions)',
    'farm/feeding/read.py:first_fed_after': 'the first feeding of fish stocked as eggs or larvae: which water limits count for them is '
                                            'the same whoever looks, and no day, feed or amount of it is shown',
    'farm/stock/read.py:came_in': 'which unit the fish of such a batch came from: the same question, and no unit, day or count of it is '
                                   'shown',
    'farm/stock/read.py:_read_lines': 'the stock fold: a fold over part of a batch’s lines is a wrong figure; what is '
                                      'shown of it is narrowed where it is shown',
    'farm/stock/read.py:fish_now': 'where fish are now: a fact the rules of a unit and its pages start from; a unit holding '
                                   'a batch hidden from the person says only that its fish data is not shared '
                                   '(read.withheld), never empty (EXP-17)',
    'farm/stock/read.py:unit_counts': 'the count of a unit a rule asks about (its status after a write), never shown',
    'farm/stock/read.py:has_lines': 'whether a unit has stock history: it stays on its site whoever moves it',
    'farm/water/services.py:were_there': 'the last day a unit was measured: how far back the withdrawal guard of a sample looks, '
                                         'never said',
    'farm/water/read.py:has_records': 'whether a unit or a piece of equipment has water records: it stays on its site whoever '
                                      'moves it',
    'farm/stock/read.py:batches_ever_in': 'the batches that were in a unit, less those hidden from the person',
    'farm/stock/read.py:units_ever_of': 'the units fish were ever in: the day the withdrawal guard reads them on',
    'farm/stock/read.py:clocks_ever_of': 'the clocks fish were ever read on: the same day, no unit and no batch is named',
    'farm/stock/read.py:there_since': 'the batches in a unit from a day on: batches_since leaves out those hidden from the person, '
                                      'a Presence reads their lines through the person\'s own manager',
    'farm/stock/read.py:there_since_each': 'the same, of many units each from a day of its own: batches_since_each leaves out '
                                           'those hidden from the person; the withdrawal guard is asked of them as stored',
    'farm/stock/read.py:stored_codes': 'whether a code the person may not see is a hidden batch’s or no batch’s at all (the one '
                                       'being stocked): said as "a restricted batch" or "the new batch"',
    'farm/stock/read.py:arrivals': 'the day and the units a batch came into, for the question of what its fish were given '
                                   'before: asked of a batch the caller holds, no unit is named',
    'farm/stock/read.py:_days_with_hidden_lines': 'on which days of a unit a line is hidden from the person: nothing is summed '
                                                 'over them, and no line, unit or day of it is said',
    'farm/stock/read.py:partly_hidden': 'which units have a line hidden from the person: left out of a number that is said to them',
    'farm/stock/read.py:production_changes': 'when a site held production fish: a day worked out from some of its lines is a '
                                             'wrong day; said only to who may read the fish of all its units '
                                             '(at_sea.closed)',
    'farm/stock/read.py:day_counted': 'the day the fish of a takeover count from: up to when the fallow of the site they come '
                                      'to is asked (at_sea.too_early); the operation is the person’s own',
    'farm/stock/read.py:first_production_days': 'since when a site at sea has held production fish: whether its fallow is read '
                                                'further back (at_sea); a day worked out from some of its lines is a wrong day',
    'farm/stock/read.py:Spans.batches': 'the stock fold’s spans, over every line of a batch',
    'farm/models/assignment.py:TargetedAssignment.validate_constraints': 'one row in force per unit and day, as the database holds '
                                                                         'it; the refusal names no row and no day',
    'farm/stock/services.py:lock_fish.present': 'the fish a write reaches, locked and asked of the withdrawal guard as '
                                                'stored '
                                                '(read as the person, a trial\'s fish were neither locked nor asked)',
    'farm/resources/withdrawal_input.py:WithdrawalInput.edited': 'the fish a reference-data edit reaches, as stored: '
                                                                 'the withdrawal guard\'s inputs (core-fixes-6a-2)',
    'farm/resources/medicine.py:MedicineWithdrawalList.save': 'the courses given with a medicine, as stored: the '
                                                              'withdrawal guard\'s inputs (an outsider\'s change moved a '
                                                              'trial\'s withdrawal unasked)',
    'farm/loops.py:_read': 'the systems a unit was in and those a system was nested in over time: which water a day was read '
                           'from (a unit left out by the person reading lost its fish the withdrawal guard); the water, '
                           'the systems and the points are read as the person',
    'farm/loops.py:moved_since': 'whether anything of that changed since a moment, never shown',
    'farm/loops.py:current': 'the stay a move ends, as stored: the unit or the system is the caller\'s own',
    'farm/loops.py:_before': 'the stay before it, as stored: whether a correction makes the two one',
    'farm/management/commands/loop_changes.py:Command.handle': 'a command of the server\'s operator: the loop changes the '
                                                               'log has, for every unit',
    'farm/stock/services.py:locked': 'the locks a write takes: the rows in turn, as stored (a batch hidden from the '
                                     'writer, not locked, let their write and the team\'s cross: 6a fix-round check)',
    'farm/health/services.py:void_event': 'whether a record names the event, as stored (one hidden from the person still '
                                          'holds it); how many is said as they may read them, the delete plan\'s rule',
    'farm/health/services.py:event_named.held': 'whether a record that names the event stands against its edit, as stored; one '
                                                'hidden from the person is said to be there, no more',
    'farm/stock/services.py:refuse_withheld': 'the write guard reads the units a write names as stored, by their ids: '
                                               'read as the person, a unit in confidential work dropped out of the very '
                                               'list it guards (REVIEW-1 of core-fixes-6a, M1)',
    'farm/stock/services.py:void': 'a void reads every line of its operation as stored: read as the person, the leg of a '
                                   'move into a trial’s tank escaped the guard and the stock check (REVIEW-1 of '
                                   'core-fixes-6a, M4)',
    'farm/stock/services.py:_lines_as_stored': 'the units of the voided operation entered again, as stored: the write guard\'s '
                                             'input (refuse_withheld), refused before anything of it is said',
    'farm/stock/services.py:_moved_back': 'the status a void gives a unit back is the one its last operation moved it from, '
                                          'whoever voids: a fact of the unit, which the guard let the person write',
    'farm/stock/services.py:_validate': 'the stock check of a write: every feeding and health record that needs the '
                                        'fish protects them whoever writes; one the writer may not read is named '
                                        'without its unit or day (core-fixes-6 A1)',
    'farm/models/assignment.py:Assignable._assigned': 'the rule that fixes an assigned feeding table or temperature '
                                                      'profile: what it gave fish in a trial’s cell is kept from a '
                                                      'person who cannot see the cell; the refusal says neither where '
                                                      'nor how many (feed-plan REVIEW-4)',
    'farm/feeding/read.py:_as_stored': 'the feeding walk: a weight of the stock is one figure whoever reads it, so every '
                                       'feeding of a batch’s lineage is credited by the table it was fed by; what lies '
                                       'behind it is read as the person (`_as_the_person_reads`, FED-LATE-1); and when '
                                       'the fish last ate is a fact their fast counts from, whoever asks, as a '
                                       'withdrawal is: one fed in a cell is said without its day, its hour or its unit '
                                       '(`last_fed_of`, LastFed.hidden, FED-LATE-2)',
    'farm/feeding/read.py:project': 'the same walk: the temperatures and the temperature profiles its tables are read at, '
                                    'asked day by day',
    'farm/feeding/read.py:_lineage_units': 'the feeding walk: the clock and site of a unit of a batch’s lineage hidden '
                                           'today, for its ration’s days; the unit is never shown (sealing-hotfix '
                                           'REVIEW-1 H-1)',
    'farm/feeding/read.py:wasted_of': 'the stock fold: which harvests among its lines were destroyed or ensiled; the '
                                      'economic feed conversion is one figure for everyone who may read the unit’s, and '
                                      'nothing of the harvest is shown',
    'farm/feeding/read.py:estimated': 'the stock’s estimate (density, capacity, a unit’s room, the questions of fish '
                                      'arriving, the 10 % acknowledgement): a figure of the stock, the same whoever '
                                      'asks (the coordinator’s call of 2026-12-12); the feed behind it is printed as '
                                      'the person reads it',
}
# Reading with SQL of its own (a cursor, raw(), RawSQL), which the managers' seal does not reach: each reads nothing
# sealed or only what the seal already let through. Management commands read as the system and are not listed.
RAW_SQL = {
    'alarms/checks.py:queue_holds': "the database checks of the alarms' queues (the open alarms against the "
                                     'clearances, the events to mirror against the alarms): ids only, no row of a '
                                     'record',
    'alarms/changes.py:token': 'the count and the sum of the transaction ids of sensors_channel_state: two numbers, no '
                               'row (the alarm worker’s look, as the system)',
    'alarms/engine.py:_lock': 'an advisory lock, no rows',
    'alarms/outbox.py:_claim': 'an advisory lock per notification, no rows',
    'alarms/outbox.py:_release': 'an advisory lock per notification, no rows',
    'alarms/services.py:_bounded': "the queues' check's statement timeout and parallel workers, set and put back, and its "
                                   'advisory lock (QUEUES_LOCK): settings and a lock, no row',
    'alarms/services.py:_set_open': 'writes an alarm subject’s state for an alarm the engine raises, as the system',
    'alarms/worker.py:Worker._finish': 'the worker’s advisory lock, no rows',
    'alarms/worker.py:Worker._holds': 'the worker’s backend pid, no rows',
    'alarms/worker.py:Worker._lead': 'the worker’s advisory lock and backend pid, no rows',
    'alarms/worker.py:Worker._session': 'the worker’s application name, no rows',
    'core/atomic.py:snapshot': 'the isolation of an answer read as one moment (a read-only snapshot), no rows',
    'core/audit.py:_written.read': 'the record types, or the people, the log has an entry of, from its index: they are only '
                                   'looked for among the entries the person may read (`values_told`), or pick the seals '
                                   'that say anything of the log',
    'core/audit.py:values_told': 'which of those the entries the person may read have: the log’s own sealed read, compiled '
                                 'into it',
    'core/checks.py:plain_private_values': 'a deployment check over the log’s private values, as the system',
    'core/checks.py:version_columns': 'a deployment check counting kept versions whose keys are not their table’s '
                                      'columns: counts per table, no row, as the system',
    'core/checks.py:invalid_indexes': 'the catalogue of the indexes PostgreSQL marks invalid: their names, no row',
    'core/codes.py:next_code': 'the next number of a code sequence: a number, no record',
    'core/copies.py:make': 'an advisory lock on the names of a kind of record, no rows',
    'core/database.py:Table.structure': 'the catalogue of a table (columns, constraints, indexes)',
    'core/database.py:estimates.read': 'the rows of each table by the database’s own statistics, said to two figures (Control centre)',
    'core/erasure.py:_attempt': 'the erasure of a person’s data by the platform admin’s command, as the system',
    'core/rev.py:drop_hypertable_triggers': 'the revision counters’ triggers taken off the hypertables: schema '
                                             'statements, no row',
    'core/rev.py:ensure': 'the revision counters of core_rev: a scope, a key and a number, no row of a record',
    'core/rev.py:mark_built': 'the revision counters of core_rev',
    'core/rev.py:missing': 'the revision counters of core_rev',
    'core/rev.py:rebuild': 'the revision counters of core_rev',
    'core/rev.py:rebuild_after_restore': 'the restored dump’s mark taken off core_rev (the table’s comment), no row',
    'core/rev.py:restored': 'the restored dump’s mark on core_rev (the table’s comment), no row',
    'core/rev.py:rev': 'the revision counters of core_rev',
    'core/rev.py:settle': 'the revision counters of core_rev',
    'core/rev.py:stamp': 'the revision counters of core_rev',
    'core/signin.py:begin': 'the lock that lets one try of a name in at a time: no row is read',
    'core/versions.py:as_of': 'the versions of kept rows (core_row_versions); a sealed model’s are those its sealed '
                              'manager’s own query returns, run over each version as it was and over the row now',
    'core/versions.py:HiddenVersions.as_sql': 'the database viewer’s versions narrowed: the seal’s own condition '
                                              'over the rows now and over their versions (the ABOUT rule)',
    'core/versions.py:resync': 'the repair bringing a kept table’s versions in step with its rows, as the system',
    'inventory/services.py:item_for': 'an advisory lock, no rows',
    'knowledge/extraction.py:_place': 'the advisory locks that are the places of the PDFs being read, no rows',
    'knowledge/search.py:parse': 'the text search configuration’s stems of the typed words, no rows',
    'reports/compute/common.py:fingerprints': 'a hash of the rows a filed report reads, worked out by the database: a hash '
                                              'per report, no row, as the system (as `fingerprint` takes it)',
    'sensors/alarms.py:_last_inside': 'the readings of a channel a sensor alarm rule watches, evaluated as the system',
    'sensors/rehearsal.py:_rows': 'the readings of the bindings the sealed Binding manager returned (`_stays`)',
    'sensors/rehearsal.py:_slices': 'the same bindings’ readings, summed up in slices of time',
    'farm/loops.py:changed_since': 'whether what a past day is read from changed since a moment: one yes or no, no row',
    'farm/water/services.py:catch_up_probe_days': 'the advisory lock of the daily closing, no rows',
    'sensors/services.py:ack_kept_loss': 'the advisory lock of an acknowledgement of kept messages lost, no rows',
    'sensors/models/device.py:gateways_that_meet': 'the codes and topics of devices, which no experiment seals (a database '
                                                   'check, as the system)',
    'sensors/provider.py:SensorSource.covered': 'the readings of the bindings the sealed Binding manager returned (asked '
                                               'by the closing of probe days, as the system)',
    'sensors/read.py:_newest_of': 'the newest reading at a moment of the channels or bindings the sealed managers returned '
                               '(value_at, the alarm rules’ rate, the sources’ values_at)',
    'sensors/read.py:_raw_rows': 'the readings of the channels the sealed managers returned, at the times the person may read '
                                 '(sensors/withheld.py)',
    'sensors/read.py:place_rows': 'the readings and rollups of the channels the sealed managers returned, over the same times',
    'sensors/read.py:replay_rows': 'the readings of the channels the sealed managers returned, over the same times',
    'sensors/withheld.py:first_row.read': 'the time of the first reading after a stretch the person may not read (the value kept from '
                                     'that stretch is cut with it), of a channel they may read',
    'sensors/storage.py:_rows': 'the catalogue of the sensor data’s storage (jobs, compression, sizes) and the readings '
                                'counted per channel and day, as the system (a database check, the heartbeat, an '
                                'operator’s measurement)',
}
# Reading the activity log past its seal (AuditLog._base_manager; its `objects` leaves out what the person may not see,
# review L5).
LOG_PAST_THE_SEAL = {
    'core/audit.py:revision': 'the change token: it reads the entries’ stamps itself (`_left_out`), never the seal, '
                              'so a poll costs two indexed queries',
}


def call_sites(found, skip_management=False, named=False):
    """{'file:function'} of the project's code (no tests, migrations or tools) where `found(node, imported)` is true for a
    node; `imported`: the names the module imports from core.sealing. `named`: `found` returns the names it found at the
    node (a relation), and each site is `file:function:name`, so a second name at a named site is a new site."""
    import ast
    import pathlib
    root = pathlib.Path(__file__).resolve().parent.parent
    sites = set()
    for path in root.rglob('*.py'):
        relative = path.relative_to(root).as_posix()
        if (is_test_module(relative) or relative.startswith(('node_modules', '.venv', 'static', 'scripts'))
                or '/migrations/' in relative
                or relative == 'core/sealing.py' or (skip_management and '/management/' in relative)):
            continue
        tree = ast.parse(path.read_text(encoding='utf-8'))
        imported = {alias.asname or alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
                    and node.module == 'core.sealing' for alias in node.names}

        def walk(node, where):
            for child in ast.iter_child_nodes(node):
                inner = where
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    inner = f'{where}.{child.name}' if where else child.name
                hit = found(child, imported)
                if hit:
                    site = f'{relative}:{where or "<module>"}'
                    sites.update({f'{site}:{name}' for name in hit} if named else {site})
                walk(child, inner)
        walk(tree, '')
    return sites


def _called(node):
    """(owner name or '', attribute or function name) of a call, or None."""
    import ast
    if not isinstance(node, ast.Call):
        return None
    func = node.func
    if isinstance(func, ast.Attribute):
        return (func.value.id if isinstance(func.value, ast.Name) else '<expr>'), func.attr
    if isinstance(func, ast.Name):
        return '', func.id
    return None


def reads_as_system(node, imported):
    called = _called(node)
    if called is None:
        return False
    owner, name = called
    if name not in ('system', 'reads_as_system'):
        return False
    return owner in ('sealing', 'core_sealing') or (owner == '' and name in imported)


def reads_with_sql(node, imported):
    called = _called(node)
    if called is None:
        return False
    owner, name = called
    return (owner != '' and name in ('cursor', 'raw')) or (owner == '' and name == 'RawSQL')


def reads_the_log_past_its_seal(node, imported):
    import ast
    return (isinstance(node, ast.Attribute) and node.attr in ('_base_manager', '_default_manager')
            and isinstance(node.value, ast.Name) and node.value.id == 'AuditLog')


class SystemCallSiteTests(SimpleTestCase):
    def test_only_the_named_places_read_as_the_system(self):
        self.assertEqual(sorted(call_sites(reads_as_system)), sorted(SYSTEM_CALLS))


class RawSqlSiteTests(SimpleTestCase):
    def test_only_the_named_places_read_with_sql_of_their_own(self):
        self.assertEqual(sorted(call_sites(reads_with_sql, skip_management=True)), sorted(RAW_SQL))


class LogReadSiteTests(SimpleTestCase):
    def test_only_the_named_places_read_the_activity_log_past_its_seal(self):
        self.assertEqual(sorted(call_sites(reads_the_log_past_its_seal)), sorted(LOG_PAST_THE_SEAL))

    def test_a_new_site_in_a_listed_file_is_found(self):
        """T3: a site is a function, not a file: a second system read in a file already listed is a new site."""
        import ast
        tree = ast.parse('from core import sealing\ndef listed():\n    with sealing.system("x"):\n        pass\n'
                         'def another():\n    with sealing.system("y"):\n        pass\n')
        calls = [node for node in ast.walk(tree) if reads_as_system(node, set())]
        self.assertEqual(len(calls), 2)


def sealed_names():
    """The class names of the models whose seal filters their rows."""
    return {seal.model.__name__ for seal in sealing.registry() if seal.filters}


def reads_a_sealed_model_past_its_seal(node, imported, names=None):
    """`X._base_manager` or `QuerySet(X)` of a model whose seal filters (review 3, S10), or `_base_manager` reached
    through a variable (`model._base_manager`: any model, perhaps a sealed one; review 4, L7): rows as stored."""
    import ast
    names = sealed_names() if names is None else names
    if isinstance(node, ast.Attribute) and node.attr == '_base_manager':
        if isinstance(node.value, ast.Name):
            return node.value.id in names or node.value.id[:1].islower()
        return True
    called = _called(node)
    if called and called[1] == 'QuerySet' and node.args and isinstance(node.args[0], ast.Name):
        return node.args[0].id in names
    return False


# Reading a sealed model's rows as stored (its base manager, a QuerySet of it), outside core/sealing.py: each named.
SEALED_PAST_THE_SEAL = {
    # `_base_manager` through a variable (review 4, L7):
    'core/database.py:Table.counts': 'the database viewer’s counts: narrowed (sealing.narrow) before they are read',
    'core/dbgrid.py:Grid.labels': 'the database viewer’s link labels: narrowed (sealing.narrow) before they are read',
    'core/dbgrid.py:Grid.queryset': 'the database viewer’s rows: narrowed (sealing.narrow) before they are read',
    'core/dbview.py:browse': 'the database viewer’s read log: narrowed (sealing.narrow) before it is read',
    'core/dbview.py:export': 'the database viewer’s export’s read log: narrowed (sealing.narrow) first',
    'core/models.py:EntryKey.record_of': 'the record a form key stands for, by the key’s own id: the form’s '
                                         'own record, sent twice',
    'core/versions.py:as_of': 'a kept row as it was, by its id: of a sealed model only the rows its sealed manager’s '
                              'own query returns, over the version then and over the row now',
    'experiments/sealing.py:holders': 'the people who hold Oversee (a user model, not a sealed one)',
    'farm/health/read.py:entered_again': 'the ids of treatments the caller holds that are entered again already, once '
                                         '(a column of the new one, nothing else of it)',
    'farm/health/withdrawal.py:blockers_while_live': 'the what-if of a record the caller holds, by its own id, rolled '
                                                     'back',
    'farm/health/withdrawal.py:weighed': 'the what-if of a record the caller holds, by its own id, rolled back',
    'farm/water/again.py:entered_again': 'the ids of samples the caller holds that are entered again already (a column of the new '
                                         'one, nothing else of it)',
    'farm/water/again.py:open_ones': 'which samples are entered again already, taken out of a query under the seal: a column of the '
                                     'new ones, nothing of them read',
    'farm/water/services.py:_in_place_of': 'whether the sample the caller holds, locked, is entered again already: yes or no',
    'farm/loops.py:put_back': 'the unit a system’s restore puts back into it, by its own id: the restore refuses one hidden from '
                              'the person before it comes here (core.softdelete)',
    'farm/models/species.py:SpeciesLinked.linked_species': 'the link rows of a document or an entry the caller holds, by its own '
                                                           'id, to species: reference data, which no seal hides',
    'farm/feeding/services.py:record_feeding': 'the once check of a feeding entered again: whether any record, one the '
                                                'person may not see too, already replaces the voided one (else the '
                                                'one-to-one refused it with a server error)',
    'farm/withdrawal_gate.py:_changed_fields': 'the stored values of the row being saved, by its own id',
    'farm/withdrawal_gate.py:_updated_rows': 'the stored rows of a queryset update the caller made, by their ids',
    'farm/withdrawal_gate.py:_weigh': 'the stored row being saved, by its own id',
    'alarms/place.py:places': 'the units and systems of the points of alarms about to open (ids), read as stored by the '
                              'alarm loop',
    'experiments/read.py:led': 'whether a person is an experiment’s live lead: the lead’s own rule',
    'experiments/sealing.py:_members': 'the provider: a person’s team places, what the seal reads grants from',
    'experiments/sealing.py:_shares': 'the provider: a person’s shares, what the seal reads grants from',
    'experiments/sealing.py:hidden_work': 'the provider: the experiments hidden from the person (the seal itself)',
    'experiments/sealing.py:keepers_of': 'the provider: the leads of the experiments whose cells hold an alarm’s '
                                         'place (the alarms’ fallback)',
    'experiments/sealing.py:lineage': 'the provider: which experiments a copy came down from, ids alone, for the works its '
                                      'log entries name and are stamped with',
    'experiments/sealing.py:load': 'the provider: a person’s viewer (their teams, shares, the private experiments)',
    'experiments/sealing.py:note_reads': 'the provider: which experiments shown were sealed (the read log)',
    'experiments/sealing.py:reach': 'the provider: the person’s Reach, one statement over the experiments',
    'experiments/services.py:take_lead': 'the platform admin takes the lead of an experiment with none: its team as '
                                         'stored, written in one transaction',
    'farm/stock/again.py:_entered_again': 'which voided operations are entered again already, one hidden from the person too: '
                                          'the place is taken; only that no link is offered shows',
    'farm/stock/services.py:_entered_again': 'whether the voided operation is entered again already, as stored (once, as the '
                                             'column holds): the refusal says neither where nor by whom',
}


class SealedModelReadSiteTests(SimpleTestCase):
    def test_only_the_named_places_read_a_sealed_model_past_its_seal(self):
        names = sealed_names()
        found = call_sites(lambda node, imported: reads_a_sealed_model_past_its_seal(node, imported, names))
        self.assertEqual(sorted(found), sorted(SEALED_PAST_THE_SEAL))


# ---- a row taken out of its place without a save (SEC-1) ---------------------------------------------------------------
def place_columns():
    """The names of every column some seal reads (core.sealing.places_of)."""
    return {name for seal in sealing.registry() for pair in sealing.places_of(seal.model).items() for name in pair}


def updates_a_place(node, imported, columns):
    """`Model.objects.filter(...).update(unit=...)`, or a bulk_update of a list of names: a queryset's update of a column some
    seal reads."""
    import ast
    called = _called(node)
    if called is None or called[1] not in ('update', 'bulk_update') or not isinstance(node.func, ast.Attribute):
        return False
    if called[1] == 'update' and not isinstance(node.func.value, ast.Call):          # a dictionary's, a form's initial's
        return False
    return bool({keyword.arg for keyword in node.keywords} & columns or {
        each.value for arg in node.args if isinstance(arg, (ast.List, ast.Tuple)) for each in arg.elts
        if isinstance(each, ast.Constant)} & columns)


# A queryset's update sends no signal, so the works its rows lay in are not noted for the entry of the change
# (core.audit.before_a_save) unless its writer does (core.audit.before_an_update; AuditedModel._write does): each named.
PLACE_UPDATES = {
    'farm/loops.py:put_back': 'a unit’s system: a unit is sealed by itself, wherever it stands, and the entry names the '
                              'system (core.softdelete), which is heard',
}


class PlaceUpdateSiteTests(SimpleTestCase):
    def test_only_the_named_places_update_a_place_without_a_save(self):
        columns = place_columns()
        self.assertLessEqual({'unit', 'system', 'due_date', 'batch'}, columns)
        found = call_sites(lambda node, imported: updates_a_place(node, imported, columns))
        self.assertEqual(sorted(found), sorted(PLACE_UPDATES))


# ---- joins into a sealed relation (feed-plan REVIEW-4, §4) -------------------------------------------------------------
def sealed_relation_names():
    """The lookup names a query follows from a record into the rows of a model whose seal filters them: a reverse foreign
    key (a weight source's `weighings`, a protocol's `assignments`), a reverse one-to-one (an operation's
    `harvest_record`) or a many-to-many (a treatment's `units`). A join through one passes no manager, so it reads the
    rows hidden from the person too. A reverse one-to-one whose name is also a forward link's (an event's `alarm`, the
    name of a notification's link to its alarm) is left out: by name, every use of the forward link would be found."""
    forward = {field.name for model in apps.get_models() for field in model._meta.get_fields()
               if field.is_relation and field.concrete}
    names = set()
    for model in apps.get_models():
        for relation in model._meta.get_fields():
            if not (relation.is_relation and relation.related_model):
                continue
            reverse_one = relation.one_to_one and relation.auto_created and not relation.concrete
            if relation.one_to_many or relation.many_to_many or reverse_one and relation.name not in forward:
                seal = sealing.seal_of(relation.related_model)
                if seal is not None and seal.filters:
                    names.add(relation.name)
    return names


JOIN_AGGREGATES = ('Count', 'Sum', 'Max', 'Min', 'Avg', 'ArrayAgg', 'StringAgg', 'JSONBAgg', 'BoolOr', 'BoolAnd')
# the calls whose string arguments name a lookup path (core.crud's filter_by takes its column's), those whose keywords do,
# and the lists of lookup paths a class declares (a tab's or the admin's search)
JOIN_PATHS = (*JOIN_AGGREGATES, 'filter', 'exclude', 'Q', 'annotate', 'aggregate', 'values', 'values_list', 'order_by',
              'F', 'OuterRef', 'filter_by', 'select_related')
JOIN_KEYWORDS = ('filter', 'exclude', 'Q', 'get')
JOIN_LISTS = ('search_fields',)


def _strings(node):
    """The string constants of a list, a tuple or their concatenation (`[...] + [...]`)."""
    import ast
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _strings(node.left) + _strings(node.right)
    if isinstance(node, (ast.List, ast.Tuple)):
        return [each.value for each in node.elts if isinstance(each, ast.Constant) and isinstance(each.value, str)]
    return []


def joins_a_sealed_relation(node, imported, names):
    """{the lookup paths of an aggregate, a lookup or a declared list of lookups that go through a relation into a sealed
    model (`sealed_relation_names`) at any step}: `Count('weighings')`, `filter(assignments__is_deleted=False)`,
    `values('units')`, `order_by('-movements__…')`, `select_related('harvest_record')`, `filter_by(…,
    'system_links__system')`, `filter(**{'units__in': …})`, `search_fields = ['units__code']` (annotated or added up
    too), `production_departments__tanks__movements__in`; empty for none. The whole path, so a second join of a named
    relation at a named site (`exclude(system_links__system__is_deleted=False)` beside `filter_by(…,
    'system_links__system')`) is a new one. What it cannot see: a path built at run time (`f'{name}__in'`, a variable
    as a `**` key), named so nobody counts on it."""
    import ast
    if isinstance(node, (ast.Assign, ast.AnnAssign)):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if node.value is None or not any(isinstance(target, ast.Name) and target.id in JOIN_LISTS for target in targets):
            return set()
        # a path that goes through a relation (`units__code`); a name alone is the record's own field (`notes`)
        paths = [each for each in _strings(node.value) if '__' in each]
    else:
        called = _called(node)
        if called is None:
            return set()
        paths = []
        if called[1] in JOIN_PATHS:
            paths += [arg.value for arg in node.args if isinstance(arg, ast.Constant) and isinstance(arg.value, str)]
        if called[1] in JOIN_KEYWORDS:
            paths += [keyword.arg for keyword in node.keywords if keyword.arg]
            paths += [key.value for keyword in node.keywords if keyword.arg is None and isinstance(keyword.value, ast.Dict)
                      for key in keyword.value.keys if isinstance(key, ast.Constant) and isinstance(key.value, str)]
    paths = [path.lstrip('-') for path in paths]
    return {path for path in paths if set(path.split('__')) & names}


# Joins into a sealed relation outside core/sealing.py, each named: why it reads nothing hidden from the person. Every
# other count or existence through such a relation goes through the sealed manager (core.sealing.visible_count,
# visible_exists); a join past it counted a weighing in a sealed tank on the weight sources' list, a pump that serves only
# a sealed loop out of "serves no system", a trial's diet on the assignments' filter (feed-plan REVIEW-4).
SAME_SEAL = ('the outer rows are sealed with the rows the join reaches (`via` their parent): it counts only what the '
             'person may see')
REPORT = 'a regulatory report\'s figures, read as the system: they count every fish (reports are exempt)'
TREATMENT_UNITS = ('a treatment or a health event is hidden when any of its units lies in a cell hidden from the person '
                   'on its days, so the units of one the person sees are all theirs to see')
CHOSEN_SYSTEM = ('the equipment of a system the person chose among those they see (filter_by checks the choice): its '
                 'links to that system are sealed by the system, so as visible as it')
ROLES = '`groups` here is a person\'s roles (auth), not an experiment\'s groups: a shared name'
STORE_BOOK = ('the store\'s book: every line, a taking for confidential work too, as the book reads them (a stock '
              'figure, the same whoever looks; SYSTEM_CALLS)')


def _joins(site, paths, why):
    """{site:path: why} for each lookup path a site joins through."""
    return {f'{site}:{path}': why for path in paths}


SEALED_JOINS = {
    **_joins('alarms/outbox.py:_annotated', ('attempts', 'attempts__outcome'),
             f'an alarm\'s delivery attempts: {SAME_SEAL}'),
    **_joins('alarms/read.py:listing', ('acknowledgements', 'escalations__level', 'notifications'),
             f'an alarm\'s acknowledgements, notifications and escalations: {SAME_SEAL}'),
    **_joins('alarms/models.py:<module>', ('open_entry__isnull',), f'an alarm\'s row in alarm_open (OPEN): {SAME_SEAL}'),
    **_joins('alarms/read.py:_in_force', ('end__ended_at__lte',), f'a shelve\'s end: {SAME_SEAL}'),
    **_joins('alarms/sources.py:sensor_events', ('unmirrored__isnull',), f'an event\'s unmirrored mark: {SAME_SEAL}'),
    **_joins('core/people.py:who_can', ('groups__permissions__in',), ROLES),
    **_joins('experiments/preflight.py:report', ('placements__is_deleted',),
             'the preflight report, the platform admin\'s checks before go-live, run as the system'),
    **_joins('experiments/resources.py:ExperimentResource.filter_list', ('members__user',),
             'Mine: the person\'s own membership rows, which a member reads with the team'),
    **_joins('experiments/resources.py:ShareForm.__init__', ('groups__isnull',), ROLES),
    **_joins('farm/forms/water.py:RoundScopeForm.points', ('system_links__system',), CHOSEN_SYSTEM),
    **_joins('farm/harvest/views.py:_filtered', ('operation__harvest_record__purpose__in',),
             'the record of the harvest line itself, which the sealed manager gives (the harvests the person sees)'),
    # The tonnes planned for one slaughter day at a facility: the plans the reader may see, each with its own harvest.
    **_joins('farm/harvest/read.py:day_loads', ('operation__harvest_record__facility', 'operation__harvest_record__facility__in'),
             'the plans are read through their sealed manager; the harvest joined is the plan’s own, of the same unit and day'),
    **_joins('farm/health/withdrawal.py:_harvest_lines', ('operation__delivery_record',
                                                          'operation__harvest_record__facility'),
             'the withdrawal\'s facts, read as the system (SYSTEM_CALLS): the harvests of every unit'),
    **_joins('farm/stock/again.py:asked', ('delivery_record', 'escape_record', 'harvest_record', 'opening_balance'),
             f'an operation\'s own records, each sealed via its operation: {SAME_SEAL}'),
    **_joins('farm/stock/services.py:_entered_again', ('escape_record', 'opening_balance'),
             f'an operation\'s own records, each sealed via its operation: {SAME_SEAL}'),
    **_joins('farm/stock/unusual.py:_twice', ('movements__unit__in',),
             f'an operation\'s lines, read as the person: {SAME_SEAL}'),
    **_joins('farm/stock/views.py:void_operation', ('escape_record', 'opening_balance'),
             f'an operation\'s own records, each sealed via its operation: {SAME_SEAL}'),
    **_joins('farm/stock/read.py:_read_lines', ('operation__harvest_record__emptied', 'operation__opening_balance'),
             'the stock fold, read as the system (SYSTEM_CALLS)'),
    **_joins('farm/stock/read.py:production_changes', ('operation__opening_balance',),
             'the days a site held production fish, read as the system (SYSTEM_CALLS)'),
    **_joins('farm/stock/read.py:day_counted', ('operation__opening_balance__isnull',),
             'the day the fish of a takeover count from, read as the system (SYSTEM_CALLS)'),
    **_joins('farm/stock/records.py:with_related', ('delivery_record', 'escape_record', 'harvest_record__facility',
                                                     'harvest_record__transport', 'opening_balance'),
             f'an operation\'s own records, each sealed via its operation: {SAME_SEAL}'),
    **_joins('alarms/engine.py:_untold', ('clearance__cleared_at__gte',),
             f'an alarm\'s clearance, read by the pass as the system: {SAME_SEAL}'),
    **_joins('alarms/floods.py:recent', ('notification__alarm__clearance__cleared_at',),
             f'an attempt\'s notification\'s alarm\'s clearance, each sealed via its parent: {SAME_SEAL}'),
    **_joins('alarms/read.py:ended', ('end',), f'a snooze\'s end: {SAME_SEAL}'),
    **_joins('alarms/read.py:history', ('end', 'end__user'), f'a snooze\'s end: {SAME_SEAL}'),
    **_joins('alarms/read.py:listing', ('clearance',), f'an alarm\'s clearance: {SAME_SEAL}'),
    **_joins('alarms/read.py:through_critical', ('clearance', 'clearance__cleared_at__gte'), f'an alarm\'s clearance: {SAME_SEAL}'),
    **_joins('alarms/services.py:drop_delivered', ('notification__attempts__outcome__in',),
             f'a notification\'s attempts: {SAME_SEAL}'),
    **_joins('alarms/services.py:shelve', ('end',), f'a snooze\'s end: {SAME_SEAL}'),
    **_joins('alarms/views.py:alarm_snoozes', ('end', 'end__user'), f'a snooze\'s end: {SAME_SEAL}'),
    **_joins('reports/compute/slaughter.py:plans', ('operation__harvest_record__facility',), REPORT),
    **_joins('reports/compute/slaughter.py:_planned', ('operation__harvest_record__facility',), REPORT),
    **_joins('farm/health/chitin.py:asked', ('units__production_department__site',),
             'read as the system: every course of a chitin synthesis inhibitor at the site counts; one hidden from the person is '
             'said without its medicine and day'),
    **_joins('farm/health/lice_due.py:stays', ('operation__opening_balance__isnull',),
             'the opening balances of the units asked about: the report asks as the system, the page only of units with no line hidden '
             'from the person'),
    **_joins('farm/health/read.py:concerning', ('units__in', 'units__isnull'), TREATMENT_UNITS),
    **_joins('farm/health/read.py:dated_records', ('units__in',), TREATMENT_UNITS),
    **_joins('farm/stock/read.py:units_naming_event', ('movements__operation__in',),
             'the units of the mortalities and culls that name an event: the operations are a sealed subquery, so a unit is '
             'named only for a record the person may read; that one is there is asked as the system (`held`)'),
    **_joins('farm/health/views.py:_filtered_treatments', ('units', 'units__production_department__site'),
             TREATMENT_UNITS),
    **_joins('farm/health/cases.py:of_batch', ('operation__movements__batch',),
             'the lines of the harvest the case itself is of: a case is sealed by its harvest, so one hidden from the person is not '
             'among the rows the join chooses from'),
    **_joins('farm/health/services.py:sampled', ('units',), 'the sedation of this unit that day, read by who records another: one they may '
             'not see is not counted, and recording a second only holds the fish the same'),
    **_joins('farm/health/effect.py:waiting', ('effects__isnull',), 'a treatment’s own words of its effect, sealed as the treatment is'),
    **_joins('farm/resources/equipment.py:EquipmentResource.filter_list', ('children', 'children__is_deleted'),
             '`children` here is a piece of equipment\'s parts (Equipment is exempt), not a system\'s nested loops: a '
             'shared name'),
    **_joins('farm/resources/equipment.py:EquipmentResource.filter_list', ('system_links__system',), CHOSEN_SYSTEM),
    **_joins('farm/resources/health_event.py:HealthEventResource', ('units__code',),
             f'the search by a unit\'s code: {TREATMENT_UNITS}'),
    **_joins('reports/compute/biomass.py:scope', ('feedings__date__lte', 'feedings__unit__in'), REPORT),
    **_joins('reports/compute/cleaner.py:scope', ('feedings__date__gte', 'feedings__date__lte', 'feedings__unit__in'),
             REPORT),
    **_joins('reports/compute/lice.py:left_out', ('units__production_department__site',), REPORT),
    **_joins('reports/due.py:_site_notices', ('operation__movements__unit__production_department__site',),
             'the regulatory due list, read as the system (SYSTEM_CALLS): the deliveries of every unit of the site'),
    **_joins('reports/compute/lice.py:scope', ('plan_items__in', 'treatments__in', 'units__production_department__site'),
             REPORT),
    **_joins('reports/compute/lice.py:week_treatments', ('units__production_department__site',), REPORT),
    **_joins('reports/compute/slaughter.py:scope', ('harvest_record__facility', 'operation__harvest_record__facility',
                                                    'plan_items__date__range', 'plan_items__facility', 'plan_items__kind'),
             REPORT),
    **_joins('reports/compute/slaughter.py:_units_before_version_3', ('operation__harvest_record__facility',), REPORT),
    **_joins('reports/compute/slaughter.py:_harvests_of', ('harvest_record__facility',), REPORT),
    **_joins('reports/compute/stock.py:scope_rows', ('batches__in', 'movements__batch_id__in'), REPORT),
    # The store (medicine stock SPEC 2.8a): its book's joins count every line, as the book does (a stock figure); its
    # pages' and the hook's joins start from operations or lines through their sealed manager.
    **_joins('inventory/read.py:book_at', ('lots__lines__location',), STORE_BOOK),
    **_joins('inventory/read.py:holds_stock', ('lots__lines__location',), STORE_BOOK),
    **_joins('inventory/read.py:variances_of', ('lots__lines__location__in',), STORE_BOOK),
    **_joins('inventory/services.py:_check_timeline', ('counts', 'lines__operation'),
             'the deleted locations of the one operation being voided, which the person sees: its own lines or its count'),
    **_joins('inventory/services.py:_items_at', ('lots__lines__location',),
             'the items a count locks: every item the location’s lines hold, as the book does'),
    **_joins('inventory/read.py:placed_after', ('lines__location',), f'an operation’s own lines: {SAME_SEAL}'),
    **_joins('inventory/ordered.py:_used_before', ('operation__draw__treatment', 'operation__draw__treatment__end_date',
                                                   'operation__draw__treatment__end_date__lt'),
             'whether a lot is left over from an earlier treatment, read as the system; one hidden from the person is not named'),
    **_joins('inventory/ordered.py:leftovers', ('operation__draw__isnull', 'operation__draw__treatment__end_date'),
             'whether a lot is left over from any treatment, read as the system; no treatment is named'),
    **_joins('inventory/services.py:_placed', ('replaced_by__isnull',),
             'the day’s counts and whether each was entered again: a count is entered again only by a count, '
             'never hidden'),
    **_joins('inventory/views.py:_movements', ('lines__isnull', 'lines__lot__item'), f'an operation’s own lines: {SAME_SEAL}'),
    **_joins('inventory/views.py:_movements', ('inventory_operations__isnull',),
             'the suppliers of the store’s operations: a taking, the one hidden operation, has no supplier'),
    **_joins('inventory/read.py:_takings_at', ('operation__draw__isnull',),
             f'a taking’s lines, read as the person and as the system (hidden_takings: the difference is the one '
             f'anonymous amount, SPEC 7.2): {SAME_SEAL}'),
    **_joins('farm/health/read.py:waiting_for_store', ('draws__operation__is_deleted',),
             f'a treatment’s own takings, sealed with it: {SAME_SEAL}'),
    **_joins('inventory/takings.py:_lines', ('operation__draw', 'operation__draw__treatment__in'),
             f'a taking’s lines and its draw: {SAME_SEAL}'),
    **_joins('inventory/takings.py:TakingsProvider.taken', ('operation__draw__treatment',
                                                            'operation__draw__treatment__in'),
             f'a taking’s lines and its draw: {SAME_SEAL}'),
    **_joins('inventory/takings.py:TakingsProvider.live_draw_days', ('operation__draw__treatment',),
             'a treatment’s takings, read as the system (SYSTEM_CALLS)'),
    **_joins('farm/stock/read.py:seen_lines', ('lines',),
             '`lines` here is the count just annotated (a number), not the store’s lines: a shared name'),
    **_joins('farm/water/degree_days.py:newest_of', ('counts',),
             '`counts` here is a probe day’s own flag, not a location’s counts: a shared name'),
    **_joins('sensors/bindings.py:closed_days_left', ('counts',),
             '`counts` here is a probe day’s own flag, not a location’s counts: a shared name'),
    **_joins('farm/water/degree_days.py:Temperatures._read', ('counts',),
             '`counts` here is a probe day’s own flag, not a location’s counts: a shared name'),
}


class SealedJoinSiteTests(SimpleTestCase):
    def test_only_the_named_places_join_a_relation_into_a_sealed_model(self):
        """Feed-plan REVIEW-4, §4: an aggregate or an existence check through a join into a sealed model reads the rows
        hidden from the person; each that remains says why it reads nothing hidden. A site is named with the relation it
        joins, so another join at a named site is a new one."""
        names = sealed_relation_names()
        self.assertTrue({'weighings', 'assignments', 'system_links', 'movements'} <= names)
        found = call_sites(lambda node, imported: joins_a_sealed_relation(node, imported, names), named=True)
        self.assertEqual(sorted(found), sorted(SEALED_JOINS))


# One owner per rule of the seal (architecture audit 2026-11-26, M-13; landing review 5, N3): the places that may state
# each rule, with why. A new place that states one is a second copy: read the owner instead (or name it here with its
# reason). The SQL statement of the audience rule (the view experiment_cells, a migration) is held to the owner by
# experiments.tests.test_review.OneRuleTests.
RULE_OWNERS = {
    'audience': {
        'experiments/sealing.py:barred_audiences': 'THE audience rule: who reads an experiment only as team or grantee',
        'experiments/models.py:Experiment': 'the field’s default (sealed), from the choices that define the audiences',
    },
    'oversee': {
        'experiments/sealing.py:<module>': 'OVERSEE, read by holders (SQL) and holds_oversee (Python) alone',
        'experiments/models.py:Experiment.Meta': 'the permission’s declaration',
    },
    'connected channels': {
        'alarms/transports.py:configured': 'THE reading of the setting; connected_channels and transport_for ask it',
        'alarms/checks.py:transports_declare_limits': 'the deploy check of the setting itself (its shape, its keys)',
    },
    'unit of a key': {
        'alarms/place.py:<module>': 'UNIT: water_key, unit_subject make the keys; unit_of_key, water_key_parts, '
                                    'names_unit read them',
        'sensors/forms.py:place_choices': 'not a subject key: a form’s choice value for a unit, read by that form',
    },
    'day on a clock': {
        'experiments/rawdata.py:filename': 'not a cell’s day: the download’s file name carries the company’s day',
    },
}
# The day rule's owner is core.sealing (day_on, _cell_day), which `call_sites` leaves out; it is looked for where a
# cell's or an alarm's moment is compared with a cell's days.
RULE_SCOPES = {'day on a clock': ('experiments/', 'alarms/')}
AUDIENCES = ('open', 'sealed', 'private')


def states_a_rule(rule):
    """The node test for one rule of RULE_OWNERS."""
    import ast

    def named_audience(node):
        return ((isinstance(node, ast.Attribute) and node.attr == 'audience')
                or (isinstance(node, ast.Name) and node.id == 'audience'))

    def an_audience(node):
        return any(isinstance(each, ast.Constant) and each.value in AUDIENCES for each in ast.walk(node))

    def audience(node, imported):
        """Experiment.Audience.X anywhere; a comparison of an `audience` with a literal; a lookup `audience...=` given
        a literal (`audience != 'open'`, `filter(audience='open')`, `audience__in=['sealed']`)."""
        if (isinstance(node, ast.Attribute) and node.attr in ('OPEN', 'SEALED', 'PRIVATE')
                and ((isinstance(node.value, ast.Attribute) and node.value.attr == 'Audience')
                     or (isinstance(node.value, ast.Name) and node.value.id == 'Audience'))):
            return True
        if isinstance(node, ast.Compare) and any(named_audience(each) for each in [node.left, *node.comparators]):
            return an_audience(node)
        return isinstance(node, ast.keyword) and (node.arg or '').startswith('audience') and an_audience(node.value)

    def oversee(node, imported):
        return isinstance(node, ast.Constant) and node.value in ('oversee_experiment', 'experiments.oversee_experiment')

    def transports(node, imported):
        return ((isinstance(node, ast.Attribute) and node.attr == 'ALARM_TRANSPORTS')
                or (isinstance(node, ast.Constant) and node.value == 'ALARM_TRANSPORTS'))

    def unit_key(node, imported):
        """Any text that begins a unit's subject or its name: a literal, an f-string's first part, a startswith."""
        return (isinstance(node, ast.Constant) and isinstance(node.value, str)
                and node.value.startswith(('unit:', 'water:unit:', 'system:unit:')))

    def day(node, imported):
        """`localtime(...).date()` / `.astimezone(...).date()`: a moment's day on some clock, worked out in place."""
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'date'
                and isinstance(node.func.value, ast.Call)):
            return False
        inner = node.func.value.func
        return (inner.attr if isinstance(inner, ast.Attribute) else getattr(inner, 'id', '')) in ('localtime',
                                                                                                'astimezone')

    return {'audience': audience, 'oversee': oversee, 'connected channels': transports, 'unit of a key': unit_key,
            'day on a clock': day}[rule]


class RuleOwnerTests(SimpleTestCase):
    def test_each_rule_of_the_seal_has_one_owner(self):
        for rule, owners in RULE_OWNERS.items():
            with self.subTest(rule=rule):
                found = [site for site in call_sites(states_a_rule(rule))
                         if site.startswith(RULE_SCOPES.get(rule, ''))]
                self.assertEqual(sorted(found), sorted(owners))

    def test_a_second_statement_of_a_rule_is_found(self):
        import ast
        copies = {
            'audience': ('e.audience != Experiment.Audience.OPEN', "e.audience != 'open'",
                         "Experiment.objects.filter(audience='open')", "rows.exclude(audience__in=['sealed', 'private'])"),
            'unit of a key': ("name.startswith('unit:')", "f'unit:{unit.pk}:no_water_point'",
                              "key.startswith('water:unit:')"),
            'day on a clock': ('timezone.localtime(alarm.opened_at, zone).date()',
                               'alarm.opened_at.astimezone(zone).date()'),
            'connected channels': ("getattr(settings, 'ALARM_TRANSPORTS', {})", 'settings.ALARM_TRANSPORTS'),
            'oversee': ("user.has_perm('experiments.oversee_experiment')",),
        }
        self.assertEqual(sorted(copies), sorted(RULE_OWNERS))
        for rule, sources in copies.items():
            for source in sources:
                with self.subTest(rule=rule, source=source):
                    self.assertTrue(any(states_a_rule(rule)(node, set()) for node in ast.walk(ast.parse(source))))

    def test_the_owners_own_calls_are_not_copies(self):
        import ast
        for rule, source in (('audience', 'audience in sealing.barred_audiences(False)'),
                             ('unit of a key', 'place.unit_subject(unit.pk, NO_WATER_POINT)'),
                             ('day on a clock', 'sealing.day_on(moment, zone)')):
            with self.subTest(rule=rule):
                self.assertFalse(any(states_a_rule(rule)(node, set()) for node in ast.walk(ast.parse(source))))
