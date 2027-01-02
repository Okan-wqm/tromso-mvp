"""The sensors configuration forms. Every field is a column of its table; the rules the database holds are its constraints
(the form shows their messages), and the ones it cannot hold are here, said in words: a device's time unit against its
interval, a device's interval against its channels' heartbeats, a channel's deadband against its quantity's precision,
its heartbeat against its device's interval, its range against what its quantity can be, its value path against its
device's payload shape, and its address as a JSON object. A new channel takes the catalogue's defaults (sensors/
quantities.py) for every reduction field left empty, and shows them when its quantity is chosen."""
from datetime import datetime
from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.translation import gettext as _, gettext_lazy

from core import platform
from core.crud import DRAFT, BoundedModelForm, CodedFormMixin, HistoryFormSet, TabbedForm, tab_fields
from core.dates import on_clock
from core.fields import StoredJSONField, WithheldField
from core.formsets import inlineformset_factory
from core.numbers import SIGN
from farm.forms.freshness import AsksLongerFresh
from farm.forms.stock import AcknowledgeInput
from farm.models import Equipment, SamplingPoint, Site, System, Tank
from farm.models.site import zone_of
from farm.models.water import NBS
from farm.water.parameters import PH
from core.widgets import MomentInput

from . import bindings, quantities, read, withheld, words
from .models import (AlarmRule, Binding, Calibration, Channel, ChannelStatus, Connection, Credential, Device,
                     PayloadFormat, Shape, TimeUnit)
from .models.alarm import DEFAULT_FIXED

DECIMAL = {'inputmode': 'decimal'}
SIGNED = {**DECIMAL, **SIGN}                # a factor, an offset, a range or a threshold may be below 0
# A whole-second device time cannot tell apart two messages of one second, and the readings' key is (channel, time):
# a device whose time is in whole seconds must send at most every two seconds.
WHOLE_SECONDS_MIN_INTERVAL = 2

CONNECTION_TABS = [
    ('general', gettext_lazy('General'), ['name', 'is_active']),
    ('connection', gettext_lazy('Connection'), ['host', 'port', 'use_tls', 'username', 'secret_file', 'client_id',
                                                'keepalive_s']),
]


class ConnectionForm(TabbedForm):
    tabs = CONNECTION_TABS

    class Meta:
        model = Connection
        fields = tab_fields(CONNECTION_TABS)
        help_texts = {
            'is_active': gettext_lazy('An inactive connection is not listened to: its devices send to no one.'),
            'username': gettext_lazy('The ingest service’s own user name at the broker.'),
            'secret_file': gettext_lazy('The name of the file under /run/secrets that holds the ingest service’s password '
                                        'at the broker (the compose secret mqtt_ingest). The password itself is never '
                                        'typed or stored here.'),
            'client_id': gettext_lazy('The MQTT client id the ingest service connects with; unique among connections.'),
            'keepalive_s': gettext_lazy('From 5 to 600 seconds.'),
        }


FORMAT_TABS = [
    ('general', gettext_lazy('General'), ['name', 'encoding']),
    ('time', gettext_lazy('Time and sequence'), ['time_path', 'time_unit', 'seq_path']),
    ('shape', gettext_lazy('Shape'), ['shape', 'items_path', 'name_key', 'value_key']),
]


# How a channel finds its value in a message of each shape: the field that says it, and the one that has no meaning
# there. A channel without its field is not read (sensors-ingest/src/config.rs `check` leaves it out): the channel's
# own form asks for it, and the forms that put another shape under a channel refuse to leave one without (`unread`).
READ_BY = {
    Shape.OBJECT: ('value_path', gettext_lazy('Give the value’s path: the device’s payload format is one object.'),
                   'item_name', gettext_lazy('No item name: the device’s payload format is one object.')),
    Shape.ARRAY: ('item_name', gettext_lazy('Give the item’s name: the device’s payload format is a list of items.'),
                  'value_path', gettext_lazy('No value path: the device’s payload format is a list of items.')),
}


def unread(shape, channels):
    """Why a payload format of this shape may not come under these channels: the ones in use it would not be read for,
    named with their devices; None when there is none."""
    channels = channels.exclude(state=ChannelStatus.RETIRED).filter(**{READ_BY[shape][0]: ''})
    names = ', '.join(f'{channel.device.code} {channel.code}'
                      for channel in channels.select_related('device').order_by('device__code', 'code'))
    if not names:
        return None
    if shape == Shape.ARRAY:
        return _('These channels have no item name, so a list of items gives them nothing: %(channels)s. Retire them, '
                 'save this, then give each its item name and set it active again.') % {'channels': names}
    return _('These channels have no value path, so one object gives them nothing: %(channels)s. Retire them, save '
             'this, then give each its value path and set it active again.') % {'channels': names}


