# TopBar

The one line above every page: where you are, the state of the alarms, the clock, the language and the person; the page's head follows it.

- **The consumer provides** the trail (panel › group › page), the line of state (`core.ui.strip`), the current language and the person's initials and name.
- It never takes a second line on a desk. When there is no room the trail gives way first (the panel and the group, then the end of the page's name), then who is on site and the person's name; the alarms and the critical units never.
- The line of state says what is wrong before it says anything else: the alarms are not being checked, nobody's phone rings, the open alarms and the critical units. Only the first critical item is filled red. On a phone it is a line of its own under the bar, and it stays when the page scrolls.
- The EN / TR / NB switch is a segmented group; the pressed language takes `action-tint` and `action`. Under 1024 px it stands in the person's menu.
- The page head below it, on one row: the area's icon, `h1` in `font-display`, its status chips (`ui-head-status`), the actions at the right (`ui-head-actions`: `templates/ui/_head_actions.html`, one primary, more than two others behind "More"). On a phone the actions take the row under the name.
- Do not put a second primary in the head, an eyebrow over the title, or the state of the alarms in a page's body.
- Classes: `ui-topbar`, `ui-crumbs`, `ui-strip`, `ui-lang`, `ui-user`, `ui-avatar`, `ui-page`, `ui-head`.
