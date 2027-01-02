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
THE_FCRS = _('FCR on feed given: the feed given divided by the growth of the fish fed (the FCR divided by the share '
             'eaten). Economic FCR, as the industry says it: the feed given divided by the biomass gained, the biomass at '
             'the end less the biomass at the start, so the weight of the fish that die is not gained; it is above the '
             'FCR on feed given whenever fish die.')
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
A_PROTOCOL_GIVES_PER_WEIGHT_BAND = _('A protocol gives, per weight band of the fish, the feed, the meals a day and the '
                                     'specific feeding rate (SFR, %% of the body weight a day) at each temperature column, '
                                     'with the FCR it expects. A ration is worked out from it on read: the fish, their '
                                     'estimated weight and the day’s water temperature, the unit’s measured one, else '
                                     'the temperature profile in force, else the species’ optimum or the default '
                                     'temperature for rations (Meal board).')

# The words of Operations › Feeding, Harvest and Health (farm/feeding/pages.py and lists.py, farm/harvest/…, farm/health/…
# and the classic list pages they mirror): each the msgid its classic template said.
# The growth cap in words: as ration.Basis.caps_growth applies it (the owner, 2026-12-01; a test pins the two together).
THE_RATION_IS_THE_ESTIMATED_BIOMASS_TIMES = _('The ration is the estimated biomass times the SFR of the '
                                              'protocol’s band at the day’s water temperature, read between the '
                                              'table’s columns: the unit’s measured one; without one, the '
                                              'temperature profile in force; without either, the species’ optimum '
                                              'or the default temperature for rations (each said in the Protocol '
                                              'column, and a stand-in beside the next meal too). The estimated '
                                              'weight is the last measured one plus the feed given since, divided '
                                              'by the expected FCR; feed above a day’s ration is not counted as '
                                              'growth where the temperature is measured '
                                              'or a profile’s, and at the species’ optimum or the default it is, so '
                                              'the next ration follows it. Outside the table, feed counts as growth up '
                                              'to the ration of the table’s nearest column, and the estimate says it '
                                              'was fed outside the table. After each meal the next one is worked '
                                              'out again. What is left counts each meal given at the ration of its '
                                              'time, so it can be less than the ration, worked out now, less the feed '
                                              'given. Over- and underfeeding are not flagged yet: compare the fed and '
                                              'remaining amounts.')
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
THE_CALCULATED_RATION_OF_A_DAY_COUNTS = _('The calculated ration of a day counts each recorded meal at the '
                                          'ration it had when it was given (the estimated weight then), and the '
                                          'meals still to come at the estimate now; a record that does not say '
                                          'its meals counts as one. The deviation is the feed given less the '
                                          'calculated ration. It is worked out again from the records, the stock '
                                          'and the water samples as they are now.')
NO_UNIT_HELD_FISH_ON_THESE_DAYS_2 = _('No unit held fish on these days with these filters.')
SFR = _('SFR')
CLEANER_FISH = _('Cleaner fish')
STALE = _('stale')
SYSTEM = _('System')
CLEAR_FILTERS = _('Clear filters')
ABOVE_THE_USUAL_FEED_RATE_ACCEPTED = _('Above the usual feed rate, accepted')
# A feeding given while the water was outside the feeding table (8-G1): counted as growth up to the nearest column's ration.
FED_OUTSIDE_THE_TABLE = _('Fed outside the table: counted as growth at the table’s nearest temperature, no more')
FASTING = _('Fasting')
RECORD_MEAL = _('Record meal')
RECORD_WATER_SAMPLE = _('Record water sample')
ALL_PRODUCTION_DEPARTMENTS = _('All production departments')
HOW_RATIONS_ARE_WORKED_OUT = _('How rations are worked out')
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
A_PROTOCOL_IS_ASSIGNED_TO_UNITS_IT = _('A protocol is assigned to units (it feeds whatever is in them), to a '
                                       'whole batch (it follows the batch into every unit it is moved to) or to '
                                       'a batch in chosen units. For a batch in a unit the most specific row in '
                                       'force applies: batch in unit, then unit, then whole batch. A row may be '
                                       'changed or deleted before its first day; afterwards it is ended by its '
                                       'last day.')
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
A_PLAN_IS_DONE_WHEN_THE_HARVEST = _('A plan is done when the harvest or transfer recorded from it counts; '
                                    'voiding that operation plans it again. The fast a plan asks of its unit '
                                    'starts at the start of its day less the handling rule’s hours.')
