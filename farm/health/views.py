"""Operations › Treatments and Operations › Sea-lice counts: read pages with their dialogs, as Feeding records
is (farm/feeding/views.py): each dialog renders in the shared dialog or as a page, posts to itself, shows the
server's reasons on their fields (422) and goes back where it was opened (`next`). The health events are a tab
(farm/resources/health_event.py); their void is here. A unit's drawer on Production units shows its health
(`drawer`) and every row the withdrawal line (`unit_withdrawals`).

Who may do what (config/access.py): reading a page needs view on its records, recording add, voiding delete;
a treatment's last day is changed, and a floor under a withdrawal lifted, with change. The buttons a person cannot use are not shown, and the views
refuse them too. The withdrawal line is shown to everyone who sees the units: it is food safety."""
from datetime import timedelta
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import permission_required
from django.core.exceptions import ValidationError
from django.db.models import Case, Q, Value, When
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _, ngettext
from django.views.decorators.http import require_GET

from core import already, dialogs, navigation, query, sendfile, uploads
from core.crud import done, render_page
from core.dates import read_day
from core.ui import is_next
from core.platform import unknown_withdrawal_days

from .. import recording, words
from ..forms.health import (
    FloorLiftForm, LastDayForm, LiceCountForm, PaperworkForm, PrescriptionCopyForm, TreatmentEffectForm, TreatmentForm, WithdrawalCaseForm,
)
from ..forms.stock import VoidForm
from ..handling import passed
from ..handling.withdrawal import harvest_from
from ..models import Batch, HealthEvent, LiceCount, Medicine, PrescriptionCopy, Site, StockOperation, Tank, Treatment, WithdrawalFloor
from ..models.health import PLANNED_DAYS, MedicineKind, MedicineSource
from ..stock import read as stock_read, views as stock_views
from ..stock.dates import earliest, earliest_today, local_today, shown_date
from ..stock.services import AlreadyRecorded
from ..templatetags.health import held_until
from ..water import degree_days
from . import (cases, courses, dose, effect, followed, lice, lice_due, notices, pages, prescriptions, read, services, sign, store,
               withdrawal)

TREATMENTS, COUNTS, EVENTS = services.TREATMENTS, services.COUNTS, services.EVENTS
PAGE_SIZE = 50
LICE_WEEKS = 12        # the weeks of site averages the lice page shows
UNDER_WITHDRAWAL, VACCINATIONS, LAST_DAY, FLOOR, EFFECT, PLANNED = (
    'withdrawal', 'vaccinations', 'last-day', 'floor', 'effect', 'planned')


def _context(perm, **extra):
    place = navigation.place(perm)
    return {'title': place.entry.label, 'eyebrow': f'{place.section.label} · {place.group.label}', **extra}


def _back(request, default):
    """Where a dialog goes back to: the page it was opened from (`next`, a local address), else `default`."""
    target = request.GET.get('next', '')
    if target.startswith('/') and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
        return target
    return default


def _page(request, template, context, props):
    """The classic page, or in the new look (core.ui.is_next) the shared list page with the props of farm/health/pages.py
    (`props`: their builder, given the request and the classic page's context)."""
    if is_next(request):
        return render_page(request, 'crud/list_next.html', {**context, 'group': context['eyebrow'],
                                                            'props': props(request, context)})
    return render_page(request, template, context)


def dialog_url(name, back, unit=None, args=()):
    """A dialog's address that comes back to `back` (and chooses `unit`)."""
    kept = {'next': back, **({'unit': str(unit.pk)} if unit is not None else {})}
    return f'{reverse(name, args=args)}?{urlencode(kept)}'


def _units_with_fish(site=None, production=False):
    """The live units a sea-lice count can be recorded for, and a treatment as any other record (of `site` when given), in code order: those
    holding fish now, and those whose fish left on a day that may still be dated (inside the correction window:
    farm.stock.read.left_within, flow fault S-04: a course given before the harvest that emptied the unit must still be
    enterable, or the harvest inside its withdrawal is never found). The service checks the fish on the record's own
    day. With `production`, units of production fish (a cage of cleaner fish alone is not counted for lice: the count is
    of the salmonids)."""
    units = Tank.objects.select_related('production_department__site').order_by('code')
    if site is not None:
        units = units.filter(production_department__site=site)
    units = list(units)
    stock = stock_read.stock_of(units)
    held = {pk for pk, unit_stock in stock.items() if unit_stock.count > 0 or not production}
    held |= set(stock_read.left_within([unit for unit in units if unit.pk not in held], earliest, production))
    return Tank.objects.filter(pk__in=held).select_related('production_department__site').order_by('code')


def _treatable_units(site=None):
    """The units a treatment can be recorded for: those of `_units_with_fish`, then every other live one that ever had fish (`gone`),
    since a treatment is recorded however late it is entered (farm.health.late)."""
    near = _units_with_fish(site)
    once = stock_read.ever_stocked()
    units = Tank.objects.filter(Q(pk__in=near.values('pk')) | Q(pk__in=once))
    if site is not None:
        units = units.filter(production_department__site=site)
    return units.annotate(gone=Case(When(pk__in=near.values('pk'), then=Value(False)), default=Value(True))).select_related(
        'production_department__site').order_by('gone', 'code')


