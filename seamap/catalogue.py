"""What the map can show: each quantity with its colours, and the Copernicus Marine layers it is read from, the first that
has a value at a place wins (the finer or the more direct source first).

Two kinds of source, always said on the page: a **satellite** product is what a satellite's sensor saw (chlorophyll,
turbidity, surface temperature); a **model** product is worked out by Copernicus' own sea model, which takes satellite
and in-situ observations in. No satellite measures oxygen, pH or nutrients: those are the model's.

A dataset's name ends with the month its version began (`_202611`) and an old version stops after a while, so a layer
names the dataset without it and the newest version that has the day is found when it is asked (seamap/wmts.py)."""
from dataclasses import dataclass

from django.utils.translation import gettext_lazy as _

SATELLITE, MODEL = 'satellite', 'model'

# mg O2 per mmol: the molar mass of O2 is 2 x 15.999 g/mol, the conventional atomic weight of oxygen (IUPAC Commission
# on Isotopic Abundances and Atomic Weights; Prohaska et al. 2022, Pure Appl. Chem. 94(5), 573-600,
# doi 10.1515/pac-2019-0603). The models give mmol/m³; mg/L is g/m³.
OXYGEN_MG_PER_L = 2 * 15.999 / 1000
KELVIN = 273.15             # 0 °C in kelvin, exact by definition (the SI Brochure, 9th edition, 2.3.1)

# The unit each variable must be stored in for the figures above to hold, as the service writes it. A version that says
# another one is not shown (seamap/wmts.py `versions`): a changed unit would else be a wrong figure nobody sees.
UNITS = {
    'o2': {'mmol m-3'}, 'no3': {'mmol m-3'}, 'nh4': {'mmol m-3'}, 'po4': {'mmol m-3'}, 'ph': {'1'},
    'chl': {'mg m-3'}, 'CHL': {'milligram m-3', 'milligram m^-3', 'mg m-3'}, 'TUR': {'FNU'},
    'thetao': {'degrees_C'}, 'so': {'1e-3', '0.001'}, 'analysed_sst': {'kelvin'},
}
# What no sea has, in the unit shown: a figure outside these is a file's filler (-32767) or a broken file, never the water's,
# and counts as none. No limit of a farm's: far wider than any water fish live in.
LIMITS = {
    'o2': (-0.1, 30), 'no3': (-0.1, 300), 'nh4': (-0.1, 300), 'po4': (-0.1, 30), 'ph': (5, 10), 'chl': (-0.01, 2000),
    'CHL': (-0.01, 2000), 'TUR': (-1, 10000), 'thetao': (-3, 45), 'so': (-0.1, 60), 'analysed_sst': (-3, 45),
}
# Cells (latitude, longitude) of a model, by its product and cell size, that hold a constant and no result: where its file
# feeds a boundary in. The Black Sea chemistry's cell at the Bosphorus says 100 mmol/m³ of oxygen (3.2 mg/L, beside 9.6 in the
# next cell) on every day and at every depth. Found on 29.12.2026 by comparing four days a year over the Black Sea, the
# Aegean and the eastern Mediterranean; it was the only one.
FILLED = {('BLKSEA_ANALYSISFORECAST_BGC_007_010', 2.5): ((41.225, 29.1),)}


@dataclass(frozen=True)
class Layer:
    """One Copernicus Marine product a quantity is read from. A value shown is the stored one x `scale` + `offset`."""
    product: str
    datasets: tuple          # the dataset names without their version, tried together (a rename between versions)
    variable: str
    name: str
    kind: str
    grid_km: float           # the side of a cell, in km
    doi: str
    area: tuple              # west, south, east, north: where the product can have anything (outside it is never asked)
    scale: float = 1.0
    offset: float = 0.0
    gaps: bool = False       # a satellite view with holes where there was cloud: a hole says nothing about the next cell
    only: tuple = ()         # boxes: a place is read from it inside these only; () everywhere in `area`
    without: tuple = ()      # boxes: a place inside one of these is other water, and is not read from it

    @property
    def link(self):
        return f'https://data.marine.copernicus.eu/product/{self.product}/description'

    def reaches(self, latitude, longitude):
        def inside(boxes):
            return any(west <= longitude <= east and south <= latitude <= north for west, south, east, north in boxes)
        return inside((self.area,)) and (not self.only or inside(self.only)) and not inside(self.without)


