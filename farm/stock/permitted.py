"""What a site holds against the biomass its permits allow it at any time (MTB, maksimalt tillatt biomasse:
akvakulturdriftsforskriften § 47; law check LAW-8). The permitted figure is the site's own (`Site.max_biomass_kg`, its form's
Reports tab), typed by the farm; the company's ceiling over the sites of a production area needs the permits themselves, which
are not kept here. Warned of, never refused. The biomass is what density and capacity read (`UnitStock.held_kg`: the production
fish at the estimate; cleaner fish are outside the rule, D-2)."""
from dataclasses import dataclass
from decimal import Decimal

from django.utils.translation import gettext as _, gettext_lazy

from ..feeding.read import with_estimates
from ..models import Tank
from ..templatetags.stock import number
from . import read
from .dates import shown_date
from .services import VIEW


# Said in place of what a site holds to a person who may not read all its fish.
WITHHELD = gettext_lazy('What it holds is not shown: you may not see the fish of all its units.')


@dataclass(frozen=True)
class Held:
    kilos: Decimal
    permitted: Decimal

    @property
    def percent(self):
        return 100 * self.kilos / self.permitted

    @property
    def over(self):
        return self.kilos > self.permitted

    def said(self):
        """The site's card: what it holds now, of what it may, and what to do above it."""
        text = (_('%(kilos)s kg now (%(percent)s %%): harvest or move fish, and check the permits') if self.over
                else _('%(kilos)s kg now (%(percent)s %%)'))
        return text % {'kilos': number(self.kilos), 'percent': number(self.percent)}

    def warning(self, day):
        """Over it on `day`, in the words of the monthly report."""
        return _('The site held %(kilos)s kg on %(date)s, %(percent)s %% of the %(permitted)s kg its permits allow at any time '
                 '(MTB, akvakulturdriftsforskriften § 47): harvest or move fish, and check the permits.') % {
            'kilos': number(self.kilos), 'date': shown_date(day), 'percent': number(self.percent),
            'permitted': number(self.permitted)}


def held_now(sites, user):
    """{site id: Held} of those of `sites` with a permitted biomass, for a person who may read the stock; None for a site with
    units whose fish are withheld from them: a sum without those would say less than the site holds."""
    asked = {site.pk: site for site in sites if site.max_biomass_kg}
    if not asked or not user.has_perm(VIEW):
        return {}
    units = list(Tank.objects.filter(production_department__site__in=asked).select_related('production_department__site'))
    hidden = read.withheld(units)
    stock = with_estimates(read.stock_of(units), user=user)
    found = {}
    for pk, site in asked.items():
        own = [unit.pk for unit in units if unit.production_department.site_id == pk]
        found[pk] = None if any(unit in hidden for unit in own) else Held(
            sum((stock[unit].held_kg for unit in own if unit in stock), Decimal(0)), site.max_biomass_kg)
    return found