def _chosen_unit(request):
    chosen = request.GET.get('unit', '')
    return Tank.objects.select_related('production_department__site').filter(pk=chosen).first() \
        if stock_views._is_uuid(chosen) else None


# ---- treatments ---------------------------------------------------------------------------------------
TREATMENT_SORTS = {'days': ('start_date', 'end_date')}
TREATMENT_FILTERS = ('site', 'unit', 'batch', 'method', 'medicine', 'from', 'to', 'show', 'voided')


def _filtered_treatments(params, request):
    treatments = Treatment.all_objects.select_related('medicine', 'before_batch', 'vet', 'health_event', 'created_by', 'deleted_by', 'end_confirmed_by')\
        .prefetch_related('units__production_department__site', 'acknowledgements', 'moves__operation', 'moves__unit', 'effects',
                          'prescription_copies')
    if params['voided'] != '1':
        params['voided'] = ''
        treatments = treatments.filter(is_deleted=False)
    everything = treatments
    choices = {
        # Through the treatments the person may see (core.sealing), never a join that reaches a sealed one.
        'site': Site.objects.filter(pk__in=Treatment.objects.values('units__production_department__site'))
        .order_by('name'),
        'unit': Tank.all_objects.filter(pk__in=Treatment.objects.values('units')).order_by('code'),
        'medicine': Medicine.all_objects.filter(pk__in=Treatment.objects.values('medicine')).order_by('name'),
        'batch': Batch.objects.order_by('-input_date', '-code'),
        'method': Treatment.Method.choices,
    }
    chosen = query.chosen(params, choices, {'site': Site.all_objects, 'unit': Tank.all_objects, 'medicine': Medicine.all_objects,
                                            'batch': Batch.all_objects})
    for key, lookup in (('site', 'units__production_department__site'), ('unit', 'units'), ('medicine', 'medicine')):
        if chosen[key] is not None and key == 'unit':
            # one whose fish were moved there in the middle of it too: the unit's health part says it (farm/health/courses.py)
            came = [each.treatment.pk for each in courses.brought([chosen[key]])[chosen[key].pk]]
            treatments = treatments.filter(Q(pk__in=came) | Q(units=chosen[key])).distinct()
        elif chosen[key] is not None:
            treatments = treatments.filter(**{lookup: chosen[key]}).distinct()
    if params['method'] in Treatment.Method.values:
        treatments = treatments.filter(method=params['method'])
    else:
        params['method'] = ''
    for key, lookup in (('from', 'end_date__gte'), ('to', 'start_date__lte')):
        day = read_day(params[key], request)
        params[key] = day or ''          # a date: the input shows it as the language writes it
        if day:
            treatments = treatments.filter(**{lookup: day})
    if params['show'] == VACCINATIONS:
        treatments = treatments.filter(medicine__kind=MedicineKind.VACCINE)
    elif params['show'] == LAST_DAY:
        treatments = treatments.filter(pk__in=[treatment.pk for treatment in read.last_days_open()])
    elif params['show'] == PLANNED:
        treatments = treatments.filter(pk__in=[treatment.pk for treatment in read.begins_by(local_today() + timedelta(days=PLANNED_DAYS + 1))])
    elif params['show'] == EFFECT:
        treatments = treatments.filter(pk__in=[treatment.pk for treatment in effect.waiting()])
    elif params['show'] == FLOOR:
        treatments = treatments.filter(pk__in={floor.treatment_id for floor in withdrawal.holding_floors()})
    elif params['show'] != UNDER_WITHDRAWAL:
        params['show'] = ''
    batch = chosen['batch']
    if batch is not None or params['show'] == UNDER_WITHDRAWAL:
        candidates = list(treatments)
        rows = withdrawal.of_treatments(candidates)
        keep = [treatment.pk for treatment in candidates
                if (batch is None or any(part.batch.pk == batch.pk for part in rows[treatment.pk]))
                # held today: on today of the site the fish are on (withdrawal.of_treatments)
                and (params['show'] != UNDER_WITHDRAWAL or any(part.held for part in rows[treatment.pk]))]
        treatments = treatments.filter(pk__in=keep)
    return treatments, choices, everything


def source_said(treatment, takings=None):
    """Where a treatment's medicine came from, as the Treatments list says it (plan/medicine-stock/SPEC.md 4.5): what a
    store treatment took (`takings`: its farm.health.store.Taking list, None when the store's records are not
    available) or that it took nothing yet; who supplied a medicine brought for it, with its lots and document; in
    medicated feed; not recorded; '' for a treatment without a medicine."""
    if treatment.medicine_id is None or treatment.before_batch_id is not None:
        return ''
    source = treatment.medicine_source
    if source == MedicineSource.OUTSIDE:
        parts = [_('Brought by %(supplier)s') % {'supplier': treatment.outside_supplier.name}
                 if treatment.outside_supplier_id else _('Brought; supplier not recorded')]
        if treatment.outside_lots:
            parts.append(_('lots: %(lots)s') % {'lots': treatment.outside_lots})
        if treatment.outside_reference:
            parts.append(_('document %(reference)s') % {'reference': treatment.outside_reference})
        return '; '.join(parts)
    if source == MedicineSource.MEDICATED_FEED:
        return _('In medicated feed')
    if source == MedicineSource.STORE:
        if takings is None:
            return _('The store’s records are not available.')
        if not takings:
            return _('Not taken from the store yet')
        shown, unit, said = services.taken_said(takings, _('lot %(lot)s (%(location)s, %(date)s)'))
        return _('%(amount)s %(unit)s from the store: %(takings)s') % {'amount': shown, 'unit': unit, 'takings': said}
    return _('Where the medicine came from was not recorded')


