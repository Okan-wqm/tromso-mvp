"""The words of the farm panels of their own, one source for both looks: the classic templates read them through the
template tag `farm_words` (templatetags/farm_words.py) and the new look's panels (core/formpanels.py, Resource.next_panels)
from here. Each is the msgid the template said itself."""
from django.utils.functional import lazy
from django.utils.translation import gettext_lazy as _, pgettext_lazy

FEEDING_TABLE = _('Feeding table')
THE_FEEDING_TABLE_CAN_BE_FILLED = _('The feeding table can be filled in once the protocol is created.')
THE_PROTOCOL_IS_ASSIGNED_SO_ITS = _('The protocol is assigned, so its table is fixed: the rations of the days it fed are read from '
      'it. To change it, duplicate the protocol, change the copy and assign it from a date.')
WEIGHT_BAND = _('Weight band')
FEED = _('Feed')
MEALS_A_DAY = _('Meals a day')
EXPECTED_FCR = _('Expected FCR')
ONE_ROW_PER_WEIGHT_BAND_FROM = _('One row per weight band, from its lower weight up to, not including, its upper one; the bands '
      'meet without gaps and only the last may have no upper weight. Fish outside the bands, or in '
      'water outside the first and last temperature column, get no ration; feed given in water outside the columns '
      'counts as growth only up to the ration of the table’s nearest column. In each cell the SFR, the %% '
      'of the body weight fed a day; 0 means no feeding at that temperature. An empty FCR, uneaten share or '
      'mortality is the protocol’s. How fish between two bands are read (smooth, or a step at the edge) '
      'is chosen on the General tab; the values it gives are shown under the saved table. The table is '
      'saved as a whole.')
UNEATEN_FEED = _('Uneaten feed')
ECONOMIC_FCR = _('Economic FCR')
FCR_ON_FEED_GIVEN = _('FCR on feed given')
MORTALITY_A_MONTH = _('Mortality a month')
BETWEEN_TWO_BANDS_THE_FCR = _('Each band’s FCR, uneaten share and SFR sit at the middle of the band (a band without an '
                              'upper weight: at its lower weight). With the rule “Smooth between bands” the value '
                              'of fish between two middles is read in between, so it does not jump at a band’s '
                              'edge; with “Step at the band edge” it is the fish’s own band’s. The rule is chosen '
                              'per quantity on the General tab. The FCR on feed given is the FCR divided by the share '
                              'eaten.')
A_BAND_OF_ZERO_BESIDE_ANOTHER = _('A band with 0 % at a temperature gives nothing only with “Step at the band edge”: with “Smooth '
                                  'between bands” fish between its middle and the next band’s still get part of that '
                                  'band’s SFR.')
VALUES_USED_OVER_THE_WEIGHT = _('Values used over the fish’s weight')
THE_VALUES_THE_TABLE_GIVES = _('What the stored table gives fish of each weight, worked out by the rule the rations and '
                               'the production plan use: at each band’s lower weight and at the weight where the '
                               'band’s entered values sit.')
FISH_WEIGHT = _('Fish weight')
POINT = _('Point')
ENTERED_FOR_THE_BAND = _('entered for the band')
THE_BANDS_LOWER_WEIGHT = _('the band’s lower weight')
FROM_G = _('From (g)')
UP_TO_G = _('Up to (g)')
REMOVE = _('Remove')
NO_BAND_YET_USE_ADD_BAND = _('No band yet. Use “Add band” to add a row.')
GIVE_THE_TEMPERATURE_COLUMNS_FIRST_THE = _('Give the temperature columns first: the grid follows them.')
ADD_BAND = _('Add band')
SAVE_TABLE = _('Save table')
DUPLICATE = _('Duplicate')
A_DRAFT_COPY_WITH_THIS_TABLE = _('A draft copy with this table, to change and assign from a date.')
MEDICINE_WITHDRAWAL = _('Medicine withdrawal')
GO_ON_DESPITE_THESE_WARNINGS = _('Go on despite these warnings')
FISH_UNDER_A_MEDICINE_WITHDRAWAL_MUST = _('Fish under a medicine withdrawal must not go to food. Going on is stored with what is shown here '
      'and logged as critical.')
