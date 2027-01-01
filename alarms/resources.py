from django.utils import formats, timezone
from django.utils.translation import gettext, gettext_lazy as _

from core import listprops as L
from core.crud import Resource
from core.dbgrid import PAGE_SIZE

from . import read
from .forms import ParameterDeadbandForm, RecipientRuleForm, SeverityPolicyForm
from .models import ParameterDeadband, RecipientRule, SeverityPolicy


class RecipientRuleResource(Resource):
    """Who is notified of which alarms, at which level (Company › Alarms › Alarm recipients)."""

    model = RecipientRule
    form_class = RecipientRuleForm
    name, plural = _('alarm recipient rule'), _('alarm recipient rules')
    url_prefix = 'alarms/recipients'
    list_template = 'alarms/recipientrule_list.html'
    # The page's safety lines, one template for every look: whether the alarms are checked and sent, then its notices
    # (nothing is sent; a rule that names people without Oversee; a time nobody is on shift) and who would be told now. The classic list draws them in its `above` and
    # `notice` blocks, the new look above its list (landing review 5, N7).
    list_above_next = 'alarms/_recipient_above_next.html'
    # The list in the new look (core/listprops.py), in the classic list's words (alarms/recipientrule_list.html).
    search_placeholder = _('Search')
    empty_text = _('Nobody is notified of an alarm until a rule says who: a role or a person, on a site or every site, from a '
                   'severity, at a level.')
    icon = 'send'
    page_size = PAGE_SIZE

    @classmethod
    def queryset(cls):
        return super().queryset().select_related('site', 'production_department', 'role', 'user')

    @classmethod
    def filter_list(cls, request, objects):
        now = timezone.now()
        return objects, {'connected': read.connected(), 'outsiders': read.rules_naming_outsiders(),
                         'told': read.told_now(request.user, now), 'told_at': now, 'empty_shifts': read.empty_shifts(now)}

    @classmethod
    def list_rows(cls, view, objects, context):
        """Each rule: its level, who (a person or a role, and whether only while on shift), where, from which severity,
        by which channel, and whether it is active (Inactive as the classic page's red badge: nobody is told through it)."""
        def who(rule):
            if rule.user:
                return rule.user.get_full_name() or rule.user.get_username()
            return str(rule.role)

        return {
            'columns': [L.column('level', _('Level'), numeric=True), L.column('who', _('Who')),
                        L.column('where', _('Where')), L.column('severity', _('At least')),
                        L.column('channel', _('Channel')), L.column('state', _('State'))],
            'rows': [L.row(rule.pk, {
                'level': L.cell(rule.level),
                'who': L.title(view, context, rule, who(rule),
                               sub=[gettext('Only while on shift') if rule.on_shift_only else '']),
                'where': L.cell(rule.production_department or rule.site or gettext('Every site')),
                'severity': L.cell(rule.get_min_severity_display()),
                'channel': L.cell(rule.get_channel_display()),
                'state': L.cell(gettext('Active')) if rule.is_active else L.badge('closed', gettext('Inactive')),
            }, L.edit_delete(view, context, rule, who(rule))) for rule in objects],
        }