@permission_required(TREATMENTS['view'], raise_exception=True)
def treatments(request):
    """Operations › Treatments: every treatment, newest first, with the batches it reached and the withdrawal
    it puts on each, filtered in the address."""
    params = {key: request.GET.get(key, '').strip() for key in TREATMENT_FILTERS}
    found, choices, everything = _filtered_treatments(params, request)
    sorting = query.Sorting(request, TREATMENT_SORTS)
    page = query.paged(sorting.applied(found), PAGE_SIZE, request.GET.get('page'))
    rows = list(page.object_list)
    batches = withdrawal.of_treatments(rows)
    # what of them the person may read, asked once for the page (each row's words are `describe`'s: 12c-G2)
    withdrawal.withheld([part.withdrawal for parts in batches.values() for part in parts if part.withdrawal])
    here = request.get_full_path()
    can_void, can_change = request.user.has_perm(TREATMENTS['delete']), request.user.has_perm(TREATMENTS['change'])
    can_add, again = request.user.has_perm(TREATMENTS['add']), set(read.entered_again(row.pk for row in rows if row.is_deleted))
    kept = {key: value for key, value in params.items() if value}

    try:
        taken = store.provider().draws_of([treatment.pk for treatment in rows
                                           if treatment.medicine_source == MedicineSource.STORE])
    except store.StoreUnavailable:
        taken = None
    can_take = store.provider().may_take(request.user)          # the store's one rule (SPEC 8.1)
    # what was gone past with each, with the values shown then, and the floors under its withdrawals (XCK-7)
    past = passed.facts_by((ack for treatment in rows for ack in treatment.acknowledgements.all()), 'treatment_id')
    floors = withdrawal.floors_said(rows)

    def lift_urls(treatment):
        """[(the batch's code, the dialog that lifts its floor)] of a live treatment's floors that still hold somebody, for a
        person with Treatments: Edit."""
        if not can_change or treatment.is_deleted or treatment.pk not in floors:
            return []
        today = earliest_today(treatment.units.all())
        return [(floor.batch.code, dialog_url('farm:floor_lift', here, args=[floor.pk]))
                for floor, _said in floors[treatment.pk] if floor.holds_on(today)]

    def take_url(treatment):
        """Take from the store, on a live treatment whose medicine comes from the store, for a person who records in the
        store (SPEC 4.1)."""
        if not can_take or treatment.is_deleted or treatment.medicine_source != MedicineSource.STORE:
            return ''
        return dialog_url('inventory:take', here, args=[treatment.pk])

    def paperwork_url(treatment):
        """Complete the paperwork, on a live treatment with details missing, for a person with Treatments: Edit."""
        if not can_change or treatment.is_deleted or not read.missing_paperwork(treatment):
            return ''
        return dialog_url('farm:treatment_paperwork', here, args=[treatment.pk])
    return _page(request, 'farm/treatment_list.html', _context(
        TREATMENTS['view'],
        rows=[{'treatment': treatment, 'batches': batches[treatment.pk], 'running': read.running(treatment) and not courses.planned(treatment),
               'planned': courses.planned(treatment),
               'moves': courses.moves_said(treatment),
               'void_url': dialog_url('farm:treatment_void', here, args=[treatment.pk]) if can_void else '',
               'last_day_url': dialog_url('farm:treatment_last_day', here, args=[treatment.pk])
               if can_change and not treatment.is_deleted and treatment.before_batch_id is None else '',
               'again_url': _again_url(treatment, here)
               if can_add and treatment.is_deleted and treatment.pk not in again else '',
               'last_day_open': read.last_day_open(treatment), 'confirmed': pages.confirmed(treatment),
               'source': source_said(treatment, None if taken is None else taken.get(treatment.pk, [])),
               'not_taken': (treatment.medicine_source == MedicineSource.STORE and taken is not None
                             and not taken.get(treatment.pk)),
               'paperwork_missing': bool(read.missing_paperwork(treatment)),
               'paperwork_url': paperwork_url(treatment), 'take_url': take_url(treatment),
               'effect': effect.said(treatment), 'effect_due': effect.due(treatment),
               'effect_url': dialog_url('farm:treatment_effect', here, args=[treatment.pk])
               if can_change and effect.sayable(treatment) else '',
               'copy_url': dialog_url('farm:treatment_copy', here, args=[treatment.pk])
               if can_change and not treatment.is_deleted and prescriptions.takes_one(treatment) else '',
               'copies': [(copy.file_name, reverse('farm:prescription_file', args=[copy.pk]))
                          for copy in treatment.prescription_copies.all()],
               'past': past.get(treatment.pk, []), 'floors': [said for _floor, said in floors.get(treatment.pk, [])],
               'lift_urls': lift_urls(treatment)}
              for treatment in rows],
        page=page, pager_query=urlencode(kept | sorting.kept), params=params, choices=choices, sorting=sorting,
        there_are=everything.count(), count_line=ngettext('%(count)d treatment', '%(count)d treatments', page.paginator.count) % {
            'count': page.paginator.count},
        filtered=bool({key for key in kept if key != 'voided'}),
        clear_url=reverse('farm:treatments'),
        record_url=dialog_url('farm:treatment_record', here) if request.user.has_perm(TREATMENTS['add']) else '',
        under_withdrawal=UNDER_WITHDRAWAL, vaccinations=VACCINATIONS, last_day=LAST_DAY, by_a_floor=FLOOR, effect=EFFECT, planned=PLANNED,
        # The courses whose unknown end has stopped holding fish (withdrawal rule 8), with what gives each an end.
        unresolved=[withdrawal.unresolved_text(batch, held) for batch, held in withdrawal.unresolved()],
        unknown_days=unknown_withdrawal_days(),
    ), pages.treatments_props)