@dataclass(frozen=True)
class Quantity:
    key: str
    name: str
    unit: str
    decimals: int
    kind: str
    colours: str             # a colour map of the service
    ranges: dict             # region: (lowest, highest) of the colours to start with; the person changes them on the page
    layers: tuple
    log: bool = False
    help: str = ''


ARCTIC = _('Arctic Ocean model')
NORTH_WEST = _('North-West Shelf model')
MEDITERRANEAN = _('Mediterranean Sea model')
BLACK_SEA = _('Black Sea model')
MARMARA = _('Marmara Sea model')
ATLANTIC_COLOUR = _('Atlantic ocean colour, gaps filled')
MEDITERRANEAN_COLOUR = _('Mediterranean ocean colour, gaps filled')
BLACK_SEA_COLOUR = _('Black Sea ocean colour, gaps filled')
ATLANTIC_COLOUR_ARCHIVE = _('Atlantic ocean colour, archive')
MEDITERRANEAN_COLOUR_ARCHIVE = _('Mediterranean ocean colour, archive')
BLACK_SEA_COLOUR_ARCHIVE = _('Black Sea ocean colour, archive')
GLOBAL_COLOUR = _('Global ocean colour, gaps filled')
GLOBAL_COLOUR_ARCHIVE = _('Global ocean colour, archive')
SENTINEL_2 = _('Sentinel-2 coastal waters')
SURFACE_TEMPERATURE = _('Global sea surface temperature, gaps filled')


# The products' extents, as their capabilities gave them in December 2026.
WORLD = (-180, -85, 180, 85)
ARCTIC_AREA = (-180, 50, 180, 90)
SHELF_CHEMISTRY, SHELF_PHYSICS = (-20, 40, 13, 65.1), (-16.1, 46, 13.1, 62.8)
BLACK_SEA_AREA, MARMARA_AREA = (27.2, 40.4, 42, 47), (25, 39.4, 30.1, 41.6)
MED_CHEMISTRY, MED_PHYSICS = (-5.6, 30.1, 36.3, 46), (-17.4, 30.1, 36.4, 46)
# The Sea of Marmara with its two straits, as boxes that leave the Saros Gulf, the Aegean and the Black Sea out. Only its own
# model has them, and it is read for nothing else: its area reaches into the Aegean and the Black Sea too, where it is much
# further from what satellites measure at the surface than those seas' own models (NOAA CoralTemp, 48 days over two years:
# 1.2 to 2.1 °C against 0.5 to 1.05 in the north Aegean, 1.5 to 1.6 against 0.3 to 0.4 in the south-west Black Sea).
MARMARA_WATERS = ((26.9, 40.28, 29.95, 41.1), (26.75, 40.28, 26.9, 40.5), (26.55, 40.28, 26.75, 40.42),
                  (26.3, 40.03, 26.55, 40.3), (26.15, 39.98, 26.3, 40.12), (28.95, 41.0, 29.2, 41.22))
# The corner of the Mediterranean models' area where the Black Sea lies.
BLACK_SEA_CORNER = (27.2, 40.2, 42, 47)
ATLANTIC_VIEW, MED_VIEW, BLACK_VIEW = (-46, 20, 13, 66), (-6, 30, 37, 46), (26, 40, 42, 48)
SHELF_VIEW = (-12, 48, 13.1, 62)


