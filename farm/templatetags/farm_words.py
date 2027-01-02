"""{% farm_words as fw %}: the words of the farm panels of their own (farm/words.py) for a template."""
from django import template

from .. import words
from ..words import WORDS

register = template.Library()


@register.simple_tag
def farm_words():
    return WORDS


# What the classic pages say over their work, by page: the new look's parts, its columns' help with their names. It goes with the classic look.
CLASSIC = {
    'protocols': words.PROTOCOLS_ABOUT, 'profiles': words.PROFILES_ABOUT, 'harvest_plan': words.HARVEST_PLAN_ABOUT,
    'plans': ((words.ESTIMATED_NOW_TARGET_REACHED, words.ESTIMATED_NOW_HELP), *words.PLANS_HOW, (words.EXPECTED_HARVEST, words.EXPECTED_HARVEST_HELP)),
    'meal_board': ((words.NEXT_MEAL, words.NEXT_MEAL_HELP), (words.TODAY, words.LEFT_TODAY_HELP), (words.RATION, words.RATION_HELP),
                   (words.BATCH, words.ESTIMATE_HELP), (words.PROTOCOL, words.RATION_TEMPERATURE_HELP), *words.MEAL_BOARD_HOW),
    'feeding_days': ((words.CALCULATED, words.CALCULATED_HELP), (words.DEVIATION, words.DEVIATION_HELP), *words.DAYS_HOW),
}


@register.inclusion_tag('farm/_about.html')
def farm_about(page='', parts=()):
    return {'parts': parts or CLASSIC[page]}


@register.simple_tag
def sfr_at(temperature):
    return words.sfr_at(temperature)
