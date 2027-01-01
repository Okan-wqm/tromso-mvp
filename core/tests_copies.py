"""core.copies: the name a copy gets, one rule for every kind of record (FBK-1, round of 1 January 2027: a protocol whose name
had 94 characters or more could not be duplicated, and the page answered with a server error)."""
from unittest import mock

from django.db import IntegrityError
from django.test import TestCase
from django.utils.translation import override

from core import copies
from farm.models import TemperatureProfile
from farm.tests.helpers import make_species

ROOM = 100


class CopyNameTests(TestCase):
    def setUp(self):
        self.salmon = make_species()

    def profile(self, name):
        return TemperatureProfile.objects.create(name=name, species=self.salmon, status='draft')

    def copies_of(self, name, count):
        made = []
        for _number in range(count):
            made.append(copies.copy_name(TemperatureProfile, name))
            self.profile(made[-1])
        return made

    def test_the_first_free_one_and_the_copy_of_a_copy_is_the_next_of_the_first(self):
        self.assertEqual(self.copies_of('Hall A', 3), ['Hall A (copy)', 'Hall A (copy 2)', 'Hall A (copy 3)'])
        self.assertEqual(copies.copy_name(TemperatureProfile, 'Hall A (copy 2)'), 'Hall A (copy 4)')
        self.assertEqual(copies.copy_name(TemperatureProfile, 'HALL A'), 'HALL A (copy 4)')       # whatever the case

    def test_every_length_up_to_the_column_gets_a_name_that_fits_and_is_its_own(self):
        for length in range(88, ROOM + 1):
            name = f'{length:03d}' + 'x' * (length - 3)
            with self.subTest(length=length):
                made = self.copies_of(name, 11)                             # up to "(copy 11)", the longer ending
                self.assertEqual(len(set(made)), 11)
                self.assertLessEqual(max(map(len, made)), ROOM)
                whole = len(name) + len(' (copy)') <= ROOM
                self.assertEqual(made[0], f'{name} (copy)' if whole else f'{name[:ROOM - 8]}… (copy)')
                self.assertTrue(made[10].endswith(' (copy 11)'))

    def test_in_the_persons_language_and_a_copy_made_in_another_one_is_known(self):
        for language, first, second in (('nb', '(kopi)', '(kopi 2)'), ('tr', '(kopya)', '(kopya 2)')):
            with self.subTest(language=language), override(language):
                self.assertEqual(copies.copy_name(TemperatureProfile, 'Hall B (copy)'), f'Hall B {first}')
                self.profile(f'Hall B {first}')
                self.assertEqual(copies.copy_name(TemperatureProfile, 'Hall B (copy 7)'), f'Hall B {second}')
                made = copies.copy_name(TemperatureProfile, 'y' * ROOM)
                self.assertEqual((len(made), made[-len(first):]), (ROOM, first))

    def test_a_name_taken_by_hand_at_the_same_moment_is_read_again(self):
        """The names are read, then a person saves the same one, then the copy is written: the next name, no server error."""
        self.profile('Hall C (copy)')
        with mock.patch.object(copies, 'copy_name', side_effect=['Hall C (copy)', 'Hall C (copy 2)']):
            self.assertEqual(copies.make(TemperatureProfile, 'Hall C', self.profile).name, 'Hall C (copy 2)')
        with mock.patch.object(copies, 'copy_name', return_value='Hall C (copy)'), self.assertRaises(IntegrityError):
            copies.make(TemperatureProfile, 'Hall C', self.profile)                      # never for ever