# The words of Operations › Feeding, Harvest and Health (farm/feeding/pages.py and lists.py, farm/harvest/…, farm/health/…
# and the classic list pages they mirror): each the msgid its classic template said.
NO_DATA = _('no data')
RECORDS = _('Records')
NO_UNIT_HELD_FISH_ON_THESE_DAYS = _('No unit held fish on these days.')
CLEANER_FISH_NO_FEEDING_TABLE_OF_THEIR = _('Cleaner fish: no feeding table of their own.')
RATION_GIVEN = _('ration given')     # nothing left of the day's ration (ShareDay.left_kg, 8-G4)
UNIT = _('Unit')
NEXT_MEAL = _('Next meal')
TODAY = _('Today')
FED_TODAY = _('Fed today')
RATION = _('Ration')
BATCH = _('Batch')
AVG_WEIGHT = _('Avg. weight')
WATER = _('Water')
PROTOCOL = _('Protocol')
PRODUCTION_DEPARTMENT = _('Production department')
OVER_AND_UNDERFEEDING_ARE_NOT_FLAGGED_YET = _('Over- and underfeeding are not flagged yet.')
NO_UNIT_WITH_FISH_MATCHES_THESE_FILTERS = _('No unit with fish matches these filters.')
NO_UNIT_HOLDS_FISH = _('No unit holds fish')
THE_BOARD_LISTS_THE_UNITS_WITH_FISH = _('The board lists the units with fish, from Production units.')
MEAL_BOARD_SCROLLS_SIDEWAYS = _('Meal board, scrolls sideways')
RECORD_FEEDING = _('Record feeding')
DATE = _('Date')
BATCHES_FED = _('Batches fed')
FEED_GIVEN = _('Feed given')
MEALS = _('Meals')
FEEDER = _('Feeder')
RECORDED_BY = _('Recorded by')
NOTES = _('Notes')
SITE = _('Site')
FROM = _('From')
TO = _('To')
GOES_TO = _('Goes to')          # where a planned harvest or transport goes (TO is a period's last day)
SHOW_VOIDED = _('Show voided')
NO_FEEDING_MATCHES_THESE_FILTERS = _('No feeding matches these filters.')
NO_FEEDING_RECORDED_YET = _('No feeding recorded yet')
FEED_GIVEN_TO_A_UNIT_IS_RECORDED = _('Feed given to a unit is recorded from its drawer on Production units, or '
                                     'with Record feeding.')
