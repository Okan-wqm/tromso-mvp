"""Reading Messages for the pages (and later the API): a person's conversations with their last message and
unread count, the unread total of the menu's badge, and a conversation's messages. Nothing here writes.

Unread, for a participant: the messages of the conversation after their read pointer, written by someone
else, not deleted. A new member starts with the conversation's latest message as read (services.add_members),
so joining a channel does not bring its whole history in as unread."""
from dataclasses import dataclass

from django.db.models import BigIntegerField, Count, IntegerField, OuterRef, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.urls import reverse

from core.navigation import Badge

from .models import Conversation, Message, Participant

# How many messages a conversation shows at once; earlier ones are a link away.
PAGE = 50
# How many new messages one poll brings at most; the next poll brings the rest.
POLL_LIMIT = 200


def _with_unread(memberships):
    """The memberships (a Participant queryset) with `unread`, how many unread messages each has: counted from its read
    pointer on, so what was read years ago costs nothing (the badge is on every page)."""
    unread = (Message.objects.filter(conversation=OuterRef('conversation'), is_deleted=False,
                                     id__gt=Coalesce(OuterRef('last_read'), Value(0), output_field=BigIntegerField()))
              .exclude(author=OuterRef('pk')).order_by().values('conversation').annotate(count=Count('pk')).values('count'))
    return memberships.annotate(unread=Coalesce(Subquery(unread, output_field=IntegerField()), Value(0)))


def unread_total(user):
    """Every unread message of the person, in all their conversations."""
    mine = Participant.objects.filter(user=user, conversation__is_deleted=False)
    return _with_unread(mine).aggregate(total=Sum('unread'))['total'] or 0


def unread_badge(user):
    """The number beside Messages in the menu (config/navigation.py), and the fragment that renders it again."""
    return Badge(unread_total(user), reverse('messaging:unread'))


@dataclass
class Row:
    """A conversation as the person's list shows it."""
    conversation: Conversation
    participant: Participant
    title: str
    other: Participant = None      # the other party of a direct conversation
    members: int = 0               # a channel's members
    last: Message = None
    unread: int = 0


def inbox(user):
    """The person's conversations, latest activity first."""
    latest = Message.objects.filter(conversation=OuterRef('conversation')).order_by('-id')
    memberships = list(
        _with_unread(Participant.objects.filter(user=user, conversation__is_deleted=False))
        .select_related('conversation')
        .annotate(last_id=Subquery(latest.values('id')[:1]),
                  last_at=Subquery(latest.values('created_at')[:1]))
        .order_by(Coalesce('last_at', 'conversation__created_at').desc(), 'conversation__name'))
    conversations = [m.conversation_id for m in memberships]
    last = Message.objects.select_related('author__user', 'author__assistant').in_bulk(
        [m.last_id for m in memberships if m.last_id])
    others = {p.conversation_id: p for p in Participant.all_objects.filter(
        conversation__in=conversations, conversation__kind=Conversation.Kind.DIRECT).exclude(user=user)
        .select_related('user', 'assistant')}
    counts = dict(Participant.objects.filter(conversation__in=conversations, conversation__kind=Conversation.Kind.CHANNEL)
                  .values_list('conversation').annotate(Count('pk')))
    rows = []
    for membership in memberships:
        conversation, other = membership.conversation, others.get(membership.conversation_id)
        rows.append(Row(conversation, membership, conversation.name if conversation.is_channel else str(other),
                        other=other, members=counts.get(conversation.pk, 0), last=last.get(membership.last_id),
                        unread=membership.unread))
    return rows


def other_party(participant):
    """The other participant of a direct conversation."""
    return (Participant.all_objects.select_related('user', 'assistant').exclude(pk=participant.pk)
            .get(conversation=participant.conversation_id))


def title(participant):
    """What the person sees as the conversation's name: a channel's name, or the other party's."""
    conversation = participant.conversation
    return conversation.name if conversation.is_channel else str(other_party(participant))


def members(conversation):
    """A channel's members, the owners first, by name."""
    return sorted(conversation.participants.select_related('user', 'assistant'),
                  key=lambda p: (not p.is_owner, str(p).lower()))


def _messages(conversation):
    return conversation.messages.select_related('author__user', 'author__assistant')


def timeline(participant, before=None):
    """The latest PAGE messages, or the PAGE before message `before`, oldest first; and whether there are
    earlier ones."""
    messages = _messages(participant.conversation)
    if before is not None:
        messages = messages.filter(id__lt=before)
    page = list(messages.order_by('-id')[:PAGE + 1])
    return page[:PAGE][::-1], len(page) > PAGE


def after(participant, message_id):
    """The messages after `message_id`, oldest first (a poll); at most POLL_LIMIT."""
    return list(_messages(participant.conversation).filter(id__gt=message_id).order_by('id')[:POLL_LIMIT])


def unread_from(participant, start=None, before=None):
    """The unread messages of the conversation: the first one's number (where the page marks "New"), and how many stand
    above message `before` (the first one a page shows). `start`: the first unread one as an earlier page found it, since
    opening the latest page marks the whole conversation read; None reads the participant's pointer."""
    unread = participant.conversation.messages.filter(is_deleted=False).exclude(author=participant.pk)
    unread = unread.filter(pk__gt=participant.last_read_id or 0) if start is None else unread.filter(pk__gte=start)
    first = unread.order_by('pk').values_list('pk', flat=True).first()
    return first, 0 if first is None or before is None else unread.filter(pk__lt=before).count()