def _again_url(treatment, back):
    """The dialog that enters a treatment again in its place, corrected, or '' (what fish were given before they came is answered
    in the batch's details)."""
    if treatment.before_batch_id is not None:
        return ''
    return f"{reverse('farm:treatment_record')}?{urlencode({'replaces': str(treatment.pk), 'next': back})}"


def _say_sign(request, treatment):
    """The withdrawal sign of the site after a treatment is saved (LAW-12): that it must stand, and until when."""
    site = treatment.units.select_related('production_department__site').first().production_department.site
    found = sign.of_sites([site]).get(site.pk) if treatment.medicine_id and site is not None else None
    if found is not None and found.down is None:
        messages.warning(request, _('Withdrawal sign at %(site)s: %(said)s') % {'site': site.name, 'said': found.said()})


def _say_dose(request, treatment):
    """What the amount just saved was not compared with, and why (farm.health.dose): said, never asked."""
    unchecked = dose.of(treatment, treatment.amount_value, treatment.amount_unit)[1]
    if unchecked:
        messages.info(request, unchecked)


def _replaced(request):
    """The treatment `?replaces=` names (Correct in its Void dialog, and Enter again of a voided one), not entered again yet, or None: a
    live one only for whoever may void it."""
    value = request.GET.get('replaces', '')
    if not stock_views._is_uuid(value):
        return None
    treatment = read.enterable_again().select_related('medicine').prefetch_related('units__production_department__site').filter(
        pk=value).first()
    if treatment is None or not (treatment.is_deleted or request.user.has_perm(TREATMENTS['delete'])):
        return None
    return treatment


@permission_required(TREATMENTS['add'], raise_exception=True)
def record_treatment(request):
    """Record treatment: from the list (the units with fish), or from a unit's drawer (that unit ticked, the
    units of its site offered), a past course's units too; or one entered again in place of another, corrected (`?replaces=`)."""
    unit, replaced = _chosen_unit(request), _replaced(request)
    units = _treatable_units(unit.production_department.site if unit is not None and
                             unit.production_department.site else None)
    back = _back(request, reverse('farm:treatments'))
    context = _context(TREATMENTS['view'], heading=_('Correct the treatment') if replaced is not None and not replaced.is_deleted
                       else _('Record treatment'), back_url=back, unit=unit, replaced=replaced)
    if request.method == 'POST':
        form = TreatmentForm(request.POST, units=units, unit=unit, replaced=replaced)
        if form.is_valid():
            try:
                with already.sending(form):
                    treatment = form.save(request.user)
            except AlreadyRecorded as recorded:
                return already.answer(request, recorded, form, back=back, shown_at='farm:treatment_void')
            except ValidationError as error:
                form.add_service_error(error)
            else:
                treated = list(treatment.units.select_related('production_department__site').order_by('code'))
                messages.success(request, ' '.join(filter(None, [
                    _('Treatment recorded: %(what)s in %(units)s from %(start)s to %(end)s.') % {
                        'what': treatment.medicine or treatment.get_method_display(),
                        'units': ', '.join(each.code for each in treated),
                        'start': shown_date(treatment.start_date), 'end': shown_date(treatment.end_date)},
                    stock_views.state_now(request.user, *treated) if len(treated) == 1 else ''])))
                _say_dose(request, treatment)
                _say_sign(request, treatment)
                if treatment.medicine_source == MedicineSource.STORE and store.provider().may_take(request.user):
                    # its medicine is taken from the store next (SPEC 4.1), by whoever may (the store's one rule, SPEC
                    # 8.1): the store's dialog, by its address (the farm never imports the store)
                    take = f"{reverse('inventory:take', args=[treatment.pk])}?{urlencode({'next': back})}"
                    return done(request, take, stay=True)
                return done(request, back)
        return dialogs.page(request, 'farm/treatment_form.html', {**context, 'form': form}, refused=True)
    return dialogs.page(request, 'farm/treatment_form.html', {
        **context, 'form': TreatmentForm(units=units, unit=unit, replaced=replaced)})