TARGET_WEIGHT = _('Target weight')
ESTIMATED_NOW_TARGET_REACHED = _('Estimated now · target reached')
EXPECTED_HARVEST = _('Expected harvest')
LAST_FED = _('Last fed')
THE_TARGET_WEIGHT_EACH_BATCH_IS_GROWN = _('The target weight each batch is grown to for harvest. The estimated '
                                          'weight now is the feeding protocols’ estimate from the feedings recorded; '
                                          'the plan walks it forward a day at a time, every day’s ration counted as '
                                          'given: the feed less the protocol’s uneaten share, divided by its FCR, at '
                                          'the temperature its temperature profile gives the fish’s weight or, '
                                          'without one, the unit’s latest measured temperature held, with no growth on a fasting day. Growth plan opens the '
                                          'curve, the feed to the target and the measured weights beside it. The '
                                          'expected harvest is the date given when the batch was stocked.')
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
A_PROFILE_IS_ASSIGNED = _('A temperature profile is assigned as a feeding protocol is: to units (it applies to whatever '
                          'is in them), to a whole batch (it follows the batch into every unit it is moved to) or to a '
                          'batch in chosen units. For a batch in a unit the most specific row in force applies: batch '
                          'in unit, then unit, then whole batch. It is read where no recent temperature is measured: for '
                          'today’s ration, past days and the plans ahead.')
A_PROFILE_GIVES = _('A temperature profile gives the water temperature the fish are expected to be kept at as they '
                    'grow: points of fish weight and temperature, read in between (smooth) or from each point on '
                    '(step), the first point’s before it and the last point’s after it. It is read at the fish’s '
                    'estimated weight where no recent temperature is measured: for today’s ration, past days and '
                    'the plans ahead; a day with a measured temperature keeps it. It is assigned to units, batches or a '
                    'batch in a unit as a feeding protocol is.')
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
BACK_TO_PRODUCTION_PLANS = _('Back to Production plans')
NO_DAY_IS_PLANNED = _('No day is planned.')
THE_PLAN_AHEAD_COUNTS = _('Every day of the plan counts the day’s ration as given. A past day is never planned: the '
                          'estimate between weighings grows on the feedings recorded only, and a day without one '
                          'adds nothing. A weighing sets the estimate to the measured weight, and the plan ahead '
                          'starts again from it.')
A_PAST_START_PLANS_EVERY_DAY = _('Every day of this plan, from its past start on, counts the day’s ration as given, '
                                 'as the plan did on that day: it is compared with what was measured since, which '
                                 'grew on the feedings recorded.')
THE_TABLE_SHOWS_ONE_DAY_A_WEEK = _('The table shows one day a week and the last day; the file has every day.')
THE_SFR_IS_ITS_BANDS = _('The FCR, the uneaten share and the SFR of fish between two weight bands follow the '
                         'protocol’s own rule for each (smooth, or a step at the band’s edge: its Feeding table tab '
                         'shows the values). A month of mortality is 30 days; the fish that die are taken to weigh '
                         'the average.')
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
A_SITE_AVERAGES_THE_AVERAGES_OF_ITS = _('A site averages the averages of its units counted that week, every unit '
                                        'weighing the same, and must stay below the limit of adult female lice per '
                                        'fish beside it (Setup › Reference data › Sea-lice limits; '
                                        'lakselusforskriften § 8 and Vedlegg 1). The latest count of each unit in '
                                        'the week counts.')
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
A_LISTED_DISEASE_IS_SUSPECTED_OR_CONFIRMED = _('A listed disease is suspected or confirmed and Mattilsynet has '
                                               'not been notified: notify at once (dyrehelseforskriften § 7), '
                                               'then record the filing of the notice.')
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
TODAY_IS_PLANNED_TOO = _('Today is planned too: today’s ration less the feed recorded today; the feed recorded today '
                         'grew today’s estimate already.')
FEED_PLANNED = _('Feed planned')
CHOOSE_A_BATCH = _('Choose a batch')
ESTIMATED_NOW = _('Estimated now')
TARGET_REACHED_ON = _('Target reached on')
FEED_BY_FEED_THE_BATCH = _('Feed by feed product, the batch')
NO_TARGET_THE_PLANS_RUN_THEIR_HORIZON = _('No target weight is set for the batch: each unit’s plan runs the whole '
                                          'horizon, and its feed is the feed of those days.')
THE_BATCH_IS_IN_NO_UNIT_NOW = _('The batch is in no unit now.')
THE_BATCH_PLAN_SAYS = _('Every unit the batch is in, each planned ahead from today’s estimate by its own protocol and '
                        'temperature profile, and the feed it will consume up to the target, by feed product.')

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
