"""{% sensor_words as sw %}: the words of the sensors panels of their own (sensors/words.py) for a template."""
from django import template

from .. import words
from ..words import WORDS

register = template.Library()


@register.simple_tag
def sensor_words():
    return WORDS


@register.simple_tag
def with_ingest(connections):
    """[(connection, chip kind or '', its words, [line])] of the page's connections, in their order (words.ingest_said)."""
    connections = list(connections)
    said = words.ingest_said(connections)
    return [(connection, *said.get(connection.pk, ('', '', ()))) for connection in connections]


@register.simple_tag
def letter_said(letter):
    return words.letter_said(letter)


@register.simple_tag
def calibration_said(days, channel):
    """(chip kind or '', its words) of the channel's calibration day among `days` (words.calibration_said), or None."""
    return words.calibration_said(days[channel.pk]) if channel.pk in days else None


@register.simple_tag
def fresh_for(channel):
    return words.fresh_for(channel)
