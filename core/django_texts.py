"""Django's own form texts that Django has not translated into every language of the app (docs/i18n.md).

Django prints them itself, so no code of ours uses these: they are named here so the catalogs carry them and a translation
can be given (gettext looks in locale/ first). core.test_catalogs lists Django's form texts and fails when a language lacks
one that is not here, after a new Django version for example.
"""
from django.utils.translation import gettext_noop as _, ngettext_lazy

FORM_TEXTS = (
    _('- Select an option -'),
    _('Enter a valid domain name.'),
    _('Enter a valid %(protocol)s address.'),
    _('IPv4'),
    _('IPv6'),
    _('IPv4 or IPv6'),
    _('Ensure this value is a multiple of step size %(limit_value)s, starting from %(offset)s, e.g. %(offset)s, '
      '%(valid_value1)s, %(valid_value2)s, and so on.'),
    _('“%(value)s” is not a valid binary value.'),
    _('%(model)s instance with %(field)s %(value)r is not a valid choice.'),
    _('Enter a valid username. This value may contain only unaccented lowercase a-z and uppercase A-Z letters, numbers, '
      'and @/./+/-/_ characters.'),
    _('Ensure that the upper bound of the range is not greater than %(limit_value)s.'),
    _('Ensure that the lower bound of the range is not less than %(limit_value)s.'),
)
COUNTED = ngettext_lazy('This password is too short. It must contain at least %d character.',
                        'This password is too short. It must contain at least %d characters.')
COUNTED_TEXTS = ('This password is too short. It must contain at least %d character.',)
