"""What a person changes on a tab's form is in the activity log (behaviour catalogue 2-G8: a unit's water origin was not,
and an edit that changed it alone stepped the unit's version with no entry, which the edit sent again is judged by).

The rule, for every tab whose records crud writes (core.crud.Resource without `service_writes`): every column its form
saves (its Meta.fields, as Django's construct_instance and save_m2m write them, whichever fields a record's form draws)
is compared by the tab's log (`Resource.recorded`): changed alone on a record of THE test world (core/test_world.py), the
logged values differ. A field the form draws that is not such a column (a choice that narrows another, an amount the form
turns into a column, a value kept on the person's profile) says here what becomes of it, so a new one cannot be left out
silently; so does a family of fields a form draws per record (an equipment type's specifications). A tab without a record
in the test world is read only when it logs by the default rule (Resource.snapshot: its form's tabs), which needs none.

The same rule for every row list a tab saves (core.crud.RowList: a site's contacts, an experiment's team): every column
its row form saves, changed alone on a row of the test world, changes what the list's log keeps (`summary`, of each
row's `describe` or its own parts); a list the test world has no row of is read on a row made in memory. Review 1 of
core-fixes-1, M2: a team member's days, which decide who reads a confidential experiment, were not in it. The
service-written tabs (HR's) log through their services, each tested there; they are not read here."""
import uuid
from datetime import date, time, timedelta
from decimal import Decimal
from importlib import import_module
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.postgres.fields import ArrayField
from django.db import models, transaction
from django.test import Client, RequestFactory, TestCase, override_settings
from django.utils import translation

from core.crud import ENTRY_KEY, Resource, tab_fields
from core.recorded_fixtures import _first_record
from core.test_world import MOMENT, harvest_ops_world, health_ops_world, world
from core.testing import FrozenClock

NOTHING, COLUMNS, LABEL = 'writes nothing', 'turned into columns', 'logged under its label'
# {(tab, field): (what becomes of it, the columns it is turned into, why)}: a field a tab's form draws that is not a
# column the form saves. COLUMNS: one of them changed must change the log; LABEL: the log has the field's own label.
FORM_ONLY = {
    ('EquipmentResource', 'category'): (NOTHING, (), 'it narrows the types offered; the type is the column'),
    ('EquipmentResource', 'systems'): (LABEL, (), 'saved as the equipment’s system links, logged as one line'),
    ('HandlingRuleResource', 'fasting_amount'): (COLUMNS, ('min_fasting_hours', 'min_fasting_degree_days'),
                                                 'an amount in the unit chosen, stored as hours or degree-days'),
    ('HandlingRuleResource', 'fasting_unit'): (COLUMNS, ('min_fasting_hours', 'min_fasting_degree_days'),
                                               'the unit of the amount, stored as hours or degree-days'),
    ('TaskResource', 'site'): (NOTHING, (), 'it narrows the places offered; the place is the column'),
    ('TaskResource', 'location'): (COLUMNS, ('site', 'production_department', 'system', 'unit', 'equipment'),
                                   'the place, stored in the link of its kind (Task.set_place)'),
    ('TaskSeriesResource', 'site'): (NOTHING, (), 'it narrows the places offered; the place is the column'),
    ('TaskSeriesResource', 'location'): (COLUMNS, ('site', 'production_department', 'system', 'unit', 'equipment'),
                                         'the place, stored in the link of its kind (TaskSeries.set_place)'),
    ('UserResource', 'language'): (LABEL, (), 'kept on the person’s profile (core.language)'),
}


def changed_specification(record, name):
    """A field of an equipment type's specifications (`spec__<type>__<key>`, core.schema) changed alone: its key in the
    record's specifications column cleared, or given a value when it had none."""
    key = name.rsplit('__', 1)[1]
    specifications = dict(record.specifications or {})
    if specifications.get(key) is not None:
        del specifications[key]
    else:
        specifications[key] = 'guard'
    record.specifications = specifications


# {(tab, the fields' name prefix): (how one is changed on a record, why)}: the fields a form draws per record from data
# (an equipment type's specifications), each saved into one column.
FORM_ONLY_FAMILIES = {
    ('EquipmentResource', 'spec__'): (changed_specification, 'the type’s specifications, saved in its specifications '
                                                             'column and logged each under its own label'),
}
# {(tab, column): why}: a column the form saves that the log shows through another value.
SHOWN_OTHERWISE = {
    ('TankResource', 'stated_volume_m3'): 'a shape of its own has its volume entered: the volume (a column the database '
                                          'works out from it, logged) shows it, so it is not logged twice',
}
# {(row list, field): (the columns of the row it is written into, why)}: a field a row list's form draws that is not a
# column of the row (RowList.values writes it).
ROW_FORM_ONLY = {
    ('ReorderLevels', 'product'): (('item',), 'the product chosen (a feed or a medicine), stored as its item of the store '
                                              '(ReorderLevels.values)'),
}