BATCHES = _('Batches')
CALCULATED = _('Calculated')
GIVEN = _('Given')
DEVIATION = _('Deviation')
NO_UNIT_HELD_FISH_ON_THESE_DAYS_2 = _('No unit held fish on these days with these filters.')
SFR = _('SFR')
CLEANER_FISH = _('Cleaner fish')
STALE = _('stale')
SYSTEM = _('System')
CLEAR_FILTERS = _('Clear filters')
ABOVE_THE_USUAL_FEED_RATE_ACCEPTED = _('Above the usual feed rate, accepted')
FED_ALTHOUGH_THE_WATER_SAID_DO_NOT_FEED = _('Fed although the water said do not feed')
DO_NOT_FEED = _('Do not feed')
# A feeding given while the water was outside the feeding table (8-G1): counted as growth up to the nearest column's ration.
FED_OUTSIDE_THE_TABLE = _('Fed outside the table: counted as growth at the table’s nearest temperature, no more')
FASTING = _('Fasting')
RECORD_MEAL = _('Record meal')
RECORD_WATER_SAMPLE = _('Record water sample')
ALL_PRODUCTION_DEPARTMENTS = _('All production departments')
VOID = _('Void')
ALL_SITES = _('All sites')
ALL_UNITS = _('All units')
ALL_BATCHES = _('All batches')
ALL_FEEDS = _('All feeds')
ALL_SYSTEMS = _('All systems')
NO_FISH_AT_THE_END_OF_THE = _('No fish at the end of the day')
VOIDED = _('Voided')
STATUS = _('Status')
WEIGHT_BANDS = _('Weight bands')
TEMPERATURES = _('Temperatures')
IN_FORCE_TODAY = _('In force today')
WHEN = _('When')
WHEREVER_IT_IS = _('wherever it is')
WHATEVER_IS_IN_IT = _('whatever is in it')
ENDED = _('ended')
OPEN = _('open')
APPLIES_TO = _('Applies to')
UNTIL = _('Until')
FEEDS_NOW = _('Feeds now')
ALL_SPECIES = _('All species')
ALL_STATUSES = _('All statuses')
STARTS_LATER = _('starts later')
EDIT = _('Edit')
DELETE = _('Delete')
ALL_PROTOCOLS = _('All protocols')
ANY_TIME = _('Any time')
NO_TABLE_YET = _('No table yet')
DELETED = _('Deleted')
NO_FISH = _('no fish')
HARVEST = _('Harvest')
HARVESTS = _('Harvests')
FISH = _('Fish')
ROUND_WEIGHT = _('Round weight')
BOOK = _('Book')
DIFFERENCE = _('Difference')
SLAUGHTER_FACILITY = _('Slaughter facility')
NO_HARVEST_MATCHES_THESE_FILTERS = _('No harvest matches these filters.')
NO_HARVEST_RECORDED_YET = _('No harvest recorded yet')
NO_HARVEST_IN_TWELVE_MONTHS = _('No harvest in the last twelve months')
SHOW_ALL_YEARS = _('Show all years')
ALL_YEARS = _('All years')
A_HARVEST_IS_RECORDED_FROM_ITS_UNIT = _('A harvest is recorded from its unit’s drawer on Production units, or '
                                        'from its plan.')
HANDLING_WARNING_ACKNOWLEDGED = _('Handling warning acknowledged')
# An operation gone on with although a listed disease was suspected or confirmed at its site (LAW-3).
MOVED_LISTED_DISEASE = _('Moved although a listed disease is suspected or confirmed')
MOVED_INFECTIOUS = _('Moved although an infectious disease is open in the unit')
NO_PERMISSION_GIVEN = _('No permission from Mattilsynet was given.')
PAPERWORK_MISSING = _('Paperwork missing')
CORRECT = _('Correct')
GIVEN_AS_PLANNED = _('Given as planned?')
LAST_DAY_TO_CONFIRM = _('Last day to confirm')
COMPLETE_THE_PAPERWORK = _('Complete the paperwork')
TAKE_FROM_THE_STORE = _('Take from the store')
WHERE_THE_MEDICINE_CAME_FROM = _('Where the medicine came from')
UNACCOUNTED_LOSS = _('Unaccounted loss')
TRANSPORT = _('Transport')
ALL_SLAUGHTER_FACILITIES = _('All slaughter facilities')
NO_FACILITY = _('No facility')                # fish destroyed or ensiled that went to no slaughterhouse (HRV-LATE-1)
NONE = _('None')
PLAN = _('Plan')
MEDICINE_WITHDRAWAL_NOT_CHECKED = _('Medicine withdrawal not checked')
PLAN_TRANSPORT = _('Plan transport')
NOT_CHECKED = _('Not checked')
AS_STOCKED = _('as stocked')
PLANNED = _('Planned')
ACTUAL = _('Actual')
BEFORE_HANDLING = _('Before handling')
TARGET_WEIGHT = _('Target weight')
ESTIMATED_NOW_TARGET_REACHED = _('Estimated now · target reached')
EXPECTED_HARVEST = _('Expected harvest')
LAST_FED = _('Last fed')
GROWTH_PLAN = _('Growth plan')
MEASURED_HELD = _('measured, held')
TEMPERATURE_PROFILES = _('Temperature profiles')
POINTS = _('Points')
TEMPERATURE_OVER_THE_WEIGHT = _('Temperature over the fish’s weight')
THE_PROFILE_IS_ASSIGNED_SO_ITS = _('The profile is assigned, so its points are fixed: the plans of the days it was read for '
                                   'keep them. To change it, duplicate the profile, change the copy and assign it.')
