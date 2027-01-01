from itertools import groupby

from django.contrib import messages
from django.utils.translation import gettext, gettext_lazy as _, pgettext, pgettext_lazy

from core import listprops as L
from core.crud import NONE, Resource, filter_by
from core.text import capfirst

from ..forms import SpeciesForm
from ..models import Species, StockMovement
from .withdrawal_input import WithdrawalInput

ANY_CLEANER_FISH = 'any'   # the cleaner-fish filter's value for "every cleaner fish, whatever its type"


class SpeciesResource(WithdrawalInput, Resource):
    model = Species
    form_class = SpeciesForm
    name, plural = _('species'), pgettext_lazy('plural', 'species')
    url_prefix = 'species'
    search_fields = ['common_name', 'local_name', 'scientific_name', 'code', 'official_code']
    list_template = 'farm/species_list.html'
    icon = 'fish'
    page_size = 50

    @classmethod
    def reached(cls, request, species):
        """A species' assumed water temperature counts the degree-days of a withdrawal on a day without a measured
        one: the fish of the units its batches were in, from the first stock line."""
        lines = StockMovement.objects.filter(batch__species=species).values_list('unit_id', 'operation__date')
        return {unit for unit, _day in lines}, min((day for _unit, day in lines), default=None)

    @classmethod
    def filter_list(cls, request, objects):
        objects, chosen_category = filter_by(request, objects, 'category', Species.Category.choices, 'category')
        objects, chosen_status = filter_by(request, objects, 'status', Species.Status.choices, 'status')
        waters = [(name, Species._meta.get_field(name).verbose_name) for name in Species.WATER_FIELDS]
        chosen_water = request.GET.get('water', '')
        if chosen_water in Species.WATER_FIELDS:
            objects = objects.filter(**{chosen_water: True})
        else:
            chosen_water = ''
        types = [(value, label) for value, label in Species.CleanerFishType.choices if value]
        chosen_cleaner = request.GET.get('cleaner_fish', '')
        if chosen_cleaner == ANY_CLEANER_FISH:
            objects = objects.exclude(cleaner_fish_type=Species.CleanerFishType.NONE)
        elif chosen_cleaner == NONE:
            objects = objects.filter(cleaner_fish_type=Species.CleanerFishType.NONE)
        else:
            objects, chosen_cleaner = filter_by(request, objects, 'cleaner_fish', types, 'cleaner_fish_type')
        return objects, {
            'categories': Species.Category.choices, 'chosen_category': chosen_category,
            'statuses': Species.Status.choices, 'chosen_status': chosen_status,
            'waters': waters, 'chosen_water': chosen_water,
            'cleaner_types': types, 'chosen_cleaner': chosen_cleaner,
            'any_cleaner': ANY_CLEANER_FISH, 'none_value': NONE,
        }

    @classmethod
    def after_save(cls, request, species, created):
        """Says what the catalogue filled in (SpeciesForm), with the values, in the person's language, which size limit a
        new species got when its box was left empty (never silently: 2, or no check for a cleaner fish), and what there
        is to doubt in the assumed water temperature a withdrawal may count with (4-G7), when one of the two changed."""
        doubt = species.assumed_temperature_doubt() if getattr(species, 'temperatures_given', False) else ''
        if doubt:
            messages.warning(request, doubt)
        if getattr(species, 'size_limit_offered', False) and species.max_weight_ratio is None:
            messages.info(request, gettext('No size check was set: a cleaner fish is topped up with fish of other sizes. '
                                           'Give it a limit on the Stocking tab if this farm wants one.'))
        elif getattr(species, 'size_limit_offered', False):
            messages.info(request, gettext('The size limit was set to %(limit)s×, the default for a production species. '
                                           'Empty it on the Stocking tab if this species needs no check.')
                          % {'limit': f'{species.max_weight_ratio:g}'})
        filled = getattr(species, 'catalogue_filled', [])
        if not filled:
            return
        label = lambda name: capfirst(Species._meta.get_field(name).verbose_name)
        shown = lambda name: getattr(species, f'get_{name}_display', lambda: getattr(species, name))()
        parts = []
        # The water environments sit together in the form, and are told together.
        for is_water, names in groupby(filled, key=lambda name: name in Species.WATER_FIELDS):
            if is_water:
                parts.append(f'{gettext("Water environment")}: {", ".join(str(label(name)) for name in names)}')
            else:
                parts += [f'{label(name)}: {shown(name)}' for name in names]
        messages.info(request, gettext('Filled in from the species catalogue: %(values)s.') % {
            'values': '; '.join(parts)})

    # The list in the new look (core/listprops.py), in the classic list's words (farm/species_list.html).
    search_placeholder = _('Search by name, scientific name or code')
    empty_text = _('A species the farm grows or stocks, such as Atlantic salmon or lumpfish: its names, its codes for the '
                   'reports and the water it lives in.')

    @classmethod
    def list_filters(cls, view, context):
        return [
            L.choice('category', _('Category'), context['chosen_category'],
                     [('', _('All categories')), *context['categories']]),
            L.choice('water', _('Water environment'), context['chosen_water'],
                     [('', _('All water environments')), *context['waters']]),
            L.choice('cleaner_fish', _('Cleaner fish'), context['chosen_cleaner'],
                     [('', _('All species')), (context['any_cleaner'], _('Cleaner fish only')), *context['cleaner_types'],
                      (context['none_value'], _('Not a cleaner fish'))]),
            L.choice('status', _('Status'), context['chosen_status'], [('', _('All statuses')), *context['statuses']]),
        ]

    list_sorts = {'species': 'common_name', 'scientific': 'scientific_name', 'code': 'code', 'official': 'official_code',
                  'category': 'category', 'size': 'max_weight_ratio', 'status': 'status'}

    @classmethod
    def list_rows(cls, view, objects, context):
        from ..templatetags.stock import times

        def official(species):
            if species.official_code:
                return L.cell(species.official_code)
            return L.cell(chip=L.chip('warning', _('Missing')), sub=[_('Reports for this species cannot be filed without it.')], keep=0)

        return {
            'columns': [L.column('species', pgettext('singular', 'Species')), L.column('scientific', _('Scientific name'), phone=False),
                        L.column('code', _('Code')), L.column('official', _('Official code')),
                        L.column('category', _('Category')), L.column('water', _('Water')),
                        L.column('cleaner', _('Cleaner fish')), L.column('size', _('Size limit')),
                        L.column('status', _('Status'))],
            'rows': [L.row(species.pk, {
                'species': L.title(view, context, species, species.common_name, sub=[species.local_name]),
                'scientific': L.cell(species.scientific_name, sub=[' · '.join(
                    part for part in (species.family, species.genus) if part)]),
                'code': L.cell(species.code),
                'official': official(species),
                'category': L.cell(species.get_category_display()),
                'water': L.cell(', '.join(str(each) for each in species.water_environments())),
                'cleaner': L.cell(species.get_cleaner_fish_type_display() if species.is_cleaner_fish else '–'),
                'size': L.cell(times(species.max_weight_ratio) if species.max_weight_ratio is not None else _('No check')),
                'status': L.badge(species.status, species.get_status_display()),
            }, L.edit_delete(view, context, species, species.common_name)) for species in objects],
        }
