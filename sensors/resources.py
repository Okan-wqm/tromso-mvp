"""The Sensors panel's configuration tabs on top of core.crud: connections, payload formats, devices, channels (with their
calibrations saved as a list) and the broker credentials. Each logs its changes, guards its edits with `version`, and is
deleted softly by the plan its links say (core.softdelete): a connection takes its devices and their channels with it, a
payload format or a credential in use blocks the delete. Readings are never deleted with a channel."""
import uuid

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import formats, timezone
from django.utils.translation import gettext, gettext_lazy as _, ngettext_lazy

from core import audit, formpanels, listprops, readable, sealing
from core.crud import CreateView, Resource, RowHistory, done, filter_by, offered, render_page
from core.models import AuditLog, refusal_text
from farm.forms.freshness import longer_fresh
from farm.models import Equipment, Site, System, Tank
from farm.models.site import zone_of

from . import alarms, bindings, credentials, heard, lists, read, services, tryout, withheld, words
from .forms import (AlarmRuleForm, BindForm, BindingForm, CalibrationFormSet, ChannelForm, ConnectionForm,
                    CredentialForm, DeviceForm, PayloadFormatForm, default_fresh_s, place_of)
from .models import AlarmRule, Binding, Channel, Connection, Credential, Device, PayloadFormat, Role


class ConnectionResource(Resource):
    model = Connection
    form_class = ConnectionForm
    name, plural = _('connection'), _('connections')
    url_prefix = 'sensors/connections'
    search_fields = ['name', 'host', 'client_id']
    list_template = 'sensors/connection_list.html'
    icon = 'plug'
    page_size = 50

    # The new look's list (sensors/lists.py, core/listprops.py): the classic template's words.
    list_sorts = {'connection': 'name', 'broker': 'host', 'devices': 'device_count', 'state': 'is_active'}
    list_rows = staticmethod(lists.connections)
    search_placeholder = _('Search by name, host or client id')
    empty_text = _('A connection is an MQTT broker the ingest service listens to. Its devices say which topics.')

    @classmethod
    def queryset(cls):
        return super().queryset().annotate(device_count=sealing.visible_count(Device, 'connection'))


class PayloadFormatResource(Resource):
    model = PayloadFormat
    form_class = PayloadFormatForm
    name, plural = _('payload format'), _('payload formats')
    url_prefix = 'sensors/payload-formats'
    search_fields = ['name']
    list_template = 'sensors/payloadformat_list.html'
    icon = 'braces'
    page_size = 50

    # The new look's list (sensors/lists.py, core/listprops.py): the classic template's words.
    list_rows = staticmethod(lists.payload_formats)
    search_placeholder = _('Search by name')
    empty_text = _('A payload format says how a kind of device writes its messages: where the time is, and where each '
                   'value is.')

    @classmethod
    def queryset(cls):
        return super().queryset().annotate(device_count=sealing.visible_count(Device, 'payload_format'))


