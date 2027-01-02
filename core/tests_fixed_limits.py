"""No page decides by a number of its own (CLAUDE.md: a limit, threshold or share a farm would want to change is the
farm's to set). The capacity bar turned amber above an 80 written in its template (FPG-22). Every number a template or
the browser's code compares with is a finding here, but an index or a "none, one, more" (0, 1, 2) and the names below, each
with why it is not a rule the farm sets; the alarm modules have their own (alarms/tests/test_freshness.py)."""
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR)
NUMBER = r'-?\d[\d_]*(?:\.\d+)?(?:e-?\d+)?'
# a tag that decides: {% if stock.capacity > 80 %}, its filters' own arguments (floatformat:2) left out
TAG = re.compile(r'\{%-?\s*(?:el)?if\s(.*?)-?%\}', re.S)
IN_A_TAG = re.compile(rf'(?<=\s)[<>]=?\s+({NUMBER})(?=\s|$)|(?<!\S)({NUMBER})\s+[<>]=?(?=\s)')
# a type that is one of some numbers (createContext<2 | 3>) compares nothing
IN_CODE = re.compile(rf'(?<![=<>-])[<>]=?\s*({NUMBER})(?![\w.]|\s\|\s)|(?<![\w.$])(?<!\s\|\s)({NUMBER})\s*[<>]=?(?![<>])')
SMALL = {'0', '1', '2', '-1'}
NAMED = {
    ('templates/monitoring/widgets/next/_feeding.html', '8'): 'how many meals are drawn as dots before they are said as a number: the room of a card',
    ('templates/hr/department_list.html', '5'): 'how deep a name is indented: the drawing of a tree',
    ('templates/farm/system_list.html', '5'): 'how deep a name is indented: the drawing of a tree',
    ('templates/farm/equipment_list.html', '5'): 'how deep a name is indented: the drawing of a tree',
    ('templates/core/database/_grid.html', '40'): 'how long a cell is before it folds: the width of a column',
    ('templates/farm/calculator/_results.html', '100'): 'past which mg/L a safe ammonia is said as "above 100": how a number is said, no judgement',
    ('templates/farm/calculator/_results.html', '10000'): 'past which µg/L a safe sulfide is said as "above": how a number is said, no judgement',
    ('templates/farm/calculator/_results.html', '1000'): 'grams said as kilograms from a thousand on: a unit',
    ('frontend/announce.ts', '3'): 'how many changes are read out one by one before they are counted: the length of a sentence',
    ('frontend/cardfit.ts', '0.25'): "the share of a line a card's height may be off: the fitting of text",
    ('frontend/cards.ts', '3'): 'from how many columns a table becomes cards on a phone: the width of a page',
    ('frontend/cards.ts', '90'): 'from how many letters a cell takes the whole width of its card: the width of a page',
    ('frontend/components.ts', '500'): 'an HTTP status',
    ('frontend/save.ts', '400'): 'an HTTP status',
    ('frontend/save.ts', '500'): 'an HTTP status',
    ('frontend/date-input.ts', '24'): 'the hours of a day',
    ('frontend/date-input.ts', '60'): 'the minutes of an hour',
    ('frontend/keys.ts', '1.05'): 'from which zoom the window is a part of the page, not one with a keyboard over it',
    ('frontend/pick.ts', '340'): 'how high a list of choices stands under its box before it goes above it: the room of a window',
    ('frontend/whole.ts', '24'): 'from how many letters what a chip says is a sentence and takes two or three lines: the width of a page',
    ('frontend/wall.ts', '12'): 'how many steps the search for the size of the text takes: a bound on its cost',
    ('frontend/wall.ts', '0.25'): 'how near the search for the size of the text comes, in pixels',
    ('frontend/islands/ui/series-parts.tsx', '1e-6'): 'two numbers that are the same but for rounding',
    ('frontend/islands/ui/RowGrid.tsx', '4'): 'from how many columns a row becomes a card: the width of a page',
}


def found():
    """{(file, number)} of every number a template's tag or the browser's code compares with."""
    numbers = set()
    for path in sorted((ROOT / 'templates').rglob('*.html')):
        name = path.relative_to(ROOT).as_posix()
        text = re.sub(r'\{%\s*comment.*?endcomment\s*%\}|\{#.*?#\}', '', path.read_text(encoding='utf-8'), flags=re.S)
        for tag in TAG.findall(text):
            numbers |= {(name, one or other) for one, other in IN_A_TAG.findall(f' {tag.strip()} ')}
    for path in sorted((ROOT / 'frontend').rglob('*.ts*')):
        name = path.relative_to(ROOT).as_posix()
        if '/test/' in name or '.test.' in name or name.endswith('.d.ts'):
            continue
        text = re.sub(r'/\*.*?\*/|(?<![:\'"`])//[^\n]*', '', path.read_text(encoding='utf-8'), flags=re.S)
        numbers |= {(name, one or other) for one, other in IN_CODE.findall(text)}
    return {(name, number) for name, number in numbers if number not in SMALL}


class NoLimitInAPageTests(SimpleTestCase):
    def test_no_template_and_no_browser_code_decides_by_a_number_of_its_own(self):
        numbers = found()
        self.assertEqual(sorted(numbers - set(NAMED)), [])
        self.assertEqual(sorted(set(NAMED) - numbers), [])              # no reason kept for a number that is gone

    def test_a_number_is_found_in_every_way_it_is_written(self):
        for text, number in (('tick and stock.capacity > 80', '80'), ('a|length >= 12.5 or b', '12.5'), ('90 < a', '90')):
            with self.subTest(text=text):
                self.assertEqual([one or other for one, other in IN_A_TAG.findall(f' {text} ')], [number])
        self.assertEqual(IN_A_TAG.findall(' a|floatformat:2 == b and c '), [])
        for text, number in (('if (share > 80) {', '80'), ('0.9 <= share', '0.9'), ('rows.length>=40)', '40'), ('a || 7 > b', '7'), ('a < 9 || b', '9')):
            with self.subTest(text=text):
                self.assertEqual([one or other for one, other in IN_CODE.findall(text)], [number])
        for text in ('(each) => 80', '<h2>', 'a >> 4', 'createContext<2 | 3>(2)', 'useState<4 | 8>()'):
            with self.subTest(text=text):
                self.assertEqual(IN_CODE.findall(text), [])
