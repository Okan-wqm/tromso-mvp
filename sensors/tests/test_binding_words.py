"""A binding the database refuses is refused on the form first, in the page's words (MON-13): a move into a time the channel
was somewhere else, an end before the start, an end over the time another probe held the place. The dialogs are asked in the
three languages for the raw name of a constraint, and nothing is written."""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.urls import reverse

from sensors import bindings
from sensors.models import Binding

from . import make_channel, make_device
from .test_read import ReadCase

RAW = ('ex_sensors', 'trg_sensors', 'chk_sensors', 'violates', 'conflicting key')


class BindingWordsTests(ReadCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser('su', 'su@example.com', 'x'))
        self.first = Binding.objects.get(channel=self.temp)
        self.begin = self.first.valid_from

    def moment(self, at):
        return at.strftime('%Y-%m-%dT%H:%M')                                       # the site's clock is UTC

    def ends(self, binding, at):
        binding.refresh_from_db()
        return self.client.post(reverse('sensors:binding_edit', args=[binding.pk]), {
            'version': binding.version, 'note': binding.note, 'valid_to': self.moment(at)})

    def said(self, response):
        text = response.context['form'].errors.as_text()
        for raw in RAW:
            self.assertNotIn(raw, text)
        return text

    def stored(self):
        return list(Binding.all_objects.order_by('valid_from', 'pk').values_list('channel', 'valid_from', 'valid_to'))

    def test_an_end_before_the_start(self):
        before = self.stored()
        for language, words in (('en', 'The end comes after the start.'), ('nb', 'Slutten kommer etter starten.'),
                                ('tr', 'Bitiş, başlangıçtan sonra gelir.')):
            self.client.cookies['django_language'] = language
            response = self.ends(self.first, self.begin - timedelta(days=1))
            self.said(response)
            self.assertEqual(response.context['form'].errors, {'valid_to': [words]})
        self.assertEqual(self.stored(), before)

    def test_a_move_into_a_time_the_channel_was_elsewhere(self):
        bindings.move(self.user, self.temp, self.begin + timedelta(days=2), point=self.mid2)
        bindings.unbind(self.user, self.temp, self.begin + timedelta(days=4))
        before = self.stored()
        response = self.client.post(reverse('sensors:binding_create'), {
            'channel': self.temp.pk, 'target': f'point:{self.mid2.pk}', 'role': 'primary',
            'valid_from': self.moment(self.begin + timedelta(days=3))})
        self.assertIn('until', self.said(response))
        self.assertEqual(self.stored(), before)
        # from the moment it left, it may
        moved = bindings.move(self.user, self.temp, self.begin + timedelta(days=4), point=self.mid1)
        self.assertEqual(moved.valid_from, self.begin + timedelta(days=4))

    def test_an_end_over_the_time_another_probe_held_the_place(self):
        other = make_channel(make_device(self.connection, self.format, self.site, code='P2'), code='P2-T')
        bindings.unbind(self.user, self.temp, self.begin + timedelta(days=1))
        bindings.move(self.user, other, self.begin + timedelta(days=2), point=self.mid1)
        before = self.stored()
        text = self.said(self.ends(self.first, self.begin + timedelta(days=3)))
        self.assertIn('already has a primary', text)
        self.assertIn('P2', text)
        self.assertEqual(self.stored(), before)
        self.assertEqual(self.ends(self.first, self.begin + timedelta(days=2)).status_code, 302)     # up to it, it may

    def test_the_note_alone_is_never_questioned(self):
        bindings.unbind(self.user, self.temp, self.begin + timedelta(seconds=30))
        self.first.refresh_from_db()
        page = self.client.get(reverse('sensors:binding_edit', args=[self.first.pk])).context['form']
        response = self.client.post(reverse('sensors:binding_edit', args=[self.first.pk]), {
            'version': self.first.version, 'note': 'a slip',
            'valid_to': page['valid_to'].value().strftime('%Y-%m-%dT%H:%M:%S')})
        self.assertEqual(response.status_code, 302, response.context and response.context['form'].errors)