class DeviceResource(Resource):
    model = Device
    form_class = DeviceForm
    name, plural = _('device'), _('devices')
    url_prefix = 'sensors/devices'
    search_fields = ['code', 'name', 'topic', 'manufacturer', 'model']
    list_template = 'sensors/device_list.html'
    form_template = 'sensors/device_form.html'
    icon = 'cpu'
    page_size = 50

    # The new look's list (sensors/lists.py, core/listprops.py): the classic template's words.
    list_sorts = {'device': 'name', 'topic': 'topic', 'connection': 'connection__name', 'site': 'site__name',
                  'channels': 'channel_count', 'state': 'is_active'}
    list_rows = staticmethod(lists.devices)
    list_filters = staticmethod(lists.device_filters)
    search_placeholder = _('Search by code, name, topic or model')
    empty_text = _('A device publishes on one topic of a connection: a probe, a PLC, a gateway. Its channels are the '
                   'values it sends.')

    @classmethod
    def queryset(cls):
        return (super().queryset().select_related('connection', 'payload_format', 'site', 'credential', 'equipment')
                .annotate(channel_count=sealing.visible_count(Channel, 'device')))

    @classmethod
    def filter_list(cls, request, objects):
        """The devices placed somewhere now (`?placed=yes`) or out of the water (`?placed=no`)."""
        placed = request.GET.get('placed', '')
        if placed == 'yes':
            return objects.filter(bindings.placed()), {'placed': placed}
        if placed == 'no':
            return objects.exclude(bindings.placed()), {'placed': placed}
        return objects, {'placed': ''}

    @classmethod
    def edit_extras(cls, request, obj):
        return {**super().edit_extras(request, obj), 'heard': heard.said(obj, request.user), **cls._listening(request, obj),
                **({'open_tab': heard.TAB} if request.GET.get('tab') == heard.TAB else {}),
                'channels': obj.channels.order_by('code'),
                'placed_at': bindings.placements([obj])[obj.pk], 'placement_history': bindings.placement_history(obj)}

    next_extras = frozenset({'heard', 'listening', 'channels', 'placed_at', 'placement_history'})

    @staticmethod
    def _listening(request, device):
        """The part of the Last message tab that shows the message itself (sensors.views.device_listening_part), for who may
        listen to the device; nothing at all for anybody else."""
        if not services.may_listen(request.user, device):
            return {}
        return {'listening': {'url': reverse('sensors:device_listening_part', args=[device.pk]),
                              'seconds': heard.FOLLOWED_EVERY_S, 'loading': words.LOADING}}

    @classmethod
    def next_panels(cls, view, form, device, extra):
        """sensors/device_form.html in the new look: an existing device's Last message (sensors/heard.py), its Channels
        (each opens its own form) and its Placement (where it is now, Move device for a person who may bind, where it was),
        on the device site's clock."""
        if device is None:
            return []
        channels = list(extra.get('channels', ()))
        channel_table = formpanels.table(words.CHANNELS, [
            listprops.column('channel', words.CHANNEL), listprops.column('quantity', words.QUANTITY),
            listprops.column('value', words.VALUE), listprops.column('heartbeat', words.HEARTBEAT_S, numeric=True),
            listprops.column('state', words.STATE)], [
            listprops.row(channel.pk, {
                'channel': listprops.cell(channel.code, href=reverse('sensors:channel_edit', args=[channel.pk]), strong=True,
                                          sub=[f'{channel.name} · #{channel.channel_no}']),
                'quantity': listprops.cell(channel.get_quantity_display()),
                'value': listprops.cell(channel.value_path or channel.item_name),
                'heartbeat': listprops.cell(formats.localize(channel.heartbeat_s)),
                'state': listprops.cell(channel.get_state_display())}) for channel in channels])
        places = [str(place) for place in extra.get('placed_at') or ()]
        history = list(extra.get('placement_history') or ())
        where = (f"{words.PLACED_AT}: {', '.join(places)}." if places
                 else words.NOT_PLACED_OUT_OF_THE_WATER)
        return [
            formpanels.panel('heard', words.LAST_MESSAGE, cls._heard_blocks(extra['heard'], extra.get('listening'))),
            formpanels.panel('channels', words.CHANNELS, [channel_table] if channels else [
                formpanels.help_text(words.NO_CHANNELS_YET_ADD_THEM_ON)]),
            formpanels.panel('placement', words.PLACEMENT, [
                formpanels.help_text(where),
                formpanels.link(f"{reverse('sensors:device_move')}?device={device.pk}", words.MOVE_DEVICE, 'target')
                if view.request.user.has_perm('sensors.add_binding') else None,
                formpanels.table(words.PLACEMENT, [
                    listprops.column('where', words.WHERE), listprops.column('from', words.FROM),
                    listprops.column('until', words.UNTIL)], [
                    listprops.row(index, {
                        'where': listprops.cell(stay.places[0] if stay.places else '', sub=stay.places[1:]),
                        'from': listprops.cell(stay.start_said),
                        'until': listprops.cell(stay.end_said) if stay.end
                        else listprops.cell(chip=listprops.chip('neutral', words.NOW))})
                    for index, stay in enumerate(history)]) if history else formpanels.help_text(words.NEVER_PLACED_YET)]),
        ]

    @staticmethod
    def _heard_blocks(heard, listening):
        def read_by(row):
            values = {'value': listprops.cell(row['value']),
                      'at': listprops.cell(row['at'] or lists.DASH, sub=[row['age']])} if heard['values'] else {}
            return listprops.row(row['channel'].pk, {
                'channel': listprops.cell(row['channel'].code, strong=True, sub=[row['channel'].get_quantity_display()]), **values,
                'state': listprops.cell(chip=listprops.chip(*row['state']), sub=row['sub'])})
        columns = [listprops.column('channel', words.CHANNEL),
                   *([listprops.column('value', words.VALUE, numeric=True), listprops.column('at', words.MEASURED)]
                     if heard['values'] else []), listprops.column('state', words.STATE)]
        return [formpanels.status(listprops.chip(*heard['status']), heard['when']),
                *[formpanels.help_text(line) for line in heard['counts']],
                *[formpanels.notice(why, 'warning') for why in heard['why']],
                formpanels.table(words.WHAT_EACH_CHANNEL_READ, columns, [read_by(row) for row in heard['rows']], caption=True)
                if heard['rows'] else formpanels.help_text(words.NO_CHANNELS_YET_ADD_THEM_ON),
                formpanels.link(heard['letters'], words.DEAD_LETTERS) if heard['letters'] else None,
                formpanels.help_text(heard['as_of']), formpanels.live(**listening) if listening else None]


