"""A Norwegian organisation number, in one place for a site's (the permit holder's, which every report carries) and a
supplier's (the slaughterhouse's operator files under it): nine digits, the first an 8 or a 9, the last worked out from the
eight before it (Brønnøysundregistrene, "Om organisasjonsnummeret": weights 3 2 7 6 5 4 3 2, modulo 11). A number that does not
fit belongs to nobody, so a digit is wrong (LAW-24)."""
import re

from django.utils.translation import gettext_lazy as _

EXAMPLE = '987654325'       # an invented number that fits, for the texts
MESSAGE = _('%(number)s is not a Norwegian organisation number: that starts with 8 or 9, and its last digit is worked out from '
            'the others. A digit is wrong: look the number up on brreg.no.')
NORWAY = ('norway', 'norge', 'noreg', 'norveç', 'no')      # a supplier's country is typed freely
WEIGHTS = (3, 2, 7, 6, 5, 4, 3, 2)


def nine_digits(text):
    """The nine digits of a number written as an organisation number or as a Norwegian VAT number (NO before, MVA after);
    None for any other text."""
    found = re.fullmatch(r'(?:NO)?([0-9]{9})(?:MVA)?', text or '')
    return found.group(1) if found else None


def wrong(number):
    """What a person is told of a number that does not fit."""
    return MESSAGE % {'number': number}


def fits(digits):
    """Whether nine digits can be an organisation number."""
    rest = 11 - sum(weight * int(digit) for weight, digit in zip(WEIGHTS, digits)) % 11
    return digits[0] in '89' and int(digits[8]) == rest % 11        # a rest of 10 is no digit: such a number is never given
