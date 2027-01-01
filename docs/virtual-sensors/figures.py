"""Draws the figures of README.md from virtual_sensors.py (SVG, standard library only).

    python3 figures.py        writes figures/<name>.svg

Every curve and number in them is worked out by the example, none is typed in.
"""
import sys
from pathlib import Path

import virtual_sensors as vs

INK, SOFT, GRID, CARD, WATER, PIPE = '#191919', '#5f5f5f', '#e4e4e4', '#f6f6f6', '#e6f1fc', '#8ab4dd'
H2S, CO2, PH = '#f47230', '#257de0', '#6a4ce2'
HERE = Path(__file__).resolve().parent
WORDS = {
    'system': 'One measuring station on the supply, only pH, temperature and salinity in each tank',
    'treatment': 'Water treatment', 'stages': ['Drum filter', 'Biofilter', 'Degasser', 'Pump'],
    'supply': 'Common supply', 'return': 'Return', 'station': 'Measuring station', 'tank': 'Tank',
    'measured': 'Measured', 'virtual': 'Virtual (worked out)', 'computer': 'Computing unit',
    'computer_lines': ['Station: free gases → totals that a change of pH does not move (alkalinity, carbon, total sulfide)',
                       'Tank: totals + the tank’s own pH, temperature and salinity → its free H₂S and free CO₂',
                       'For each tank: the pH at which H₂S or CO₂ passes its limit, how far away it is, and the uncertainty'],
    'data': 'Data', 'water': 'Water',
    'method': 'The method in five steps', 'reads': 'Reads', 'works': 'Works out', 'gives': 'Gives',
    'steps': [
        ('Totals at the station', ['T, S, pH, free CO₂,', 'free H₂S at the station'],
         ['Σ = [H₂S] · (1 + K_H2S / [H⁺])', 'C = [CO₂] / α₀,  A = C·(α₁ + 2α₂) + B'],
         ['total sulfide Σ, inorganic', 'carbon C, alkalinity A']),
        ('Carry to each tank', ['flow, volume, pipe delay,', 'mixing, dosing'],
         ['V·dX/dt = Q·(X_in − X) + P − k·V·X', 'for X = Σ and X = A'],
         ['Σ and A of the water', 'that is in the tank now']),
        ('Virtual sensors', ['T, S and pH', 'in the tank'],
         ['[H₂S] = Σ · [H⁺] / ([H⁺] + K_H2S)', '[CO₂] = α₀ · (A − B) / (α₁ + 2α₂)'],
         ['free H₂S and free CO₂', 'of the tank']),
        ('What if the pH moves', ['the limits of', 'H₂S and CO₂'],
         ['pH_H2S = −log₁₀(K_H2S · f / (1 − f)), f = limit / Σ', 'pH_CO2: solve [CO₂](pH) = limit'],
         ['the critical pH, the margin', 'and the time left']),
        ('Uncertainty and checks', ['the probes’ errors,', 'any real reading'],
         ['σ² = Σᵢ (∂y/∂xᵢ · σᵢ)²', 'real − virtual = what the tank makes or loses'],
         ['± of each value, a drifting', 'probe, sulfide made in the tank'])],
    'curves': 'What each pH means for the water of the worked example (12 °C, 12 g/kg)',
    'h2s_axis': 'Free H₂S, µg/L', 'co2_axis': 'Free CO₂, mg/L', 'ph_axis': 'pH', 'limit': 'example limit',
    'station_dot': 'Station', 'crit': 'critical pH',
    'event': 'SIMULATED: the degasser fails at 60 min and runs again from 150 min',
    'ph_measured': 'pH in the tank (measured)', 'h2s_virtual': 'Free H₂S, µg/L (virtual)',
    'co2_virtual': 'Free CO₂, mg/L (virtual)', 'minutes': 'minutes', 'failure': 'degasser off',
    'alarm': 'The pH alarm of a tank follows the total sulfide that arrives (the worked example’s water)',
    'sulfide_axis': 'total sulfide Σ at the station, µg/L', 'alarm_axis': 'pH in the tank',
    'alarm_keys': ['warn below this pH (the higher of the two, and 0.10)', 'H₂S passes its example limit, 2 µg/L',
                   'CO₂ passes its example limit, 15 mg/L'],
    'loop': 'What the computing unit does at each reading',
    'loop_steps': [
        ('A reading arrives', 'station: T, S, pH, CO₂, H₂S; or a tank: T, S, pH', None),
        ('Recent, and a water that can exist?', 'each reading younger than the oldest allowed', 'No: says “no recent data”, shows no number'),
        ('Station totals (1) to (4)', 'Σ, C and A, held back by the pipe’s delay', 'Virtual alkalinity and TIC, each with its ±'),
        ('The tank’s water brought forward (6)', 'flow, volume, what the tank makes or loses', 'Real reading in the tank: (17) and (20) correct it'),
        ('Virtual sensors (7), (8), (10)', 'free H₂S and CO₂, and their upper side', 'Shown, marked as worked out'),
        ('Critical pH and alarm pH (9), (12)', 'margin and time left (13)', 'Upper side over a limit, or pH under the alarm: alarm'),
        ('A dose is planned?', 'the water after it (14)', 'Interlock (16): refused when a limit would be passed')],
}


