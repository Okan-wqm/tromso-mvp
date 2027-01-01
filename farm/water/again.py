"""A water sample entered again in place of another, corrected (`?replaces=`; the owner's suggestions, C5), as a stock operation, a
feeding and a treatment are: from the Void dialog of a live one (voided and written again in one save, `services.record`), and from the
history of a voided one. The dialog starts from what was entered: a pH on the scale it was measured on, a phosphate in its own unit;
what the program worked out from it (the NBS pH, an oxygen's basis) is worked out again. Once each: what was corrected before is
corrected at the newer sample."""
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils.http import urlencode

from farm.models import WaterMeasurement
from farm.models.water import NBS
from farm.models.water_point import local_time

from . import parameters, services
from .read import POINT_RELATED


def entered_again(pks):
    """The ids among `pks` that are entered again (whatever became of the new one)."""
    return set(WaterMeasurement._base_manager.filter(replaces__in=list(pks)).values_list('replaces', flat=True))


def open_ones():
    """The samples that can be entered again: every one recorded, voided or not, but those entered again. The service judges its day
    once more."""
    return WaterMeasurement.all_objects.exclude(
        pk__in=WaterMeasurement._base_manager.filter(replaces__isnull=False).values('replaces')).select_related(*POINT_RELATED)


def url(sample, back):
    """The dialog that enters a sample again in its place, corrected; '' for one from before the farm's window, which is not dated
    again."""
    if local_time(sample.measured_at, sample.point).date() < services.earliest(sample.point):
        return ''
    return f"{reverse('farm:water_record')}?{urlencode({'replaces': str(sample.pk), 'next': back})}"


def asked(request):
    """The sample `?replaces=` names, not entered again yet, or None; a live one only for whoever may void it."""
    try:
        sample = open_ones().filter(pk=request.GET.get('replaces', '')).first()
    except ValidationError:         # no id
        sample = None
    return sample if sample is not None and (sample.is_deleted or request.user.has_perm(services.VOID)) else None


def entered(sample):
    """{field: value} of what a person entered for a sample, as its dialog takes it."""
    return {**sample.values(), 'source': sample.source, 'notes': sample.notes, 'point': str(sample.point_id),
            'measured_at': local_time(sample.measured_at, sample.point).replace(second=0, microsecond=0, tzinfo=None),
            'ph_scale': sample.ph_scale or NBS, 'phosphate_unit': sample.phosphate_unit or services.AS_P,
            **({parameters.PH: sample.ph_as_measured} if sample.ph_scale else {}),
            **({parameters.PHOSPHATE: sample.phosphate_as_measured} if sample.phosphate_unit else {})}
