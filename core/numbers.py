"""A number typed into a page, read the way the page's language writes it, or refused in words; never guessed. The one
reader of typed numbers (`read_whole`, `read_decimal`) and the rules every form's number field follows (`install`, from
core apps, as core.dates has them for a date):

- a whole number may carry the language's own thousands (1.000 in Turkish, 1 000 in Norwegian, 1,000 in English), when the
  groups are well formed; any other separator is refused (1.000 on an English page is not 1);
- in a decimal the language's own decimal sign is always the decimal sign, with or without its own thousands before it
  (1.234,5); a dot is one too in Norwegian and Turkish (a numeric keypad has no comma), unless what is typed also reads as
  a thousand: 4.200 may be 4200 or 4.2, a thousandfold apart, so it is refused with both ways to write it. English 1,234
  the same;
- the minus sign the pages print (−, U+2212) is a minus where a number is typed or pasted, as the keyboard's - is.

What the product itself puts into a box is a number, not text, so Django writes it in the language and it reads back as
the same number; a number an address carries (a link's `planned_kg=1234.500`) is a machine's text and is read by
`from_address`, never as if a person had typed it.

The other way, a stored number as a page says it: `said` (a record's read page, the activity log), and `logged_numbers` for
the numbers inside a sentence of the activity log."""
import re
from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError
from django.utils import formats
from django.utils.translation import gettext_lazy as _

SPACES = ' \u00a0\u202f'        # what stands between the thousands where the language writes a space: typed, or copied
TWO_WAYS = _('“%(typed)s” can be read two ways: write %(whole)s or %(decimal)s.')
OTHERWISE = _('“%(typed)s” is not how this page writes a number: write it like %(plain)s or %(grouped)s.')
_NUMBER = re.compile(r'([+-]?)(.*?)([eE][+-]?[0-9]{1,3})?', re.DOTALL)
_DIGITS = re.compile(r'[0-9]+')                                             # ASCII digits only, as core.dates
_LOOKS_GROUPED = re.compile(r"[0-9]{1,3}(?:[.,'’\u00a0\u202f ][0-9]{3})+")
MINUS = '\u2212'                # as the pages write it (farm.templatetags.stock.signed)
_MACHINE = re.compile(r'-?[0-9]{1,30}(?:\.[0-9]{1,30})?')


def _signs():
    """(the decimal sign, the characters a thousand may be parted by) of the page's language."""
    thousands = formats.get_format('THOUSAND_SEPARATOR')
    return formats.get_format('DECIMAL_SEPARATOR'), thousands if thousands.strip() else SPACES


def _signed(text):
    """What was typed, without the blanks around it and with the keyboard's sign for the printed minus."""
    text = text.strip()
    return f'-{text[1:]}' if text[:1] == MINUS else text


def _ungrouped(text, thousands):
    """The digits of a well-formed grouped whole number (1.234.567); None for anything else."""
    if re.fullmatch(rf'[1-9][0-9]{{0,2}}(?:[{re.escape(thousands)}][0-9]{{3}})+', text):
        return re.sub('[^0-9]', '', text)
    return None


def _shown(number, grouped=False):
    return formats.number_format(number, use_l10n=True, force_grouping=grouped)


def _otherwise(typed, example):
    return ValidationError(OTHERWISE, code='separator', params={
        'typed': typed, 'plain': _shown(example), 'grouped': _shown(example, grouped=True)})


def read_whole(text):
    """The whole number typed in `text`, as an int; ValidationError for anything else: code 'separator' when it is written
    another way than the page's (the words say how), 'invalid' when it is no whole number at all."""
    typed = _signed(text)
    sign, digits = (typed[:1], typed[1:]) if typed[:1] in ('+', '-') else ('', typed)
    whole = digits if _DIGITS.fullmatch(digits) else _ungrouped(digits, _signs()[1])
    if whole is None and _LOOKS_GROUPED.fullmatch(digits):
        meant = int(re.sub('[^0-9]', '', digits)[:30])
        raise _otherwise(typed, meant if meant >= 1000 else 1000)           # an example with a thousand in it
    if whole is None or len(whole) > 1000:                                  # more digits than Python turns into a number
        raise ValidationError(forms.IntegerField.default_error_messages['invalid'], code='invalid')
    return int(sign + whole)


def read_decimal(text):
    """The number typed in `text`, as a Decimal; ValidationError for anything else: code 'ambiguous' when it reads two
    ways (the words give both), 'separator' when it is written another way than the page's, 'invalid' when it is no
    number."""
    typed = _signed(text)
    sign, number, power = _NUMBER.fullmatch(typed).groups()
    own, thousands = _signs()
    whole, point, rest = number.partition(own)
    plain = None
    if point:                                                               # the language's own decimal sign: always one
        if (whole or rest) and (not rest or _DIGITS.fullmatch(rest)):
            grouped = _ungrouped(whole, thousands) if rest else None
            plain = whole if not whole or _DIGITS.fullmatch(whole) else grouped
    elif _DIGITS.fullmatch(number):
        plain = number
    elif re.fullmatch(r'[1-9][0-9]{0,2}[.,][0-9]{3}', number):              # one sign, and it could be either
        digits = re.sub('[^0-9]', '', number)
        raise ValidationError(TWO_WAYS, code='ambiguous', params={
            'typed': typed, 'whole': _shown(Decimal(sign + digits)),
            'decimal': _shown(Decimal(f'{sign}{digits[:-3]}.{digits[-3:]}').normalize())})
    elif own != '.' and re.fullmatch(r'[0-9]+\.[0-9]*|\.[0-9]+', number):   # a numeric keypad's dot
        whole, _dot, rest = number.partition('.')
        plain = whole
    else:
        plain = _ungrouped(number, thousands)                               # 1 234, 1.234.567: reads one way only
    if plain is None:
        if re.fullmatch(rf'[0-9{SPACES}.,]+', number) and re.search('[0-9]', number):
            raise _otherwise(typed, Decimal('1234.5'))
        raise ValidationError(forms.DecimalField.default_error_messages['invalid'], code='invalid')
    return Decimal(f'{sign}{plain or "0"}.{rest or "0"}{power or ""}') if rest else Decimal(f'{sign}{plain}{power or ""}')


