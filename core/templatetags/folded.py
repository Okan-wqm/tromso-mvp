"""What a page the server draws folds on a phone (core/folded.py), in either look from one template.

`{% folded_filters %}` … `{% endfolded_filters %}` stands around a list's filter form, or inside it after the search, which stays
outside: the button is put at the head of the form's controls, named after what they say themselves. Around something without
a filter it changes nothing, so the shared list page (templates/crud/list.html) has it around every tab's.

`{% list_bar often="site assignee" count=counted %}` … `{% endlist_bar %}` stands around the whole form of a list the server draws in the
new look and makes it the one toolbar every list has (templates/ui/_toolbar.html; the islands' is ListPage.tsx ListToolbar): the
search, the filters used most in its line (`often`, their names; none: the rule of core.folded.often), the others behind "Filters (n)", what is
in force as chips, and how many there are (`count`: core.listprops.counted). `sort`: the phone's choice of what to sort by
(core.query.Sorting.choice), whose heads are `{% sort_head sorting "due" label %}`; `beside`: a template drawn before the form, the
week a page is of. `{% row_actions actions name own %}` is what a row can do. In the form each filter is a <label> around a <span> with
its name and its control; its buttons are the toolbar's.

`{% folded_intro %}` … `{% endfolded_intro %}` stands around a page's help: each long `panel-help` paragraph in it gets the
button that shows the whole of it. One with a link in it is left whole: a link out of sight would still take the focus.

`{% parted_intro %}` … `{% endparted_intro %}` stands around what a form of the server's says before its boxes: of each long
paragraph the first sentence stands and the rest is behind "More about this", as under a field (core/asking.py)."""
import re

from django import template
from django.http import QueryDict
from django.template.base import token_kwargs
from django.template.loader import render_to_string
from django.utils.html import strip_tags
from django.utils.safestring import mark_safe

from core import asking, folded

register = template.Library()

FORM = re.compile(r'\s*(?:<form\b[^>]*>)?')
HELP = re.compile(r'<p class="panel-help">(?:(?!</p>|<a\b).)*</p>', re.DOTALL)

PLAIN = re.compile(r'<p class="panel-help">[^<]*</p>')          # words only: no markup in it is ever cut in two


class FiltersNode(template.Node):
    def __init__(self, nodelist):
        self.nodelist = nodelist

    def render(self, context):
        body = self.nodelist.render(context)
        request = context.get('request')        # none where a part of a page is drawn alone (core/layout_pages.py)
        button = folded.filters(folded.read(body), request.GET if request else {})
        if button is None:
            return body
        at = FORM.match(body).end()
        return mark_safe(body[:at] + render_to_string('ui/_folded_filters.html', button) + body[at:])


BOX = re.compile(r'<label\b(?![^>]*\bfor=)(?P<said>[^>]*)>(?P<held>.*?)</label>', re.DOTALL)
WHOLE = re.compile(r'\s*(?P<form><form\b[^>]*>)(?P<held>.*)</form>\s*', re.DOTALL)


class ListBarNode(template.Node):
    def __init__(self, nodelist, said):
        self.nodelist, self.said = nodelist, said

    def render(self, context):
        said = {key: value.resolve(context) for key, value in self.said.items()}
        form = WHOLE.fullmatch(self.nodelist.render(context))
        boxes, named = list(BOX.finditer(form['held'])), (said.get('often') or '').split()
        filters = [folded.read(box[0])[0] for box in boxes]
        filters = folded.often([{**each, 'often': each['name'] in named} if named else each for each in filters])
        request = context.get('request')        # none where a part of a page is drawn alone (core/layout_pages.py)
        drawn = [mark_safe(f'<label{box["said"]}{" data-often" if each["often"] else ""}>{box["held"]}</label>')
                 for box, each in zip(boxes, filters, strict=True)]
        return render_to_string('ui/_toolbar.html', {
            'form': mark_safe(form['form']), 'lead': mark_safe(BOX.sub('', form['held']).strip()),
            'first': [box for box, each in zip(drawn, filters, strict=True) if each['often']],
            'rest': [box for box, each in zip(drawn, filters, strict=True) if not each['often']],
            'fold': folded.toolbar(filters, request.GET if request else QueryDict(), folded.read_search(form['held'])),
            'beside': context.template.engine.get_template(said['beside']).render(context) if said.get('beside') else '',
            'sort': said.get('sort'), 'count': said.get('count')})


class IntroNode(template.Node):
    def __init__(self, nodelist):
        self.nodelist = nodelist

    def render(self, context):
        def cut(found):
            words = folded.intro(' '.join(strip_tags(found[0]).split()))
            return found[0] + (render_to_string('ui/_folded_intro.html', words) if words else '')
        return mark_safe(HELP.sub(cut, self.nodelist.render(context)))


class PartedNode(template.Node):
    def __init__(self, nodelist):
        self.nodelist = nodelist

    def render(self, context):
        def part(found):
            hint, rest = asking.parted(' '.join(strip_tags(found[0]).split()))
            return render_to_string('ui/_parted_intro.html', {'hint': mark_safe(hint), 'rest': mark_safe(rest)}) if rest else found[0]
        return mark_safe(PLAIN.sub(part, self.nodelist.render(context)))


def _around(node, end):
    def compiled(parser, token):
        nodelist = parser.parse((end,))
        parser.delete_first_token()
        return node(nodelist)
    return compiled


register.tag('folded_filters', _around(FiltersNode, 'endfolded_filters'))
register.tag('folded_intro', _around(IntroNode, 'endfolded_intro'))
register.tag('parted_intro', _around(PartedNode, 'endparted_intro'))


@register.inclusion_tag('ui/_sort_head.html')
def sort_head(sorting, key, label, num=False, wide=False, later=False):
    return {'label': label, 'num': num, 'wide': wide, 'later': later, 'sort': sorting.head(key) if sorting else None}


@register.inclusion_tag('ui/_row_actions.html', takes_context=True)
def row_actions(context, actions, name, own):
    """What a row can do (core.listprops.link and post), as the islands' rows show it (ListPage.tsx RowActions): the first that is labelled
    with its word, the others in one menu, what deletes last. `own`: what tells the row's menu from the page's others."""
    first = next((each for each in actions if each.get('labelled') and not each.get('danger')), None)
    rest = [each for each in actions if each is not first]
    return {'first': first, 'name': name, 'id': f'more-{own}', 'csrf_token': context.get('csrf_token'),
            'rest': sorted(rest, key=lambda each: bool(each.get('danger')))}


@register.tag
def list_bar(parser, token):
    said = token_kwargs(token.split_contents()[1:], parser)
    nodelist = parser.parse(('endlist_bar',))
    parser.delete_first_token()
    return ListBarNode(nodelist, said)