class ChannelCalibrations(RowHistory):
    """A channel's calibrations on its Calibration tab: the newest to correct, and new ones; all of them are read on the
    channel's page. A pH probe calibrated every week has two hundred in four years. Needs the right to edit channels."""

    key, tab, label = 'calibrations', 'calibration', _('Calibrations')
    on_record_tab = True             # under the channel's own Calibration tab: how often (Channel.calibrate_every_days)
    # Its panel's words (sensors/channel_form.html).
    title = _('Calibrations')
    help_text = _('Value = gain × raw value + offset, from the moment given on the site’s clock, applied by the ingest at the '
                  'device’s time before the unit conversion. Stored values are calibrated; a later calibration never changes '
                  'them. The earliest calibration also covers the time before it. The calibrations are saved separately from '
                  'the channel’s details.')
    empty_text = _('No calibrations to show. Without one, values are stored as the device sends them (after the unit '
                   'conversion).')
    add_label, save_label = _('Add calibration'), _('Save calibrations')
    pending_text = _('Calibrations can be added once the channel is created.')
    formset = CalibrationFormSet
    saved = ngettext_lazy('%(count)d calibration saved.', '%(count)d calibrations saved.', 'count')

    @classmethod
    def describe(cls, row):
        """e.g. "2026-11-01 07:00 UTC: × 1.02 + -0.1 (Kari) · two-point buffer", in English, its note too (review 1 of
        core-fixes-1, M2: a change of the note alone wrote no entry)."""
        text = f'{row.valid_from:%Y-%m-%d %H:%M} UTC: × {row.gain} + {row.offset}'
        text = f'{text} ({row.performed_by})' if row.performed_by else text
        return f'{text} · {row.note}' if row.note else text


class ChannelResource(Resource):
    model = Channel
    form_class = ChannelForm
    name, plural = _('channel'), _('channels')
    url_prefix = 'sensors/channels'
    search_fields = ['code', 'name', 'device__code', 'device__name']
    list_template = 'sensors/channel_list.html'
    form_template = 'sensors/channel_form.html'
    icon = 'activity'
    row_lists = (ChannelCalibrations,)
    page_size = 100

    # The new look's list (sensors/lists.py, core/listprops.py): the classic template's words.
    list_sorts = {'channel': 'code', 'device': 'device__code', 'quantity': 'quantity'}
    list_rows = staticmethod(lists.channels)
    list_filters = staticmethod(lists.channel_filters)
    search_placeholder = _('Search by code, name or device')
    empty_text = _('A channel is one value a device sends: what it measures, where it is in the message and how it is '
                   'stored.')

    @classmethod
    def next_panels(cls, view, form, channel, extra):
        """sensors/channel_form.html in the new look: on its Storing tab how long a value stays fresh, and its
        calibrations."""
        fresh = [formpanels.panel('reduction', None, [formpanels.help_text(words.fresh_for(channel))], tab='reduction')
                 ] if channel is not None else []
        return fresh + formpanels.row_list_panels(cls, view, channel, extra)

    @classmethod
    def read_parts(cls, request, channel):
        """The times of confidential work hidden from the person: a calibration of then is not in the list above."""
        said = withheld.said(channel)
        return [readable.part('withheld', _('Calibrations'), [{'text': said}])] if said else []

    @classmethod
    def queryset(cls):
        return super().queryset().select_related('device__connection', 'device__payload_format', 'device__site')

    @classmethod
    def change_severity(cls, before, obj):
        """Values made to count as fresh for longer than they did and than the quantity's default: critical (the person was
        asked: forms.ChannelForm), since a probe that stops is noticed that much later."""
        longer = longer_fresh(obj.heartbeat_s * obj.fresh_heartbeats, before.fresh_s, default_fresh_s(obj.quantity))
        return AuditLog.Severity.CRITICAL if longer else super().change_severity(before, obj)

    @classmethod
    def after_save(cls, request, obj, created):
        obj.refresh_from_db(fields=['fresh_s'])
        usual = default_fresh_s(obj.quantity)
        if created and longer_fresh(obj.fresh_s, None, usual):
            # asked as on an edit: its own critical entry beside the new channel's, the quantity's default and what was chosen
            with audit.source_language():
                audit.record(request.user, AuditLog.Action.UPDATE, obj, {'Fresh for (seconds)': [usual, obj.fresh_s]},
                             severity=AuditLog.Severity.CRITICAL)
        if words.fresh_short(obj):
            messages.warning(request, words.fresh_short(obj))

    @classmethod
    def filter_list(cls, request, objects):
        """The channels of one device, when the address names it (a device's Channels tab links here), and the probes to
        calibrate (`?calibration=due`: the overviews link here); asked for only once a channel has a calibration day."""
        device = request.GET.get('device', '')
        devices = Device.objects.order_by('code')
        days = read.calibration_days()
        due = request.GET.get('calibration') == 'due'
        found = {'devices': devices, 'device': '', 'calibration_days': days, 'calibration': 'due' if due else ''}
        if due:
            objects = objects.filter(pk__in=[pk for pk, day in days.items() if day.state])
        if _uuid(device) and devices.filter(pk=device).exists():
            objects, found['device'] = objects.filter(device_id=device), device
        return objects, found