def from_address(text):
    """The number an address of the product's own carries (digits, a dot before the decimals), as a Decimal; None for
    anything else. Never for what a person typed."""
    return Decimal(text) if isinstance(text, str) and _MACHINE.fullmatch(text) else None


# The spoken name of the ± button a box that takes a value below 0 has on a touch screen (frontend/sign-key.ts): the decimal
# keypad of a telephone may have no minus. A field whose lowest value is below 0 gets it by itself (`install`); a form names
# it for a box without a lowest value of its own whose record may hold one (a sensor's offset, a limit of the temperature):
# `forms.TextInput(attrs={'inputmode': 'decimal', **SIGN})`. Never where a negative value is refused.
SIGN = {'data-sign': _('Change the sign (+/−)')}


def takes_negative(field):
    """Gives the box of a form's number field its ± button: the value may be below 0."""
    field.widget.attrs.update(SIGN)


def _is_whole(field):
    return not isinstance(field, (forms.DecimalField, forms.FloatField))


def _reading(read, to_python):
    """A field's `to_python` that reads typed text by `read`; a number (a stored value, checked again) goes as it is."""
    def typed(self, value):
        if isinstance(value, str) and value.strip():
            try:
                value = read(value)
            except ValidationError as error:
                if error.code == 'invalid':                                 # the field's own words for what is no number
                    raise ValidationError(self.error_messages['invalid'], code='invalid') from None
                raise
        return to_python(self, value)
    return typed


def install():
    """The rules of every form's number field (called once, from core apps): what is typed is read by the one reader, what
    is shown is written the page's way, in a text box: a browser's own number box (type="number") throws a sign it does
    not know away before anything is sent, so 1,5 arrives as 15. A box that takes a value below 0 has a ± button (SIGN)."""
    init, show = forms.IntegerField.__init__, forms.IntegerField.prepare_value

    def number_field(self, *args, **kwargs):
        init(self, *args, **kwargs)
        self.localize = self.widget.is_localized = True
        if isinstance(self.widget, forms.NumberInput):
            self.widget.input_type = 'text'
            self.widget.attrs.setdefault('inputmode', 'numeric' if _is_whole(self) else 'decimal')
        if isinstance(self.widget, (forms.NumberInput, forms.TextInput)) and not callable(self.min_value) and (self.min_value or 0) < 0:
            takes_negative(self)

    def prepare_value(self, value):
        """A whole number held as a decimal (500.000) is shown as the whole number it is, which reads back."""
        if _is_whole(self) and isinstance(value, (Decimal, float)) and value == value // 1:
            value = int(value)
        return show(self, value)

    forms.IntegerField.__init__ = number_field
    forms.IntegerField.prepare_value = prepare_value
    for field, read in ((forms.IntegerField, read_whole), (forms.DecimalField, read_decimal),
                        (forms.FloatField, read_decimal)):
        field.to_python = _reading(read, field.to_python)


def said(number, decimals=0):
    """A stored decimal number in the language of the page, its thousands grouped: no zeros at its end (12.500 is 12.5)
    beyond the `decimals` its pages always say (a pH of 7.40); nothing that was stored is rounded or cut off."""
    number = Decimal(format(Decimal(number).normalize(), 'f'))
    return formats.number_format(number, max(decimals, -number.as_tuple().exponent), use_l10n=True, force_grouping=True)


# The units the product writes after a number: what the store counts in, the equipment catalogue's, a feeding table's, a price's
# currency. Held against the code by core/tests_log_numbers.py.
UNIT = (r'(?:kg|g|mg/L|t|L|mm|µm|m|m²|m³|m²/m³|m³/h|L/h|g/h|°C|%|‰|kW|W|V|mbar|mJ/cm²|h|min|units|[A-Z]{3})'
        r'(?![\w/.])')
# In a label's part ("Feeding · T-01 · 26.10.2026 · 12.375 kg") and in a sentence ("weighed 5.2 kg", "FCR 1.05", "× 1.02 + -0.1").
_IN_A_LABEL = re.compile(rf'(?:(?<= · )|^)()([0-9]+\.[0-9]+)(?= {UNIT}(?: · |$))')
_IN_A_SENTENCE = re.compile(rf'(?<![\w.,/–-])([+-]?)([0-9]+\.[0-9]+)(?= {UNIT})'
                            r'|(?:(?<=FCR )|(?<=× )|(?<= \+ ))(-?)([0-9]+\.[0-9]+)(?![\w.,])')


def logged_numbers(text, sentence=False):
    """A text of the activity log, stored in English (12.375 kg), with the numbers the product wrote into it as the page's
    language writes them (12,375 kg: a reader of Turkish took the stored one for twelve tonnes). Only a number
    with its unit after it: a code, a serial number or a version that looks like a number stays as it was typed."""
    def shown(found):
        sign, number = [each for each in found.groups() if each is not None]
        return sign + said(number)
    return (_IN_A_SENTENCE if sentence else _IN_A_LABEL).sub(shown, text) if isinstance(text, str) else text
