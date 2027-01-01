"""The activity log is English at rest, whoever wrote it: the same work done by a Turkish and by a Norwegian reader leaves the
entries an English one's does, name and values. A choice's words, a sampling point's or an event's name are in the language
in force when they are read, so a name made before `audit.source_language` was entered was kept in the person's ("Sayım ·
TS-01 · …", "Treatment · TM-01 · Termal bitten arındırma · …"): a search of the log in another language did not find it, and
the page could not say it in the reader's."""
import ast
import re
from importlib import import_module
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.test import SimpleTestCase, TestCase
from django.utils import translation

from core.models import AuditLog

OWN = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-f]{20,64}')     # ids and digests


class TheSameWorkTests(TestCase):
    def setUp(self):
        from core.test_world import MOMENT, world
        clock = mock.patch('django.utils.timezone.now', return_value=MOMENT)
        clock.start()
        self.addCleanup(clock.stop)
        self.admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        world(self.admin, self.client)

    def work(self):
        """A day's records through the services, and what was entered wrongly voided again."""
        from core.test_world import feeding_ops_world, harvest_ops_world, health_ops_world
        from farm.feeding import services as feeding
        from farm.health import services as health, withdrawal
        from farm.models import FeedingRecord, HealthEvent, LiceCount, StockOperation, Tank, Treatment, WaterMeasurement
        from farm.stock import services as stock
        from farm.water import services as water
        from inventory import services as store
        from inventory.models import InventoryOperation
        feeding_ops_world(self.admin)
        health_ops_world(self.admin)
        harvest_ops_world(self.admin)
        reason = 'Entered twice'

        def past_the_warning(void, record):          # the person ticks what they were asked
            try:
                void(self.admin, record, reason)
            except withdrawal.WithdrawalChanged as asked:
                void(self.admin, record, reason, withdrawal_ack=asked.change.fingerprint)
        for event in HealthEvent.objects.order_by('pk'):
            health.void_event(self.admin, event, reason)
        for count in LiceCount.objects.all():
            health.void_lice_count(self.admin, count, reason)
        for treatment in Treatment.objects.order_by('start_date'):
            past_the_warning(health.void_treatment, treatment)
        for sample in WaterMeasurement.objects.order_by('measured_at'):
            past_the_warning(water.void, sample)
        store.void(self.admin, InventoryOperation.objects.latest('ordered_at', 'entered'), reason)
        for meal in FeedingRecord.objects.filter(unit__code='TT-02'):
            past_the_warning(feeding.void_feeding, meal)
        newest = StockOperation.objects.filter(movements__unit=Tank.objects.get(code='TT-02')).latest('created_at')
        past_the_warning(stock.void, newest)

    def entries(self, language):
        """What the log holds of the work done in `language`: [(kind of record, action, name, values)], nothing kept."""
        before = set(AuditLog.objects.values_list('pk', flat=True))
        with transaction.atomic(), translation.override(language):
            self.work()
            found = [(entry.entity_type, entry.action, OWN.sub('#', entry.entity_label), OWN.sub('#', repr(sorted(entry.changes.items()))))
                     for entry in AuditLog.objects.exclude(pk__in=before)]
            transaction.set_rollback(True)
        return sorted(found)

    def test_the_entries_are_the_same_whatever_the_language_of_who_writes_them(self):
        english = self.entries('en')
        self.assertGreater(len(english), 15)
        for language in ('nb', 'tr'):
            with self.subTest(language=language):
                self.assertEqual([entry for entry in self.entries(language) if entry not in english], [])


class EveryNameIsMadeInEnglishTests(SimpleTestCase):
    """A name handed to the log (`label=` of core.audit's writers, and what farm.stock.services.voided is told) is made by a
    function marked `audit.in_english`, by `audit.english(…)`, inside `with audit.source_language()`, or is a stored text."""
    WRITERS = {'record', 'created', 'entry', 'record_create', 'record_update', 'record_delete'}
    # Texts of columns, not built from a choice: an alarm's stored summary and the account or the level it went to.
    STORED = re.compile(r"^f?'?\{?(row|notification|escalation|alarm|ack)\.?(alarm\.)?summary\b")
    KNOWN = {
        'farm/health/withdrawal.py': {'label'},                    # made under source_language a few lines above
        'reports/services.py': {'label'},                          # the same
        'core/erasure.py': {"_label(user, names.get(pk), found.address) or f'account {pk}'"},      # names and addresses only
    }

    @staticmethod
    def marked(path, name):
        """Whether the function `name` as the module at `path` knows it is marked, `module.name` followed."""
        found = import_module('.'.join(path.with_suffix('').parts))
        for part in name.split('.'):
            found = getattr(found, part, None)
        return getattr(found, 'in_english', False)

    def unmarked(self, path, source):
        tree = ast.parse(source)
        safe = {id(inner) for node in ast.walk(tree) if isinstance(node, ast.With)
                and any('source_language' in ast.unparse(item.context_expr) for item in node.items) for inner in ast.walk(node)}
        found = []
        for call in ast.walk(tree):
            if not isinstance(call, ast.Call) or id(call) in safe:
                continue
            name = ast.unparse(call.func)
            if name.startswith('audit.') and name.removeprefix('audit.') in self.WRITERS:
                given = next((keyword.value for keyword in call.keywords if keyword.arg == 'label'), None)
            elif name in ('voided', 'stock.voided', 'services.voided') and len(call.args) >= 5:
                given = call.args[4]
            else:
                continue
            if given is None or isinstance(given, ast.Constant):
                continue
            said = ast.unparse(given)
            made_by = ast.unparse(given.func) if isinstance(given, ast.Call) else ''
            if (made_by == 'audit.english' or self.STORED.match(said) or said in self.KNOWN.get(path.as_posix(), ())
                    or made_by and self.marked(path, made_by)):
                continue
            found.append(f'{path}:{call.lineno}: {said}')
        return found

    def test_every_name_given_to_an_entry(self):
        root, found, seen = Path(settings.BASE_DIR), [], 0
        for app in ('alarms', 'config', 'core', 'experiments', 'farm', 'hr', 'inventory', 'knowledge', 'messaging', 'monitoring',
                    'reports', 'sensors', 'tasks'):
            for path in sorted((root / app).rglob('*.py')):
                if 'tests' in path.parts or 'migrations' in path.parts or path.name.startswith(('test', 'tests')):
                    continue
                source = path.read_text(encoding='utf-8')
                seen += 'audit.record' in source
                found += self.unmarked(path.relative_to(root), source)
        self.assertGreater(seen, 20)
        self.assertEqual(found, [])

    def test_a_name_made_in_the_language_in_force_is_found(self):
        source = ("def write(user, count):\n    audit.record_create(user, count, {}, label=plain(count))\n"
                  "    with audit.source_language():\n        audit.record(user, 'x', count, label=plain(count))\n")
        self.assertEqual(self.unmarked(Path('farm/health/services.py'), source), ['farm/health/services.py:2: plain(count)'])