@permission_required(TREATMENTS['change'], raise_exception=True)
def change_last_day(request, pk):
    """The last day of a course, changed: it ended earlier, or goes on longer; and, once the last day of a course planned ahead
    has come, whether it was given as planned (the suggestions, A8)."""
    treatment = get_object_or_404(Treatment.objects.select_related('medicine'), pk=pk)
    back = _back(request, reverse('farm:treatments'))
    waits, planned = read.last_day_open(treatment), treatment.end_date
    context = _context(TREATMENTS['view'], heading=_('Was it given as planned?') if waits else _('Change the last day'),
                       back_url=back, treatment=treatment, waits=waits, **({'submit': _('Save the last day')} if waits else {}))
    if request.method == 'POST':
        form = LastDayForm(request.POST, treatment=treatment)
        if form.is_valid():
            try:
                form.save(request.user)
            except ValidationError as error:
                form.add_service_error(error)
            else:
                day = form.cleaned_data['end_date']
                messages.success(request, (_('The treatment was given as planned, until %(date)s.') if waits and day == planned
                                           else _('The last day of the treatment is now %(date)s.')) % {'date': shown_date(day)})
                return done(request, back)
        return dialogs.page(request, 'farm/treatment_last_day.html', {**context, 'form': form}, refused=True)
    return dialogs.page(request, 'farm/treatment_last_day.html', {**context, 'form': LastDayForm(treatment=treatment)})


@permission_required(TREATMENTS['change'], raise_exception=True)
def complete_paperwork(request, pk):
    """Complete the paperwork (SPEC 4.7): the details of where the medicine came from that are still missing."""
    treatment = get_object_or_404(Treatment.objects.select_related('medicine'), pk=pk)
    back = _back(request, reverse('farm:treatments'))
    context = _context(TREATMENTS['view'], heading=_('Complete the paperwork'), back_url=back, treatment=treatment)
    if request.method == 'POST':
        form = PaperworkForm(request.POST, treatment=treatment)
        if form.is_valid():
            try:
                treatment = form.save(request.user)
            except ValidationError as error:
                form.add_service_error(error)
            else:
                messages.success(request, _('The paperwork of the treatment of %(date)s is completed.') % {
                    'date': shown_date(treatment.start_date)})
                if form.cleaned_data.get('amount_value') is not None:
                    _say_dose(request, treatment)
                return done(request, back)
        return dialogs.page(request, 'farm/treatment_paperwork.html', {**context, 'form': form}, refused=True)
    return dialogs.page(request, 'farm/treatment_paperwork.html',
                        {**context, 'form': PaperworkForm(treatment=treatment)})


@permission_required(TREATMENTS['delete'], raise_exception=True)
def void_treatment(request, pk):
    """Voids a treatment, with the reason: its withdrawal is lifted."""
    treatment = get_object_or_404(Treatment.objects.select_related('medicine'), pk=pk)
    back = _back(request, reverse('farm:treatments'))
    context = _context(TREATMENTS['view'], heading=_('Void treatment'), back_url=back, treatment=treatment,
                       again_url=_again_url(treatment, back) if request.user.has_perm(TREATMENTS['add']) else '')
    if request.method == 'POST':
        form = VoidForm(request.POST)
        if form.is_valid():
            try:
                services.void_treatment(request.user, treatment, form.cleaned_data['reason'],
                                        withdrawal_ack=form.cleaned_data['withdrawal_ack'])
            except ValidationError as error:
                form.add_service_error(error)
            else:
                messages.success(request, _('Treatment of %(date)s voided.') % {
                    'date': shown_date(treatment.start_date)})
                return done(request, back)
        return dialogs.page(request, 'farm/treatment_void.html', {**context, 'form': form}, refused=True)
    return dialogs.page(request, 'farm/treatment_void.html', {**context, 'form': VoidForm()})


@permission_required(effect.RECORD, raise_exception=True)
def treatment_effect(request, pk):
    """What a treatment did (farm/health/effect.py), beside what the records know of it."""
    treatment = get_object_or_404(Treatment.objects.select_related('medicine').prefetch_related(
        'units__production_department__site', 'moves__operation', 'moves__unit', 'effects'), pk=pk)
    if not effect.sayable(treatment):
        raise Http404
    back = _back(request, reverse('farm:treatments'))
    context = _context(TREATMENTS['view'], heading=str(words.EVALUATE_THE_EFFECT), back_url=back, treatment=treatment, submit=_('Save'),
                       facts=effect.facts(treatment), said=effect.said(treatment), against_lice=effect.against_lice(treatment),
                       units=', '.join(unit.code for unit in treatment.units.all()))
    if request.method == 'POST':
        form = TreatmentEffectForm(request.POST, treatment=treatment)
        if form.is_valid():
            try:
                form.save(request.user)
            except ValidationError as error:
                form.add_service_error(error)
            else:
                messages.success(request, _('The effect of the treatment of %(date)s is saved.') % {'date': shown_date(treatment.start_date)})
                return done(request, back)
        return dialogs.page(request, 'farm/treatment_effect.html', {**context, 'form': form}, refused=True)
    return dialogs.page(request, 'farm/treatment_effect.html', {**context, 'form': TreatmentEffectForm(treatment=treatment)})


