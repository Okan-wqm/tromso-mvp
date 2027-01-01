"""Django's `lower`, `upper` and `capfirst`, as the person's language writes small and large letters (core/text.py). A builtin
library (settings.TEMPLATES): every template has these in place of Django's own, so none can write "i\u0307tlaf" or "Ilaç". And
`recorder`, who wrote a record (core/people.py)."""
from django import template
from django.template.defaultfilters import stringfilter

from core import people, text

register = template.Library()
register.filter('recorder', people.recorder)
for name in ('lower', 'upper', 'capfirst'):
    register.filter(name, stringfilter(getattr(text, name)), is_safe=True)
