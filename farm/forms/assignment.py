"""The assignment dialogs of a table assigned to fish (a feeding protocol, a temperature profile: farm/models/
assignment.py), written once: several units at once on create (a row per unit, one group), one row on edit. A table's
own forms (farm/forms/feeding_protocol.py, temperature_profile.py) name their model, their table's field and their
words; the rules are here."""
from datetime import timedelta

from django import forms
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.utils.translation import gettext_lazy as _, ngettext

from core.crud import TabbedForm
from core.widgets import DayInput

from ..feeding import assignments
from ..models import Batch, StockMovement, Tank
from ..models.assignment import ProtocolStatus
from ..stock.dates import earliest, local_today, too_old


class UnitChoices(forms.ModelMultipleChoiceField):
    def label_from_instance(self, unit):
        place = unit.production_department.name
        if unit.production_department.site:
            place = f'{place} · {unit.production_department.site.name}'
        return f'{unit.code} · {unit.name} · {place}'


class BatchChoice(forms.ModelChoiceField):
    def label_from_instance(self, batch):
        return f'{batch.code} · {batch.species}' + (f' · {batch.name}' if batch.name else '')


class SubjectChoice(forms.ModelChoiceField):
    """A protocol or a profile, with its species."""

    def label_from_instance(self, subject):
        return f'{subject.name} · {subject.species}'


def batches_in_stock():
    """The live batches with fish now (farm.stock.read.present), the ones a table can be assigned to, but those the
    person looking reads only in units whose fish data they may not (a trial's tank they hold the water of: its batch's
    code and name never reach them, and no row is written for it, REVIEW-1 L10)."""
    from types import SimpleNamespace

    from core import sealing

    from ..stock import read
    ids = read.present('batch_id').values('batch_id')
    if any(sealing.reach().hidden.values()):
        rows = [(row['unit_id'], row['batch_id']) for row in read.fish_now('unit_id', 'batch_id')]
        hidden = read.withheld([SimpleNamespace(pk=unit_id) for unit_id in {unit_id for unit_id, _batch_id in rows}])
        ids = {batch_id for unit_id, batch_id in rows if unit_id not in hidden}
    return Batch.objects.filter(pk__in=ids).select_related('species').order_by('-input_date', '-code')


def within_window(day, stored=None, units=()):
    """A first day changed or new is at most the correction window back, as every daily record (farm/stock/dates.py):
    the days before are history. Counted on the clock of each of `units`' sites (6-G4: the units chosen, a batch's
    units, `assignments.places`), the company's without any."""
    if day != stored and day < max((earliest(unit) for unit in units), default=earliest()):
        raise ValidationError(too_old(_('An assignment can start at most %(days)d days back.')))
    return day


def new_tabs(subject):
    return [('assignment', _('Assignment'), [subject, 'units', 'batch', 'valid_from', 'valid_until', 'notes'])]


def edit_tabs(subject):
    return [('assignment', _('Assignment'), list(assignments.fields_of(subject)))]


HELP = {
    'valid_from': _('The first day it feeds by, on the site’s clock.'),
    'valid_until': _('Optional: the last day. Empty: until it is ended.'),
}
WITHHELD_HELP = {
    'valid_from': _('Not shown to you. It stays as it is: the last day can be set.'),
    'valid_until': _('Not shown to you: the row has ended. Assign another from a later day.'),
}
WIDGETS = {'valid_from': DayInput(), 'valid_until': DayInput(), 'notes': forms.Textarea(attrs={'rows': 2})}


def _subject_model(model):
    return model._meta.get_field(model.SUBJECT).related_model


