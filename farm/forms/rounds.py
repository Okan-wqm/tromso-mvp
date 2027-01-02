"""The form every round begins with (farm/rounds.py): which places it lists, chosen in its address."""
import uuid

from django import forms
from django.utils.translation import gettext_lazy as _

from ..models import ProductionDepartment, Site, System, Tank


class PlacesForm(forms.Form):
    """A site, and a production department or a system of it: the places of a round (a GET form: the round's address). A
    round that is asked for more of them (the water round's columns) adds its own fields."""

    mine = 'site'           # opened without saying where: the person's own (farm.rounds.at_own_site)

    site = forms.ModelChoiceField(label=_('Site'), queryset=Site.objects.order_by('name'), required=False,
                                  empty_label=_('Select a site'))
    site.needed = True      # the round lists nothing before it is chosen: without a site the list says where one is added
    production_department = forms.ModelChoiceField(label=_('Production department'), required=False,
                                                   queryset=ProductionDepartment.objects.none(),
                                                   empty_label=_('All production departments'))
    system = forms.ModelChoiceField(label=_('System'), required=False, queryset=System.objects.none(),
                                    empty_label=_('All systems'))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        site = self.chosen_site()
        departments = ProductionDepartment.objects.filter(site=site) if site else ProductionDepartment.objects.none()
        self.fields['production_department'].queryset = departments.order_by('name')
        self.fields['system'].queryset = (System.objects.filter(site=site) if site else System.objects.none()).order_by(
            'name')

    def chosen_site(self):
        value = self.data.get('site', '')
        try:
            uuid.UUID(value)
        except ValueError:
            return None
        return Site.objects.filter(pk=value).first()

    def places(self):
        """(site, department, system) chosen; three None while the address says something that is not there."""
        if not self.is_valid():
            return None, None, None
        return tuple(self.cleaned_data[name] for name in ('site', 'production_department', 'system'))

    def said(self):
        """The places chosen in words: on paper they stand in the controls' place (farm/round.html)."""
        return ' · '.join(place.name for place in self.places() if place is not None)

    def behind(self):
        """What the button says that the choices stand behind: the places, and what else a round asks there."""
        return self.said()

    @staticmethod
    def units(site, department, system):
        """The live units of the places chosen, a queryset; none without a site."""
        units = Tank.objects.filter(production_department__site=site) if site is not None else Tank.objects.none()
        if department is not None:
            units = units.filter(production_department=department)
        return units.filter(system=system) if system is not None else units
