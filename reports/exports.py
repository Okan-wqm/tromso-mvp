"""A report as a file a person files from: CSV (section, the authority's field name, value) for every kind, and JSON in
the shape of Mattilsynet's reporting API for the kinds it takes, its fields as the API's OpenAPI names them (read
2026-11-03; docs/regulatory-reports.md, section 1). Both are built from the content: the frozen one once the report
is filed, else the content the records give now (the page says which). The field names stay Norwegian, as the
authority writes them."""
import csv
import io
import re

from django.utils.translation import gettext

from core import csvfile

from .kinds import ReportKind
from .labels import TABLED, names

# The reports Mattilsynet's reporting API takes: the kinds `api_json` builds.
API_KINDS = (ReportKind.SEA_LICE, ReportKind.SMOLT, ReportKind.CLEANER_FISH, ReportKind.SLAUGHTER_PLANNED)
CULL_FIELDS = {'sick': 'antallAvlivetSykdom', 'injured': 'antallAvlivetSkader', 'emaciated': 'antallAvlivetAvmagret',
               'salmon_handling': 'antallAvlivetForeståendeHåndteringAvLaksen',
               'poor_environment': 'antallAvlivetForeståendeUgunstigLevemiljø', 'not_used': 'antallAvlivetSkalIkkeBrukes'}
ORIGINS = {'farmed': 'OPPDRETTET', 'wild_caught': 'VILLFANGET'}
BOTH_ORIGINS = 'VILLFANGET_OG_OPPDRETTET'      # "if the fish comes from both farming and fishing": one row per species
SPECIES_FIGURES = ('opening', 'stocked', 'moved_in', 'died', 'moved_out', 'unaccounted')
WEEKDAY_FIELDS = {'monday': 'mandagKg', 'tuesday': 'tirsdagKg', 'wednesday': 'onsdagKg', 'thursday': 'torsdagKg',
                  'friday': 'fredagKg', 'saturday': 'lørdagKg', 'sunday': 'søndagKg'}


def contact(report):
    return {'navn': report.contact_name, 'epost': report.contact_email, 'telefonnummer': report.contact_phone}


def _number(text):
    """A decimal kept as text in the content, as a JSON number."""
    if text is None:
        return None
    value = float(text)
    return int(value) if value == int(value) else value


def _non_medicinal(item):
    return {'type': item['type'], 'beskrivelse': item['description'], 'gjennomførtFørTelling': item['before_count'],
            'heleLokaliteten': item['whole_site'], 'antallMerder': item['cages']}


def _medicinal(item):
    substance = item['substance']
    return {'type': item['type'], 'beskrivelse': item['description'], 'gjennomførtFørTelling': item['before_count'],
            'heleLokaliteten': item['whole_site'], 'antallMerder': item['cages'],
            'virkestoff': {
                'type': substance['type'], 'annetVirkestoff': substance['other'],
                'styrke': {'verdi': _number(substance['strength']['value']), 'enhet': substance['strength']['unit']},
                'mengde': {'verdi': _number(substance['amount']['value']), 'enhet': substance['amount']['unit']}}}


def _lice(report, content, base):
    """The weekly lice report as LakselusrapporteringDto: the treatments given together are a combination each, the
    rest are listed on their own."""
    year, week = report.period.iso
    identity = content['identity']
    alone = [item for item in content['treatments'] if item['combination'] is None]
    together = {}
    for item in content['treatments']:
        if item['combination'] is not None:
            together.setdefault(item['combination'], []).append(item)
    counts = content['counts']
    body = {**base, 'organisasjonsnummer': identity['organisation_number'], 'lokalitetsnummer': identity['lokalitetsnummer'],
            'rapporteringsår': year, 'rapporteringsuke': week, 'sjøtemperatur': _number(content['temperature_c']),
            'lusetelling': None if counts is None else {
                'voksneHunnlus': _number(counts['adult_females']), 'bevegeligeLus': _number(counts['mobile']),
                'fastsittendeLus': _number(counts['attached'])},
            'ikkeMedikamentelleBehandlinger': [_non_medicinal(item) for item in alone if not item['medicinal']],
            'medikamentelleBehandlinger': [_medicinal(item) for item in alone if item['medicinal']],
            'kombinasjonsbehandlinger': [{
                'ikkeMedikamentelleBehandlinger': [_non_medicinal(item) for item in items if not item['medicinal']],
                'medikamentelleBehandlinger': [_medicinal(item) for item in items if item['medicinal']],
            } for _number_of, items in sorted(together.items())],
            'resistensMistanker': [{
                'resistens': row['substance'], 'annenResistens': row['other_substance'], 'årsak': row['cause'],
                'annenÅrsak': row['other_cause']} for row in content['resistance_suspicions']],
            'følsomhetsundersøkelser': [{
                'utførtDato': f'{row["tested_on"]}T00:00:00Z', 'laboratorium': row['laboratory'],
                'resistens': row['substance'], 'annenResistens': row['other_substance'],
                'testresultat': row['result']} for row in content['sensitivity_tests']]}
    return body


