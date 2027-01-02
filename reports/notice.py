"""Telling Mattilsynet of a health event, as one act of whoever suspects it. dyrehelseforskriften § 7 binds the person in charge and
every other person who suspects or finds a listed disease, and akvakulturdriftsforskriften § 14 asks for the notice at once: the vet
who records the event calls, and records here that they did, without the right on the regulatory reports (whose Read shows the whole
farm's figures). Its own right, `reports.notify_report`, is a column of the Regulatory reports' row in the role matrix.

What is kept is the notice the reports keep: a disease or a welfare notice of the event, filed in the same moment
(reports/services.py), so the health records, the due list and the overviews read that Mattilsynet was told as they do of any other."""
from django import forms
from django.contrib import messages
from django.core.exceptions import NON_FIELD_ERRORS, PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _, gettext_lazy

from core import audit, dialogs, navigation
from core.crud import done
from core.dates import on_clock_or_earlier
from core.widgets import EMPTY_CHOICE
from farm.forms.water import SiteClockField
from farm.health import notices
from farm.models import HealthEvent
from farm.models.site import zone_of

from . import compute, periods, services
from .kinds import ReportKind, info
from .models import Channel, Report
from .resources import ReportResource, _from_event, _is_uuid

NOTIFY = 'reports.notify_report'
ANSWERS = ('found_at', 'what_happened', 'cause', 'fish_dead', 'measures', 'contact_name', 'contact_email', 'contact_phone')
WRITTEN = ('found_at', 'contact_email', 'contact_phone')          # what every way but the telephone asks for besides


def may(user):
    """Whether the person may record that Mattilsynet was told of a health event: by this right, or by the reports' own."""
    return user.has_perm('farm.view_healthevent') and (
        user.has_perm(NOTIFY) or user.has_perm(services.ADD) and user.has_perm(services.CHANGE))


def tell(user, event, *, told_at, channel, reference, answers):
    """Records that Mattilsynet was told of `event` at `told_at`, through `channel`, with `answers` ({a field of ANSWERS: what was
    told}): the event's notice, made (or its draft filled in, or a correction of the one that told of another diagnosis started)
    and filed in one transaction; returns it. Refused when it owes no notice, or Mattilsynet has been told."""
    if not may(user):
        raise PermissionDenied
    with transaction.atomic():
        event = HealthEvent.objects.select_for_update(of=('self',), no_key=True).select_related('site').get(pk=event.pk)
        if not notices.pending([event]):
            raise ValidationError({NON_FIELD_ERRORS: _('This event owes no notice any more: Mattilsynet has been told of it, or its '
                                                      'diagnosis was changed.')})
        kind = ReportKind.DISEASE if event.notifiable else ReportKind.WELFARE
        standing = Report.objects.filter(~Exists(Report.objects.filter(corrects=OuterRef('pk'))), kind=kind, health_event=event).first()
        if standing is not None and standing.submitted_at is not None:
            standing = services.correction_of(user, standing)
        notice = standing or Report(kind=kind, site=event.site, health_event=event, occurred_on=event.date, created_by=user)
        before = ReportResource.recorded(notice) if standing is not None else None
        for name, value in answers.items():
            setattr(notice, name, value)
        notice.updated_by = user
        notice.full_clean()
        notice.save()
        if before is None:
            audit.record_create(user, notice, ReportResource.recorded(notice), entity_type=ReportResource.entity_type())
        else:
            audit.record_update(user, notice, before, ReportResource.recorded(notice), entity_type=ReportResource.entity_type())
        notice.refresh_from_db()                       # the times as the database gives them back, which is what `filed` compares with
        return services.filed(user, notice, submitted_at=told_at, channel=channel, reference=reference, version=notice.version,
                              content_sha256=compute.content_hash(compute.compute(notice).content))


