"""The research collaborator as data (core.roles: a starting point for Company › Administration › Roles, never made on
migrate, a role that exists kept as it is), made by `manage.py experiments_roles` or chosen on the Roles page. An outside
researcher is an ordinary account the platform admin makes (there are no guest accounts: owner decision of 23.11.2026); the
admin gives it this role, and an experiment's lead adds the person to the experiment's team or shares a part of it with
them (experiments.sealing).

- Research collaborator: Experiments: read, nothing else. The person sees the Research menu and the experiments they are
  in the team of, hold a share of, or that are open; no farm page, no list of the farm's records, no other area. The
  experiment's own pages show the figures of its tanks without the farm's rights (owner decision F-168)."""
from django.utils.translation import gettext_lazy as _, gettext_noop

from core import roles
from core.roles import Preset

COLLABORATOR = gettext_noop('Research collaborator')
RIGHTS = ('experiments.view_experiment',)
PRESETS = (
    Preset(COLLABORATOR, RIGHTS,
           can=_('Reads the experiments they are in the team of, that are shared with them or that are open, with the farm '
                 'figures of those experiments’ own tanks.'),
           cannot=_('Cannot change an experiment. It opens no page of the farm.')),
)


def create(language='en'):
    """Makes the Research collaborator role, named in `language`, when no role has that name. Returns (name, created)."""
    return roles.create(PRESETS, language)[0]