NAME = _('Name')
BETWEEN_POINTS = _('Between points')
TEMPERATURE_PROFILE = _('Temperature profile')
ALL_PROFILES = _('All profiles')
APPLIES_NOW = _('Applies now')
A_DRAFT_COPY_WITH_THESE_POINTS = _('A draft copy with these points, to change and assign from a date.')
PLAN_FROM = _('Plan from')
TODAYS_ESTIMATE = _('Today’s estimate')
MEASURED_AGAINST_THE_PLAN = _('Measured against the plan')
MEASURED = _('Measured')
ESTIMATED_BEFORE_IT = _('Estimated before it')
PLANNED_THAT_DAY = _('Planned that day')
FCR_REALISED_EXPECTED = _('FCR realised · expected')
BIOMASS = _('Biomass')
FEED_THAT_DAY = _('Feed that day')
FEED_TO_DATE = _('Feed to date')
EATEN = _('Eaten')
UNEATEN = _('Uneaten')
FCR_IN_FORCE = _('FCR in force')
TEMPERATURE = _('Temperature')
FASTING_DAY = _('fasting day')
STOCKED = _('Stocked')
WEIGHED = _('Weighed')
HARVESTED_OUT = _('Harvested out')
DOWNLOAD_EVERY_DAY_CSV = _('Download every day (CSV)')
FOR_EXCEL = _('For Excel')
NO_DAY_IS_PLANNED = _('No day is planned.')
THE_TABLE_SHOWS_ONE_DAY_A_WEEK = _('The table shows one day a week and the last day. Every day is in the file:')
NO_MEASURED_POINT_YET = _('No measured weight in this unit to show.')
HARVESTS_AND_TRANSPORTS = _('Harvests and transports')
EDIT_OR_CANCEL = _('Edit or cancel')
SET_TARGET = _('Set target')
PLAN_HARVEST = _('Plan harvest')
RECORD_HARVEST = _('Record harvest')
RECORD_TRANSFER = _('Record transfer')
TARGET_REACHED = _('target reached')
NO_LONGER_IN_STOCK = _('No longer in stock')
NO_FISH_FOUND_IN_THESE_UNITS_ON = _('No fish found in these units on these days')
DAYS = _('Days')
UNITS = _('Units')
TREATMENT = _('Treatment')
DOSE_AMOUNT = _('Dose · amount')
BATCHES_AND_WITHDRAWAL = _('Batches and withdrawal')
PRESCRIPTION = _('Prescription')
WHAT_WAS_GIVEN = _('What was given')
PER_BATCH = _('Per batch')
NOT_FOR_FOOD = _('Not for food (destroyed or ensilage)')
ADD_UNIT = _('Add unit')
CHOOSE_THE_UNIT_THAT_WAS_FED = _('Choose the unit that was fed.')
NO_UNIT_HOLDS_FISH_A_FEEDING_NEEDS = _('No unit holds fish: a feeding needs fish in its unit.')
SPECIES_SINGULAR = pgettext_lazy('singular', 'Species')
PER_SITE = _('Per site')
DOSE_AND_AMOUNT = _('Dose and amount')
METHOD = _('Method')
MEDICINE = _('Medicine')
SHOW = _('Show')
NO_TREATMENT_MATCHES_THESE_FILTERS = _('No treatment matches these filters.')
NO_TREATMENT_RECORDED_YET = _('No treatment recorded yet')
A_BATH_A_MEDICATED_FEED_AN_INJECTION = _('A bath, a medicated feed, an injection or a vaccination, or a '
                                         'treatment without a medicine, is recorded here or from a unit’s drawer '
                                         'on Production units.')