class NoticeForm(forms.Form):
    """When and how Mattilsynet was told, and what was told, as the event says it until the person writes it otherwise."""

    told_at = SiteClockField(label=gettext_lazy('Told at'), help_text=gettext_lazy('Oslo time, as the authority keeps it.'))
    channel = forms.ChoiceField(label=gettext_lazy('Told through'), choices=[EMPTY_CHOICE, *(
        (channel.value, channel.label) for channel in Channel if channel != Channel.API)])
    reference = forms.CharField(label=gettext_lazy('Receipt or reference'), max_length=200, required=False,
                                help_text=gettext_lazy('Not needed for a notice given by telephone.'))
    found_at = SiteClockField(label=gettext_lazy('Found at'), required=False,
                              help_text=gettext_lazy('When it was suspected or found, on the site’s clock.'))
    what_happened = forms.CharField(label=gettext_lazy('What happened'), max_length=4000, widget=forms.Textarea(attrs={'rows': 4}))
    cause = forms.CharField(label=gettext_lazy('Cause'), max_length=2000, required=False)
    fish_dead = forms.IntegerField(label=gettext_lazy('Fish dead'), min_value=0, max_value=2147483647, required=False)
    measures = forms.CharField(label=gettext_lazy('Measures taken'), max_length=2000, required=False,
                               widget=forms.Textarea(attrs={'rows': 2}))
    contact_name = forms.CharField(label=gettext_lazy('Contact person'), max_length=255)
    contact_email = forms.EmailField(label=gettext_lazy('Contact e-mail'), max_length=255, required=False,
                                     help_text=gettext_lazy('Not needed for a notice given by telephone.'))
    contact_phone = forms.CharField(label=gettext_lazy('Contact telephone'), max_length=40, required=False,
                                    widget=forms.TextInput(attrs={'type': 'tel'}),
                                    help_text=gettext_lazy('Not needed for a notice given by telephone.'))

    def __init__(self, *args, event, **kwargs):
        super().__init__(*args, **kwargs)
        self.event = event

    def clean(self):
        data = super().clean()
        for name, zone in (('told_at', periods.OSLO), ('found_at', zone_of(self.event.site))):
            if data.get(name):
                try:
                    data[name] = on_clock_or_earlier(data[name], zone)
                except ValidationError as error:                  # an hour the clocks skipped that night
                    self.add_error(name, error)
                else:
                    if data[name] > timezone.now():
                        self.add_error(name, _('The time cannot be in the future.'))
        for name in WRITTEN if data.get('channel') not in (None, '', Channel.TELEPHONE) else ():
            if not data.get(name) and name not in self.errors:
                self.add_error(name, _('Needed for a notice in writing: fill it in, or choose Telephone when you called.'))
        return data

    def save(self, user):
        data = self.cleaned_data
        return tell(user, self.event, told_at=data['told_at'], channel=data['channel'], reference=data['reference'],
                    answers={name: data[name] for name in ANSWERS})

    def add_service_error(self, error):
        names = {'submitted_at': 'told_at'}
        for key, said in (error.message_dict if hasattr(error, 'error_dict') else {NON_FIELD_ERRORS: error.messages}).items():
            name = names.get(key, key)
            self.add_error(name if name in self.fields else None, said)


def notice(request):
    """The dialog: what Mattilsynet is told, when and how (`?health_event=`), opened from the event, from the overviews' first line
    and from Health events."""
    if not may(request.user):
        raise PermissionDenied
    given = request.GET.get('health_event', '')
    if not _is_uuid(given):
        raise Http404
    event = get_object_or_404(HealthEvent.objects.select_related('site').prefetch_related('units'), pk=given)
    kind = info(ReportKind.DISEASE if event.notifiable else ReportKind.WELFARE)
    place, back = navigation.place('farm.view_healthevent'), reverse('farm:healthevent_list')
    context = {'event': event, 'why': notices.why(event) if notices.pending([event]) else '', 'way': kind.channel, 'basis': kind.basis,
               'heading': _('Mattilsynet told'), 'title': _('Mattilsynet told'), 'back_url': back,
               'eyebrow': f'{place.heading} · {place.entry.label}'}
    if request.method == 'POST':
        form = NoticeForm(request.POST, event=event)
        if form.is_valid():
            try:
                form.save(request.user)
            except ValidationError as error:
                form.add_service_error(error)
            else:
                messages.success(request, _('Recorded: Mattilsynet has been told of %(event)s at %(site)s.') % {
                    'event': event, 'site': event.site})
                return done(request, back)
        return dialogs.page(request, 'reports/notice.html', {**context, 'form': form}, refused=True)
    user, begun = request.user, _from_event(event, '')
    form = NoticeForm(event=event, initial={
        **{name: begun[name] for name in ('what_happened', 'cause', 'fish_dead')},
        'told_at': timezone.localtime(timezone.now(), periods.OSLO).replace(tzinfo=None, second=0, microsecond=0),
        'contact_name': user.get_full_name() or user.get_username(), 'contact_email': user.email})
    return dialogs.page(request, 'reports/notice.html', {**context, 'form': form})