def rows_record(tab, rows):
    """The first record of the tab, by its words, that has rows in the row list `rows`; None when none has."""
    records = sorted(tab.queryset(), key=lambda record: (str(record), str(record.pk)))
    return next((record for record in records if rows.applies_to(record) and rows.rows(record).exists()), None)


def seed_value(field):
    """(the attribute to set, a first value of `field`) for a row made in memory only: a row list the test world has no
    row of (a report's answers) is read on one."""
    if isinstance(field, models.ForeignKey):
        found = field.related_model._base_manager.order_by('pk').first()
        if found is None:
            raise Unchangeable(f'no {field.related_model._meta.verbose_name} in the test world')
        return field.name, found
    if field.choices:
        return field.attname, next(value for value, _label in field.flatchoices if value not in ('', None))
    if isinstance(field, models.BooleanField):
        return field.attname, False
    if isinstance(field, (models.CharField, models.TextField)):
        return field.attname, 'Test'
    if isinstance(field, models.DecimalField):
        return field.attname, Decimal(1)
    if isinstance(field, (models.IntegerField, models.FloatField)):
        return field.attname, 1
    if isinstance(field, models.DateTimeField):
        return field.attname, MOMENT
    if isinstance(field, models.DateField):
        return field.attname, date(2026, 1, 1)
    if isinstance(field, models.TimeField):
        return field.attname, time(6, 0)
    raise Unchangeable(f'a {type(field).__name__}')


def row_columns(rows, name):
    """The columns of the row a row list's form field `name` is written into: its own, or those declared here."""
    if (rows.__name__, name) in ROW_FORM_ONLY:
        return [rows.formset.model._meta.get_field(column) for column in ROW_FORM_ONLY[(rows.__name__, name)][0]]
    return [rows.formset.model._meta.get_field(name)]


def row_fields(rows):
    """The fields a row list's form saves (an inline formset adds the link to the parent, which is not one)."""
    return [name for name in rows.formset.form._meta.fields if name != rows.formset.fk.name]


class Unchangeable(Exception):
    """No other value of a field could be made for the check."""


def other_value(record, field):
    """(the attribute to set, a value of `field` other than the record's): one the log must show as a change."""
    current = getattr(record, field.attname)
    if isinstance(field, models.ForeignKey):
        shown = str(getattr(record, field.name)) if current is not None else None
        others = field.related_model._base_manager.order_by('pk')
        for candidate in (others.exclude(pk=current) if current is not None else others)[:50]:
            if str(candidate) != shown:
                return field.name, candidate
        if field.null and current is not None:
            return field.name, None
        # The test world has no other: a stand-in, never saved (the log is read off the record in memory).
        stand_in = field.related_model()
        try:
            if str(stand_in) != shown:
                return field.name, stand_in
        except Exception:       # a name the stand-in cannot give
            pass
        raise Unchangeable(f'no other {field.related_model._meta.verbose_name} to point at')
    if field.choices:
        values = [value for value, _label in field.flatchoices if value != current and value not in ('', None)]
        if values:
            return field.attname, values[0]
        if field.blank and current not in ('', None):
            return field.attname, None if field.null else ''
        if isinstance(current, str):        # one choice only: a value outside them, which the log writes as it is
            return field.attname, f'{current}Z'
        raise Unchangeable('no other choice')
    if isinstance(field, ArrayField):
        current = list(current or [])
        options = [value for value, _label in field.base_field.flatchoices if value not in current] \
            if field.base_field.choices else []
        if options:
            return field.attname, [*current, options[0]]
        if current:
            return field.attname, current[1:]
        raise Unchangeable('an empty list of free values')
    if isinstance(field, models.BooleanField):
        return field.attname, not current
    if isinstance(field, models.EmailField):
        return field.attname, f'other.{current}' if current else 'other@example.com'
    if isinstance(field, (models.CharField, models.TextField)):
        return field.attname, f'{current}Z' if current else 'Z'
    if isinstance(field, models.DecimalField):
        return field.attname, (current or Decimal(0)) + 1
    if isinstance(field, (models.IntegerField, models.FloatField)):
        return field.attname, (current or 0) + 1
    if isinstance(field, models.DateTimeField):
        return field.attname, (current or MOMENT) + timedelta(hours=1)
    if isinstance(field, models.DateField):
        return field.attname, (current or date(2026, 1, 1)) + timedelta(days=1)
    if isinstance(field, models.TimeField):
        return field.attname, time(5, 17) if current != time(5, 17) else time(6, 17)
    if isinstance(field, models.DurationField):
        return field.attname, (current or timedelta()) + timedelta(hours=1)
    if isinstance(field, models.JSONField):
        if isinstance(current, list) and current:
            return field.attname, current[:-1]
        if isinstance(current, dict) and current:
            return field.attname, {key: value for key, value in current.items() if key != list(current)[-1]}
        return field.attname, {'guard': 1} if current != {'guard': 1} else ['guard']
    if isinstance(field, models.FileField):
        return field.attname, 'guard/another-file.pdf'
    if isinstance(field, models.UUIDField):
        return field.attname, uuid.uuid4()
    raise Unchangeable(f'a {type(field).__name__}')