class SeverityPolicyResource(Resource):
    """The rules of each severity (Company › Alarms › Alarm severity rules): one row per severity, seeded, changed only."""

    model = SeverityPolicy
    form_class = SeverityPolicyForm
    name, plural = _('alarm severity rule'), _('alarm severity rules')
    url_prefix = 'alarms/severity-rules'
    actions = ('change',)
    list_template = 'alarms/severitypolicy_list.html'
    # the classic list's {% alarm_watch %}, unusual values and the skew note, drawn by the server (review 1, R1-2)
    list_above_next = 'alarms/_rules_above_next.html'
    # The list in the new look (core/listprops.py), in the classic list's words (alarms/severitypolicy_list.html).
    search_placeholder = _('Search')
    empty_text = _('One rule per severity is made by the platform; it is changed, never added or deleted.')
    icon = 'timer'
    # Each setting of a severity as a column of its list: (key, its column's words, the field).
    SETTINGS = (('on', _('Raise after (seconds)'), 'on_delay_seconds'), ('off', _('Clear after (seconds)'), 'off_delay_seconds'),
                ('escalate', _('Escalate after (minutes)'), 'escalation_minutes'),
                ('repeat', _('Tell again after (minutes)'), 'repeat_minutes'),
                ('shift', _('Warn of an empty shift ahead (days)'), 'shift_ahead_days'),
                ('attempts', _('Delivery attempts'), 'delivery_attempts'), ('retry', _('Retry after (seconds)'), 'retry_seconds'),
                ('snooze', _('Longest snooze (minutes)'), 'shelve_max_minutes'),
                ('flood', _('A flood from (alarms)'), 'flood_count'), ('window', _('Flood window (seconds)'), 'flood_window_seconds'),
                ('follow', _('Follow-up after (seconds)'), 'follow_up_seconds'),
                ('skew', _('Device clock off by more than (seconds)'), 'clock_skew_seconds'),
                ('deadband', _('Device clock deadband (seconds)'), 'clock_skew_deadband_seconds'))

    @classmethod
    def filter_list(cls, request, objects):
        """The unusual values of the rows (SeverityPolicy.advice), and what the ingest contract's future skew leaves of
        a device clock ahead (round-2 review N3), shown above them."""
        from sensors.models import Contract
        advice, notes = [line for policy in objects for line in policy.advice()], []
        contract = Contract.objects.first()
        topped = [policy for policy in objects if contract is not None
                  and policy.clock_skew_seconds > contract.future_skew_s]
        if topped:
            notes.append(_('The ingest replaces a device time further ahead than %(seconds)d s (its contract’s future '
                            'skew) by the time it received the value: the values stay right, and a device clock ahead '
                            'tops out at the warning “more than %(seconds)d s ahead”. %(levels)s is reached only by a '
                            'clock behind.') % {'seconds': contract.future_skew_s,
                                                'levels': ', '.join(str(policy) for policy in topped)})
        return objects, {'advice': advice, 'notes': notes}

    @classmethod
    def list_rows(cls, view, objects, context):
        """Each severity's rules as a card, a line a setting (two rows of fourteen columns showed nine of them on an office
        screen; its unusual values and the skew note are the server's, above the list: alarms/_rules_above_next.html)."""
        return {
            'cards': L.cards(),
            'columns': [L.column('severity', _('Severity')),
                        *(L.column(key, label, numeric=True) for key, label, _field in cls.SETTINGS)],
            'rows': [L.row(policy.pk, {
                'severity': L.title(view, context, policy, policy.get_severity_display()),
                **{key: L.cell(formats.localize(getattr(policy, field))) for key, _label, field in cls.SETTINGS},
            }, L.edit_delete(view, context, policy, policy.get_severity_display())) for policy in objects],
        }


class ParameterDeadbandResource(Resource):
    """The deadband of each water parameter (Company › Alarms › Alarm deadbands)."""

    model = ParameterDeadband
    form_class = ParameterDeadbandForm
    name, plural = _('alarm deadband'), _('alarm deadbands')
    url_prefix = 'alarms/deadbands'
    list_template = 'alarms/parameterdeadband_list.html'
    # the classic list's {% alarm_watch %} and unusual deadbands, drawn by the server (review 1, R1-2)
    list_above_next = 'alarms/_rules_above_next.html'
    # The list in the new look (core/listprops.py), in the classic list's words (alarms/parameterdeadband_list.html).
    search_placeholder = _('Search')
    empty_text = _('A parameter without a deadband clears its alarm as soon as a fresh value is back inside the limit.')
    icon = 'gauge'

    @classmethod
    def filter_list(cls, request, objects):
        """The unusual deadbands (ParameterDeadband.advice against the live water limits), shown above them."""
        from farm.models import WaterLimit
        limits = {}
        for row in WaterLimit.objects.all():
            limits.setdefault(row.parameter, []).append(row)
        return objects, {'advice': [line for row in objects for line in row.advice(limits.get(row.parameter, []))]}

    @classmethod
    def list_rows(cls, view, objects, context):
        """Each parameter's deadband (the unusual ones, against the live water limits, are the server's warnings above
        the list: alarms/_rules_above_next.html)."""
        return {
            'columns': [L.column('parameter', _('Parameter')), L.column('deadband', _('Deadband'), numeric=True)],
            'rows': [L.row(row.pk, {
                'parameter': L.title(view, context, row, row.get_parameter_display()),
                'deadband': L.cell(formats.localize(row.deadband.normalize())),
            }, L.edit_delete(view, context, row, row.get_parameter_display())) for row in objects],
        }