WEEKLY_AVERAGES = _('Weekly averages')
WAITING_FOR_THIS_WEEKS_COUNT = _('Waiting for this week’s count')
LAST_COUNTED = _('Last counted')
COUNT_BY = _('Count by')
NEVER_COUNTED = _('Never counted')
NOT_KNOWN = _('Not known')
OVERDUE = _('Overdue')
RECORD_COUNT = _('Record count')
FISH_EXAMINED = _('Fish examined')
ADULT_FEMALES = _('Adult females')
MOBILE = _('Mobile')
ATTACHED = _('Attached')
NO_COUNT_MATCHES_THESE_FILTERS = _('No count matches these filters.')
NO_SEA_LICE_COUNT_RECORDED_YET = _('No sea-lice count recorded yet')
LICE_ARE_COUNTED_AT_LEAST_EVERY_7 = _('Lice are counted at least every 7 days at 4 °C or above, every 14 days '
                                      'below (lakselusforskriften § 6).')
RUNNING = _('Running')
COPY_OF_THE_PRESCRIPTION = _('Copy of the prescription')
OVER_THE_LIMIT = _('Over the limit')
ALL_METHODS = _('All methods')
ALL_MEDICINES = _('All medicines')
ALL_TREATMENTS = _('All treatments')
UNDER_WITHDRAWAL_TODAY = _('Under withdrawal today')
HELD_BY_A_FLOOR = _('Held by a floor')
RECORDED_LATE = _('Recorded late')
LIFT_THE_FLOOR = _('Lift the floor')
EFFECT_NOT_EVALUATED = _('Effect not evaluated')
EVALUATE_THE_EFFECT = _('Evaluate the effect')
WHAT_WAS_DONE = _('What was done')
WHO_WAS_TOLD = _('Who was told')
THE_FISH = _('The fish')
INSIDE_A_WITHDRAWAL = _('Found inside a withdrawal')
# A closed temperature day voided and worked out again (farm/water/days_page.py).
WORK_OUT_AGAIN = _('Work out again')
VACCINATIONS = _('Vaccinations')
RECORD_TREATMENT = _('Record treatment')
WEEK = _('Week')
ADULT_FEMALES_PER_FISH = _('Adult females per fish')
LIMIT = _('Limit')
MOBILE_PER_FISH = _('Mobile per fish')
ATTACHED_PER_FISH = _('Attached per fish')
UNITS_COUNTED = _('Units counted')
RECORD_SEA_LICE_COUNT = _('Record sea-lice count')
LAST_DAY = _('Last day')
UNRESOLVED_OLD_COURSES = _('Unresolved old courses')
AREA_NOT_SET_THE_STRICTER_LIMIT_APPLIES = _('Area not set: the stricter limit applies (Facility › Sites)')
A_SITE_AVERAGES_THE_AVERAGES_OF_ITS = _('The average of the averages of its units counted that week, every unit weighing the same. The latest '
                                        'count of a unit in the week counts.')
LICE_LIMIT_HELP = _('The average of adult female lice per fish must stay below it (lakselusforskriften § 8 and Vedlegg 1). The limits are in '
                    'Setup › Reference data › Sea-lice limits.')
SHARED_A_UNIT = _('shared a unit')
KIND = _('Kind')
OPEN_2 = _('Open')
EVENT = _('Event')
WHERE = _('Where')
SIGNS = _('Signs')
MATTILSYNET = _('Mattilsynet')
EXAMINED_BY = _('Examined by')
DEATHS = _('Deaths')
CLOSED = pgettext_lazy('health event', 'Closed')
ALL_KINDS = _('All kinds')
OPEN_AND_CLOSED = _('Open and closed')
A_LISTED_DISEASE_IS_SUSPECTED_OR_CONFIRMED = _('A listed disease, suspected or confirmed, is notified at once (dyrehelseforskriften § 7). '
                                               'Then record the filing of the notice.')