def number(value, digits):
    return f'{value:.{digits}f}'


def text(x, y, said, size=15, fill=INK, anchor='start', weight=400, over=False):
    """`over`: a label on a chart, with the surface's colour round it, so a line behind it does not cross it."""
    ring = ' stroke="#ffffff" stroke-width="4" stroke-linejoin="round" paint-order="stroke"' if over else ''
    return (f'<text x="{x:g}" y="{y:g}" font-size="{size}" fill="{fill}" text-anchor="{anchor}" '
            f'font-weight="{weight}"{ring}>{said}</text>')


def box(x, y, w, h, fill='#ffffff', stroke=SOFT, r=8, dash='', width=1.5):
    dashed = f' stroke-dasharray="{dash}"' if dash else ''
    return (f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" rx="{r}" fill="{fill}" stroke="{stroke}" '
            f'stroke-width="{width}"{dashed}/>')


def line(points, stroke, width=2.0, dash='', arrow=''):
    path = ' '.join(f'{x:.1f},{y:.1f}' for x, y in points)
    extra = (f' stroke-dasharray="{dash}"' if dash else '') + (f' marker-end="url(#{arrow})"' if arrow else '')
    return (f'<polyline points="{path}" fill="none" stroke="{stroke}" stroke-width="{width}" stroke-linejoin="round" '
            f'stroke-linecap="round"{extra}/>')


def dot(x, y, fill):
    return f'<circle cx="{x:.1f}" cy="{y:.1f}" r="6" fill="{fill}" stroke="#ffffff" stroke-width="2"/>'


def chip(x, y, w, said, colour=None):
    if colour is None:
        return box(x, y, w, 28, CARD, SOFT, 14, width=1.2) + text(x + w / 2, y + 19, said, 14, INK, 'middle')
    return box(x, y, w, 28, '#ffffff', colour, 14, '5 3', 2) + text(x + w / 2, y + 19, said, 14, INK, 'middle', 600)


def page(width, height, title, parts):
    def head(name, colour, size=7):
        return (f'<marker id="{name}" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="{size}" markerHeight="{size}" '
                f'orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="{colour}"/></marker>')
    marks = head('water', PIPE, 3) + head('data', SOFT) + head('gas', INK)
    body = '\n'.join(parts)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" '
            f'font-family="system-ui, -apple-system, Segoe UI, Roboto, Arial, sans-serif">\n<title>{title}</title>\n'
            f'<defs>{marks}</defs>\n<rect width="{width}" height="{height}" fill="#ffffff"/>\n{body}\n</svg>\n')


