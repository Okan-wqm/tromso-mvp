"""What a vet or a fish-health biologist recommends in a health event is work for the people at the units, who may not read the
health events: it is handed on as a task. The farm does not know the tasks, as it does not know the reports (notices.py): the app
that keeps them registers what follows an event's recommendation in its `ready()` (tasks/advice.py):

    from farm.health import advice
    advice.register(follow)

`follow(user, event)` is called inside the save, of a new event, of an edit that changed what is recommended, where, or whether the
event is open, and of a void."""
_followers = []

# What of an event its task says: an edit of anything else leaves the task, and what people made of it, alone.
FIELDS = ('recommendations', 'closed_on')


def register(follow):
    """Adds a follower (called once, from an app's ready())."""
    if follow not in _followers:
        _followers.append(follow)


def of(event):
    """What the followers of an event are told of: compared before and after an edit."""
    return [getattr(event, name) for name in FIELDS], sorted(str(pk) for pk in event.units.values_list('pk', flat=True))


def given(user, event):
    """Hands on the event's recommendation as it stands now, written by `user`."""
    for follow in _followers:
        follow(user, event)