def _per_species(rows):
    """The cleaner-fish rows of a unit as the API takes them: one per species (`ArtDto` is per species), the figures of its
    origins added together and the origin the mixed value when both farmed and wild-caught fish are in it."""
    species = {}
    for row in rows:
        merged = species.get(row['species'])
        if merged is None:
            species[row['species']] = {**row, 'culled': dict(row['culled']), 'origins': {row['origin']}}
            continue
        for name in SPECIES_FIGURES:
            merged[name] += row[name]
        for cause, fish in row['culled'].items():
            merged['culled'][cause] += fish
        merged['origins'].add(row['origin'])
    found = []
    for row in species.values():
        origins = {ORIGINS.get(origin) for origin in row['origins']}
        found.append({**row, 'origin': BOTH_ORIGINS if len(origins) > 1 else origins.pop()})
    return found


# The reporting API's endpoints (docs/regulatory-reports.md, 7.2): a report is a POST; a correction of the kinds that have it is a
# PUT to the id the first POST returned. The sea-lice endpoint has POST only.
ENDPOINTS = {ReportKind.SEA_LICE: '/api/lakselus/v1/lakselus', ReportKind.SMOLT: '/api/settefisk/v1/settefisk',
             ReportKind.CLEANER_FISH: '/api/rensefisk/v1/rensefisk',
             ReportKind.SLAUGHTER_PLANNED: '/api/slakt/v1/planlagt'}
PUT_KINDS = (ReportKind.SMOLT, ReportKind.CLEANER_FISH, ReportKind.SLAUGHTER_PLANNED)


def api_call(report):
    """How the reporting API takes this report: {'method', 'path', 'client_reference', 'corrects_client_reference',
    'note'}; None for a kind it has no endpoint for. A correction of a smolt, cleaner-fish or planned-slaughter report is a PUT to
    the id the authority returned for the original (`Report.authority_id`; the note says when it was not recorded), under its own
    client reference; the original's is given so the sender can find what it replaces. A correction of a sea-lice report is a
    POST again (the endpoint has no PUT: whether a second POST for the week replaces or duplicates is unverified, R02)."""
    path = ENDPOINTS.get(report.kind)
    if path is None:
        return None
    call = {'method': 'POST', 'path': path, 'client_reference': str(report.pk), 'corrects_client_reference': None,
            'note': ''}
    original = report.corrects
    if original is None:
        return call
    call['corrects_client_reference'] = str(original.pk)
    if report.kind in PUT_KINDS:
        if original.authority_id:
            call.update(method='PUT', path=f'{path}/{original.authority_id}')
        else:
            call.update(method='PUT', path=f'{path}/{{id}}', note=gettext(
                'The id the authority returned for the first filing was not recorded: it is needed to correct it.'))
    else:
        call['note'] = gettext('The sea-lice endpoint has no PUT: a correction is sent again as a POST (whether it '
                               'replaces the week or duplicates it is unverified).')
    return call


def api_json(report, content):
    """The report as Mattilsynet's reporting API takes it, or None for a kind the API has no endpoint for."""
    identity = content.get('identity', {})
    base = {'klientReferanse': str(report.pk), 'kontaktperson': contact(report)}
    if report.kind == ReportKind.SEA_LICE:
        return _lice(report, content, base)
    if report.kind == ReportKind.CLEANER_FISH:
        year, month = report.period.iso
        return {**base, 'organisasjonsnummer': identity['organisation_number'], 'rapporteringsmåned': month,
                'rapporteringsår': year, 'lokalitetsnummer': identity['lokalitetsnummer'],
                'tørrforKg': content['feed']['dry_kg'], 'våtforKg': content['feed']['wet_kg'],
                'produksjonsenheter': [{
                    'merdId': unit['number'],
                    'arter': [{
                        'artskode': found['species'], 'opprinnelse': found['origin'],
                        'beholdningVedForrigeMånedsslutt': found['opening'],
                        'utsett': {'antallNy': found['stocked'], 'antallFlyttetInn': found['moved_in']},
                        'uttak': {**{CULL_FIELDS[cause]: fish for cause, fish in found['culled'].items()},
                                  'antallSelvdød': found['died'], 'antallFlyttetUt': found['moved_out'],
                                  'antallKanIkkeGjøresRedeFor': found['unaccounted']},
                    } for found in _per_species(unit['species'])],
                } for unit in sorted(content['units'].values(), key=lambda unit: unit['number'])]}
    if report.kind == ReportKind.SMOLT:
        year, month = report.period.iso
        return {**base, 'organisasjonsnummer': identity['organisation_number'], 'rapporteringsmåned': month,
                'rapporteringsår': year, 'lokalitetsnummer': identity['lokalitetsnummer'],
                'produksjonsenheter': [{
                    'karId': unit['number'], 'artskode': unit['species'],
                    'snittvektGram': _number(unit['avg_weight_g']),
                    'beholdningVedMånedsslutt': unit['fish_at_end'], 'antallAvlivet': unit['culled'],
                    'antallSelvdød': unit['died'], 'antallFlyttetEksternt': unit['moved_out_of_site'],
                } for unit in sorted(content['units'].values(), key=lambda unit: unit['number'])]}
    if report.kind == ReportKind.SLAUGHTER_PLANNED:
        year, week = report.period.iso
        localities = sorted(content['localities'].values(), key=lambda locality: locality['site'])
        return {**base, 'uke': week, 'år': year,
                'organisasjonsnummer': content['facility']['organisation_number'],
                'godkjenningsnummer': content['facility']['approval_number'],
                'planlagteLokaliteter': [{
                    'organisasjonsnummer': locality['organisation_number'],
                    'lokalitetsnummer': locality['lokalitetsnummer'],
                    'ukeplanPerArt': [{'artskode': code, **{WEEKDAY_FIELDS[day]: kilos for day, kilos in days.items()}}
                                      for code, days in sorted(locality['species'].items())],
                } for locality in localities]}
    return None