def system(w):
    out = [text(20, 30, w['system'], 18, weight=600)]
    # the treatment loop
    out += [box(20, 60, 150, 350, CARD), text(95, 86, w['treatment'], 15, anchor='middle', weight=600)]
    for n, stage in enumerate(reversed(w['stages'])):
        y = 104 + n * 76
        out += [box(35, y, 120, 44), text(95, y + 27, stage, 14, anchor='middle')]
        if n:
            out.append(line([(95, y - 2), (95, y - 28)], PIPE, 4, arrow='water'))
    # the water
    out += [line([(170, 126), (900, 126), (900, 196)], PIPE, 6, arrow='water'),
            line([(500, 126), (500, 196)], PIPE, 6, arrow='water'), line([(700, 126), (700, 196)], PIPE, 6, arrow='water'),
            text(560, 112, w['supply'], 14, SOFT)]
    for x in (500, 700, 900):
        out.append(line([(x, 344), (x, 380)], PIPE, 6))
    out += [line([(900, 380), (176, 380)], PIPE, 6, arrow='water'), text(290, 402, w['return'], 14, SOFT)]
    # the station
    out += [box(200, 66, 214, 120, '#ffffff', INK, 8, width=2), text(307, 90, w['station'], 16, anchor='middle', weight=600)]
    out += [chip(212, 102, 58, 'T'), chip(278, 102, 58, 'S'), chip(344, 102, 58, 'pH'), chip(212, 142, 91, 'H₂S'),
            chip(311, 142, 91, 'CO₂')]
    # the tanks
    for n, x in enumerate((415, 615, 815)):
        out += [box(x, 200, 170, 144, WATER, PIPE, 14, width=2),
                text(x + 85, 226, f"{w['tank']} {n + 1}", 16, anchor='middle', weight=600),
                chip(x + 10, 242, 46, 'T'), chip(x + 62, 242, 46, 'S'), chip(x + 114, 242, 46, 'pH'),
                chip(x + 10, 288, 71, 'H₂S', H2S), chip(x + 89, 288, 71, 'CO₂', CO2),
                line([(x + 45, 346), (x + 45, 444)], SOFT, 1.8, '6 4', 'data'),
                line([(x + 125, 448), (x + 125, 350)], INK, 1.8, '6 4', 'gas')]
    out.append(line([(230, 188), (230, 444)], SOFT, 1.8, '6 4', 'data'))
    # the computing unit
    out += [box(200, 450, 785, 122, '#ffffff', INK, 8, width=2), text(216, 476, w['computer'], 16, weight=600)]
    out += [text(216, 502 + 25 * n, said, 14.5) for n, said in enumerate(w['computer_lines'])]
    # the key
    out += [chip(20, 596, 46, 'pH'), text(74, 615, w['measured'], 14, SOFT), chip(190, 596, 56, 'H₂S', H2S),
            text(254, 615, w['virtual'], 14, SOFT), line([(430, 610), (474, 610)], PIPE, 6, arrow='water'),
            text(488, 615, w['water'], 14, SOFT), line([(560, 610), (606, 610)], SOFT, 1.8, '6 4', 'data'),
            text(618, 615, w['data'], 14, SOFT)]
    return page(1000, 640, w['system'], out)


def method(w):
    out = [text(20, 30, w['method'], 18, weight=600)]
    out += [text(x, 62, w[name], 14, SOFT, weight=600) for x, name in ((70, 'reads'), (325, 'works'), (755, 'gives'))]
    for n, (name, reads, works, gives) in enumerate(w['steps']):
        y = 74 + n * 122
        out += [box(20, y, 960, 104, CARD, GRID, 10), f'<circle cx="44" cy="{y + 24}" r="14" fill="{INK}"/>',
                text(44, y + 29, str(n + 1), 15, '#ffffff', 'middle', 600), text(70, y + 30, name, 16, weight=600)]
        out += [text(70, y + 60 + 22 * k, said, 14.5) for k, said in enumerate(reads)]
        out += [box(315, y + 38, 415, 56, '#ffffff', GRID, 6, width=1)]
        out += [text(327, y + 61 + 22 * k, said, 14.5) for k, said in enumerate(works)]
        out += [text(755, y + 60 + 22 * k, said, 14.5) for k, said in enumerate(gives)]
        out += [line([(285, y + 66), (308, y + 66)], SOFT, 1.8, arrow='data'),
                line([(732, y + 66), (748, y + 66)], SOFT, 1.8, arrow='data')]
        if n:
            out.append(line([(500, y - 17), (500, y - 3)], SOFT, 1.8, arrow='data'))
    return page(1000, 74 + 5 * 122, w['method'], out)


def scaled(low, high, start, end):
    return lambda value: start + (value - low) / (high - low) * (end - start)


