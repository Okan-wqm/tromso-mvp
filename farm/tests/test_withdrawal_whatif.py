"""The data-layering audit, L-7: the withdrawal what-if of a restore (farm.health.withdrawal.blockers_while_live) weighs
the record as it would stand live and leaves the caller's object as it was: it never hands back an object that says
live while its row is deleted."""
from django.test import TestCase

from farm.health import withdrawal
from farm.models import Species

from .helpers import make_species


class WhatIfLeavesTheObjectTests(TestCase):
    def test_a_restore_weighed_leaves_the_object_deleted(self):
        species = make_species()
        Species.all_objects.filter(pk=species.pk).update(is_deleted=True)
        stored = Species.all_objects.get(pk=species.pk)
        self.assertEqual(withdrawal.blockers_while_live(stored, stored), [])
        self.assertTrue(stored.is_deleted)
        self.assertTrue(Species.all_objects.get(pk=species.pk).is_deleted)       # the row too: rolled back

    def test_one_whose_code_another_has_by_now_is_weighed_under_the_code_it_comes_back_with(self):
        """Weighed under its own code the row broke the rule of one code for each, and no new code could bring the record back."""
        species = make_species()
        Species.all_objects.filter(pk=species.pk).update(is_deleted=True)
        make_species(common_name='Another', scientific_name='Another one')
        stored, new = (Species.all_objects.get(pk=species.pk) for _each in range(2))
        new.code, new.scientific_name = 'NEWCODE', 'Yet another'
        self.assertEqual(withdrawal.blockers_while_live(stored, new), [])
        self.assertEqual(Species.all_objects.get(pk=species.pk).code, species.code)