def _chemistry(arctic, shelf, mediterranean, black_sea, scale=1.0):
    """The biogeochemistry models' layers of one variable, north to south; None where a model does not have it."""
    found = []
    if arctic:
        found.append(Layer('ARCTIC_ANALYSISFORECAST_BGC_002_004', ('cmems_mod_arc_bgc_anfc_ecosmo_P1D-m',), arctic,
                           ARCTIC, MODEL, 6.25, '10.48670/moi-00003', ARCTIC_AREA, scale))
    if shelf:
        found.append(Layer('NWSHELF_ANALYSISFORECAST_BGC_004_002', (f'cmems_mod_nws_bgc-{shelf}_anfc_7km-3D_P1D-m',),
                           shelf, NORTH_WEST, MODEL, 7, '10.48670/moi-00056', SHELF_CHEMISTRY, scale))
    if black_sea:
        found.append(Layer('BLKSEA_ANALYSISFORECAST_BGC_007_010', (f'cmems_mod_blk_bgc-{black_sea[0]}_anfc_2.5km_P1D-m',),
                           black_sea[1], BLACK_SEA, MODEL, 2.5, '10.48670/mds-00354', BLACK_SEA_AREA, scale,
                           without=MARMARA_WATERS))
    if mediterranean:
        found.append(Layer('MEDSEA_ANALYSISFORECAST_BGC_006_014',
                           (f'cmems_mod_med_bgc-{mediterranean[0]}_anfc_4.2km_P1D-m',), mediterranean[1], MEDITERRANEAN,
                           MODEL, 4.2, '10.48670/mds-00358', MED_CHEMISTRY, scale,
                           without=(BLACK_SEA_CORNER, *MARMARA_WATERS)))
    return tuple(found)


def _physics(variable, names):
    return (
        Layer('NWSHELF_ANALYSISFORECAST_PHY_004_013',
              tuple(f'cmems_mod_nws_phy-{n}_anfc_1.5km-3D{d}_P1D-m' for n in names for d in ('', '-detided')), variable,
              NORTH_WEST, MODEL, 1.5, '10.48670/moi-00054', SHELF_PHYSICS),
        Layer('ARCTIC_ANALYSISFORECAST_PHY_002_001', ('cmems_mod_arc_phy_anfc_6km_detided_P1D-m',), variable,
              ARCTIC, MODEL, 6.25, '10.48670/moi-00001', ARCTIC_AREA),
        Layer('BLKSEA_ANALYSISFORECAST_PHY_007_001', tuple(f'cmems_mod_blk_phy-{n}_anfc_2.5km_P1D-m' for n in names),
              variable, BLACK_SEA, MODEL, 2.5, '10.48670/mds-00355', BLACK_SEA_AREA, without=MARMARA_WATERS),
        Layer('MEDSEA_ANALYSISFORECAST_PHY_006_013', tuple(f'cmems_mod_med_phy-{n}_anfc_4.2km_P1D-m' for n in names),
              variable, MEDITERRANEAN, MODEL, 4.2, '10.48670/mds-00359', MED_PHYSICS,
              without=(BLACK_SEA_CORNER, *MARMARA_WATERS)),
        # the last, so the map draws it under the two seas beside it
        Layer('BLKSEA_ANALYSISFORECAST_PHY_007_001', tuple(f'cmems_mod_blk_phy-{n}_anfc_mrm-500m_P1D-m' for n in names),
              variable, MARMARA, MODEL, 0.5, '10.48670/mds-00355', MARMARA_AREA, only=MARMARA_WATERS),
    )


def _coastal(variable):
    """The Sentinel-2 products' layers: 100 m, a strip along the coast only, to 62° N."""
    return tuple(Layer(f'OCEANCOLOUR_{area.upper()}_BGC_HR_L3_NRT_{number}',
                       (f'cmems_obs_oc_{area}_bgc_tur-spm-chl_nrt_l3-hr-mosaic_P1D-m',), variable, SENTINEL_2, SATELLITE,
                       0.1, doi, area_of, gaps=True)
                 for area, number, doi, area_of in (
                     ('nws', '009_203', '10.48670/moi-00118', SHELF_VIEW),
                     ('blk', '009_206', '10.48670/moi-00086', BLACK_VIEW),
                     ('med', '009_205', '10.48670/moi-00109', MED_VIEW)))


