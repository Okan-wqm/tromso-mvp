"""A person's name as every HR page searches and sorts it. A person with an account is named by the account (their own
first and last name stay empty: hr.models.Employee), so a search or an order that reads the person's own two columns alone
does not find them, or puts them first. Written once here for the lists of people, of their plans, leave and attendance,
the boards and the choosers."""
from django.db.models import F, Value
from django.db.models.functions import Coalesce, NullIf

from core.find import folded, matching

NAMES = ('employee_number', 'first_name', 'last_name', 'user__username', 'user__first_name', 'user__last_name')


def person_match(query, prefix=''):
    """The condition "the person's number or name holds `query`"; `prefix` leads to the person ('employee__')."""
    return matching(query, *(prefix + name for name in NAMES))


def by_name(prefix=''):
    """What a list of people is ordered by: the name shown (Employee.full_name), last name first (of an account with no
    last name its first name, else its username), then the number."""
    def first_filled(*names):
        return folded(Coalesce(*(NullIf(F(prefix + name), Value('')) for name in names), Value('')))
    return (first_filled('user__last_name', 'last_name', 'user__first_name', 'user__username').asc(),
            first_filled('user__first_name', 'first_name').asc(), F(f'{prefix}employee_number').asc())
