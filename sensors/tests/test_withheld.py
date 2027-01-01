"""THE cut of the readings of confidential work (sensors/withheld.py) is one, and every reader goes through it: a module that
names the readings, their rollups or the channels' states is listed here with how it cuts, or why it need not."""
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from sensors import withheld

# The stores of what was measured, by every name code reads them under.
STORES = re.compile(r'\bsensors_(?:reading|rollup_\w+|channel_state)\b|\bChannelState\b|\bnewest_sql\b|'
                    r'\bReading\.(?:objects|_base_manager|_default_manager)\b')
READERS = {
    'sensors/read.py': 'THE reader: a place’s stays are cut by `withheld.parts` (`stays_of`), a look-up back never passes '
                       '`withheld.floor` (`newest`), the newest values come from `withheld.states` (`latest`)',
    'sensors/withheld.py': 'the cut itself',
    'sensors/rehearsal.py': 'its stays are cut by `withheld.without` and its look-ups by `withheld.floor` (`_stays`)',
    'sensors/heard.py': 'the states from `withheld.states`',
    'sensors/provider.py': 'the newest values from `withheld.states`, a past moment’s from `read.newest`; `covered` is asked by '
                           'the closing of the probe days, as the system',
    'sensors/alarms.py': 'the alarm rules’ check, as the system: what it says is an alarm event, sealed by its moment',
    'sensors/clock.py': 'how far a device’s clock is off, of the two times of its newest value, never the value',
    'sensors/storage.py': 'the size of the store and the count of readings by channel and day, for an operator’s command and a '
                          'check, as the system',
    'sensors/screens.py': 'the words of the screens’ list: reads no row',
    'sensors/sealing.py': 'the seal of the states’ rows in the database viewer (`withheld.told`)',
    'alarms/changes.py': 'the count and the sum of the states’ transaction ids: whether anything changed, as the system',
    'config/database.py': 'the database viewer: the readings are left out of it, the states narrowed by their seal',
    'core/rev.py': 'the tables no revision counter is kept of: names, no row',
}
# The tables’ own definitions, their making and the tools that fill or measure a test database.
NOT_READERS = ('sensors/models/', 'sensors/management/commands/bench_sensors.py')


class EveryReaderCutsTests(SimpleTestCase):
    def test_every_module_that_names_the_readings_is_listed_with_how_it_cuts(self):
        root, found = Path(settings.BASE_DIR), set()
        for path in root.glob('*/**/*.py'):
            name = path.relative_to(root).as_posix()
            parts = set(path.relative_to(root).parts)
            if (parts & {'tests', 'migrations', 'node_modules', 'static'} or path.name.startswith('test')
                    or name.startswith(NOT_READERS) or name.startswith(('scripts/', '.'))):
                continue
            if STORES.search(path.read_text(encoding='utf-8')):
                found.add(name)
        self.assertEqual(found - READERS.keys(), set(), 'reads what the probes measured and is not listed: it cuts by '
                                                        'sensors/withheld.py, or says here why it need not')
        self.assertEqual(READERS.keys() - found, set(), 'listed and reads nothing any more')

    def test_those_that_say_they_cut_do(self):
        root = Path(settings.BASE_DIR)
        for name, why in READERS.items():
            for called in re.findall(r'`withheld\.(\w+)`', why):
                with self.subTest(name, called=called):
                    self.assertTrue(callable(getattr(withheld, called)))
                    self.assertIn(f'withheld.{called}', (root / name).read_text(encoding='utf-8'))


class StretchTests(SimpleTestCase):
    """The arithmetic of the stretches, on plain numbers."""

    def test_a_stretch_without_others(self):
        self.assertEqual(withheld.without(0, 10, []), [(0, 10)])
        self.assertEqual(withheld.without(0, 10, [(2, 4), (6, 7)]), [(0, 2), (4, 6), (7, 10)])
        self.assertEqual(withheld.without(0, 10, [(-5, 3), (8, 12)]), [(3, 8)])
        self.assertEqual(withheld.without(0, 10, [(-5, 12)]), [])
        self.assertEqual(withheld.without(0, 10, [(12, 15)]), [(0, 10)])
