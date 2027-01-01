"""Messages' pages brought into the new look by COVERAGE.md branch 2, on THE test world (world(), its messages_world: a
direct conversation of the test admin and the test writer, a channel of the two the admin owns), the clock at MOMENT:
New message, New channel, Rename channel, Leave channel and Delete message as dialogs drawn by the record-form island
(messaging/dialogs.py), and a channel's members as plates; each says everything its classic page says (core.pagesays) in
English, Norwegian and Turkish and opens no classic dialog. A refused dialog says why (422) and changes nothing; a sent
one does what it says."""
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from core.island_props import props_of
from core.test_world import MOMENT, world
from core.testing import DialogPages, FrozenClock, LookPages

from ..models import Conversation, Message, Participant

LANGUAGES = ('en', 'nb', 'tr')


def fields_of(html):
    form = props_of(html, 'record-form')['form']
    return form, {field['name']: field for tab in form['tabs'] for fieldset in tab['fieldsets'] for field in fieldset['fields']}


@override_settings(ALLOWED_HOSTS=['localhost', 'testserver'])
class MessagingDialogsNextTests(DialogPages, LookPages, FrozenClock, TestCase):
    NOW = MOMENT

    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        world(cls.admin, Client())

    def setUp(self):
        self.signed_in = self.admin
        self.client.force_login(self.admin)
        self.channel = Conversation.objects.get(name='Test channel')
        self.direct = Conversation.objects.get(kind=Conversation.Kind.DIRECT, participants__user=self.admin)

    def test_new_message_and_new_channel_say_everything_the_classic_dialogs_say(self):
        start = self.assert_dialog_says_all('message-start', reverse('messaging:start'))
        self.assertEqual((start['submit'], start['cancel']['href']), ('Open conversation', reverse('messaging:inbox')))
        channel = self.assert_dialog_says_all('message-channel', reverse('messaging:create_channel'))
        self.assertEqual(channel['submit'], 'Create channel')

    def test_a_refused_channel_says_why_and_a_channel_sent_is_made(self):
        address = f"{reverse('messaging:create_channel')}?ui=next"
        refused = self.client.post(address, {'name': ''})
        self.assertEqual(refused.status_code, 422)
        self.assertTrue(fields_of(refused.content.decode())[1]['name']['errors'])
        writer = get_user_model().objects.get(username='test.writer')
        sent = self.client.post(address, {'name': 'Test new channel', 'members': [writer.pk]})
        self.assertEqual(sent.status_code, 302)
        made = Conversation.objects.get(name='Test new channel')
        self.assertEqual(set(made.participants.values_list('user__username', flat=True)), {'test.admin', 'test.writer'})

    def test_rename_channel_says_everything_the_classic_dialog_says_and_a_channel_is_renamed(self):
        members = reverse('messaging:members', args=[self.channel.pk])
        address = reverse('messaging:rename', args=[self.channel.pk])
        dialog = self.assert_dialog_says_all('channel-rename', address, keep=())
        self.assertEqual((dialog['submit'], dialog['cancel']['href']), ('Save', members))
        self.assertIn(f'href="{address}"', self.client.get(f'{members}?ui=next').content.decode())
        version = next(field['value'] for field in dialog['form']['hidden'] if field['name'] == 'version')
        refused = self.client.post(f'{address}?ui=next', {'name': ' ', 'version': version})
        self.assertEqual(refused.status_code, 422)
        self.assertTrue(fields_of(refused.content.decode())[1]['name']['errors'])
        sent = self.client.post(f'{address}?ui=next', {'name': 'Test hall', 'version': version})
        self.assertRedirects(sent, reverse('messaging:conversation', args=[self.channel.pk]), fetch_redirect_response=False)
        self.channel.refresh_from_db()
        self.assertEqual(self.channel.name, 'Test hall')

    def test_a_refused_new_message_says_why(self):
        refused = self.client.post(f"{reverse('messaging:start')}?ui=next", {'person': ''})
        self.assertEqual(refused.status_code, 422)
        self.assertTrue(fields_of(refused.content.decode())[1]['person']['errors'])

    def test_leave_and_delete_message_ask_as_the_classic_dialogs_do(self):
        leave = self.assert_dialog_says_all('channel-leave', reverse('messaging:leave', args=[self.channel.pk]))
        self.assertEqual((leave['submit'], leave['danger']), ('Leave', False))
        mine = Message.objects.get(conversation=self.direct, body='A test question?')
        delete = self.assert_dialog_says_all('message-delete', reverse('messaging:delete_message',
                                                                       args=[self.direct.pk, mine.pk]))
        self.assertEqual((delete['submit'], delete['danger']), ('Delete', True))
        # the message set apart from the dialog's own words, as the classic dialog's quote (review L4)
        self.assertIn({'kind': 'notice', 'tone': 'info', 'text': 'A test question?'}, delete['intro'])
        self.assertNotIn('A test question?', [block['text'] for block in delete['intro'] if block['kind'] == 'help'])

    def test_a_message_of_several_lines_is_quoted_with_its_lines(self):
        """The message a person deletes is said with its own line breaks (review 2, L2), as the classic dialog breaks it."""
        from ..services import post_as
        body = 'Test tank 4: 200 kg\nTest tank 5: 150 kg'
        note = post_as(self.admin, self.direct.pk, body)
        props = self.assert_dialog_says_all('message-delete-lines', reverse('messaging:delete_message',
                                                                             args=[self.direct.pk, note.pk]), keep=())
        self.assertIn({'kind': 'notice', 'tone': 'info', 'text': body}, props['intro'])

    def test_the_last_owner_leaving_is_refused_with_why_and_a_message_deleted_is_gone(self):
        refused = self.client.post(f"{reverse('messaging:leave', args=[self.channel.pk])}?ui=next")
        self.assertEqual(refused.status_code, 422)
        self.assertTrue(fields_of(refused.content.decode())[0]['errors'])
        self.assertTrue(Participant.objects.filter(conversation=self.channel, user=self.admin).exists())
        mine = Message.objects.get(conversation=self.direct, body='A test question?')
        gone = self.client.post(f"{reverse('messaging:delete_message', args=[self.direct.pk, mine.pk])}?ui=next")
        self.assertEqual(gone.status_code, 302)
        self.assertTrue(Message.objects.get(pk=mine.pk).is_deleted)

    def test_a_channels_members_are_plates_saying_everything_in_three_languages(self):
        address = reverse('messaging:members', args=[self.channel.pk])
        for language in LANGUAGES:
            with self.subTest(language=language):
                main = self.assert_page_says_all(address, language=language, keep=f'messaging-members-{language}')
                self.assertIn(reverse('messaging:add_members', args=[self.channel.pk]), main)
                self.assertIn(reverse('messaging:leave', args=[self.channel.pk]), main)

    def test_a_member_who_is_no_owner_reads_the_members_without_an_owners_actions(self):
        writer = get_user_model().objects.get(username='test.writer')
        self.signed_in = writer
        self.client.force_login(writer)
        address = reverse('messaging:members', args=[self.channel.pk])
        main = self.assert_page_says_all(address, language='en')
        self.assertNotIn(reverse('messaging:add_members', args=[self.channel.pk]), main)
        self.assertNotIn('/remove/', main)
        self.assertIn(reverse('messaging:leave', args=[self.channel.pk]), main)

    def test_a_refused_add_draws_the_plates_again(self):
        refused = self.client.post(f"{reverse('messaging:add_members', args=[self.channel.pk])}?ui=next", {'people': []})
        self.assertEqual(refused.status_code, 422)
        page = refused.content.decode()
        main = page[page.index('<main'):page.index('</main>')]
        self.assertIn('class="ui-plate"', main)
        self.assertEqual(self.channel.participants.count(), 2)