NOTIFY_AT_ONCE = _('Notify at once')
NOTIFY_MATTILSYNET = _('Notify Mattilsynet')
WHOLE_SITE = _('Whole site')
# the growth plan's charts (farm/harvest/plan_charts.py) and a feeding table's values over the weight (farm/feeding/curves.py)
PLAN_FROM_EACH_MEASURED_POINT = _('Plan from each measured point')
WORKED_OUT_FROM_THE_MEASURED_WEIGHT = _('Worked out from the measured weight')
VALUE_USED = _('Value used')
ENTERED_AT_THE_BANDS_ANCHOR = _('Entered, at the band’s anchor weight')
BETWEEN_THE_BANDS = _('Between the bands')
# a batch's plan over the units it is in (farm/harvest/batch_plan.py)
BATCH_PLAN = _('Batch plan')
FEED_PLANNED = _('Feed planned')
CHOOSE_A_BATCH = _('Choose a batch')
ESTIMATED_NOW = _('Estimated now')
TARGET_REACHED_ON = _('Target reached on')
FEED_BY_FEED_THE_BATCH = _('Feed by feed product, the batch')
NO_TARGET_ALL_THE_DAYS = _('No target weight is set: each unit is planned over all the days a plan may cover.')
THE_BATCH_IS_IN_NO_UNIT_NOW = _('The batch is in no unit now.')
# For a template: {name in lower case: the words}, said as the template's trans tag said them (a msgid's per cent signs are
# doubled, as a template's msgid has them: core.formpanels.said).
_said = lazy(lambda text: str(text).replace('%%', '%'), str)
WORDS = {name.lower(): _said(value) for name, value in dict(globals()).items() if name.isupper() and name != 'WORDS'}


def sfr_at(temperature):
    """A feeding table's SFR column (`temperature` as it is said, e.g. 8 °C)."""
    from django.utils.translation import gettext
    return gettext('SFR at %(temperature)s') % {'temperature': temperature}
# A total of the units' biomass that is not the book's alone (farm.stock.read.held_together).
ESTIMATED_SINCE = _('estimated: the feed since the last measured weight counted')

# What explains a page of the farm, in parts: (name of what it explains, the words), behind "How it is worked out" or "About
# this page" at the table's foot (core.listprops.explained), a column's own behind its head's "?" too.
# The growth cap in words: as ration.Basis.caps_growth applies it (the owner, 2026-12-01; a test pins the two together).
NEXT_MEAL_HELP = _('Worked out again after each meal.')
LEFT_TODAY_HELP = _('Each meal given counts at the ration it had then. So what is left can be less than the ration now less the feed given.')
RATION_HELP = _('The estimated biomass times the feeding rate (SFR): the share of the body weight fed a day. The protocol gives '
                'the rate for the fish’s weight and the day’s water temperature, read between the table’s columns.')
ESTIMATE_HELP = _('The average weight is an estimate: the last measured weight plus the feed given since, divided by the expected FCR.')
RATION_TEMPERATURE_HELP = _('The water temperature a ration is read at is the unit’s measured one. Without one it is the '
                            'temperature profile’s in force; without either, the species’ optimum or the default '
                            'temperature for rations. Each is said here, and a stand-in beside the next meal too.')
MEAL_BOARD_HOW = (
    (_('Feed above the ration'), _('Not counted as growth where the temperature is measured or a profile’s. At the species’ optimum '
                                   'or the default temperature it is counted, so the next ration follows it.')),
    (_('Fed outside the table'), _('The feed counts as growth up to the ration of the table’s nearest column, and the estimate says so.')),
    (_('Too much or too little feed'), _('Not flagged yet: compare the feed given with what is left.')),
)
CALCULATED_HELP = _('The day’s ration. Each recorded meal counts at the ration it had when it was given, the meals still to come at '
                    'the estimate now. A record without its number of meals counts as one meal.')
DEVIATION_HELP = _('The feed given less the calculated ration.')
DAYS_HOW = (('', _('Worked out again each time from the records, the stock and the water samples as they are now.')),)
PROTOCOLS_ABOUT = (
    (_('What a protocol gives'), _('For each weight of the fish: the feed, the meals a day, the feeding rate at each water temperature '
                                   '(SFR, the share of the body weight fed a day) and the FCR to expect.')),
    (_('The ration'), _('Worked out from it on the Meal board: the fish, their estimated weight and the day’s water temperature. '
                        'Without a measured temperature it is the temperature profile’s in force, else the species’ optimum or '
                        'the default temperature for rations.')),
)
_SCOPES = _('To units: it holds for whatever is in them. To a whole batch: it follows the batch into every unit. To a batch in '
            'chosen units: only there.')
