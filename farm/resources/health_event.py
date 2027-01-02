from datetime import date

from django.db.models import Q
from django.utils.translation import gettext_lazy as _, pgettext_lazy

from core.crud import Resource, filter_by, offered
from core.dates import read_iso

from ..forms.health import HealthEventForm
from ..health import advice, controls, diseases, lists, notices, read as health_read, services
from ..health.read import with_deaths
from ..models import HealthEvent, Site, Tank
from ..stock import views as stock_views
from ..stock.dates import site_today
from ..stock.services import locked

OPEN, CLOSED = 'open', 'closed'
NOTIFIABLE = 'notifiable'


class HealthEventResource(Resource):
    """Operations › Health events: observations, vet visits, lab results and rises in mortality, recorded and
    edited on their form and voided with a reason instead of deleted (farm/health/views.py)."""

    model = HealthEvent
    form_class = HealthEventForm
    name, plural = _('health event'), _('health events')
    url_prefix = 'operations/health/events'
    search_fields = ['findings', 'recommendations', 'examined_by', 'lab_reference', 'outcome', 'site__name',
                     'units__code']
    list_template = 'farm/health_event_list.html'
    icon = 'stethoscope'
    # the new look's list (farm/health/lists.py) in the classic list's words (farm/health_event_list.html)
    search_placeholder = _('Search findings, units, site or vet')
    empty_text = _("What was seen, found or advised about the fish's health: observations, vet and fish-health visits, "
                   'lab results and rises in mortality.')
    list_sorts = {'date': 'date', 'event': 'kind', 'where': 'site__name', 'closed': 'closed_on'}
    list_rows = staticmethod(lists.events)
    list_filters = staticmethod(lists.event_filters)
    actions = ('add', 'change')       # a health event is voided with a reason, not deleted
    page_size = 50

    @classmethod
    def form(cls, request, *args, **kwargs):
        """A new event from a unit's drawer starts on its site and with the unit ticked (`?unit=`), one from a rise in mortality
        also with its kind and its day (`?kind=`, `?date=`; farm/health/rises.py). The form is handed
        who writes it: its date is asked of the seal as them (core-fixes-6a-2 B3)."""
        if not args and 'instance' not in kwargs and 'draft' not in kwargs:
            chosen = request.GET.get('unit', '')
            unit = Tank.objects.select_related('production_department').filter(pk=chosen).first() \
                if stock_views._is_uuid(chosen) else None
            if unit is not None and unit.production_department.site_id:
                kwargs['initial'] = {'site': unit.production_department.site_id, 'units': [unit.pk]}
                kind, day = request.GET.get('kind', ''), read_iso(request.GET.get('date', ''))
                kwargs['initial'] |= {**({'kind': kind} if kind in HealthEvent.Kind.values else {}), **({'date': day} if isinstance(day, date) else {})}
                if kind == HealthEvent.Kind.OBSERVATION:          # what a keeper saw, now (the unit's drawer)
                    kwargs['initial'] |= {'date': site_today(unit.production_department.site),
                                          'examined_by': request.user.get_full_name() or request.user.get_username()}
        return cls.form_class(*args, editor=request.user, **kwargs)

    @classmethod
    def edited(cls, request, record, write, seen):
        """An edit is held to the records that name the event (services.event_named). The units it had and gets are locked
        before the event is, in the order a mortality or a treatment that names it takes them."""
        units = set(HealthEvent.units.through.objects.filter(healthevent_id=record.pk).values_list('tank_id', flat=True))
        locked(Tank, units | {pk for pk in request.POST.getlist('units') if stock_views._is_uuid(pk)}, no_key=True)
        told = advice.of(record)
        event = write()
        after = set(HealthEvent.units.through.objects.filter(healthevent_id=event.pk).values_list('tank_id', flat=True))
        if event.date != record.date or after != units:
            services.event_named(request.user, event)
        if advice.of(event) != told:
            advice.given(request.user, event)
        return event

    @classmethod
    def after_save(cls, request, event, created):
        """What a new event recommends is handed on (an edit's: `edited`, which knows what it was)."""
        if created:
            advice.given(request.user, event)

    @classmethod
    def queryset(cls):
        return with_deaths(super().queryset().select_related('site', 'vet', 'lab').prefetch_related('units'))

    @classmethod
    def list_queryset(cls, request):
        if request.GET.get('voided') == '1':
            return with_deaths(HealthEvent.all_objects.select_related('site', 'vet', 'lab', 'deleted_by')
                               .prefetch_related('units'))
        return cls.queryset()

    @classmethod
    def filter_list(cls, request, objects):
        sites = offered(request, 'site', Site.objects.filter(pk__in=health_read.event_sites()).order_by('name'))   # seen (core.sealing)
        objects, chosen_site = filter_by(request, objects, 'site', sites, 'site_id')
        objects, chosen_kind = filter_by(request, objects, 'kind', HealthEvent.Kind.choices, 'kind')
        states = [(OPEN, _('Open')), (CLOSED, pgettext_lazy('health event', 'Closed')), (NOTIFIABLE, _('Notifiable diagnosis'))]
        chosen_state = request.GET.get('state', '')
        conditions = {OPEN: Q(closed_on__isnull=True), CLOSED: Q(closed_on__isnull=False),
                      NOTIFIABLE: Q(diagnosis__in=diseases.NOTIFIABLE)}
        if chosen_state in conditions:
            objects = objects.filter(conditions[chosen_state])
        else:
            chosen_state = ''
        if request.GET.get('q'):
            objects = objects.distinct()      # a search in the units can match an event twice
        every = list(Site.objects.order_by('name'))
        visits, waiting = controls.of_sites(every), notices.waiting()
        return objects, {
            'sites': sites, 'chosen_site': chosen_site,
            'kinds': HealthEvent.Kind.choices, 'chosen_kind': chosen_kind,
            'states': states, 'chosen_state': chosen_state,
            'show_voided': request.GET.get('voided') == '1',
            # Whom Mattilsynet has been told of: the filed notices (farm/health/notices.py); None: not checked.
            'told': notices.told(HealthEvent.all_objects.filter(notices.OWING)),
            'to_notify': [(event, notices.start_url(event, request.user)) for event in waiting],
            'notify_why': list(dict.fromkeys(map(notices.why, waiting))),
            # how many of the year's health controls each site has had (farm/health/controls.py)
            'controls': [(site.name, visits[site.pk].said(), visits[site.pk].behind) for site in every
                         if visits[site.pk].said()],
            'can_void': request.user.has_perm('farm.delete_healthevent'),
        }