SATELLITE_CHLOROPHYLL = (
    Layer('OCEANCOLOUR_ATL_BGC_L4_NRT_009_116', ('cmems_obs-oc_atl_bgc-plankton_nrt_l4-gapfree-multi-1km_P1D',), 'CHL',
          ATLANTIC_COLOUR, SATELLITE, 1, '10.48670/moi-00288', ATLANTIC_VIEW),
    Layer('OCEANCOLOUR_BLK_BGC_L4_NRT_009_152', ('cmems_obs-oc_blk_bgc-plankton_nrt_l4-gapfree-multi-1km_P1D',), 'CHL',
          BLACK_SEA_COLOUR, SATELLITE, 1, '10.48670/moi-00302', BLACK_VIEW),
    Layer('OCEANCOLOUR_MED_BGC_L4_NRT_009_142', ('cmems_obs-oc_med_bgc-plankton_nrt_l4-gapfree-multi-1km_P1D',), 'CHL',
          MEDITERRANEAN_COLOUR, SATELLITE, 1, '10.48670/moi-00298', MED_VIEW),
    # Those keep about six weeks; the days before them are the archives' of the same seas. The global archive is the last: its
    # chlorophyll read up to three times theirs in the Black Sea (Samsun, 0.45 against 0.15 µg/L).
    Layer('OCEANCOLOUR_ATL_BGC_L4_MY_009_118', ('cmems_obs-oc_atl_bgc-plankton_my_l4-gapfree-multi-1km_P1D',), 'CHL',
          ATLANTIC_COLOUR_ARCHIVE, SATELLITE, 1, '10.48670/moi-00289', ATLANTIC_VIEW),
    Layer('OCEANCOLOUR_BLK_BGC_L4_MY_009_154', ('cmems_obs-oc_blk_bgc-plankton_my_l4-gapfree-multi-1km_P1D',), 'CHL',
          BLACK_SEA_COLOUR_ARCHIVE, SATELLITE, 1, '10.48670/moi-00304', BLACK_VIEW),
    Layer('OCEANCOLOUR_MED_BGC_L4_MY_009_144', ('cmems_obs-oc_med_bgc-plankton_my_l4-gapfree-multi-1km_P1D',), 'CHL',
          MEDITERRANEAN_COLOUR_ARCHIVE, SATELLITE, 1, '10.48670/moi-00300', MED_VIEW),
    Layer('OCEANCOLOUR_GLO_BGC_L4_NRT_009_102', ('cmems_obs-oc_glo_bgc-plankton_nrt_l4-gapfree-multi-4km_P1D',), 'CHL',
          GLOBAL_COLOUR, SATELLITE, 4, '10.48670/moi-00279', WORLD),
    Layer('OCEANCOLOUR_GLO_BGC_L4_MY_009_104', ('cmems_obs-oc_glo_bgc-plankton_my_l4-gapfree-multi-4km_P1D',), 'CHL',
          GLOBAL_COLOUR_ARCHIVE, SATELLITE, 4, '10.48670/moi-00281', WORLD),
)

NORTH, MED, BLACK = 'north', 'mediterranean', 'black_sea'


def region(latitude, longitude):
    """Which waters a place is in, for the colours to start with: the Norwegian side, the Black Sea with Marmara, or the
    Aegean and the Mediterranean."""
    if latitude >= 48:
        return NORTH
    if latitude >= 40.2 and longitude >= 27.2:
        return BLACK
    return MED


