"""JSON typed into a form (core.fields.StoredJSONField): what is nested too deep is refused in words and shown again as it was
typed, never an error page; the same for what is too deep for Python itself to read."""
import json

from django.forms import Form
from django.test import SimpleTestCase

from core.fields import MOST_NESTED, StoredJSONField, too_nested


class Typed(Form):
    value = StoredJSONField()


def nested(levels):
    return '[' * levels + ']' * levels


class NestedTests(SimpleTestCase):
    def test_the_deepest_that_is_kept_and_the_first_that_is_not(self):
        self.assertTrue(Typed({'value': nested(MOST_NESTED).replace('[]', '[1]')}).is_valid())
        for levels in (MOST_NESTED + 1, 400, 990, 5000, 100_000):
            with self.subTest(levels=levels):
                form = Typed({'value': nested(levels)})
                self.assertEqual(form.errors['value'], [
                    f'The lists and named values stand in one another more than {MOST_NESTED} levels deep.'])
                self.assertEqual(str(form['value'].value()), nested(levels))           # what was typed is still there
                self.assertTrue(form.has_changed())
                self.assertIn(nested(levels), str(form))

    def test_a_real_value_is_read_as_before(self):
        for value in ({'unit_id': 1, 'function': 3}, [], 'text', 3, {'a': [{'b': [None, True]}]}):
            with self.subTest(value=value):
                self.assertFalse(too_nested(value))
        form = Typed({'value': json.dumps({'a': [{'b': [None, True]}]})})
        self.assertEqual((form.is_valid(), form.cleaned_data['value']), (True, {'a': [{'b': [None, True]}]}))