class NewAssignmentBase(TabbedForm):
    """Assigns an active table: to units (one or more: a row each), to a whole batch (one row, which follows the batch
    through transfers and splits), or to a batch in chosen units (a row per unit). The units and the batch chosen say
    which; the rows are written together, with one group (TargetedAssignment.group_id). A subclass sets Meta.model, its
    table's field first in Meta.fields, `tabs`, `select_label` and `units_help`."""

    select_label = ''
    units_help = ''
    units = UnitChoices(label=_('Units'), queryset=Tank.objects.none(), required=False,
                        widget=forms.CheckboxSelectMultiple)

    class Meta:
        fields = ['batch', 'valid_from', 'valid_until', 'notes']
        field_classes = {'batch': BatchChoice}
        widgets = WIDGETS

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        subject = self._meta.model.SUBJECT
        self.fields[subject].queryset = (_subject_model(self._meta.model).objects
                                         .filter(status=ProtocolStatus.ACTIVE).select_related('species')
                                         .order_by('name'))
        self.fields[subject].empty_label = self.select_label
        self.fields['units'].help_text = self.units_help
        self.fields['units'].queryset = (Tank.objects.select_related('production_department__site')
                                         .order_by('code'))
        self.fields['batch'].queryset = batches_in_stock()
        self.fields['batch'].empty_label = _('No batch')
        self.fields['valid_from'].initial = local_today()
        self.rows = []
        self.unvisited = []

    def _check_conditional_constraints(self, cleaned):
        """The form's own record is not one of the rows it writes (a row per unit chosen): each row is checked
        against the constraints in clean()."""

    def clean(self):
        cleaned = super().clean()
        if self.errors:
            return cleaned
        units, batch = list(cleaned.get('units') or []), cleaned.get('batch')
        if not units and batch is None:
            self.add_error('units', _('Choose units, a batch, or a batch and units.'))
            return cleaned
        try:
            # on the clocks of the units chosen, or of the batch's (6-G4): known only once both are cleaned
            within_window(cleaned['valid_from'], units=units or assignments.places(None, batch))
        except ValidationError as error:
            self.add_error('valid_from', error)
            return cleaned
        self.rows, errors = assignments.rows(cleaned[self._meta.model.SUBJECT], units, batch, cleaned['valid_from'],
                                             cleaned.get('valid_until'), cleaned.get('notes', ''))
        for error in errors:
            # What concerns a field the form shows is said once by the form's own check of the record; what concerns a
            # unit (the fish in it are of another species, 6-G2: the message names the unit) is said on the units; what
            # concerns the row as a whole (another table on those days) is said per unit.
            if error.field == 'unit' and error.unit is not None:
                self.add_error('units', error.message)
                continue
            if error.field != NON_FIELD_ERRORS:
                continue
            if error.unit is not None:
                self.add_error('units', f'{error.unit.code}: {error.message}')
            else:
                self.add_error('batch', error.message)
        if batch is not None:
            visited = set(StockMovement.objects.filter(batch=batch, operation__is_deleted=False)
                          .values_list('unit_id', flat=True))
            self.unvisited = [unit for unit in units if unit.pk not in visited]
        return cleaned

    def notices(self):
        """What to tell after saving: units the batch has not been in yet (planning a move is allowed)."""
        if not self.unvisited:
            return []
        batch = self.cleaned_data['batch']
        return [ngettext('%(batch)s has not been in %(units)s yet: the row applies once it is.',
                         '%(batch)s has not been in %(units)s yet: the rows apply once it is.', len(self.unvisited))
                % {'batch': batch.code, 'units': ', '.join(unit.code for unit in self.unvisited)}]


class AssignmentBase(TabbedForm):
    """One assignment row. Its unit and batch are chosen once. Before its first day everything else may change; from
    then on only its last day and notes (the days it applied to keep their table), and its last day is yesterday at the
    earliest (ending it today still applies today). A subclass sets Meta.model, Meta.fields and `tabs`; the
    message for a last day too early is its model's KEPT."""

    fixed_after_creation = ('unit', 'batch')

    class Meta:
        field_classes = {'batch': BatchChoice}
        widgets = WIDGETS
        help_texts = HELP

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        stored, subject = self.instance, self._meta.model.SUBJECT
        self.today = stored.today()
        model = _subject_model(self._meta.model)
        tables = model.objects.filter(status=ProtocolStatus.ACTIVE)
        if stored.subject_id:
            tables = tables | model.objects.filter(pk=stored.subject_id)
        self.fields[subject].queryset = tables.select_related('species').order_by('name')
        self.fields['batch'].queryset = Batch.all_objects.select_related('species')
        self.fields['unit'].queryset = Tank.all_objects.all()
        self.started = stored.pk is not None and stored.valid_from <= self.today
        if self.started:
            for name in (subject, 'valid_from'):
                self.fields[name].disabled = True
                self.fields[name].help_text = _('Fixed: the row has started. End it and add another to change it.')
        for name in stored.withheld:
            # a day that is not for the person (core.sealing.withheld_days) is said in words, here and on the read page, and
            # is kept as it is
            self.fields[name] = forms.CharField(label=self.fields[name].label, disabled=True, required=False,
                                                help_text=WITHHELD_HELP[name])
            self.initial[name] = stored.said(name)

    def clean_valid_until(self):
        until = self.cleaned_data.get('valid_until')
        stored = self.instance.valid_until
        if 'valid_until' in self.instance.withheld:
            return stored
        if self.started and until != stored and until is not None and until < self.today - timedelta(days=1):
            raise ValidationError(str(self._meta.model.KEPT))
        if until != stored and until is not None and assignments.days_withheld([self.instance.unit_id], until, stored):
            raise ValidationError(assignments.WITHHELD)
        return until

    def clean_valid_from(self):
        if 'valid_from' in self.instance.withheld:
            return self.instance.valid_from
        return within_window(self.cleaned_data['valid_from'], self.instance.valid_from,
                             assignments.places(self.instance.unit, self.instance.batch))