@permission_required(prescriptions.RECORD, raise_exception=True)
def treatment_copy(request, pk):
    """The copies of a treatment's prescription: those kept, and another added (farm/health/prescriptions.py)."""
    treatment = get_object_or_404(Treatment.objects.select_related('medicine').prefetch_related('prescription_copies'), pk=pk)
    if not prescriptions.takes_one(treatment):
        raise Http404
    back = _back(request, reverse('farm:treatments'))
    context = _context(TREATMENTS['view'], heading=_('Copy of the prescription'), back_url=back, treatment=treatment, submit=_('Save'),
                       copies=treatment.prescription_copies.all())
    if request.method == 'POST':
        form = PrescriptionCopyForm(request.POST, request.FILES, treatment=treatment)
        if form.is_valid():
            try:
                copy = form.save(request.user)
            except ValidationError as error:
                form.add_service_error(error)
            else:
                messages.success(request, _('The copy is kept with the treatment: %(name)s.') % {'name': copy.file_name})
                return done(request, back)
        return dialogs.page(request, 'farm/treatment_copy.html', {**context, 'form': form}, refused=True)
    return dialogs.page(request, 'farm/treatment_copy.html', {**context, 'form': PrescriptionCopyForm(treatment=treatment)})


@require_GET
@permission_required(TREATMENTS['view'], raise_exception=True)
def prescription_file(request, pk):
    """A kept copy, to whoever may read its treatment, a voided one's too."""
    copy = get_object_or_404(PrescriptionCopy, pk=pk)
    response = sendfile.send(copy.file, copy.file_name, uploads.content_type(copy.file.name), download='download' in request.GET)
    response['Cache-Control'] = 'private, no-cache'
    return response


@permission_required(cases.RECORD, raise_exception=True)
def withdrawal_case(request, pk):
    """What was done about a harvest or a live delivery found inside a withdrawal (farm/health/cases.py): who was told and when, and
    what became of the fish."""
    operation = get_object_or_404(StockOperation, pk=pk)
    case = cases.of([operation.pk]).get(operation.pk)
    if case is None:
        raise Http404
    back = _back(request, reverse('farm:stock_records'))
    context = _context(TREATMENTS['view'], heading=_('Fish inside a withdrawal: what was done'), back_url=back, case=case, submit=_('Save'))
    if request.method == 'POST':
        form = WithdrawalCaseForm(request.POST, case=case)
        if form.is_valid():
            try:
                form.save(request.user)
            except ValidationError as error:
                form.add_service_error(error)
            else:
                left = cases.of([operation.pk])[operation.pk]
                messages.success(request, _('Saved. Still to be written: %(missing)s.') % {'missing': ', '.join(left.missing)}
                                 if left.open else _('Saved: the case is answered.'))
                return done(request, back)
        return dialogs.page(request, 'farm/withdrawal_case.html', {**context, 'form': form}, refused=True)
    return dialogs.page(request, 'farm/withdrawal_case.html', {**context, 'form': WithdrawalCaseForm(case=case)})


@permission_required(TREATMENTS['change'], raise_exception=True)
def lift_floor(request, pk):
    """Lifts a floor under a withdrawal (services.lift_floor), with the reason: the withdrawal then ends where the days counted
    put it. The withdrawal guard's question is asked before anything is written, and where a second person must approve it is
    refused here as everywhere."""
    floor = get_object_or_404(WithdrawalFloor.objects.select_related('treatment__medicine', 'batch', 'lifted_by'), pk=pk)
    back = _back(request, reverse('farm:treatments'))
    held = withdrawal.end_of(floor.treatment, floor.batch_id)
    context = _context(TREATMENTS['view'], heading=_('Lift the floor of a withdrawal'), back_url=back, floor=floor,
                       reached=held is not None, catching_up=bool(degree_days.catch_ups()),
                       days_give=harvest_from(held.worked_out, held.estimated) if held is not None else '',
                       submit=words.LIFT_THE_FLOOR)
    if request.method == 'POST':
        form = FloorLiftForm(request.POST)
        if form.is_valid():
            try:
                services.lift_floor(request.user, floor, form.cleaned_data['reason'],
                                    withdrawal_ack=form.cleaned_data['withdrawal_ack'])
            except ValidationError as error:
                form.add_service_error(error)
            else:
                messages.success(request, (_('The floor is lifted. The withdrawal of %(batch)s from this treatment: %(until)s.') % {
                    'batch': floor.batch.code, 'until': held_until(withdrawal.end_of(floor.treatment, floor.batch_id))})
                                 if held is not None else _('The floor is lifted.'))
                return done(request, back)
        return dialogs.page(request, 'farm/floor_lift.html', {**context, 'form': form}, refused=True)
    return dialogs.page(request, 'farm/floor_lift.html', {**context, 'form': FloorLiftForm()})


# ---- sea-lice counts ----------------------------------------------------------------------------------
COUNT_SORTS = {'date': 'date', 'unit': 'unit__code', 'fish': 'fish_counted', 'adult': 'adult_females', 'mobile': 'mobile',
               'attached': 'attached'}