def logged_by_default(tab):
    """The fields a tab that logs by the default rule logs (Resource.snapshot: every field its form's tabs name, each
    read off the record); None for a tab that writes its own."""
    if getattr(tab.snapshot, '__func__', None) is not Resource.snapshot.__func__:
        return None
    return set(tab_fields(tab.form_class.tabs))


def saved_columns(form):
    """The columns the form saves: its Meta.fields that are fields of the model (a many-to-many one too)."""
    model = form._meta.model
    columns = {field.name: field for field in model._meta.get_fields()
               if (field.concrete and not field.auto_created) or (field.many_to_many and not field.auto_created)}
    return {name: columns[name] for name in form._meta.fields or () if name in columns and name != 'version'}


@override_settings(ALLOWED_HOSTS=['localhost', 'testserver'])
class LoggedFieldsTests(FrozenClock, TestCase):
    NOW = MOMENT
    maxDiff = None              # every finding is named in full

    @classmethod
    def setUpTestData(cls):
        import_module(settings.ROOT_URLCONF)        # declares every resource
        cls.admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        with translation.override('en'):
            world(cls.admin, Client())
            health_ops_world(cls.admin)
            harvest_ops_world(cls.admin)

    def request(self):
        made = RequestFactory().get('/')
        made.user, made.session = self.admin, {}
        return made

    def changes_the_log(self, tab, record, field, change=None):
        """Whether the tab's log shows `field` of `record` changed alone (by `change(row)` when given); Unchangeable when
        it cannot be changed here."""
        def fresh():
            return tab.queryset().get(pk=record.pk)
        before = tab.recorded(fresh())
        if change is not None:
            row = fresh()
            change(row)
            return tab.recorded(row) != before
        if field.many_to_many:
            with transaction.atomic():
                row = fresh()
                links = getattr(row, field.name)
                present = list(links.all())
                if present:
                    links.remove(present[0])
                else:
                    other = field.related_model._base_manager.order_by('pk').first()
                    if other is None:
                        raise Unchangeable(f'no {field.related_model._meta.verbose_name} to link')
                    links.add(other)
                after = tab.recorded(fresh())
                transaction.set_rollback(True)
            return after != before
        row = fresh()
        name, value = other_value(row, field)
        setattr(row, name, value)
        return tab.recorded(row) != before

    def check(self, tab, record, found, declared):
        """Reads one tab: its form on `record`, every column it saves, every other field it draws."""
        form = tab.form(self.request(), instance=record)
        columns = saved_columns(form)
        for name, field in columns.items():
            if (tab.__name__, name) in SHOWN_OTHERWISE:
                declared.add((tab.__name__, name))
                continue
            try:
                if not self.changes_the_log(tab, record, field):
                    found['left out of the log'].append(f'{tab.__name__}.{name}')
            except Unchangeable as reason:
                if name not in (logged_by_default(tab) or ()):      # else the default rule reads it: logged
                    found['not checked'].append(f'{tab.__name__}.{name}: {reason}')
        for name in tab_fields(form.tabs):
            if name not in form.fields or name in columns or name in ('version', ENTRY_KEY):
                continue
            family = next(((key, value) for key, value in FORM_ONLY_FAMILIES.items()
                           if key[0] == tab.__name__ and name.startswith(key[1])), None)
            if family is not None:
                declared.add(family[0])
                if not self.changes_the_log(tab, record, None, lambda row: family[1][0](row, name)):
                    found['left out of the log'].append(f'{tab.__name__}.{name}')
                continue
            if (tab.__name__, name) not in FORM_ONLY:
                if not form.fields[name].disabled:        # a disabled field the form does not save is only shown
                    found['drawn, not saved, not declared here'].append(f'{tab.__name__}.{name}')
                continue
            declared.add((tab.__name__, name))
            what, into, _why = FORM_ONLY[(tab.__name__, name)]
            if what == LABEL and str(form.fields[name].label) not in tab.recorded(record):
                found['left out of the log'].append(f'{tab.__name__}.{name} (its label)')
            elif what == COLUMNS:
                changed = []
                for column in into:
                    try:
                        changed.append(self.changes_the_log(tab, record, record._meta.get_field(column)))
                    except Unchangeable:
                        pass
                if not any(changed):
                    found['left out of the log'].append(f'{tab.__name__}.{name} (as {", ".join(into)})')

    def test_every_column_a_form_saves_is_in_its_tabs_log(self):
        kinds = ('left out of the log', 'not checked', 'drawn, not saved, not declared here', 'tabs without a record',
                 'could not be read', 'declared here, not found')
        found = {kind: [] for kind in kinds}
        declared = set()
        with translation.override('en'):
            for tab in Resource.registry:
                if tab.form_class is None or tab.service_writes:
                    continue
                record = _first_record(tab)
                if record is None:
                    # The default snapshot logs the fields its form's tabs name (Resource.snapshot): read without a
                    # record. A tab that writes its own is read only on a record: the test world must have one.
                    logged = logged_by_default(tab)
                    if logged is None:
                        found['tabs without a record'].append(tab.__name__)
                        continue
                    found['left out of the log'] += [f'{tab.__name__}.{name}' for name in saved_columns(tab.form_class)
                                                     if name not in logged and (tab.__name__, name) not in SHOWN_OTHERWISE]
                    continue
                try:
                    with transaction.atomic():
                        self.check(tab, record, found, declared)
                except Exception as error:      # every tab is read, whatever one of them does
                    found['could not be read'].append(f'{tab.__name__}: {type(error).__name__}: {error}')
        found['declared here, not found'] = sorted(
            f'{tab}.{name}' for tab, name in {*FORM_ONLY, *SHOWN_OTHERWISE, *FORM_ONLY_FAMILIES} - declared)
        self.assertEqual(found, {kind: [] for kind in kinds})

    def members(self, rows, record):
        """The rows of `record` in a fixed order, fresh; when the test world has none, one row made in memory only, every
        field its form saves given a first value (Unchangeable when one cannot be)."""
        if record is not None:
            found = sorted(rows.rows(record), key=lambda row: str(row.pk))
            if found:
                return found
        made = rows.formset.model()
        for name in row_fields(rows):
            for column in row_columns(rows, name):
                attribute, value = seed_value(column)
                setattr(made, attribute, value)
        return [made]

    @staticmethod
    def logged(rows, record, members):
        """What the row list's log keeps of `record` (its `summary`, one value of the record's entry) with `members` as its
        rows."""
        with mock.patch.object(rows, 'rows', staticmethod(lambda obj: members)):
            return rows.summary(record, members)

    def row_changes_the_log(self, rows, record, column):
        """Whether the row list's log shows `column` of the first row changed alone; Unchangeable when it cannot be
        changed here."""
        before = self.logged(rows, record, self.members(rows, record))
        members = self.members(rows, record)
        try:
            name, value = other_value(members[0], column)
        except Unchangeable:
            # a link the test world has no other record for (one treatment): logged when the record it points at is
            # named in what the log keeps, so another one would be
            linked = getattr(members[0], column.name) if isinstance(column, models.ForeignKey) else None
            if linked is not None and str(linked) in str(before):
                return True
            raise
        setattr(members[0], name, value)
        return self.logged(rows, record, members) != before

    def test_every_column_a_row_list_saves_is_in_its_log(self):
        kinds = ('left out of the log', 'not checked', 'could not be read', 'declared here, not found')
        found = {kind: [] for kind in kinds}
        declared = set()
        with translation.override('en'):
            for tab in Resource.registry:
                for rows in tab.row_lists:
                    record = rows_record(tab, rows)
                    try:
                        with transaction.atomic():
                            for name in row_fields(rows):
                                if (rows.__name__, name) in ROW_FORM_ONLY:
                                    declared.add((rows.__name__, name))
                                changed = []
                                for column in row_columns(rows, name):
                                    try:
                                        changed.append(self.row_changes_the_log(rows, record, column))
                                    except Unchangeable as reason:
                                        found['not checked'].append(f'{rows.__name__}.{name}: {reason}')
                                if changed and not any(changed):
                                    found['left out of the log'].append(f'{rows.__name__}.{name}')
                    except Exception as error:      # every list is read, whatever one of them does
                        found['could not be read'].append(f'{rows.__name__}: {type(error).__name__}: {error}')
        found['declared here, not found'] = sorted(f'{rows}.{name}' for rows, name in set(ROW_FORM_ONLY) - declared)
        self.assertEqual(found, {kind: [] for kind in kinds})