QUANTITIES = (
    Quantity('oxygen', _('Oxygen'), 'mg/L', 1, MODEL, 'viridis', {NORTH: (7.5, 11), MED: (6.2, 8.2), BLACK: (7, 11)},
             _chemistry('o2', 'o2', ('bio', 'o2'), ('pp-o2', 'o2'), OXYGEN_MG_PER_L)),
    Quantity('ph', _('pH'), '', 2, MODEL, 'plasma', {NORTH: (7.95, 8.25), MED: (8, 8.2), BLACK: (8.1, 8.5)},
             _chemistry('ph', 'ph', ('car', 'ph'), ('car', 'ph')),
             help=_('On the total scale, as sea water is reported. The farm’s own meters read the NBS scale, which gives '
                    'another figure for the same water: do not compare the two directly.')),
    Quantity('chlorophyll', _('Chlorophyll'), 'µg/L', 2, SATELLITE, 'algae', {NORTH: (0.1, 10), MED: (0.05, 3), BLACK: (0.1, 10)},
             SATELLITE_CHLOROPHYLL, log=True,
             help=_('Seen by satellite. In the dark months there is too little light over Norway for it: read the model’s '
                    'chlorophyll then.')),
    Quantity('chlorophyll_model', _('Chlorophyll (model)'), 'µg/L', 2, MODEL, 'algae',
             {NORTH: (0.1, 10), MED: (0.05, 3), BLACK: (0.1, 10)},
             _chemistry('chl', 'chl', ('pft', 'chl'), ('pft', 'chl')), log=True),
    Quantity('turbidity', _('Turbidity'), 'FNU', 2, SATELLITE, 'inferno', {NORTH: (0.1, 10), MED: (0.1, 10), BLACK: (0.1, 10)},
             _coastal('TUR'), log=True,
             help=_('Seen by Sentinel-2 at 100 m, in a strip along the coast up to 62° N, only where the sky was clear '
                    'that day.')),
    Quantity('nitrate', _('Nitrate'), 'µmol/L', 2, MODEL, 'cividis', {NORTH: (0, 12), MED: (0, 3), BLACK: (0, 5)},
             _chemistry('no3', 'no3', ('nut', 'no3'), ('nut', 'no3'))),
    Quantity('phosphate', _('Phosphate'), 'µmol/L', 3, MODEL, 'cividis', {NORTH: (0, 1), MED: (0, 0.2), BLACK: (0, 0.5)},
             _chemistry('po4', 'po4', ('nut', 'po4'), ('nut', 'po4'))),
    Quantity('ammonium', _('Ammonium'), 'µmol/L', 2, MODEL, 'cividis', {NORTH: (0, 2), MED: (0, 1), BLACK: (0, 1)},
             _chemistry(None, 'nh4', ('nut', 'nh4'), None),
             help=_('Given by the North-West Shelf model (to 65° N) and the Mediterranean model only.')),
    Quantity('surface_temperature', _('Surface temperature'), '°C', 1, SATELLITE, 'thermal',
             {NORTH: (0, 18), MED: (14, 30), BLACK: (4, 28)},
             (Layer('SST_GLO_SST_L4_NRT_OBSERVATIONS_010_001', ('METOFFICE-GLO-SST-L4-NRT-OBS-SST-V2',), 'analysed_sst',
                    SURFACE_TEMPERATURE, SATELLITE, 5, '10.48670/moi-00165', WORLD, offset=-KELVIN),)),
    Quantity('temperature', _('Temperature (model)'), '°C', 1, MODEL, 'thermal',
             {NORTH: (0, 18), MED: (14, 30), BLACK: (4, 28)}, _physics('thetao', ('temp', 'tem'))),
    Quantity('salinity', _('Salinity'), 'PSU', 1, MODEL, 'haline', {NORTH: (28, 36), MED: (36, 40), BLACK: (15, 25)},
             _physics('so', ('sal',))),
)
BY_KEY = {quantity.key: quantity for quantity in QUANTITIES}

# A place that is deep open sea to each model (its product and cell size), below the deepest of DEPTHS: where even it has no
# value on a day, the product lacks the day (seamap/read.py `_is_hole`). Each was read at every depth on 28.12.2026.
OPEN_SEA = {
    ('ARCTIC_ANALYSISFORECAST_BGC_002_004', 6.25): (72.0, 5.0),             # the Norwegian Sea
    ('ARCTIC_ANALYSISFORECAST_PHY_002_001', 6.25): (72.0, 5.0),
    ('NWSHELF_ANALYSISFORECAST_BGC_004_002', 7): (57.0, -12.0),             # west of Scotland
    ('NWSHELF_ANALYSISFORECAST_PHY_004_013', 1.5): (57.0, -12.0),
    ('MEDSEA_ANALYSISFORECAST_BGC_006_014', 4.2): (34.5, 20.0),             # the Ionian Sea
    ('MEDSEA_ANALYSISFORECAST_PHY_006_013', 4.2): (34.5, 20.0),
    ('BLKSEA_ANALYSISFORECAST_BGC_007_010', 2.5): (43.0, 34.0),             # the middle of the Black Sea
    ('BLKSEA_ANALYSISFORECAST_PHY_007_001', 2.5): (43.0, 34.0),
    ('BLKSEA_ANALYSISFORECAST_PHY_007_001', 0.5): (40.8, 28.2),             # the Marmara's western basin
}

DEPTHS = (0, 5, 10, 20, 30, 50, 100, 200)     # offered on the page, in metres; each layer answers with its nearest level