_MOST_SPECIFIC = _('The most specific one in force: batch in the unit, then the unit, then the whole batch.')
ASSIGNMENTS_ABOUT = (
    (_('What a protocol can be assigned to'), _SCOPES), (_('When several fit the same fish'), _MOST_SPECIFIC),
    (_('Changing one'), _('It can be changed or deleted before its first day. After that, give it a last day to end it.')),
)
_WHERE_A_PROFILE_COUNTS = _('Where no recent temperature is measured: for today’s ration, past days and the plans ahead. A day with a '
                            'measured temperature keeps it.')
PROFILES_ABOUT = (
    (_('What a profile gives'), _('The water temperature the fish are expected to be kept at as they grow: points of fish weight and '
                                  'temperature. Before the first point and after the last, that point’s temperature holds.')),
    (_('When it is used'), _WHERE_A_PROFILE_COUNTS),
)
PROFILE_ASSIGNMENTS_ABOUT = (
    (_('What a profile can be assigned to'), _SCOPES), (_('When several fit the same fish'), _MOST_SPECIFIC),
    (_('When it is used'), _WHERE_A_PROFILE_COUNTS),
)
HARVEST_PLAN_ABOUT = (
    (_('When a plan is done'), _('When the harvest or transfer recorded from it counts. Voiding that record plans it again.')),
    (_('When the fast starts'), _('The hours of the handling rule before the start of the plan’s day.')),
)
ESTIMATED_NOW_HELP = _('The feeding protocols’ estimate from the feedings recorded since the last measured weight.')
EXPECTED_HARVEST_HELP = _('The date given when the batch was stocked.')
PLANS_HOW = (
    (_('How the plan goes on'), _('A day at a time, each day’s ration counted as given: the feed less the protocol’s uneaten share, divided '
                                  'by its FCR. No growth on a fasting day.')),
    (_('The temperature of the plan'), _('The one the temperature profile gives for the fish’s weight. Without a profile, the unit’s '
                                         'latest measured temperature, held.')),
    (GROWTH_PLAN, _('Opens the curve, the feed up to the target and the measured weights beside it.')),
)
_TODAY = (_('Today'), _('Today’s ration less the feed recorded today. What is recorded has already grown today’s estimate.'))
_AHEAD = (_('The days ahead'), _('Each day’s ration counts as given. A weighing sets the estimate to the measured weight, and the plan '
                                 'starts again from it.'))
_PAST = (_('The days before'), _('Never planned: between weighings the estimate grows on the recorded feedings only.'))
_BANDS = (_('Between two weight bands'), _('The FCR, the uneaten share and the SFR follow the protocol’s own rule for each: smooth, or a step '
                                           'at the band’s edge. The protocol’s Feeding table shows the values.'))
_DEATHS = (_('Expected deaths'), _('A month of mortality is 30 days. The fish that die are taken to weigh the average.'))
GROWTH_PLAN_HOW = (_TODAY, _AHEAD, _PAST, _BANDS, _DEATHS)
GROWTH_PLAN_FROM_A_PAST_DAY_HOW = ((_('The days of this plan'), _(
    'From its start on, each day’s ration counts as given, as the plan did on that day. Measured since is beside it: that grew on the '
    'feedings recorded.')), _BANDS, _DEATHS)
FCR_IN_FORCE_HELP = _('FCR on feed given: the feed given divided by the growth of the fish fed. Economic FCR: the feed given divided by the '
                      'biomass gained, so fish that die count as not gained. It is the higher of the two whenever fish die.')
BATCH_PLAN_HOW = (('', _('Each unit the batch is in is planned ahead from today’s estimate by its own protocol and temperature profile. The '
                        'feed it will eat up to the target is given by feed product.')),)