HEADER = ('section', 'field', 'value')
PART = re.compile(r'[.\[\]]+')
def daily_shape(content):
    """The days of a monthly report from January 2027 with the field names of Fiskeridirektoratet's reporting interface (its
    "tap" and "beholdning" requests; OpenAPI read 26.12.2026): what a person types from or checks a sender against. It is no
    body to send: the interface wants its own codes (the category's, from a list behind a login, and a species code of 4 to
    6 characters, where the farm holds the FAO one), so a category's name stands beside its code and no JSON is offered."""
    losses, holdings = [], []
    for day, held in sorted(content['days'].items()):
        lost, stock = [], []
        for unit in sorted(held['units'].values(), key=lambda unit: unit['number']):
            cohorts = [({'fiskeart': row['species'], 'aarsklasse': row['year_class']}, row)
                       for _key, row in sorted(unit['cohorts'].items())]
            stock.append({'enhetId': unit['number'], 'beholdningPerKohort': [
                {'kohort': cohort, 'utgaaendeBeholdning': row['fish'], 'snittvekt': row['avg_weight_g']}
                for cohort, row in cohorts]})
            per_cohort = [{'kohort': cohort, 'tap': [
                {'tapskategoriKode': content['categories'][key]['official_code'],
                 'tapskategori': content['categories'][key]['category'], 'antall': fish}
                for key, fish in sorted(row['lost'].items())]} for cohort, row in cohorts if row.get('lost')]
            if per_cohort:
                lost.append({'enhetId': unit['number'], 'tapPerKohort': per_cohort})
        holdings.append({'dato': day, 'beholdningPerEnhet': stock})
        if lost:
            losses.append({'dato': day, 'tapPerEnhet': lost})
    return {'tap': losses, 'beholdning': holdings}


def csv_text(report, content):
    """The report as CSV: one row per field, `section,field,value`; free text guarded against spreadsheet formulas,
    numbers left as numbers, a negative one too (core.csvfile.guarded)."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator='\n')
    writer.writerow(HEADER)
    for section, field, value in rows(report, content):
        writer.writerow([section, field, csvfile.guarded(value)])
    return out.getvalue()


def excel_text(report, content):
    """The same rows as a file to open in a spreadsheet of the reader's language (core.csvfile.for_excel); what names (an
    organisation number, a unit's number) is no figure there. The API's shape has its figures as numbers, so its texts name;
    the content of a kind without one keeps its decimals as text, and labels.names tells the two apart."""
    shaped = report.kind in API_KINDS

    def cell(section, field, value):
        parts = [part for part in PART.split(f'{section}.{field}') if part]
        return csvfile.Name(value) if isinstance(value, str) and (shaped or names(parts)) else value
    return csvfile.for_excel([HEADER, *((section, field, cell(section, field, value))
                                        for section, field, value in rows(report, content))])


def rows(report, content):
    """(section, field, value) of every leaf: of the API's shape, with its Norwegian field names, for a kind the API
    takes; else of the content, the contact person first (its days by `daily_shape`)."""
    shaped = api_json(report, content)
    source = shaped if shaped is not None else {'kontaktperson': contact(report), **content}
    if 'days' in content:
        source = {**{key: value for key, value in source.items() if key not in TABLED}, **daily_shape(content)}
    found = []
    for key, value in source.items():
        found += _leaves(key, value)
    return found


def _leaves(section, value, field=''):
    if isinstance(value, dict):
        found = []
        for key, item in value.items():
            found += _leaves(section, item, f'{field}.{key}' if field else key)
        return found
    if isinstance(value, list):
        found = []
        for index, item in enumerate(value):
            found += _leaves(section, item, f'{field}[{index}]')
        return found
    return [(section, field, '' if value is None else value)]