COUNT_FILTERS = ('site', 'unit', 'from', 'to', 'voided')


def _filtered_counts(params, request):
    counts = LiceCount.all_objects.select_related('unit__production_department__site', 'created_by', 'deleted_by')
    if params['voided'] != '1':
        params['voided'] = ''
        counts = counts.filter(is_deleted=False)
    everything = counts
    choices = {
        # Through the lice counts the person may see (core.sealing).
        'site': Site.objects.filter(pk__in=LiceCount.objects.values('unit__production_department__site'))
        .order_by('name'),
        'unit': Tank.all_objects.filter(pk__in=LiceCount.objects.values('unit')).order_by('code'),
    }
    chosen = query.chosen(params, choices, {'site': Site.all_objects, 'unit': Tank.all_objects})
    for key, lookup in (('site', 'unit__production_department__site'), ('unit', 'unit')):
        if chosen[key] is not None:
            counts = counts.filter(**{lookup: chosen[key]})
    for key, lookup in (('from', 'date__gte'), ('to', 'date__lte')):
        day = read_day(params[key], request)
        params[key] = day or ''          # a date: the input shows it as the language writes it
        if day:
            counts = counts.filter(**{lookup: day})
    return counts, choices, everything



def _waiting_sites(params):
    """The sites the list shows, for the units that wait for their count this week (farm.health.lice_due.this_week): the one chosen,
    a chosen unit's, or every site."""
    sites = Site.objects.order_by('name')
    if params['unit']:
        return sites.filter(pk__in=Tank.all_objects.filter(pk=params['unit']).values('production_department__site'))
    return sites.filter(pk=params['site']) if params['site'] else sites


def _site_weeks(params):
    """The weekly table: each site's average over every cage counted that week (Vedlegg 1 point 6) and its badge. The
    filters choose which sites and weeks are shown (a unit filter: its site; a date range: the weeks it touches), never
    which counts make an average: one cage's average is not the site's (audit F-082). The average and its limit are of the
    salmonids at sea (farm.health.lice.at_sea), so a site on land is no row of it (10-G5): returned beside, by name, so
    that it is said and never just missing. The latest LICE_WEEKS weeks of counts of each site."""
    counts = LiceCount.objects.all()
    if params['unit']:
        unit = Tank.all_objects.select_related('production_department').get(pk=params['unit'])
        site_id = unit.production_department.site_id
        counts = counts.filter(unit__production_department__site=site_id) if site_id else counts.filter(unit=unit)
    elif params['site']:
        counts = counts.filter(unit__production_department__site=params['site'])
    first, last = params['from'] or None, params['to'] or None     # dates already: _filtered_counts read them (read_day)
    if first:
        counts = counts.filter(date__gte=first - timedelta(days=first.weekday()))          # its week's Monday
    if last:
        counts = counts.filter(date__lte=last + timedelta(days=6 - last.weekday()))      # its week's Sunday
    on_land = Site.objects.filter(pk__in=counts.values('unit__production_department__site')).exclude(
        type=Site.Type.SEA_CAGE).order_by('name')
    weeks = read.lice_weeks(counts.exclude(unit__production_department__site__in=on_land), last=LICE_WEEKS)
    read.count_stocked(weeks)
    return weeks, [site.name for site in on_land]


@permission_required(COUNTS['view'], raise_exception=True)
def lice_counts(request):
    """Operations › Sea-lice counts: the site's weekly averages against the statutory limit, the units that wait for their
    count this week, then every count."""
    params = {key: request.GET.get(key, '').strip() for key in COUNT_FILTERS}
    counts, choices, everything = _filtered_counts(params, request)       # first: it reads the dates (read_day) and the choices
    weeks, on_land = _site_weeks(params)
    sorting = query.Sorting(request, COUNT_SORTS)
    page = query.paged(sorting.applied(counts), PAGE_SIZE, request.GET.get('page'))
    here = request.get_full_path()
    can_void, may_record = request.user.has_perm(COUNTS['delete']), request.user.has_perm(COUNTS['add'])
    owed = lice_due.this_week(_waiting_sites(params))
    kept = {key: value for key, value in params.items() if value}
    return _page(request, 'farm/lice_list.html', _context(
        COUNTS['view'], owed=owed, waiting=[
            {'waits': waits, 'record_url': dialog_url('farm:lice_record', here, unit=waits.unit) if may_record else ''}
            for each in owed for waits in each.rows], weeks=weeks, weeks_shown=LICE_WEEKS, on_land=', '.join(on_land),
        rows=[{'count': count, 'void_url': dialog_url('farm:lice_void', here, args=[count.pk]) if can_void else ''}
              for count in page.object_list],
        page=page, pager_query=urlencode(kept | sorting.kept), params=params, choices=choices, sorting=sorting,
        there_are=everything.count(), count_line=ngettext('%(count)d count', '%(count)d counts', page.paginator.count) % {
            'count': page.paginator.count},
        filtered=bool({key for key in kept if key != 'voided'}),
        clear_url=reverse('farm:lice_counts'),
        record_url=dialog_url('farm:lice_record', here) if may_record else '',
    ), pages.lice_props)


