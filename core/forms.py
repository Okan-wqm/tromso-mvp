from django import forms
from django.conf import settings
from django.contrib.auth import forms as auth_forms, get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _, pgettext_lazy

from . import access, accountmail, navigation
from .crud import TabbedForm, tab_fields
from .language import account_language, save_account_language
from .models import PlatformSettings
from .people import refuse_same_name, username_problem
from .signin import Held

User = get_user_model()


class PermissionMatrix(forms.CheckboxSelectMultiple):
    """A role's permissions as the access matrix (core.access): a row per area under its group, a
    column per action, a box only where the area offers the action. Create, Edit and Delete point at
    their row's Read box (data-requires, see frontend/components.ts), as access.implied adds it on save."""

    template_name = 'core/widgets/permission_matrix.html'

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        options = {access.perm_name(option['value'].instance): option
                   for _, group, _ in context['widget']['optgroups'] for option in group}
        sections = {}
        for area in access.areas():
            cells = {action: options.get(area.perm(action)) for action in area.actions}
            read = cells.get(access.READ)
            for action, cell in cells.items():
                if cell and read and action in access.INCLUDES_READ:
                    cell['attrs']['data-requires'] = read['attrs']['id']
            sections.setdefault(area.group, []).append(
                {'label': area.label, 'cells': [(label, cells.get(action)) for action, label in access.ACTIONS],
                 # under the area: what its rights also reach (Area.note), then its lines shown only to some
                 'notes': [*([area.note] if area.note else []), *([area.duties] if area.duties else []),
                           *navigation.notes(area.perm(access.READ))]})
        context['widget']['columns'] = [label for _, label in access.ACTIONS]
        context['widget']['sections'] = sections.items()
        return context


ROLE_FORM_TABS = [('role', _('Role'), ['name', 'permissions'])]


