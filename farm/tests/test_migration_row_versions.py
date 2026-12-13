"""Migration farm/0056 (the rows a plan from a past start reads, kept in every version: core.versions) on a database that
already has them: each row gets one version from when it was made (a band and a cell from their protocol's making), a
row deleted by then two (as it was before its delete, and from it on), the triggers keep every change after, and the
migration goes back."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import SimpleTestCase
from core.testing import MigrationTestCase

BEFORE = [('farm', '0055_weighing_names_its_source')]
AFTER = [('farm', '0056_row_versions')]
D = Decimal
MADE = datetime(2026, 10, 1, 8, 0, tzinfo=timezone.utc)
DELETED = MADE + timedelta(days=20)


class RowVersionsMigrationTests(MigrationTestCase):
    serialized_rollback = True

    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def setUp(self):
        self.old = self.migrate(BEFORE)
        self.addCleanup(lambda: self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes()))

    def rows(self, apps):
        """A protocol with a band and a cell, a profile with a point, and a protocol's row on a unit deleted since, all
        made on MADE, as the old tables held them."""
        get = lambda name: apps.get_model('farm', name)       # noqa: E731
        species = get('Species').objects.create(code='SAL', common_name='Atlantic salmon', scientific_name='Salmo salar',
                                                freshwater=True, saltwater=True)
        protocol = get('FeedingProtocol').objects.create(name='Old table', species=species, expected_fcr=D('1.10'),
                                                         status='active')
        feed = get('Feed').objects.create(name='Grower', code='GR', feed_type='grower')
        band = get('ProtocolBand').objects.create(protocol=protocol, min_weight_g=0, feed=feed, meals_per_day=4)
        cell = get('ProtocolRate').objects.create(band=band, temperature_c=D(10), sfr_pct=D(1))
        profile = get('TemperatureProfile').objects.create(name='Hall', species=species, status='active')
        point = get('TemperatureProfilePoint').objects.create(profile=profile, weight_g=0, temperature_c=D(10))
        hall = get('ProductionDepartment').objects.create(
            site=get('Site').objects.create(name='Bergen', code='BG'), name='Hall A', code='HA')
        unit = get('Tank').objects.create(name='Unit T-01', code='T-01', kind='tank', production_department=hall,
                                          water_type='freshwater', shape='circular', material='fiberglass',
                                          diameter=D(2), depth=D('1.5'), max_density_kg_m3=D(60))
        row = get('ProtocolAssignment').objects.create(protocol=protocol, unit=unit, valid_from=date(2026, 10, 1),
                                                       is_deleted=True, deleted_at=DELETED)
        for model, made in ((protocol, MADE), (profile, MADE), (point, MADE + timedelta(hours=1)), (row, MADE)):
            type(model).objects.filter(pk=model.pk).update(created_at=made)
        return protocol, band, cell, point, row

    def versions(self, apps, table, row_id):
        return list(apps.get_model('core', 'RowVersion').objects.filter(table_name=table, row_id=str(row_id))
                    .order_by('valid_from', 'id').values_list('valid_from', 'valid_to', 'data'))

    def test_the_rows_there_get_their_versions_and_every_change_after_is_kept(self):
        protocol, band, cell, point, row = self.rows(self.old)
        new = self.migrate(AFTER)
        [(since, until, data)] = self.versions(new, 'feeding_protocols', protocol.pk)
        self.assertEqual((since, until, data['name']), (MADE, None, 'Old table'))
        # a band and a cell are known from their protocol's making (the table is saved whole); a point from its own
        self.assertEqual([version[:2] for version in self.versions(new, 'feeding_protocol_bands', band.pk)],
                         [(MADE, None)])
        self.assertEqual([version[:2] for version in self.versions(new, 'feeding_protocol_rates', cell.pk)],
                         [(MADE, None)])
        self.assertEqual([version[:2] for version in self.versions(new, 'temperature_profile_points', point.pk)],
                         [(MADE + timedelta(hours=1), None)])
        # a row deleted by then: as it was before its delete, and from it on
        self.assertEqual([(since, until, data['is_deleted'], data['deleted_at'])
                          for since, until, data in self.versions(new, 'protocol_assignments', row.pk)],
                         [(MADE, DELETED, False, None), (DELETED, None, True, '2026-10-21T08:00:00+00:00')])
        # from now on the triggers keep every change
        new.get_model('farm', 'FeedingProtocol').objects.filter(pk=protocol.pk).update(name='Renamed')
        first, second = self.versions(new, 'feeding_protocols', protocol.pk)
        self.assertEqual((first[2]['name'], second[2]['name'], second[1]), ('Old table', 'Renamed', None))
        self.assertEqual(first[1], second[0])

    def test_going_back_takes_the_triggers_and_the_versions_away_and_coming_again_makes_them(self):
        protocol, *_rest = self.rows(self.old)
        self.migrate(AFTER)
        old = self.migrate(BEFORE)
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM core_row_versions WHERE table_name = 'feeding_protocols'")
            self.assertEqual(cursor.fetchone()[0], 0)
            cursor.execute("SELECT count(*) FROM pg_trigger WHERE tgname LIKE 'core\\_versions\\_%%'")
            self.assertEqual(cursor.fetchone()[0], 0)
        old.get_model('farm', 'FeedingProtocol').objects.filter(pk=protocol.pk).update(name='Changed meanwhile')
        new = self.migrate(AFTER)
        [(since, until, data)] = self.versions(new, 'feeding_protocols', protocol.pk)
        self.assertEqual((since, until, data['name']), (MADE, None, 'Changed meanwhile'))

    def log(self, row, at, changes, entity_type='protocol assignment'):
        """An update of `row` in the activity log at `at`, as the assignments' edits wrote it (raw: the log refuses an
        UPDATE of its own rows, and a model's created_at is its save's moment)."""
        import json
        import uuid
        with connection.cursor() as cursor:
            cursor.execute('INSERT INTO audit_log (id, created_at, user_name, action, entity_type, entity_id, '
                           "entity_label, changes, severity, works) VALUES (%s, %s, 'kari', 'update', %s, %s, 'T-01', "
                           "%s, 'normal', '{}')", [uuid.uuid4(), at, entity_type, str(row.pk), json.dumps(changes)])

    def test_an_assignments_earlier_days_are_read_from_the_activity_log_by_its_id(self):
        # Review 2, M5: a row on T-01 made on MADE open-ended, given a last day of 25 October three days later, and
        # brought forward to 20 October ten days later. The log's entries about it, by its id, give its earlier days; an
        # entry about another row with the same words changes nothing of it.
        protocol, *_rest = self.rows(self.old)
        Row = self.old.get_model('farm', 'ProtocolAssignment')
        row = Row.objects.create(protocol=protocol, unit_id=Row.objects.first().unit_id, valid_from=date(2026, 10, 1),
                                 valid_until=date(2026, 10, 20))
        self.log(row, MADE + timedelta(days=3), {'Until': [None, '2026-10-25']})
        self.log(row, MADE + timedelta(days=10), {'Until': ['2026-10-25', '2026-10-20'], 'Notes': [None, 'Shorter']})
        other = Row.objects.create(protocol=protocol, unit_id=row.unit_id, valid_from=date(2026, 11, 1))
        Row.objects.filter(pk__in=[row.pk, other.pk]).update(created_at=MADE)
        self.log(other, MADE + timedelta(days=5), {'From': ['2026-10-02', '2026-11-01']})
        new = self.migrate(AFTER)
        self.assertEqual([(since, until, data['valid_from'], data['valid_until'])
                          for since, until, data in self.versions(new, 'protocol_assignments', row.pk)],
                         [(MADE, MADE + timedelta(days=3), '2026-10-01', None),
                          (MADE + timedelta(days=3), MADE + timedelta(days=10), '2026-10-01', '2026-10-25'),
                          (MADE + timedelta(days=10), None, '2026-10-01', '2026-10-20')])
        # the other row's entry gives its own earlier first day only
        self.assertEqual([data['valid_from'] for _since, _until, data in self.versions(new, 'protocol_assignments',
                                                                                       other.pk)],
                         ['2026-10-02', '2026-11-01'])
        # each kept table says since when its versions are kept: the migration's moment
        kept = dict(new.get_model('core', 'KeptTable').objects.values_list('table_name', 'kept_since'))
        self.assertEqual(sorted(kept), sorted(['feeding_protocols', 'feeding_protocol_bands', 'feeding_protocol_rates',
                                               'protocol_assignments', 'temperature_profiles',
                                               'temperature_profile_points', 'temperature_profile_assignments',
                                               'handling_plan_items', 'handling_rules']))
        self.assertGreater(min(kept.values()), MADE + timedelta(days=30))


class SeedWordsTests(SimpleTestCase):
    """The words migration farm/0056 reads the assignments' earlier days by (its record types and labels, written in
    it as history is): what the activity log names these rows and their days by today."""

    def test_the_migrations_words_are_the_logs(self):
        import importlib

        from core import audit
        from django.utils.text import capfirst
        from farm.models import ProtocolAssignment, TemperatureProfileAssignment
        from farm.resources.feeding_protocol import ProtocolAssignmentResource
        from farm.resources.temperature_profile import ProfileAssignmentResource
        seed = importlib.import_module('farm.migrations.0056_row_versions')
        for model, resource in ((ProtocolAssignment, ProtocolAssignmentResource),
                                (TemperatureProfileAssignment, ProfileAssignmentResource)):
            self.assertEqual(set(seed.SEEDED[model._meta.db_table]), set(audit.entity_types(model)))
            labels = getattr(resource.form_class.Meta, 'labels', {})
            with audit.source_language():
                said = {name: str(labels.get(name, capfirst(model._meta.get_field(name).verbose_name)))
                        for name in seed.LABELS}
            self.assertEqual(said, seed.LABELS)          # the tab's edit and the service's end write the same labels