@permission_required(COUNTS['add'], raise_exception=True)
def record_lice_count(request):
    """Record a sea-lice count, of a unit with fish (the drawer's unit chosen)."""
    unit = _chosen_unit(request)
    units = _units_with_fish(production=True)
    back = _back(request, reverse('farm:lice_counts'))
    context = _context(COUNTS['view'], heading=_('Record sea-lice count'), back_url=back, unit=unit)
    if request.method == 'POST':
        form = LiceCountForm(request.POST, units=units, unit=unit)
        if form.is_valid():
            try:
                with already.sending(form):
                    count = form.save(request.user)
            except AlreadyRecorded as recorded:
                return already.answer(request, recorded, form, back=back, shown_at='farm:lice_void')
            except ValidationError as error:
                form.add_service_error(error)
            else:
                messages.success(request, _('Sea-lice count recorded: %(unit)s on %(date)s.') % {
                    'unit': count.unit.code, 'date': shown_date(count.date)})
                if form.sedation is not None:
                    messages.warning(request, services.sedation_said(form.sedation))
                if not lice.at_sea(count.unit.production_department.site):
                    messages.warning(request, services.not_at_sea(count.unit.production_department.site))
                return done(request, back)
        return dialogs.page(request, 'farm/lice_form.html', {**context, 'form': form}, refused=True)
    return dialogs.page(request, 'farm/lice_form.html', {**context, 'form': LiceCountForm(units=units, unit=unit)})


@permission_required(COUNTS['delete'], raise_exception=True)
def void_lice_count(request, pk):
    count = get_object_or_404(LiceCount.objects.select_related('unit'), pk=pk)
    back = _back(request, reverse('farm:lice_counts'))
    context = _context(COUNTS['view'], heading=_('Void sea-lice count'), back_url=back, count=count)
    if request.method == 'POST':
        form = VoidForm(request.POST)
        if form.is_valid():
            try:
                services.void_lice_count(request.user, count, form.cleaned_data['reason'])
            except ValidationError as error:
                form.add_service_error(error)
            else:
                messages.success(request, _('Sea-lice count of %(date)s in %(unit)s voided.') % {
                    'date': shown_date(count.date), 'unit': count.unit.code})
                return done(request, back)
        return dialogs.page(request, 'farm/lice_void.html', {**context, 'form': form}, refused=True)
    return dialogs.page(request, 'farm/lice_void.html', {**context, 'form': VoidForm()})


# ---- health events ------------------------------------------------------------------------------------
@permission_required(EVENTS['delete'], raise_exception=True)
def void_event(request, pk):
    """Voids a health event recorded by mistake, with the reason."""
    event = get_object_or_404(HealthEvent.objects.select_related('site'), pk=pk)
    back = _back(request, reverse('farm:healthevent_list'))
    context = _context(EVENTS['view'], heading=_('Void health event'), back_url=back, event=event)
    if request.method == 'POST':
        form = VoidForm(request.POST)
        if form.is_valid():
            try:
                services.void_event(request.user, event, form.cleaned_data['reason'])
            except ValidationError as error:
                form.add_service_error(error)
            else:
                messages.success(request, _('Health event “%(event)s” voided.') % {'event': event})
                return done(request, back)
        return dialogs.page(request, 'farm/health_event_void.html', {**context, 'form': form}, refused=True)
    return dialogs.page(request, 'farm/health_event_void.html', {**context, 'form': VoidForm()})


# ---- what Production units shows --------------------------------------------------------------------
def drawer(request, unit, back):
    """The Health part of a unit's drawer, for people who may read them: its open health events, its treatments of
    the last RECENT_DAYS days, its latest sea-lice count, and the dialogs with the unit chosen. The withdrawal of
    its fish is the drawer's Harvest and handling section (the registry, farm/handling)."""
    user = request.user
    context = {}
    shown = False
    if user.has_perm(TREATMENTS['view']):
        context['health_treatments'] = read.recent_treatments([unit])[unit.pk]
        context['health_treatments_url'] = f'{reverse("farm:treatments")}?{urlencode({"unit": unit.pk})}'
        shown = True
    if user.has_perm(EVENTS['view']):
        context['health_events'] = followed.at([unit])[unit.pk]
        context['health_notify'] = {event.pk for event in notices.pending(context['health_events']) or []}
        shown = True
    if user.has_perm(COUNTS['view']):
        context['health_lice'] = read.latest_counts([unit.pk]).get(unit.pk)
        shown = True
    actions = [{'label': kind.action, 'url': kind.address(unit, back)}
               for kind in map(recording.KINDS.get, ('treatment', 'lice', 'health_event')) if user.has_perm(kind.record_right)]
    if user.has_perm(EVENTS['add']) and not any(map(user.has_perm, ('farm.change_healthevent', EVENTS['delete']))):
        # a keeper says what was seen; what it is and what to do is for whoever answers for the health records
        actions[-1] = {'label': _('Report what you see'), 'url': (
            f"{reverse('farm:healthevent_create')}?{urlencode({'unit': unit.pk, 'kind': HealthEvent.Kind.OBSERVATION})}")}
    context.update(health_shown=shown, health_actions=actions)
    return context
