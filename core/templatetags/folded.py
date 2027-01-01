"""What a page the server draws folds on a phone (core/folded.py), in either look from one template.

`{% folded_filters %}` … `{% endfolded_filters %}` stands around a list's filter form, or inside it after the search, which stays
outside: the button is put at the head of the form's controls, named after what they say themselves. Around something without
a filter it changes nothing, so the shared list page (templates/crud/list.html) has it around every tab's.

`{% folded_intro %}` … `{% endfolded_intro %}` stands around a page's help: each long `panel-help` paragraph in it gets the
button that shows the whole of it. One with a link in it is left whole: a link out of sight would still take the focus.

`{% parted_intro %}` … `{% endparted_intro %}` stands around what a form of the server's says before its boxes: of each long
paragraph the first sentence stands and the rest is behind "More about this", as under a field (core/asking.py)."""
import re

from django import template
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