def _uuid(value):
    """Whether `value` is a UUID as text."""
    try:
        uuid.UUID(value)
    except (ValueError, AttributeError, TypeError):
        return False
    return True


def secret_page(request, resource, credential, secret, rotated):
    """The one page a credential's secret is ever shown on: right after it is made or replaced. Never stored by a browser
    or a proxy (no-store; Pragma for an HTTP/1.0 cache), so Back or a cache never shows it again, in either look."""
    response = render_page(request, 'sensors/credential_secret.html', {
        'credential': credential, 'secret': secret, 'rotated': rotated,
        'list_url': reverse(resource.url_name('list')), 'title': resource.title(), 'group': resource.group()})
    response['Cache-Control'] = 'no-store'
    response['Pragma'] = 'no-cache'
    return response


class CredentialCreateView(CreateView):
    """A new credential: saved as any tab's record (its secret made in the same transaction, `after_save`), then the
    secret shown once instead of the usual redirect."""

    def post(self, request):
        response = super().post(request)
        made = getattr(request, 'sensors_secret', None)
        if made is None:
            return response
        credential, secret = made
        return secret_page(request, self.resource, credential, secret, rotated=False)


class CredentialResource(Resource):
    model = Credential
    form_class = CredentialForm
    name, plural = _('sensor credential'), _('sensor credentials')
    url_prefix = 'sensors/credentials'
    search_fields = ['username']
    list_template = 'sensors/credential_list.html'
    form_template = 'sensors/credential_form.html'
    icon = 'key-round'
    page_size = 50
    create_view = CredentialCreateView

    # The new look's list (sensors/lists.py, core/listprops.py): the classic template's words.
    list_sorts = {'user': 'username', 'made': 'rotated_at', 'devices': 'device_count'}
    list_rows = staticmethod(lists.credentials)
    search_placeholder = _('Search by user name')
    empty_text = _('A credential is the name and secret a device or gateway signs in to the broker with. The secret is '
                   'shown once, when it is made.')

    @classmethod
    def next_panels(cls, view, form, credential, extra):
        """sensors/credential_form.html in the new look: on an existing credential, for a person who may edit it, the
        button that replaces its secret (shown once on the next page)."""
        if credential is None or not (cls.allows('change') and view.request.user.has_perm(cls.perm('change'))):
            return []
        return [formpanels.panel('general', None, [
            formpanels.help_text(words.REPLACING_THE_SECRET_MAKES_A_NEW),
            formpanels.post(reverse('sensors:credential_rotate', args=[credential.pk]), words.REPLACE_THE_SECRET,
                            [('version', credential.version)])], tab='general')]

    @classmethod
    def queryset(cls):
        return super().queryset().annotate(device_count=sealing.visible_count(Device, 'credential'))

    @classmethod
    def after_save(cls, request, obj, created):
        """A new credential gets its secret now, in the save's transaction (sensors/views.py shows it once)."""
        if created:
            request.sensors_secret = (obj, credentials.give_secret(obj))



