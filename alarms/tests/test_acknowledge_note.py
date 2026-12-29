"""A note with the acknowledgement of an alarm: a person may write what they found or did, with the press or after it; none
is asked for. It is kept with the acknowledgement for good, corrected by a new one that says why, shown with who and when
in the alarm's history, and the activity log says that it was written, never its words."""
import re
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.utils import DatabaseError
from django.urls import reverse

from core.models import AuditLog
from core.templatetags.dates import on, zone_for
from farm.tests.helpers import role

from .. import services
from ..models import Acknowledgement, AcknowledgementNote
from . import AlarmsCase

LOOKS = ('classic', 'next')


class NoteTests(AlarmsCase):
    def setUp(self):
        super().setUp()
        self.kari, self.per = (get_user_model().objects.create_user(name, first_name=name.title()) for name in ('kari', 'per'))
        role('Alarm desk', 'view_alarm', 'change_alarm').user_set.add(self.kari, self.per)
        self.rule()
        self.sample(5.5)
        self.loop()
        self.alarm = self.critical()
        self.detail = reverse('alarms:alarm_detail', args=[self.alarm.pk])
        self.client.force_login(self.kari)

    def press(self, **data):
        return self.client.post(reverse('alarms:alarm_acknowledge', args=[self.alarm.pk]), data, follow=True)

    def write(self, **data):
        return self.client.post(reverse('alarms:alarm_note', args=[self.alarm.pk]), data, follow=True)

    def notes(self):
        return list(AcknowledgementNote.objects.values_list('note', 'why'))

    def assert_history(self, *lines):
        for look in LOOKS:
            page = ' '.join(self.client.get(self.detail, {'ui': look}).content.decode().split())
            for at, said in lines:
                self.assertIn(f'>{on(at, zone_for(self.bergen)):%d.%m.%Y %H:%M}</time> · {said} </li>', page, look)

    def test_one_press_acknowledges_and_nothing_is_asked(self):
        for look in LOOKS:
            page = self.client.get(self.detail, {'ui': look})
            [box] = re.findall(r'<input[^>]*name="note"[^>]*>', page.content.decode())
            self.assertNotIn('required', box)
        self.assertContains(self.press(), 'Alarm acknowledged.')
        self.assertEqual(Acknowledgement.objects.get().user, self.kari)
        self.assertEqual(self.notes(), [])

    def test_a_note_written_with_the_press_is_shown_with_who_and_when_and_its_words_are_not_in_the_log(self):
        self.press(note='  Pump 2 stopped,\n reserve started ')
        self.assertEqual(self.notes(), [('Pump 2 stopped, reserve started', '')])
        ack = Acknowledgement.objects.get()
        self.assert_history((ack.acknowledged_at, 'Note by Kari: Pump 2 stopped, reserve started'))
        [entry] = AuditLog.objects.filter(entity_type='alarm acknowledgement')
        self.assertEqual(entry.changes['Note'][1]['msgid'], 'Private text')
        self.assertFalse(AuditLog.objects.filter(changes__icontains='reserve').exists())

    def test_a_note_too_long_never_refuses_the_acknowledgement(self):
        self.press(note='a' * 1000)
        self.assertEqual(Acknowledgement.objects.count(), 1)
        self.assertEqual(self.notes(), [('a' * 300, '')])

    def test_a_note_may_come_after_the_press_and_is_corrected_by_a_new_one_that_says_why(self):
        ack = services.acknowledge(self.alarm, self.kari, at=self.now)
        self.assertContains(self.write(note=' '), 'Write the note first.')
        self.assertContains(self.write(note='Pump 2 stopped'), 'Note saved.')
        self.assertContains(self.write(note='Pump 3 stopped'), 'Say why the note is corrected.')
        self.assertEqual(self.notes(), [('Pump 2 stopped', '')])
        self.write(note='Pump 2 stopped')                                     # sent twice: the note that is there
        self.assertEqual(self.notes(), [('Pump 2 stopped', '')])
        services.write_note(ack, self.kari, 'Pump 3 stopped', 'Wrong pump', at=self.now + timedelta(minutes=9))
        self.assertEqual(self.notes(), [('Pump 2 stopped', ''), ('Pump 3 stopped', 'Wrong pump')])
        first, last = AcknowledgementNote.objects.order_by('pk')
        self.assert_history((first.written_at, 'Note by Kari: Pump 2 stopped · Corrected'),
                            (last.written_at, 'Note corrected by Kari: Pump 3 stopped (why: Wrong pump)'))
        entry = AuditLog.objects.filter(entity_type='alarm acknowledgement').order_by('created_at').last()
        self.assertEqual([each['msgid'] for each in (*entry.changes['Note'], entry.changes['Why it is corrected'][1])],
                         ['Private text'] * 3)
        self.assertEqual(entry.user, self.kari)
        self.assertContains(self.client.get(self.detail), 'value="Pump 3 stopped"')      # the one in force is corrected

    def test_a_note_is_its_writers_alone(self):
        ack = services.acknowledge(self.alarm, self.kari, note='Pump 2 stopped')
        self.client.force_login(self.per)                       # reads it, and has acknowledged nothing to write on
        self.assertContains(self.client.get(self.detail), 'Note by Kari: Pump 2 stopped')
        self.assertEqual(self.write(note='Nothing stopped', why='x').status_code, 404)
        with self.assertRaises(PermissionDenied):
            services.write_note(ack, self.per, 'Nothing stopped', 'x')
        self.assertEqual(self.notes(), [('Pump 2 stopped', '')])

    def test_what_was_written_is_never_changed(self):
        ack = services.acknowledge(self.alarm, self.kari, note='Pump 2 stopped')
        first = AcknowledgementNote.objects.get()
        for statement in ("UPDATE alarm_acknowledgement_notes SET note = 'x'", 'DELETE FROM alarm_acknowledgement_notes'):
            with self.subTest(statement), self.assertRaises(DatabaseError), transaction.atomic(), \
                    connection.cursor() as cursor:
                cursor.execute(statement)
        for fields in ({}, {'replaces': first}, {'why': 'x'}):          # a second first one; a correction without its why
            with self.subTest(fields), self.assertRaises(IntegrityError), transaction.atomic():
                AcknowledgementNote.objects.create(acknowledgement=ack, note='y', written_at=self.now, **fields)
        with self.assertRaises(ValidationError):
            services.write_note(ack, self.kari, 'Pump 3 stopped')