class PayloadFormatForm(TabbedForm):
    tabs = FORMAT_TABS

    class Meta:
        model = PayloadFormat
        fields = tab_fields(FORMAT_TABS)
        help_texts = {
            'time_path': gettext_lazy('A JSON pointer to the device’s time, e.g. /ts. Empty: the time the message is '
                                      'received, and the reading says so.'),
            'seq_path': gettext_lazy('A JSON pointer to the device’s sequence number, e.g. /seq; empty for none. It is '
                                     'shown, never used to refuse a message.'),
            'items_path': gettext_lazy('A list of items: where the list is, e.g. /items; empty when the message is the '
                                       'list.'),
            'name_key': gettext_lazy('A list of items: the key of an item that names its channel, e.g. n.'),
            'value_key': gettext_lazy('A list of items: the key of an item’s value, e.g. v.'),
        }

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('shape') and 'shape' in self.changed_data and not self.instance._state.adding:
            why = unread(cleaned['shape'], Channel.objects.filter(device__payload_format=self.instance,
                                                                  device__is_deleted=False))
            if why:
                self.add_error('shape', why)
        return cleaned


DEVICE_TABS = [
    ('general', gettext_lazy('General'), ['connection', 'code', 'name', 'site', 'equipment', 'manufacturer', 'model',
                                          'note', 'is_active', 'is_simulated']),
    ('payload', gettext_lazy('Payload'), ['payload_format', 'topic', 'expected_interval_s']),
    ('credential', gettext_lazy('Credential'), ['credential']),
]