def curves(w):
    totals, probe = vs.totals_of(vs.EXAMPLE_STATION), vs.EXAMPLE_TANKS['Tank 1']
    out = [text(20, 30, w['curves'], 18, weight=600)]
    panels = [('h2s', w['h2s_axis'], H2S, 5.0, 1.0, vs.LIMIT_H2S, vs.ph_at_h2s, 1),
              ('co2', w['co2_axis'], CO2, 50.0, 10.0, vs.LIMIT_CO2, vs.ph_at_co2, 0)]
    for n, (name, label, colour, top, tick, limit, border, digits) in enumerate(panels):
        left, right, high, low = 60 + n * 490, 480 + n * 490, 90, 400
        x, y = scaled(6.6, 8.0, left, right), scaled(0.0, top, low, high)
        out.append(text(left - 40, 66, label, 15, weight=600))
        for k in range(round(top / tick) + 1):
            out += [line([(left, y(k * tick)), (right, y(k * tick))], GRID, 1),
                    text(left - 8, y(k * tick) + 5, number(k * tick, 0), 13, SOFT, 'end')]
        for k in range(8):
            out.append(text(x(6.6 + 0.2 * k), low + 22, number(6.6 + 0.2 * k, 1), 13, SOFT, 'middle'))
        out += [text((left + right) / 2, low + 44, w['ph_axis'], 14, SOFT, 'middle'),
                line([(left, y(limit)), (right, y(limit))], SOFT, 1.5, '6 4'),
                text(right, y(limit) - 8, f"{w['limit']} {number(limit, 0)}", 13, SOFT, 'end')]
        points = []
        for k in range(141):
            ph = 6.6 + k * 0.01
            points.append((x(ph), y(getattr(vs.virtual(totals, vs.Probe(probe.temp_c, probe.salinity, ph)), name))))
        out.append(line(points, colour, 2.5))
        critical = border(totals, probe, limit)
        out += [line([(x(critical), y(limit)), (x(critical), low)], INK, 1.2, '2 3'),
                text(x(critical) - 8, low - 10, f"{w['crit']} {number(critical, 2)}", 13, INK, 'end')]
        for tank, at in vs.EXAMPLE_TANKS.items():
            value = getattr(vs.virtual(totals, at), name)
            out += [dot(x(at.ph), y(value), colour),
                    text(x(at.ph) + 11, y(value) - 8, f"{w['tank']} {tank[-1]}: {number(value, digits)}", 13, over=True)]
        station = getattr(vs.EXAMPLE_STATION, name)
        out += [dot(x(vs.EXAMPLE_STATION.ph), y(station), INK),
                text(x(vs.EXAMPLE_STATION.ph) - 8, y(station) + 20,
                     f"{w['station_dot']}: {number(station, digits)}", 13, anchor='end', over=True)]
    return page(1000, 460, w['curves'], out)


def event(w):
    rows = vs.event()
    out = [text(20, 30, w['event'], 18, weight=600)]
    x = scaled(0, 240, 60, 860)
    panels = [(w['ph_measured'], 1, PH, 6.6, 7.6, 0.2, 1, 2, None), (w['h2s_virtual'], 2, H2S, 0.0, 4.0, 1.0, 0, 1, vs.LIMIT_H2S),
              (w['co2_virtual'], 3, CO2, 0.0, 30.0, 10.0, 0, 0, vs.LIMIT_CO2)]
    for n, (label, column, colour, low, high, tick, digits, shown, limit) in enumerate(panels):
        top = 84 + n * 186
        y = scaled(low, high, top + 126, top)
        out += [f'<rect x="{x(60):g}" y="{top}" width="{x(150) - x(60):g}" height="126" fill="#f0f0f0"/>',
                text(20, top - 14, label, 15, weight=600)]
        if not n:
            out.append(text(x(105), top + 18, w['failure'], 13, SOFT, 'middle'))
        for k in range(round((high - low) / tick) + 1):
            value = low + k * tick
            out += [line([(60, y(value)), (860, y(value))], GRID, 1),
                    text(52, y(value) + 5, number(value, digits), 13, SOFT, 'end')]
        if limit is not None:
            out += [line([(60, y(limit)), (860, y(limit))], SOFT, 1.5, '6 4'),
                    text(868, y(limit) + 5, f"{w['limit']} {number(limit, 0)}", 13, SOFT)]
        out.append(line([(x(row[0]), y(row[column])) for row in rows], colour, 2.5))
        peak = (min if column == 1 else max)(rows, key=lambda row, c=column: row[c])
        out += [dot(x(peak[0]), y(peak[column]), colour),
                text(x(peak[0]), y(peak[column]) + (24 if column == 1 else -13), number(peak[column], shown), 14,
                     anchor='middle', weight=600, over=True)]
    for minute in range(0, 241, 30):
        out.append(text(x(minute), 606, str(minute), 13, SOFT, 'middle'))
    out.append(text(884, 606, w['minutes'], 13, SOFT))
    return page(1000, 624, w['event'], out)


