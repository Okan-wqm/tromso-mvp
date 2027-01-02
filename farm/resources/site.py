from django.utils.translation import gettext_lazy as _

from core import formpanels
from core.crud import Resource

from ..forms import SiteContactFormSet, SiteForm
from ..health import controls, sign
from ..health.services import TREATMENTS
from ..models import Site
from ..stock import at_sea, permitted
from ..stock.dates import site_today
from ..stock.services import VIEW
from ..templatetags.stock import number
from .contact import ContactList


class SiteContacts(ContactList):
    """A site's contacts, saved as a whole list on the Contact tab (the source replaces them too)."""

    formset = SiteContactFormSet
    help_text = _('The site’s operational contacts. At most one can be the primary contact. Contacts are saved separately '
                  'from the site details.')
    pending_text = _('Contacts can be added once the site is created.')


def closed_from(site):
    """"Closed from 08.12.2026", the first day a Closed site takes no fish (Site.closed_on), or '' (L7 of REVIEW-1 of
    core-fixes-3)."""
    from django.utils import formats
    if site.status != Site.Status.CLOSED or site.closed_on is None:
        return ''
    return _('Closed from %(date)s') % {'date': formats.date_format(site.closed_on, 'DATE_FORMAT')}


class SiteResource(Resource):
    model = Site
    form_class = SiteForm
    name, plural = _('site'), _('sites')
    url_prefix = 'sites'
    search_fields = ['name', 'code', 'region']
    list_template = 'farm/site_list.html'
    form_template = 'farm/site_form.html'
    icon = 'building'
    row_lists = (SiteContacts,)
    # A person's address and number: private in the activity log like a contact's (ContactList.describe, F-059).
    private_fields = ('contact_email', 'contact_phone')
    # Whom to call is what the page is opened for at night: first on it, for who may read the site (XCK-5).
    read_private, read_first = private_fields, 'contact'

    @classmethod
    def filter_list(cls, request, objects):
        """The sites, each with what it holds against its permitted biomass (LAW-8): `held` (farm/stock/permitted.py; None when
        the person may not read the fish of all its units) and `held_known`, whether there is anything to say; and what the
        ledger says of its fallow (`fallow_said`, '' on land; LAW-10, farm/stock/at_sea.py) to who may read the stock; and
        whether its withdrawal sign must stand (`sign_up`, `sign_said`; LAW-12, farm/health/sign.py) to who may read the treatments, and
        its health controls of the year (`controls_said`; LAW-16, farm/health/controls.py) to who may read the health events."""
        sites = list(objects)
        held = permitted.held_now(sites, request.user)
        fallows = at_sea.standing(sites) if request.user.has_perm(VIEW) else {}
        signs = sign.of_sites(sites) if request.user.has_perm(TREATMENTS['view']) else {}
        visits = controls.of_sites(sites) if request.user.has_perm('farm.view_healthevent') else {}
        for site in sites:
            site.sign_said = signs[site.pk].said() if site.pk in signs else ''
            site.sign_up = site.pk in signs and signs[site.pk].down is None
            site.controls_said = visits[site.pk].said() if site.pk in visits else ''
            site.held, site.held_known = held.get(site.pk), site.pk in held
            fallow = fallows.get(site.pk)
            site.fallow_said = ('' if site.pk not in fallows else at_sea.WITHHELD if fallow is None
                                else fallow.said(site_today(site)))
        return sites, {'withheld': permitted.WITHHELD}

    @classmethod
    def next_panels(cls, view, form, obj, extra):
        """farm/site_form.html in the new look: its row lists."""
        return formpanels.row_list_panels(cls, view, obj, extra)

    # The list in the new look (core/listprops.py): the classic page's cards (farm/site_list.html), in its words.
    search_placeholder = _('Search by name, code or region')
    empty_text = _('Add the first site; production departments, systems and tanks are set up under a site.')

    @classmethod
    def list_rows(cls, view, objects, context):
        from django.template.defaultfilters import floatformat
        from django.utils import formats

        from core import listprops as L
        from core.templatetags.dates import site_clock

        def location(site):
            return ', '.join(part for part in (site.region, site.country) if part) or None

        def biomass(site):
            if site.max_biomass_kg is None:
                return L.cell(_('not entered') if site.type == Site.Type.SEA_CAGE else None)
            over = site.held is not None and site.held.over
            return L.cell(_('%(kilos)s kg') % {'kilos': number(site.max_biomass_kg)},
                          sub=[site.held.said() if site.held is not None else permitted.WITHHELD if site.held_known else None],
                          chips=[L.chip('critical', _('Over MTB'))] if over else ())

        return {
            'columns': [L.column('site', _('Site')), L.column('status', _('Status')), L.column('type', _('Type')),
                        L.column('location', _('Location')), L.column('area', _('Area')), L.column('biomass', _('Permitted biomass (MTB)')),
                        L.column('fallow', _('Fallow period')), L.column('sign', _('Withdrawal sign')),
                        L.column('controls', _('Health controls')),
                        L.column('contact', _('Contact')), L.column('created', _('Created'))],
            'cards': L.cards(chip='status', foot=['created']),
            'rows': [L.row(site.pk, {
                'site': L.title(view, context, site, site.name, sub=[site.code]),
                'status': L.badge(site.status, closed_from(site) or site.get_status_display()),
                'type': L.cell(site.get_type_display()),
                'location': L.cell(location(site)),
                'area': L.cell(f"{floatformat(site.area_m2, '-2g')} m²" if site.area_m2 is not None else None),
                'biomass': biomass(site),
                # a duty said in a sentence is read whole: the sign that must stand in its tone, wherever the card is read
                'fallow': L.cell(site.fallow_said or None, cut=False),
                'sign': L.cell(alert=L.chip('hold', site.sign_said)) if site.sign_up else L.cell(site.sign_said or None, cut=False),
                'controls': L.cell(site.controls_said or None, cut=False),
                'contact': L.cell(site.contact_email or None),
                'created': L.cell(_('Created %(date)s') % {
                    'date': formats.date_format(site_clock(site.created_at, site), 'DATE_FORMAT')}),
            }, L.edit_delete(view, context, site, site.name)) for site in objects],
        }