class BindView(CreateView):
    """The Move dialog: binds a channel from a moment (sensors/bindings.py `move`, which ends its open binding then). A
    link may name the channel and the place (`?channel=…&target=point:…`, from a monitoring card or a Deffeyes window)."""

    def get(self, request):
        initial = {name: request.GET[name] for name in ('channel', 'target', 'role') if request.GET.get(name)}
        chosen = initial.get('channel', '')
        channel = Channel.objects.select_related('device__site').filter(pk=chosen).first() if _uuid(chosen) else None
        # Now, on the clock of the place's site, else the channel's device's (the company's while no channel is chosen).
        zone = bindings.clock(channel.device, place_of(initial.get('target', ''))) if channel is not None \
            else zone_of(None)
        initial['valid_from'] = timezone.localtime(timezone=zone).replace(tzinfo=None, second=0, microsecond=0)
        return self.page(BindForm(initial=initial))

    def post(self, request):
        form = BindForm(request.POST)
        if form.sent_before() is not None:                 # the same dialog sent again (core.models.EntryKey)
            return done(request, reverse(self.resource.url_name('list')))
        if not form.is_valid():
            return self.page(form)
        data = form.cleaned_data
        try:
            with transaction.atomic():
                form.note_sent(bindings.move(request.user, data['channel'], data['valid_from'], role=data['role'],
                                             note=data['note'], closed_days_ack=data.get(bindings.CLOSED_DAYS_ACK, ''),
                                             **{data['target_kind']: data['target_object']}))
        except ValidationError as error:
            for field, messages_ in error.message_dict.items():
                form.add_error(field if field in form.fields else None, messages_)
            return self.page(form)
        except IntegrityError as error:
            if form.sent_before() is not None:             # sent twice at once: the other sending bound it
                return done(request, reverse(self.resource.url_name('list')))
            form.add_error(None, refusal_text(error))
            return self.page(form)
        messages.success(request, gettext('%(channel)s bound to %(target)s.') % {'channel': data['channel'],
                                                                          'target': data['target_object']})
        return done(request, reverse(self.resource.url_name('list')))


def _at_place(place):
    """The bindings at a place: a unit's or a piece of equipment's sampling points (and the piece itself), a system and
    its loop's points, a sampling point."""
    if isinstance(place, Tank):
        return Q(point__unit=place)
    if isinstance(place, System):
        return Q(system=place) | Q(point__system=place)
    if isinstance(place, Equipment):
        return Q(equipment=place) | Q(point__equipment=place)
    return Q(point=place)


