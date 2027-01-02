"""Telling Mattilsynet of a health event, as one act of whoever suspects it. dyrehelseforskriften § 7 binds the person in charge and
every other person who suspects or finds a listed disease, and akvakulturdriftsforskriften § 14 asks for the notice at once: the vet
who records the event calls, and records here that they did, without the right on the regulatory reports (whose Read shows the whole
farm's figures). Its own right, `reports.notify_report`, is a column of the Regulatory reports' row in the role matrix.

What is kept is the notice the reports keep: a disease or a welfare notice of the event, filed in the same moment
(reports/services.py `tell`), so the health records, the due list and the overviews read that Mattilsynet was told as they do of any other."""
from django import forms
from django.contrib import messages
from django.core.exceptions import NON_FIELD_ERRORS, PermissionDenied, ValidationError
from django.http import Http404
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _, gettext_lazy

from core import dialogs, navigation
from core.crud import done
from core.dates import on_clock_or_earlier
from core.widgets import EMPTY_CHOICE
from farm.forms.water import SiteClockField
from farm.health import notices, read as health_read
from farm.models.site import zone_of

from . import periods, services
from .kinds import ReportKind, info
from .models import Channel
from .resources import _from_event, _is_uuid

ANSWERS = services.TOLD
WRITTEN = ('found_at', 'contact_email', 'contact_phone')          # what every way but the telephone asks for besides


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
        return services.tell(user, self.event, told_at=data['told_at'], channel=data['channel'], reference=data['reference'],
                    answers={name: data[name] for name in ANSWERS})

    def add_service_error(self, error):
        names = {'submitted_at': 'told_at'}
        for key, said in (error.message_dict if hasattr(error, 'error_dict') else {NON_FIELD_ERRORS: error.messages}).items():
            name = names.get(key, key)
            self.add_error(name if name in self.fields else None, said)


def notice(request):
    """The dialog: what Mattilsynet is told, when and how (`?health_event=`), opened from the event, from the overviews' first line
    and from Health events."""
    if not services.may_tell(request.user):
        raise PermissionDenied
    given = request.GET.get('health_event', '')
    if not _is_uuid(given):
        raise Http404
    event = health_read.event_of(given)
    if event is None:
        raise Http404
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