class DeviceForm(CodedFormMixin, TabbedForm):
    """A device: where it publishes, how, and how often. Its connection is chosen once (its channels' numbers and
    readings stay with it). Its site is where it is: while it is placed, the site of its place, which a move
    changes (sensors/bindings.py `move_device`), never this form."""

    rare = ('manufacturer', 'model', 'note', 'is_simulated')
    again = ('connection', 'site', 'manufacturer', 'model', 'payload_format', 'expected_interval_s')
    mine = 'site'

    tabs = DEVICE_TABS
    fixed_after_creation = ('connection',)

    class Meta:
        model = Device
        fields = tab_fields(DEVICE_TABS)
        help_texts = {
            'topic': gettext_lazy('The topic the device publishes on, as its maker or integrator set it. No “#”; one '
                                  '“+” may stand for a level the device fills in (its serial number).'),
            'equipment': gettext_lazy('The piece of equipment this device is, if it is one on the Equipment tab.'),
            'credential': gettext_lazy('The broker credential the device publishes with; one gateway may serve many '
                                       'devices.'),
            'is_simulated': gettext_lazy('A simulator or test device: its values are stored marked simulated and used '
                                         'nowhere.'),
        }
        widgets = {'note': forms.Textarea(attrs={'rows': 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['expected_interval_s'].help_text = _(
            'How often the device sends a message. Offline after %(times)s times this without one.') % {
            'times': platform.device_offline_intervals()}
        self.fields['site'].queryset = Site.objects.order_by('name')
        self.fields['equipment'].queryset = Equipment.objects.order_by('code')
        self.fields['credential'].queryset = Credential.objects.order_by('username')
        self.fields['payload_format'].queryset = PayloadFormat.objects.order_by('name')
        self.fields['connection'].queryset = Connection.objects.order_by('name')
        if self.instance.pk and bindings.holds_site(self.instance):
            self.fields['site'].disabled = True
            self.fields['site'].help_text = _('Where the device is placed now: a move to another site changes it (Move '
                                              'device).')

    def clean(self):
        cleaned = super().clean()
        payload_format, interval = cleaned.get('payload_format'), cleaned.get('expected_interval_s')
        if payload_format and interval and payload_format.time_unit == TimeUnit.EPOCH_S \
                and interval < WHOLE_SECONDS_MIN_INTERVAL:
            self.add_error('expected_interval_s', _(
                'Times in whole seconds cannot tell apart messages sent every second: send every %(seconds)d seconds '
                'or more, or use a format with milliseconds.') % {'seconds': WHOLE_SECONDS_MIN_INTERVAL})
        if interval and not self.instance._state.adding:
            for channel in self.instance.channels.filter(heartbeat_s__lt=interval).order_by('code'):
                self.add_error('expected_interval_s', _(
                    'Channel %(code)s stores at least every %(heartbeat)d seconds, more often than the device would send: '
                    'lengthen its heartbeat first.') % {'code': channel.code, 'heartbeat': channel.heartbeat_s})
                break
        if payload_format and 'payload_format' in self.changed_data and not self.instance._state.adding:
            why = unread(payload_format.shape, self.instance.channels.all())
            if why:
                self.add_error('payload_format', why)
        return cleaned


CHANNEL_TABS = [
    ('source', gettext_lazy('Source'), ['device', 'code', 'name', 'value_path', 'item_name', 'note']),
    ('quantity', gettext_lazy('Quantity and unit'), ['quantity', 'ph_scale', 'unit', 'unit_factor', 'unit_offset']),
    ('address', gettext_lazy('Address'), ['address_protocol', 'address']),
    ('reduction', gettext_lazy('Storing'), ['reduction', 'deadband', 'heartbeat_s', 'fresh_heartbeats', 'range_min',
                                            'range_max', 'state']),
    ('calibration', gettext_lazy('Calibration'), ['calibrate_every_days']),    # and its calibrations (ChannelCalibrations)
]
# Said of the address: the ingest reads MQTT alone, and nothing reads a PLC by it.
GATEWAY = gettext_lazy('Information only, for whoever sets up the gateway: messages are read over MQTT alone.')
# The fields a new channel takes from its quantity when they are left empty.
DEFAULTED = ('unit', 'reduction', 'deadband', 'heartbeat_s', 'range_min', 'range_max')


def number(value):
    """A catalogue number as the pages write it: 2, 0.02, -1000."""
    return format(Decimal(value).normalize(), 'f')


class AddressField(StoredJSONField):
    """A channel's address: a JSON object (an empty one for MQTT)."""

    def to_python(self, value):
        found = super().to_python(value if value not in (None, '') else '{}')
        if not isinstance(found, dict):
            raise ValidationError(_('The address is a JSON object, e.g. {"unit_id": 1, "function": 3, "register": '
                                    '40001}.'))
        return found


def default_fresh_s(quantity):
    """How long a value of the quantity is fresh when nobody chose otherwise: its heartbeat, the default number of times."""
    return quantities.get(quantity).heartbeat_s * Channel._meta.get_field('fresh_heartbeats').default


class ChannelForm(AsksLongerFresh, CodedFormMixin, TabbedForm):
    """A channel. Its device and its quantity are chosen once: the readings stored under its number mean that quantity
    of that device. A new channel's empty reduction fields take the quantity's defaults, and choosing the quantity shows
    them. Values fresh for longer than they were and than the quantity's default asks (AsksLongerFresh); fresh for so
    short that a normal delay leaves a gap is said, never refused (words.fresh_short)."""

    rare = ('item_name', 'note', 'unit_factor', 'unit_offset', 'deadband', 'heartbeat_s', 'fresh_heartbeats')
    again = ('device',)

    tabs = CHANNEL_TABS
    longer_fresh_tab = 'reduction'
    fixed_after_creation = ('device', 'quantity')
    refresh_on = ('quantity',)
    words_only = dict.fromkeys(('address_protocol', 'address'), GATEWAY)

    class Meta:
        model = Channel
        fields = tab_fields(CHANNEL_TABS)
        field_classes = {'address': AddressField}
        localized_fields = ['unit_factor', 'unit_offset', 'deadband', 'range_min', 'range_max']
        help_texts = {
            'quantity': quantities.PH_SCALE_NOTE,
            'ph_scale': quantities.PH_SCALE_HELP,
            'value_path': gettext_lazy('One object per message: a JSON pointer to this channel’s value, e.g. '
                                       '/tags/o2/value.'),
            'item_name': gettext_lazy('A list of items: the name the item of this channel has, e.g. do.'),
            'unit': gettext_lazy('The unit the instrument sends, when it differs from the quantity’s.'),
            'unit_factor': gettext_lazy('Stored value = factor × (calibrated value) + offset, in the quantity’s unit.'),
            'address': gettext_lazy('Where a PLC or field bus holds the value, as JSON. Modbus: unit_id, function, '
                                    'register; S7: db, offset; OPC UA: node_id; MQTT: nothing.'),
            'deadband': gettext_lazy('A value is stored again when it moves this much from the last stored one, in the '
                                     'quantity’s unit. Empty: the quantity’s default.'),
            'heartbeat_s': gettext_lazy('A value is stored at least this often even when it does not move. Fresh for '
                                        'the heartbeats below. Empty: the quantity’s default.'),
            'range_min': gettext_lazy('A value outside the range is stored, marked, and used nowhere. Empty on a new '
                                      'channel: what the quantity can be.'),
            'state': gettext_lazy('In maintenance its values are stored, marked, and used nowhere; retired, they are '
                                  'not listened to.'),
            'fresh_heartbeats': gettext_lazy('How many heartbeats a value stays fresh without a new one; then the place '
                                             'shows no recent data. 1 to 20. Empty: as it is (3 for a new channel).'),
            'calibrate_every_days': gettext_lazy('As the probe’s maker says, or as you do it. The day counts from the last '
                                                 'calibration below, and is said before it comes on Channels and on the '
                                                 'overviews; a calibration that changed nothing is added too, with the '
                                                 'same gain and offset. Empty: nothing is said.'),
        }
        widgets = {
            'note': forms.Textarea(attrs={'rows': 2}),
            'address': forms.Textarea(attrs={'rows': 3, 'spellcheck': 'false'}),
            **{name: forms.TextInput(attrs=SIGNED) for name in ('unit_factor', 'unit_offset', 'range_min', 'range_max')},
            'deadband': forms.TextInput(attrs=DECIMAL),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['device'].queryset = Device.objects.select_related('payload_format').order_by('code')
        adding = self.instance._state.adding
        self.stored_fresh_s = self.instance.fresh_s if not adding else None        # before the form's values are put on it
        for name in DEFAULTED:
            if adding:
                self.fields[name].required = False
        # Empty: as it is (a new channel: the platform's default, 3), so a form or a client that does not send it
        # changes nothing (cross review F10 made it the channel's own).
        self.fields['fresh_heartbeats'].required = False
        # A pH scale is a pH channel's alone (chk_sensors_channel_ph_scale): asked while the quantity is pH or not chosen.
        chosen = self.instance.quantity or (self.data.get(self.add_prefix('quantity')) if self.is_bound else None) \
            or (self.draft or {}).get('quantity')
        if chosen and chosen != PH:
            del self.fields['ph_scale']
        else:
            # Empty: as it is (a new channel: NBS), so a form or a client that does not send it changes nothing.
            self.fields['ph_scale'].required = False
        if not adding:
            self.tab_help['reduction'] = words.fresh_short(self.instance)
            day = read.calibration_days([self.instance]).get(self.instance.pk)
            self.tab_help['calibration'] = ' '.join(each for each in (
                f'{words.calibration_said(day)[1]}.' if day else '', withheld.said(self.instance)) if each)
        if 'ph_scale' in self.fields and not adding and self.instance.ph_scale_from is not None:
            self.tab_help['quantity'] = _('The pH scale was changed on %(time)s: what the probe measured before is used '
                                          'nowhere (its scale is not known).') % {
                'time': timezone.localtime(self.instance.ph_scale_from, zone_of(self.instance.device.site))
                .strftime('%d.%m.%Y %H:%M')}
        if adding and self.draft is not None and self.draft.get(DRAFT) == 'quantity' \
                and self.draft.get('quantity') in quantities.BY_CODE:
            for name, value in quantities.defaults(self.draft['quantity']).items():
                self.initial[name] = value
                self.draft = self.draft.copy()
                self.draft.pop(name, None)

    def get_initial_for_field(self, field, field_name):
        if self.instance._state.adding and field_name in DEFAULTED and field_name in self.initial \
                and self.draft is not None and self.draft.get(DRAFT) == 'quantity':
            return self.initial[field_name]
        return super().get_initial_for_field(field, field_name)

    def clean_fresh_heartbeats(self):
        found = self.cleaned_data.get('fresh_heartbeats')
        if found is None:
            return self.instance.fresh_heartbeats if self.instance.fresh_heartbeats is not None else                 Channel._meta.get_field('fresh_heartbeats').default
        return found

    def clean_ph_scale(self):
        """Empty: the channel's scale as it is (NBS for a new one)."""
        return self.cleaned_data.get('ph_scale') or self.instance.ph_scale or NBS

    def clean(self):
        cleaned = super().clean()
        code = cleaned.get('quantity') or getattr(self.instance, 'quantity', '')
        quantity = quantities.BY_CODE.get(code)
        device = cleaned.get('device') or (self.instance.device if self.instance.device_id else None)
        if quantity is None:
            return cleaned
        if self.instance._state.adding:
            defaults = quantities.defaults(code)
            ranged = cleaned.get('range_min') is None and cleaned.get('range_max') is None
            for name in DEFAULTED:
                if name in ('range_min', 'range_max'):
                    if ranged:
                        cleaned[name] = defaults[name]
                elif cleaned.get(name) in (None, ''):
                    cleaned[name] = defaults[name]
            for name in DEFAULTED:
                setattr(self.instance, name, cleaned[name])
        self._check_deadband(cleaned, quantity)
        self._check_range(cleaned, quantity)
        if device is not None:
            self._check_device(cleaned, device)
        if cleaned.get('heartbeat_s') and cleaned.get('fresh_heartbeats'):
            self.ask_longer_fresh(cleaned['heartbeat_s'] * cleaned['fresh_heartbeats'],
                                  None if self.instance._state.adding else self.stored_fresh_s, default_fresh_s(code))
        return cleaned

    def _check_deadband(self, cleaned, quantity):
        deadband = cleaned.get('deadband')
        if cleaned.get('reduction') == quantities.DEADBAND and deadband is not None and 0 < deadband < quantity.step:
            self.add_error('deadband', _('A deadband of %(value)s is finer than the precision of %(quantity)s, %(step)s: '
                                         'a smaller change is noise.') % {
                'value': number(str(deadband)), 'quantity': quantity.label, 'step': number(quantity.step)})

    def _check_range(self, cleaned, quantity):
        low, high = cleaned.get('range_min'), cleaned.get('range_max')
        if low is not None and high is not None and (low < quantity.low or high > quantity.high):
            self.add_error('range_max', _('The range %(low)s to %(high)s is outside what %(quantity)s can be: %(min)s to '
                                          '%(max)s.') % {
                'low': number(str(low)), 'high': number(str(high)), 'quantity': quantity.label,
                'min': number(quantity.low), 'max': number(quantity.high)})

    def _check_device(self, cleaned, device):
        heartbeat = cleaned.get('heartbeat_s')
        if heartbeat and heartbeat < device.expected_interval_s:
            self.add_error('heartbeat_s', _('A heartbeat of %(heartbeat)d seconds is shorter than the %(interval)d '
                                            'seconds the device sends every.') % {
                'heartbeat': heartbeat, 'interval': device.expected_interval_s})
        needed, give, unused, none = READ_BY[device.payload_format.shape]
        if not cleaned.get(needed):
            self.add_error(needed, give)
        if cleaned.get(unused):
            self.add_error(unused, none)


class SiteClockDateTimeField(forms.DateTimeField):
    """A moment typed on the clock of the channel's site (farm.models.site.zone_of), never the browser's. A time a
    change of clocks skips or repeats is refused, so a calibration never starts an hour off."""

    widget = MomentInput()

    def __init__(self, *args, zone=None, **kwargs):
        self.zone = zone
        super().__init__(*args, **kwargs)

    def prepare_value(self, value):
        if isinstance(value, datetime) and timezone.is_aware(value) and self.zone is not None:
            return timezone.make_naive(value, self.zone)
        return value

    def to_python(self, value):
        moment = super().to_python(value)
        if moment is None or self.zone is None:
            return moment
        return on_site_clock(timezone.make_naive(moment, timezone.get_current_timezone()), self.zone)


# The moment a wall-clock time (naive) is on a site's clock, refused when the clocks skip it or show it twice: the one
# check, core.dates.on_clock, under the name the sensors' forms and views use.
on_site_clock = on_clock


class CalibrationForm(BoundedModelForm):
    """A row of a channel's calibrations: from when, gain and offset, by whom."""

    class Meta:
        model = Calibration
        fields = ['valid_from', 'gain', 'offset', 'performed_by', 'note']
        localized_fields = ['gain', 'offset']
        widgets = {'gain': forms.TextInput(attrs=SIGNED), 'offset': forms.TextInput(attrs=SIGNED),
                   'note': forms.TextInput()}

    def __init__(self, *args, zone=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['valid_from'] = SiteClockDateTimeField(label=self.fields['valid_from'].label, zone=zone)

    def validate_constraints(self):
        # One row per moment spans the channel's whole history: the formset checks it, the database backs it.
        pass


class BaseCalibrationFormSet(HistoryFormSet):
    def get_form_kwargs(self, index):
        kwargs = super().get_form_kwargs(index)
        kwargs['zone'] = zone_of(self.instance.device.site) if self.instance.pk else None
        return kwargs

    def get_unique_error_message(self, unique_check):
        return _('Two calibrations start at the same moment.')


CalibrationFormSet = inlineformset_factory(
    Channel, Calibration, form=CalibrationForm, formset=BaseCalibrationFormSet,
    can_delete=True, max_num=200,       # of one save: the channel may have any number (core.crud.RowHistory)
)

CREDENTIAL_TABS = [('general', gettext_lazy('General'), ['username', 'is_enabled'])]


class CredentialForm(TabbedForm):
    """A broker credential: its user name and whether it may sign in. The secret is never a field: it is made on the
    server, shown once, and only its hash is kept (sensors/credentials.py)."""

    tabs = CREDENTIAL_TABS

    class Meta:
        model = Credential
        fields = tab_fields(CREDENTIAL_TABS)
        help_texts = {
            'username': gettext_lazy('The name the device or gateway signs in to the broker with. Letters, digits and '
                                     '. _ @ - only.'),
            'is_enabled': gettext_lazy('A disabled credential cannot sign in once the broker’s files are written again '
                                       '(manage.py sensor_broker_sync).'),
        }



BIND_TABS = [('general', gettext_lazy('Binding'), ['channel', 'target', 'role', 'valid_from', 'note',
                                                   bindings.CLOSED_DAYS_ACK])]
# The places a dialog or a chart names as "kind:pk": a unit (tank, pond, cage), a sampling point, a system, a piece of
# equipment. A channel is bound to the last three; a unit stands for its middle point (sensors/bindings.py `landing`).
PLACE_KINDS = {'unit': Tank, 'point': SamplingPoint, 'system': System, 'equipment': Equipment}


def place_of(value):
    """The unit, sampling point, system or piece of equipment a "kind:pk" names; None for anything else."""
    kind, _sep, pk = (value or '').partition(':')
    model = PLACE_KINDS.get(kind)
    try:
        return model.objects.filter(pk=pk).first() if model is not None and pk else None
    except (ValueError, ValidationError):
        return None


def place_choices(units=True):
    """The places, grouped: units (when asked), live active sampling points (the owner's code and the point's name),
    systems and pieces of equipment. A value is "kind:pk"."""
    points = SamplingPoint.objects.filter(is_active=True).with_owners()
    return [
        *([(_('Units'), [(f'unit:{unit.pk}', str(unit)) for unit in Tank.objects.order_by('code')])] if units else []),
        (_('Sampling points'), sorted(((f'point:{point.pk}', str(point)) for point in points), key=lambda item: item[1])),
        (_('Systems'), [(f'system:{system.pk}', str(system)) for system in System.objects.order_by('code')]),
        (_('Equipment'), [(f'equipment:{item.pk}', str(item)) for item in Equipment.objects.order_by('code')]),
    ]


def closed_days_box():
    return forms.CharField(label=gettext_lazy('Go on: the closed days stay as they are'), required=False,
                           widget=AcknowledgeInput, help_text=gettext_lazy('Going on is logged as critical.'))


class AsksClosedDays:
    """The box of a dialog that ends a channel's binding before closed probe days of it (sensors/bindings.py
    `closed_days_left`): there only when there are such days, its value their fingerprint (AcknowledgeInput), so a
    dialog whose days changed meanwhile asks again. The form declares `closed_days_ack = closed_days_box()`, a dialog
    not sent yet has none (`carry_closed_days` in __init__), and `ask_closed_days` in clean keeps or drops it."""

    def carry_closed_days(self):
        if not self.is_bound:
            self.fields.pop(bindings.CLOSED_DAYS_ACK, None)

    def ask_closed_days(self, cleaned, ends):
        left = bindings.closed_days_left(ends)
        if not left:
            self.fields.pop(bindings.CLOSED_DAYS_ACK, None)
            return left
        self.fields[bindings.CLOSED_DAYS_ACK].widget.fingerprint = left.fingerprint
        if cleaned.get(bindings.CLOSED_DAYS_ACK) != left.fingerprint:
            self.add_error(bindings.CLOSED_DAYS_ACK, left.said)
        return left


class BindForm(AsksClosedDays, TabbedForm):
    """The Move dialog: bind a channel from a moment to a sampling point, a system or a piece of equipment (one choice,
    `target`, that fills the column of its kind). The channel's open binding ends at that moment (sensors/bindings.py).
    The moment is typed on the clock of the place's site (sensors/bindings.py `clock`)."""

    rare = ('note',)

    tabs = BIND_TABS
    target = forms.ChoiceField(label=gettext_lazy('Bound to'))
    valid_from = forms.DateTimeField(label=gettext_lazy('From'),
                                     widget=MomentInput())
    closed_days_ack = closed_days_box()

    class Meta:
        model = Binding
        fields = ['channel', 'role', 'valid_from', 'note']
        help_texts = {
            'note': gettext_lazy('e.g. moved to the new tank after the grading'),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['channel'].queryset = Channel.objects.select_related('device__site').order_by('device__code', 'code')
        self.fields['target'].choices = [('', _('Select a place')), *place_choices(units=False)]
        self.fields['target'].help_text = _('A water value goes to a sampling point or a system; a process value '
                                            '(flow, level, power…) to a piece of equipment or a system.')
        self.fields['valid_from'].help_text = _('On the clock of the place’s site. Its binding until now ends then.')
        self.carry_closed_days()

    def clean(self):
        cleaned = super().clean()
        channel, chosen = cleaned.get('channel'), cleaned.get('target', '')
        target = place_of(chosen)
        if chosen and target is None:
            self.add_error('target', _('Choose a place from the list.'))
        if channel is None or target is None:
            return cleaned
        if cleaned.get('valid_from') is not None:
            wall = timezone.make_naive(cleaned['valid_from'], timezone.get_current_timezone())
            try:
                cleaned['valid_from'] = on_site_clock(wall, bindings.clock(channel.device, target))
            except ValidationError as error:
                self.add_error('valid_from', error)
                return cleaned
        # The rules of a move (sensors/bindings.py), said on the form before it is sent; the move checks them again.
        for field, message in bindings.refusals(channel, target, cleaned.get('role'),
                                                cleaned.get('valid_from') or timezone.now()):
            self.add_error(field, message)
        self.ask_closed_days(cleaned, [
            (channel.bindings.filter(valid_to__isnull=True).first(), cleaned.get('valid_from'), target)])
        cleaned['target_kind'], cleaned['target_object'] = bindings.kind_of(target), target
        return cleaned

    def _check_conditional_constraints(self, cleaned):
        # The channel's period overlaps its own open binding, which the move ends: sensors/bindings.py checks the
        # moment, the database the rest.
        pass


EDIT_BINDING_TABS = [('general', gettext_lazy('Binding'), ['valid_to', 'note', bindings.CLOSED_DAYS_ACK])]


class BindingForm(AsksClosedDays, TabbedForm):
    """An existing binding: only its end and its note change; where and from when it held is history (a move is a new
    binding)."""

    tabs = EDIT_BINDING_TABS
    closed_days_ack = closed_days_box()

    class Meta:
        model = Binding
        fields = ['valid_to', 'note']
        help_texts = {'valid_to': gettext_lazy('When the channel stopped being here; empty while it still is.')}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        zone = bindings.clock(self.instance.channel.device, self.instance.target) if self.instance.channel_id else None
        self.fields['valid_to'] = SiteClockDateTimeField(label=self.fields['valid_to'].label, required=False, zone=zone,
                                                         help_text=self.fields['valid_to'].help_text)
        if self.instance.channel_id:
            WithheldField.put(self)
        self.carry_closed_days()

    def clean(self):
        cleaned = super().clean()
        # the binding as it is stored: its end moved back leaves the closed days between (one moved on leaves none)
        stored = Binding.objects.filter(pk=self.instance.pk).first()         # None: the form without a binding
        self.instance.closed_days_left = self.ask_closed_days(cleaned, [(stored, cleaned.get('valid_to'), None)])
        return cleaned

    def clean_valid_to(self):
        if self.instance.channel_id and 'valid_to' in self.instance.withheld:
            return self.instance.valid_to
        value = self.cleaned_data.get('valid_to')
        if value is not None and value > timezone.now():
            raise ValidationError(_('A binding cannot end in the future.'))
        # only what the person changes: an end that stays as the page showed it is not questioned (its note is edited)
        was = self.initial.get('valid_to')
        shown = (was, was and was.replace(microsecond=0), was and was.replace(second=0, microsecond=0))
        if value not in shown:
            first, last = sorted((value, was), key=lambda end: (end is None, end or 0))       # no end: the last
            refusal = (bindings.withheld_refusal(self.instance.channel, first, last, self.instance.target)
                       or bindings.end_refusal(self.instance, value))
        else:
            refusal = ''
        if refusal:
            raise ValidationError(refusal)
        return value


OUT = 'out'


class DeviceMoveForm(AsksClosedDays, forms.Form):
    """The Move device dialog: a whole device (a portable probe) to a unit, a sampling point, a system or a piece of
    equipment, or out of the water, from a moment typed on the clock of the place's site (sensors/bindings.py
    `move_device`, `clock`). Choosing the device, the place or the role renders the dialog again with where each channel
    will land (`refresh_on`, saving nothing)."""

    rare = ('note',)

    refresh_on = ('device', 'target', 'role')
    device = forms.ModelChoiceField(label=gettext_lazy('Device'), queryset=Device.objects.none())
    target = forms.ChoiceField(label=gettext_lazy('Move to'))
    role = forms.ChoiceField(label=gettext_lazy('Role'), choices=Binding.Role.choices, initial=Binding.Role.PRIMARY)
    valid_from = forms.DateTimeField(label=gettext_lazy('From'), widget=MomentInput())
    note = forms.CharField(label=gettext_lazy('Note'), max_length=300, required=False,
                           help_text=gettext_lazy('e.g. moved to the new tank after the grading'))
    closed_days_ack = closed_days_box()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['device'].queryset = Device.objects.select_related('site').order_by('code')
        self.fields['target'].choices = [('', _('Select a place')), (OUT, _('Out of the water (not placed)')),
                                         *place_choices()]
        self.fields['target'].help_text = _('A unit takes the water values at its middle point; a system takes them '
                                            'as its own water. A process value goes to a system or a piece of '
                                            'equipment.')
        self.fields['valid_from'].help_text = _('On the clock of the place’s site. Every channel’s binding until now '
                                                'ends then.')
        for name in self.refresh_on:
            self.fields[name].widget.attrs['data-refresh'] = DRAFT
        self.carry_closed_days()

    def chosen(self):
        """(device, place, out) as far as the data names them: for the landing shown before the move."""
        data = self.data if self.is_bound else self.initial
        device_id, value = str(data.get('device') or ''), data.get('target') or ''
        device = None
        try:
            device = Device.objects.select_related('site').filter(pk=device_id).first() if device_id else None
        except (ValueError, ValidationError):
            pass
        return device, (None if value == OUT else place_of(value)), value == OUT

    def clean(self):
        cleaned = super().clean()
        device, chosen = cleaned.get('device'), cleaned.get('target', '')
        place = None if chosen == OUT else place_of(chosen)
        if chosen and chosen != OUT and place is None:
            self.add_error('target', _('Choose a place from the list.'))
            return cleaned
        cleaned['place'] = place
        if device is not None and cleaned.get('valid_from') is not None:
            wall = timezone.make_naive(cleaned['valid_from'], timezone.get_current_timezone())
            try:
                cleaned['valid_from'] = on_site_clock(wall, bindings.clock(device, place))
            except ValidationError as error:
                self.add_error('valid_from', error)
        at = cleaned.get('valid_from')
        self.ask_closed_days(cleaned, [] if device is None or not chosen or at is None else [
            (step.current, at, step.place) for step in bindings.plan_device(device, place, at)])
        return cleaned


ALARM_TABS = [('general', gettext_lazy('Alarm rule'), ['channel', 'quantity', 'kind', 'threshold', 'for_s', 'hysteresis',
                                                        'severity', 'is_active', 'off_reason'])]
# The right that switches a default rule off (owner decision of 2026-11-20): Delete on Alarm rules, the right that ends a
# rule's alarms (config/access.py says it under the area); a default rule itself is never deleted.
SWITCH_OFF = 'sensors.delete_alarmrule'


class AlarmRuleForm(TabbedForm):
    """An alarm rule: on one channel or on every channel of a quantity. Its events are alarms (Company › Alarms).

    A default rule (AlarmRule.is_default) keeps what it is (DEFAULT_FIXED, shown and not editable): its severity is the
    farm's, and switching it off takes the Delete right (SWITCH_OFF) and a reason, which goes when it is switched on
    again. Another rule has no reason field."""

    tabs = ALARM_TABS

    class Meta:
        model = AlarmRule
        fields = tab_fields(ALARM_TABS)
        localized_fields = ['threshold', 'hysteresis']
        widgets = {'threshold': forms.TextInput(attrs=SIGNED), 'hysteresis': forms.TextInput(attrs=DECIMAL)}
        help_texts = {
            'quantity': gettext_lazy('Instead of one channel: every active channel of this quantity.'),
            'threshold': gettext_lazy('In the quantity’s unit; for a rate, the change over the time below. A water value, '
                                      'a pH among them, takes no above or below here: the water limits judge its level '
                                      '(a pH on the NBS scale). A rate of pH is about the same on every scale, and does '
                                      'not compare a value with one from before the channel’s pH scale was changed.'),
            'for_s': gettext_lazy('Above or below: the value must have been past the threshold for this whole time. No '
                                  'fresh value: this long past the channel’s freshness. A rate: the change over this '
                                  'time.'),
            'hysteresis': gettext_lazy('An open alarm closes only once the value is back past the threshold by this much.'),
            'off_reason': gettext_lazy('Needed to switch a default rule off: what then tells that a probe of this '
                                       'quantity stopped sending. Logged.'),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields['channel'].queryset = Channel.objects.select_related('device').order_by('device__code', 'code')
        if not self.instance.is_default:
            del self.fields['off_reason']
            return
        for name in DEFAULT_FIXED:
            self.fields[name].disabled = True
            self.fields[name].required = False
        self.tab_help['general'] = gettext_lazy(
            'The default rule of this quantity: every channel of it raises this alarm once its value is no longer fresh '
            '(its heartbeat times its fresh heartbeats, set on the channel), whatever its pH scale. Its severity can be '
            'changed; switching it off takes the Delete right on Alarm rules and a reason.')

    def tryout(self):
        """What the classic page says after the fields (sensors/tryout.py `said`)."""
        from .tryout import said
        return said(self)

    def clean(self):
        cleaned = super().clean()
        if not self.instance.is_default or 'is_active' not in cleaned:
            return cleaned
        if cleaned['is_active']:
            cleaned['off_reason'] = ''                  # on again: the reason it was off goes, logged as a change
        elif self.initial.get('is_active') and (self.user is None or not self.user.has_perm(SWITCH_OFF)):
            self.add_error('is_active', _('Switching a default rule off takes the Delete right on Alarm rules.'))
        return cleaned
