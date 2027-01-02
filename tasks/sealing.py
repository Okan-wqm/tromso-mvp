"""How the tasks are sealed (core.sealing): a task at a sealed unit or system, due inside its cell, does not exist for
someone the cell's owner has not granted; its assignees, checklist and notes go with it. A recurring task is a standing
fact of its place, like a feeding table: hidden while today is in a cell its days meet, and for good when they all lie inside
one; on every other day the farm's round of the tank is there for the people who keep it, its tasks each sealed by their own
day."""
from core.sealing import declare


def declare_all():
    from . import models as m
    declare(m.Task, unit='unit', system='system', day='due_date', via=('batch', 'health_event'))
    declare(m.TaskSeries, unit='unit', system='system', day=('starts_on', 'ends_on'), standing=True)
    for model in (m.TaskAssignee, m.TaskChecklistItem, m.TaskNote):
        declare(model, via=('task',))
    for model in (m.TaskSeriesAssignee, m.TaskSeriesChecklistItem):
        declare(model, via=('series',))
