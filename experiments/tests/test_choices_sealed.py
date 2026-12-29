"""A form's choices of a sealed model carry the seal (SEC-5): 27 of 54 had been made before it was declared, when an app's
ready imported another's forms. What a person outside a trial posts of its system is answered as an id nobody has."""
import uuid

from django.urls import reverse

from . import world
from .test_tasks_out_of_sight import SealedPlaceTestCase


class ParentOfASystemTests(SealedPlaceTestCase):
    def test_a_sealed_parent_is_answered_as_an_unknown_one(self):
        """The systems' form asks from when a changed parent holds ("Moved on"): it asked of the sealed system too, so the box
        told that the system is there."""
        editor = world.person('editor', *world.area_perms(('view', 'change')))
        self.client.force_login(editor)
        address = reverse('farm:system_edit', args=[self.open_system.pk])
        form = self.client.get(address).context['form']
        with world.as_person(editor):
            self.assertNotIn(self.sealed_system, form.fields['parent'].queryset)
            shown = world.sent(form)
        told = []
        for parent in (self.sealed_system.pk, uuid.uuid4()):
            answer = self.client.post(address, {**shown, 'parent': str(parent)})
            self.assertEqual(answer.status_code, 200)
            told.append(('loop_moved_at' in answer.context['form'].fields, answer.context['form'].errors.as_json()))
        self.assertEqual(told[0], told[1])