def alarm(w):
    totals, probe = vs.totals_of(vs.EXAMPLE_STATION), vs.EXAMPLE_TANKS['Tank 1']
    out = [text(20, 30, w['alarm'], 18, weight=600)]
    left, right, high, low = 70, 960, 150, 480
    x, y = scaled(0.0, 20.0, left, right), scaled(6.6, 8.2, low, high)
    keys = [(INK, 3.0, ''), (H2S, 2.5, ''), (CO2, 2.5, '')]
    for n, (said, (colour, width, dash)) in enumerate(zip(w['alarm_keys'], keys)):
        out += [line([(20, 56 + 22 * n), (52, 56 + 22 * n)], colour, width, dash), text(62, 61 + 22 * n, said, 14, SOFT)]
    out.append(text(20, 134, w['alarm_axis'], 15, weight=600))
    for k in range(9):
        ph = 6.6 + 0.2 * k
        out += [line([(left, y(ph)), (right, y(ph))], GRID, 1), text(left - 8, y(ph) + 5, number(ph, 1), 13, SOFT, 'end')]
    for k in range(0, 21, 5):
        out.append(text(x(k), low + 22, str(k), 13, SOFT, 'middle'))
    out.append(text((left + right) / 2, low + 44, w['sulfide_axis'], 14, SOFT, 'middle'))
    critical, warn = [], []
    for k in range(401):
        water = vs.Totals(totals.alkalinity, totals.carbon, k * 0.05)
        at = vs.ph_at_h2s(water, probe, vs.LIMIT_H2S)
        if at is not None and at >= 6.6:
            critical.append((x(water.sulfide), y(at)))
        warn.append((x(water.sulfide), y(vs.ph_alarm(water, probe, vs.LIMIT_H2S, vs.LIMIT_CO2))))
    carbon = vs.ph_at_co2(totals, probe, vs.LIMIT_CO2)
    out += [line([(left, y(carbon)), (right, y(carbon))], CO2, 2.5), line(critical, H2S, 2.5), line(warn, INK, 3)]
    for (tank, at), (aside, anchor) in zip(vs.EXAMPLE_TANKS.items(), ((-12, 'end'), (46, 'start'), (12, 'start'))):
        out += [dot(x(totals.sulfide), y(at.ph), PH), text(x(totals.sulfide) + aside, y(at.ph) + 5,
                                                           f"{w['tank']} {tank[-1]}: pH {number(at.ph, 2)}", 13, anchor=anchor)]
    return page(1000, 544, w['alarm'], out)


def loop(w):
    out = [text(20, 30, w['loop'], 18, weight=600)]
    for n, (name, more, aside) in enumerate(w['loop_steps']):
        y = 52 + n * 88
        out += [box(20, y, 450, 62, CARD, SOFT, 8), text(36, y + 26, name, 15.5, weight=600), text(36, y + 49, more, 14, SOFT)]
        if n:
            out.append(line([(245, y - 24), (245, y - 4)], SOFT, 1.8, arrow='data'))
        if aside:
            out += [line([(472, y + 31), (532, y + 31)], SOFT, 1.8, '6 4', 'data'), box(540, y + 8, 440, 46, '#ffffff', GRID, 8),
                    text(556, y + 36, aside, 14.5)]
    return page(1000, 52 + len(w['loop_steps']) * 88, w['loop'], out)


FIGURES = {'1-system': system, '2-method': method, '3-what-if': curves, '4-event': event, '5-alarm-ph': alarm, '6-loop': loop}


def draw():
    """{file name: its SVG} of every figure."""
    return {f'{name}.svg': make(WORDS) for name, make in FIGURES.items()}


if __name__ == '__main__':
    (HERE / 'figures').mkdir(exist_ok=True)
    for file_name, svg in draw().items():
        (HERE / 'figures' / file_name).write_text(svg, encoding='utf-8', newline='\n')
        sys.stdout.write(f'figures/{file_name}\n')