class RoleForm(TabbedForm):
    tabs = ROLE_FORM_TABS

    class Meta:
        model = Group
        fields = tab_fields(ROLE_FORM_TABS)
        labels = {'name': _('Role name'), 'permissions': _('Permissions')}
        help_texts = {'permissions': _('Create, Edit and Delete include Read. '
                                       'Roles and users are managed by the platform admin only.')}
        error_messages = {'name': {'unique': _('Another role already uses this name.')}}
        widgets = {
            'name': forms.TextInput(attrs={'placeholder': _('e.g. Site manager')}),
            'permissions': PermissionMatrix,
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Only what the matrix offers: saving the role sets exactly the ticked boxes.
        self.fields['permissions'].queryset = access.permissions()

    # the database's own refusals of a second one, for two saved at once (core.crud.constraint_error)
    unique_indexes = {'auth_group_name_key': 'name', 'uniq_auth_group_name_folded': 'name'}

    def clean_name(self):
        name = self.cleaned_data['name'].strip()
        refuse_same_name(self, 'name', name)
        return name

    def clean_permissions(self):
        names = access.implied(access.perm_name(permission) for permission in self.cleaned_data['permissions'])
        return [permission for permission in self.fields['permissions'].queryset
                if access.perm_name(permission) in names]


USER_FORM_TABS = [('account', _('Account'), [
    'username', 'first_name', 'last_name', 'email', 'language', 'is_active', 'groups'])]


class UserForm(TabbedForm):
    """A person's account. Who may sign in is `is_active`: people are deactivated, not deleted, so
    their name stays on their history. Platform admin status is not set here. The language is kept on
    the person's profile (core.language)."""

    tabs = USER_FORM_TABS
    language = forms.ChoiceField(
        label=_('Language'), required=False, choices=[('', _('Browser default'))] + settings.LANGUAGES,
        help_text=_('The language of the console and of the emails this person gets. '
                    'Left empty, it follows their browser.'),
    )

    class Meta:
        model = User
        fields = tab_fields(USER_FORM_TABS)
        labels = {'username': _('Username'), 'first_name': _('First name'), 'last_name': _('Last name'),
                  'email': _('Email'), 'is_active': _('Active'), 'groups': _('Roles')}
        help_texts = {
            'username': _('Used to sign in. Letters, digits and . + - _ only, never an e-mail address: it is shown '
                          'on every record the person saves.'),
            'email': _('The invitation to set a password is sent here. Without an address the person cannot be '
                       'invited, and cannot sign in until one is added.'),
            'is_active': _('Inactive people cannot sign in.'),
            'groups': _('What the person can open and change. Without a role they see only the overview.'),
        }
        widgets = {
            'username': forms.TextInput(attrs={'placeholder': _('e.g. kari.nordmann')}),
            'email': forms.EmailInput(attrs={'placeholder': 'email@example.com'}),
            'groups': forms.CheckboxSelectMultiple(attrs={'class': 'choices'}),
        }

    def __init__(self, *args, editor, **kwargs):
        super().__init__(*args, **kwargs)
        self.editor = editor
        self.initial['language'] = account_language(self.instance) or ''
        self.fields['groups'].queryset = Group.objects.order_by('name')
        if self.instance._state.adding:
            # A new person has no password until they set one through the invitation link.
            self.instance.set_unusable_password()

    unique_indexes = {'auth_user_username_key': 'username', 'uniq_auth_user_username_folded': 'username'}

    def _save_m2m(self):
        super()._save_m2m()
        save_account_language(self.instance, self.cleaned_data['language'])

    def clean_email(self):
        """An address belongs to one person; it may be left out (the person then cannot be invited: accountmail)."""
        email = self.cleaned_data['email']
        if email and User.objects.exclude(pk=self.instance.pk).filter(email__iexact=email).exists():
            raise ValidationError(_('Another user already uses this email.'))
        return email

    def clean_username(self):
        """A handle, never an e-mail address (core.people.username_problem: REVIEW-12b M1, 12b-G1)."""
        username = self.cleaned_data['username']
        problem = username_problem(username)
        if problem:
            raise ValidationError(problem)
        refuse_same_name(self, 'username', username)
        return username

    def clean_is_active(self):
        active = self.cleaned_data['is_active']
        if not active and self.instance.pk == self.editor.pk:
            raise ValidationError(_('You cannot deactivate your own account.'))
        return active


class PasswordResetForm(auth_forms.PasswordResetForm):
    """Django's "Forgot your password?" form, also for people who have not set a password yet: users the platform
    admin creates start without one, so this is how an invited person whose link has expired gets a new one
    themselves. The mail takes the one path every account e-mail takes (core.accountmail)."""

    def save(self, **kwargs):
        """Hands the address over and nothing else (accountmail.reset_later): no account is looked up here, so the
        request does the same work and takes the same time for every address, and the page is told nothing: an
        address without an account, a request held back and a mail that failed are answered like one that went
        out. What Django's view hands over (the request, the templates' names) is not used: the link starts with the
        configured public address."""
        accountmail.reset_later(self.cleaned_data['email'])


class SignInForm(Held, auth_forms.AuthenticationForm):
    """The console's sign-in, with the wait after wrong passwords (core.signin)."""


PLATFORM_TABS = [
    ('records', _('Records'), ['correction_window_days', 'second_approval_withdrawal', 'unknown_withdrawal_days',
                               'minimum_withdrawal_degree_days', 'off_text_withdrawal_factor',
                               'off_text_withdrawal_degree_days', 'same_substance_days', 'treatment_effect_days']),
    ('clocks', _('Clocks'), ['clock_tolerance_seconds']),
    ('plans', _('Plans'), ['plan_horizon_days', 'ration_default_temperature_c', 'ration_temperature_max_age_hours']),
    ('degree_days', _('Degree-days'), ['sensor_day_hours', 'sensor_hold_seconds', 'assumption_cap_days',
                                         'probe_sample_tolerance_c']),
    ('schedule', _('Shift schedule'), ['plan_batch_cells']),
    ('feed_plan', _('Feed plan'), ['feed_plan_margin_days', 'feed_plan_default_days', 'feed_plan_warning_days',
                                   'feed_plan_order_margin_days', 'feed_plan_cover_days']),
    ('units', _('Production units'), ['capacity_high_percent']),
    ('feeding', _('Feeding'), ['feeding_ack_percent', 'ration_ack_factor', 'weigh_soon_days', 'weigh_now_days']),
    ('store', pgettext_lazy('the stock store', 'Store'), ['expiry_warning_days']),
    ('reports', _('Reports'), ['report_weighing_days', 'duty_soon_days']),
    ('tasks', _('Tasks'), ['task_ahead_days']),
    ('experiments', _('Experiments'), ['share_ending_days']),
    ('water', _('Water'), ['oxygen_tolerance_pct', 'calculated_co2_counts', 'salted_window_days', 'salted_spread_hours']),
    ('sensors', _('Sensors'), ['device_offline_intervals', 'calibration_soon_days']),
    ('round', _('Daily round'), ['round_by_hour', 'round_named_until_hour']),
    ('server', _('Server'), ['server_silent_minutes']),
    ('sea', _('Sites at sea'), ['sea_unit_max_fish', 'cage_max_density', 'fallow_months', 'chitin_months']),
    ('sign_in', _('Sign-in'), ['signin_tries', 'signin_wait_seconds', 'signin_wait_max_minutes', 'signin_log_days']),
    ('unusual', _('Typed wrong?'), ['unusual_loss_percent', 'unusual_weight_percent', 'least_weighed_fish',
                                       'weight_spread_percent', 'least_feed_per_growth', 'unusual_dose_percent',
                                       'unusual_bath_percent']),
]


class PlatformSettingsForm(TabbedForm):
    """The platform owner's settings (core.models.PlatformSettings); the bounds are the database's, and every number
    input says them (core.crud.BoundedModelForm)."""

    tabs = PLATFORM_TABS

    class Meta:
        model = PlatformSettings
        fields = tab_fields(PLATFORM_TABS)
        help_texts = {
            'correction_window_days': _('How many days back a daily record (a stock operation, a feeding, a water sample, '
                                        'a movement of the store, a plan, a treatment) may be dated, how old a record '
                                        'may be voided, and how long after its last day an approved leave may still be '
                                        'shortened or cancelled. Older records stay as they are. 1 to 3650; 31 until you '
                                        'set another.'),
            'plan_batch_cells': _('How many days of the shift schedule may be planned in one go (a paint over the '
                                  'week’s grid: people times days). More than this is refused, and the person paints '
                                  'fewer and repeats. 1 to 5000; 500 until you set another.'),
            'second_approval_withdrawal': _('When ticked, going on past a medicine withdrawal (a harvest during one, a '
                                            'treatment reaching back over a harvest) needs a second person’s approval. '
                                            'That approval is not built yet: while this is ticked, every such step is '
                                            'refused, so nobody goes on alone.'),
            'unknown_withdrawal_days': _('How many days after a course’s last day a medicine withdrawal whose end is '
                                         'unknown because nothing says how long it lasts (a medicine with no '
                                         'withdrawal recorded for the species, medicated feed with no treatment) '
                                         'holds the fish, and never less than the minimum in degree-days below. '
                                         'After both the fish are no longer held, and the course is '
                                         'listed as unresolved on the Treatments page until it is given an end. A '
                                         'withdrawal in degree-days is never let go this way: it holds until the water '
                                         'temperature is recorded or the species’ assumed temperature is set. 1 to '
                                         '3650; 180 until you set another. A change that would free fish held today, '
                                         'hold fish again or bring a recorded harvest inside a withdrawal asks '
                                         'first.'),
            'minimum_withdrawal_degree_days': _('The fewest degree-days a medicine withdrawal holds the fish when no '
                                                'product text gives one for them: a withdrawal the vet has set, and '
                                                'one whose end is unknown. Restkontrollforskriften § 9b: at least 500 '
                                                'for a medicine without a Norwegian withdrawal for fish. It only ever '
                                                'makes a withdrawal end later. 0 to 5000 (0: none); 500 until you set '
                                                'another. The farm’s vet confirms it before go-live. A change that '
                                                'would free fish held today, hold fish again or bring a recorded '
                                                'harvest inside a withdrawal asks first.'),
            'off_text_withdrawal_factor': _('A medicine given in a larger dose, or for another length of time, than its '
                                            'product text says: how many times the withdrawal of the product text counts, '
                                            'rounded up. Regulation (EU) 2019/6, art. 115 (Mattilsynet, Tilbakeholdelsestider): '
                                            '1.5 for fish, and no less can be set. The withdrawal on the prescription counts '
                                            'when it is longer. 1.5 to 5; 1.5 until you set another. A change that would free '
                                            'fish held today, hold fish again or bring a recorded harvest inside a withdrawal '
                                            'asks first.'),
            'off_text_withdrawal_degree_days': _('The fewest degree-days it holds the fish when the product text says no '
                                                 'withdrawal (0). The same article: 25 degree-days. 25 to 500; 25 until you '
                                                 'set another.'),
            'same_substance_days': _('A treatment with the same active substance as one some of the same fish had within so many '
                                     'days is asked about before it is saved, because each repeat selects for the lice or '
                                     'bacteria that survived. It never stops a treatment, and vaccines and sedatives are not '
                                     'asked about. No rule gives a number: agree it with the vet. 1 to 730; 90 until you set '
                                     'another.'),
            'treatment_effect_days': _('So many days after its last day, a treatment whose effect nobody has evaluated is '
                                       'listed under Needs attention until somebody does. Luseforskriften § 9 asks for the '
                                       'evaluation after every medicinal treatment against sea lice. 1 to 90; 14 until you '
                                       'set another.'),
            'clock_tolerance_seconds': _('How far ahead of the server’s clock a water value may be stamped and still '
                                         'count as fresh (a device or tablet clock a little fast). A value further ahead, '
                                         'up to an hour, still decides its unit’s status and its alarm, but is not shown '
                                         'as the newest. 0 to 3600; 300 until you set another.'),
            'plan_horizon_days': _('How many days ahead a production plan walks a batch’s growth. A target weight not '
                                   'reached within them is said as not reached. 7 to 3650; 730 until you set '
                                   'another.'),
            'ration_default_temperature_c': _('The water temperature a ration is read at where none is measured, no '
                                              'temperature profile is in force and the species has no optimum '
                                              'temperature of its own (Setup › Reference data › Species). Feed '
                                              'recorded above a ration read at it still counts as growth. 0 to 40 °C; '
                                              '10.0 until you set another.'),
            'ration_temperature_max_age_hours': _('How long a measured water temperature gives the ration. Past it, a '
                                                  'temperature profile in force for the fish (Setup › Feeding rules › '
                                                  'Water temperature profiles) gives the ration instead, and the meal board '
                                                  'says the measured one is too old; without a profile the measured one '
                                                  'stays, however old. 1 to 8760 hours; 48 until you set another.'),
            'sensor_day_hours': _('How many of a day’s hours must each hold a good reading of a temperature probe before '
                                  'the probe’s daily mean counts for a medicine withdrawal or a purging fast. 12 to '
                                  '24; 20 until you set another. It applies to the days closed from now on: a closed '
                                  'day keeps the hours it was closed with.'),
            'sensor_hold_seconds': _('How long one probe reading stands for the water when no next one comes: its part '
                                     'of the daily mean. 60 to 3600 (an hour at most); 3600 until you set another. A '
                                     'closed day keeps the value it was closed with.'),
            'assumption_cap_days': _('A day without a measured water temperature counts at the species’ assumed '
                                     'temperature, but never above the coldest daily mean measured in this many '
                                     'calendar days before its gap of days without a measurement began (counted back '
                                     'from the gap, each day measured or not), nor above the first day measured after '
                                     'the gap. 1 to 30; 7 until you set another. A change that would free fish held '
                                     'today or bring a recorded harvest inside a withdrawal asks first.'),
            'probe_sample_tolerance_c': _('When a probe’s daily mean and the same day’s water samples differ by more '
                                          'than this, the withdrawal says so; the lower always counts. 0 to 10 °C; 1.0 '
                                          'until you set another.'),
            'report_weighing_days': _('The monthly biomass report takes a unit’s measured weight when it was weighed at '
                                      'most this many days before the month’s end; weighed longer ago, it takes the '
                                      'weight worked out from the feeding, and says so. Filed reports stay as they were '
                                      'filed. 1 to 366; 30 until you set another.'),
            'duty_soon_days': _('How many days before its deadline a yearly duty outside this system is marked as due '
                                'soon on Reports. 1 to 366; 60 until you set another.'),
            'share_ending_days': _('The lead of an experiment is told that a share of it ends this many days before it does, on '
                                   'the experiment’s page and on the list of experiments, so that who still needs the data '
                                   'keeps reading it. Nobody else is told. 1 to 90; 7 until you set another.'),
            'task_ahead_days': _('How many days ahead the tasks of a recurring task are made. Fewer days: the tasks '
                                 'already made stay. 1 to 366; 14 until you set another.'),
            'oxygen_tolerance_pct': _('When an oxygen is typed in mg/L and in % and the two disagree by more than this at '
                                      'the sample’s temperature and salinity, the water page says to check the meter, '
                                      'and neither is judged. 1 to 100; 10 until you set another.'),
            'calculated_co2_counts': _('Where no CO₂ is measured, it is worked out from the pH, the alkalinity, the temperature '
                                       'and the salinity, as the calculator does, and judged by the fish’s CO₂ limit. Past '
                                       'the critical limit it is said as a warning, with a warning’s alarm. When ticked, it '
                                       'is critical, with a critical alarm, as a measured CO₂ and a worked-out NH₃ are. '
                                       'Not ticked until you tick it.'),
            'salted_window_days': _('A unit marked fresh water gives the warning “looks salted” when its conductivity '
                                    'proves salt more than once within this many days, today included. 2 to 31; 7 '
                                    'until you set another.'),
            'salted_spread_hours': _('And only when the first and the last of those proofs are more than this many hours '
                                     'apart, so one salt bath never warns. 1 to 720, and fewer than the days above hold; '
                                     '24 until you set another.'),
            'device_offline_intervals': _('A sensor device is offline when nothing came from it for this many of its '
                                          'expected intervals. 1 to 100; 3 until you set another.'),
            'calibration_soon_days': _('How many days before its calibration day a probe is marked on Channels and on the '
                                       'overviews, and never earlier than halfway through its own interval. Which probes '
                                       'have a calibration day is set on each channel. 0 to 90; 7 until you set another.'),
            'round_by_hour': _('From this hour of a site’s day on, the overview, the mortality round and the Control centre name '
                               'every unit with fish in which nobody has recorded dead fish, or that there were none, that day. '
                               'Akvakulturdriftsforskriften §§ 12 and 16 ask for the round every day. 0 to 23; 12 until you set '
                               'another.'),
            'round_named_until_hour': _('A round nobody recorded is named the next day too, until it is recorded or this hour of the '
                                        'site’s day has come. 0 to 24, where 0 is not at all; 12 until you set another.'),
            'server_silent_minutes': _('The Server page says that the server is silent, and no longer how it is, when its own '
                                       'check has said nothing for this many minutes. The check comes every five minutes: 20 is '
                                       'four missed in a row. 10 to 1440; 20 until you set another.'),
            'sea_unit_max_fish': _('Fish that take a unit at sea above this number are asked about before they are saved: a '
                                   'stocking, a transfer, a grading, a recount. Never refused: the tick is kept with the '
                                   'operation. Cleaner fish are not counted. 200,000 is the law’s number '
                                   '(akvakulturdriftsforskriften § 47a); a dispensation can give another. 1 to '
                                   '10,000,000.'),
            'cage_max_density': _('Food fish and broodstock of salmon and rainbow trout that take a cage above this density are '
                                  'asked about before they are saved, at the estimated biomass, whatever max density the unit '
                                  'has. Never refused: the tick is kept with the operation. 25 is the law’s number for an open '
                                  'cage (akvakulturdriftsforskriften § 25); a slaughter cage and a closed unit are not bound by '
                                  'it. 1 to 300.'),
            'fallow_months': _('A site at sea stands without production fish for at least this many months after its last '
                               'production fish left. Fish put there earlier are asked about before they are saved, never '
                               'refused. Two months is the law’s least (akvakulturdriftsforskriften § 40); Mattilsynet can '
                               'decide a longer or a shorter time for a site. 1 to 24.'),
            'chitin_months': _('A second course of a chitin synthesis inhibitor (diflubenzuron, teflubenzuron) in the feed '
                               'on the same site within this many months of the last is asked about before it is saved, '
                               'whichever of the two was given. Six months is the law’s least (akvakulturdriftsforskriften '
                               '§ 15a). 6 to 36.'),
            'feed_plan_margin_days': _('The feed plan counts a batch’s feed until the day its target weight is reached '
                                       'and this many days more, a safety margin for a harvest later than planned. 0 '
                                       'to 365; 10 until you set another.'),
            'feed_plan_default_days': _('The feed plan counts the feed of a batch without a target weight over this '
                                        'many days, today the first, and says that it has no target; never past the '
                                        'production plans’ horizon. 1 to 3650; 90 until you set another.'),
            'feed_plan_warning_days': _('The feed plan warns when a feed’s order-by day is within this many days. 0 to '
                                        '365; 7 until you set another.'),
            'feed_plan_order_margin_days': _('A safety margin for the order: the feed plan’s order-by day is the day the '
                                             'stock runs out, less the feed’s delivery time, less this many days, so '
                                             'the delivery arrives before the last feed is used. 0 to 365; 2 until you '
                                             'set another.'),
            'feed_plan_cover_days': _('The feed plan says how many kilos of a feed to order: enough for this many days '
                                      'from the day an order placed today would arrive, and back to the reorder level. '
                                      'Past the days a batch without a target is counted over, no amount can be said. 1 '
                                      'to 365; 30 until you set another.'),
            'feeding_ack_percent': _('When the feed given to a unit’s fish on one day comes to more than this much of their '
                                     'biomass, estimated at the start of that day, the person recording it has to tick that '
                                     'the amount is right. It catches a kilo typed for a gram; a hatchery that feeds its fry '
                                     'more sets it higher. 1 to 100; 10 until you set another.'),
            'ration_ack_factor': _('The same is asked when it comes to more than this many times the ration the feeding table gives '
                                   'the fish that day. Large fish eat under 1 % of their weight a day, so the share above lets '
                                   'twelve days’ feed through at once. Fish without a feeding table, or on a day it gives no '
                                   'ration, are asked about by the share above alone. 1.1 to 20; 2 until you set another.'),
            'capacity_high_percent': _('The bar of a unit’s capacity on the monitoring cards has a tick here and turns amber '
                                       'above it: how full the unit is, of the greatest biomass its max density and water '
                                       'volume give. It is said before the unit is over its capacity, which is always above '
                                       '100 %. 1 to 100; 80 until you set another.'),
            'weigh_soon_days': _('The weight between two weighings is an estimate from the feed given. When the last measured '
                                 'weight is older than this many days, the meal board and the monitoring cards say “Weigh '
                                 'soon”. 1 to 364; 14 until you set another.'),
            'weigh_now_days': _('Past this many days they say “Weigh now”: the ration rests on an estimate too old to trust. '
                                'More than the days above. 2 to 365; 28 until you set another.'),
            'expiry_warning_days': _('The Storage overview lists a lot, a medicine’s or a feed’s, as expiring from this '
                                     'many days before its expiry date. 1 to 366; 30 until you set another.'),
            'signin_tries': _('After this many wrong passwords for one username the next try has to wait. A browser the '
                              'person has signed in on before counts its own tries, so nobody else can keep them out of '
                              'it. 1 to 20; 5 until you set another.'),
            'signin_wait_seconds': _('How long the first wait is; each wrong password after it doubles the wait. The '
                                     'right password clears the count. 5 to 900; 30 until you set another.'),
            'signin_wait_max_minutes': _('The wait never grows past this. 1 to 60; 15 until you set another.'),
            'signin_log_days': _('How long it is kept who signed in, was refused or signed out, and when (Users › the '
                                 'person › Sign-in). Older rows are deleted every day and do not come back. 30 to 1095; '
                                 '365 until you set another.'),
            'unusual_loss_percent': _('A mortality, a cull, an escape or a recount of more than this part of the batch’s '
                                      'fish in the unit is asked about before it is saved, in case a zero too many was '
                                      'typed or the unit is the wrong one. It is never refused: the person ticks that it '
                                      'is right, and the activity log keeps it as critical. 1 to 100 %; 10 until you set '
                                      'another.'),
            'unusual_weight_percent': _('An average weight, weighed or worked out from the kilos of a harvest or a '
                                        'delivery, this far above or below the estimate for the batch that day is asked '
                                        'about before it is saved, in the same way. 5 to 1000 %; 50 until you set '
                                        'another.'),
            'least_weighed_fish': _('A sample of fewer fish than this is asked about before it is saved, unless it is every fish in '
                                    'the unit, and “only 3 fish weighed” stands beside the weight wherever it is used. No authority '
                                    'sets a number: the average of 30 fish is up to 9 % off by chance, of 100 up to 5 %. 2 to '
                                    '1000; 30 until you set another.'),
            'weight_spread_percent': _('How far the weights of the fish of one unit spread around their average (the coefficient of '
                                       'variation), from which the program works out how far the average of a sample may be off. '
                                       'Farmed fish of one batch spread by 20 to 30 %; weigh fish one by one to learn yours. 5 to '
                                       '100; 25 until you set another.'),
            'least_feed_per_growth': _('A weighing that would mean more growth than the feed recorded since the last measured weight '
                                       'can give is asked about: a wrong number of fish, a wrong scale, or feed nobody recorded. '
                                       '0.50 is the lowest feed conversion a feeding table takes here. '
                                       '0.20 to 2.00 kg of feed for a kilo of growth; 0.50 until you set another.'),
            'unusual_dose_percent': _('The amount of medicine used for a treatment, or taken from the store for it, this far '
                                      'above or below what its dose gives for the fish or the water is asked about in the same '
                                      'way. Half as much again is let through, since the fish’s weight is an estimate and a pack '
                                      'is seldom used to the gram; a zero too many or a wrong unit is not. From 100 % only too '
                                      'much is asked about. Confirm the limit with your vet. 10 to 1000 %; 50 until you set '
                                      'another.'),
            'unusual_bath_percent': _('A bath has a limit of its own, since its water is measured, not estimated, and too much '
                                      'acts on all the fish at once. Above it the amount is asked about with the '
                                      'concentration it gives in the water. Less than the dose is said and not asked, since the '
                                      'water may have been lowered. Confirm the limit with your vet. 2 to 100 %; 10 until you '
                                      'set another.'),
        }