class BindingResource(Resource):
    model = Binding
    form_class = BindingForm
    name, plural = _('channel binding'), _('channel bindings')
    url_prefix = 'sensors/bindings'
    search_fields = ['channel__code', 'channel__device__code', 'point__name', 'system__code', 'equipment__code']
    list_template = 'sensors/binding_list.html'
    icon = 'link'
    create_view = BindView
    page_size = 100

    # The new look's list (sensors/lists.py, core/listprops.py): the classic template's words.
    list_sorts = {'channel': 'channel__code', 'role': 'role'}
    list_rows = staticmethod(lists.bindings)
    search_placeholder = _('Search by channel, device or place')
    empty_text = _("A binding says where a channel's values belong from a moment on: a sampling point or a system for a "
                   'water value, a piece of equipment or a system for a process value.')

    @classmethod
    def snapshot(cls, obj):
        """The end and the note, and the closed probe days a new end leaves as they are (BindingForm found them)."""
        left = getattr(obj, 'closed_days_left', None)
        return {**audit.snapshot(obj, ['valid_to', 'note']),
                **{label: value for label, (_none, value) in bindings.closed_days_logged(left).items()}}

    @classmethod
    def change_severity(cls, before, obj):
        """An end moved back over closed probe days is logged as critical, as a move over them is (sensors/bindings.py)."""
        return bindings.severity_of(getattr(obj, 'closed_days_left', None))

    @classmethod
    def allowed(cls, request, obj, action):
        """A binding that held at a time withheld from the person is not deleted by them: the values of that work would have
        no place any more (sensors.bindings.withheld_refusal)."""
        return super().allowed(request, obj, action) and not (
            action == 'delete' and bindings.withheld_refusal(obj.channel, obj.valid_from, obj.valid_to))

    @classmethod
    def queryset(cls):
        """The newest first (core.sealing.newest_first)."""
        return (Binding.objects.visible()
                .select_related('channel__device', 'point__unit', 'point__system', 'point__equipment', 'system',
                                'equipment').order_by(sealing.newest_first(Binding, 'valid_from')))

    list_filters = staticmethod(lists.binding_filters)

    @classmethod
    def filter_list(cls, request, objects):
        """The bindings of one channel (its history), or of one place (`?place=unit:…`: the sensors there now, then
        those there before), when the address names it; then by the channel's device's site (`site`), the role (`role`)
        and those that hold now (`bound=now`), the new look's selects (the classic page has no control for them: its
        address narrows it the same way)."""
        channel = request.GET.get('channel', '')
        place = None
        if _uuid(channel):
            objects = objects.filter(channel_id=channel)
        else:
            channel = ''
            place = place_of(request.GET.get('place', ''))
            if place is not None:
                objects = objects.filter(_at_place(place)).order_by(*(
                    sealing.newest_first(Binding, field) for field in ('valid_to', 'valid_from')))      # no end yet: first
        sites = offered(request, 'site', Site.objects.filter(sensor_devices__isnull=False).distinct().order_by('name'))
        objects, chosen_site = filter_by(request, objects, 'site', sites, 'channel__device__site_id')
        objects, chosen_role = filter_by(request, objects, 'role', Role.choices, 'role')
        bound = 'now' if request.GET.get('bound') == 'now' else ''
        if bound:
            objects = objects.at(timezone.now())
        return objects, {'channel': channel, 'place': place, 'sites': sites, 'chosen_site': chosen_site,
                         'roles': Role.choices, 'chosen_role': chosen_role, 'chosen_bound': bound}


class AlarmRuleResource(Resource):
    model = AlarmRule
    form_class = AlarmRuleForm
    name, plural = _('alarm rule'), _('alarm rules')
    url_prefix = 'sensors/alarm-rules'
    search_fields = ['channel__code', 'quantity']
    list_template = 'sensors/alarmrule_list.html'
    form_template = 'sensors/alarmrule_form.html'
    icon = 'bell'
    page_size = 100

    # The new look's list (sensors/lists.py, core/listprops.py): the classic template's words.
    list_sorts = {'severity': 'severity', 'state': 'is_active'}
    list_rows = staticmethod(lists.alarm_rules)
    list_above_next = 'sensors/_alarm_watch.html'     # the classic list's {% alarm_watch %}, drawn by the server
    search_placeholder = _('Search by channel or quantity')
    empty_text = _('A rule says when a channel needs a look: no fresh value, its device offline, a value above or below '
                   'a threshold, or a change too fast.')

    @classmethod
    def queryset(cls):
        return super().queryset().select_related('channel__device')

    @classmethod
    def next_panels(cls, view, form, obj, extra):
        return []                                   # the form's own template adds no panel

    @classmethod
    def next_after(cls, form):
        """sensors/alarmrule_form.html's Try it in the new look (sensors/tryout.py)."""
        return tryout.blocks(form)

    @classmethod
    def form(cls, request, *args, **kwargs):
        """The form knows who edits: switching a default rule off takes the Delete right (forms.SWITCH_OFF)."""
        return cls.form_class(*args, user=request.user, **kwargs)

    @classmethod
    def allowed(cls, request, obj, action):
        """A default rule is switched off, never deleted (the database refuses it too: sensors 0015)."""
        return not (action == 'delete' and obj.is_default)

    @classmethod
    def change_severity(cls, before, obj):
        """Switching a default rule off is logged as critical: a probe of its quantity that stops sending is then warned
        of by nothing (the activity log shows it apart, as going on past a warning that protects fish)."""
        if obj.is_default and before.is_active and not obj.is_active:
            return AuditLog.Severity.CRITICAL
        return AuditLog.Severity.NORMAL

    @classmethod
    def filter_list(cls, request, objects):
        """The list says which channels of a quantity the water limits judge no active "No fresh value" rule covers (as
        the system check sensors.W001 does)."""
        return objects, {'uncovered': alarms.uncovered()}
