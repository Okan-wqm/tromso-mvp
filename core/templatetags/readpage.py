"""The parts of a page that is read, not filled in (COVERAGE.md C4), in either look from one template: a tab's read page
(templates/crud/detail.html and the tab's own template), an alarm, a document's text, Platform settings.

`{% plate title span=6 %}` … `{% endplate %}` is one part of it. In the classic look it is the part it always was: a
`detail-section` with its title as a `section-title` heading. In the new look (`UI_NEXT`) it is a plate of the page's
`ui-plates` grid (docs/design/system/README.md, "The new look"): its title in the plate's head, what it holds in its
body, `span` columns of twelve (6: two plates side by side from 1100 px, the read page's default; 12: the whole width,
for a table or figures). A part without a title has no head. `paper=False`: a part to act in, not to read (a form), is left
off a printed page.

`{% notice tone %}` … `{% endnotice %}` is a sentence that must stay in sight: in the new look a `ui-notice` of its tone
(critical, warning, info) with the tone's glyph, in the classic look the `notice` it was (`as="p"` when it was a
paragraph). Both say what they hold word for word, so core.pagesays holds the new page to the old one. A page's own warnings over its
work are `{% notices list %}` and what explains it `{% how text %}`, at its foot (core.listprops, `over` and `explained`)."""
from itertools import count

from django import template
from django.template.loader import render_to_string
from django.utils.html import format_html

from core import listprops

register = template.Library()

SPANS = {'4', '6', '8', '12'}
# a tone: (the classic notice's class, the new look's glyph)
TONES = {'critical': ('notice notice-error', 'octagon'), 'warning': ('notice notice-warning', 'alert'),
         'info': ('notice', 'info')}
ELEMENTS = {'div', 'p'}


def _next(context):
    return bool(context.get('UI_NEXT'))


def _options(parser, bits, tag):
    """The tag's first word (an expression, or None) and its name=value options, each an expression."""
    first, options = None, {}
    for bit in bits:
        if '=' in bit:
            name, value = bit.split('=', 1)
            options[name] = parser.compile_filter(value)
        elif first is None:
            first = parser.compile_filter(bit)
        else:
            raise template.TemplateSyntaxError(f'{tag} takes one word and name=value options: {bit!r}')
    return first, options


class PlateNode(template.Node):
    def __init__(self, title, options, body):
        self.title, self.options, self.body = title, options, body

    def render(self, context):
        title = self.title.resolve(context) if self.title is not None else ''
        body = self.body.render(context)
        paper = self.options['paper'].resolve(context) if 'paper' in self.options else True
        screen = '' if paper else ' ui-screen-only'
        if not _next(context):
            head = format_html('<h2 class="section-title">{}</h2>', title) if title else ''
            return format_html('<section class="detail-section{}">{}{}</section>', screen, head, body)
        span = str(self.options['span'].resolve(context)) if 'span' in self.options else '6'
        if span not in SPANS:
            raise template.TemplateSyntaxError(f'a plate spans 4, 6, 8 or 12 columns, not {span!r}')
        if not title:
            return format_html('<section class="ui-plate{}" data-span="{}"><div class="ui-plate-body">{}</div></section>',
                               screen, span, body)
        # one count for the whole page: an included template's render context is a dict of its own, its root is shared
        numbers = context.render_context.dicts[0].setdefault('readpage_plates', count(1))
        anchor = f'plate-{next(numbers)}'
        return format_html('<section class="ui-plate{}" data-span="{}" aria-labelledby="{}"><div class="ui-plate-head">'
                           '<h2 id="{}">{}</h2></div><div class="ui-plate-body">{}</div></section>',
                           screen, span, anchor, anchor, title, body)


@register.tag
def plate(parser, token):
    title, options = _options(parser, token.split_contents()[1:], 'plate')
    unknown = set(options) - {'span', 'paper'}
    if unknown:
        raise template.TemplateSyntaxError(f'plate has no option {", ".join(sorted(unknown))}')
    body = parser.parse(('endplate',))
    parser.delete_first_token()
    return PlateNode(title, options, body)


class NoticeNode(template.Node):
    def __init__(self, tone, options, body):
        self.tone, self.options, self.body = tone, options, body

    def render(self, context):
        tone = self.tone.resolve(context)
        if tone not in TONES:
            raise template.TemplateSyntaxError(f'no notice tone {tone!r}')
        classic, glyph = TONES[tone]
        role = self.options['role'].resolve(context) if 'role' in self.options else ''
        role = format_html(' role="{}"', role) if role else ''
        body = self.body.render(context)
        if not _next(context):
            element = self.options['as'].resolve(context) if 'as' in self.options else 'div'
            if element not in ELEMENTS:
                raise template.TemplateSyntaxError(f'a classic notice is a div or a p, not {element!r}')
            return format_html('<{} class="{}"{}>{}</{}>', element, classic, role, body, element)
        icon = render_to_string('icons/_icon.html', {'name': glyph})
        # an info notice is the pattern's plain one (ds.css's .ui-notice without a tone)
        toned = format_html(' data-tone="{}"', tone) if tone != 'info' else ''
        return format_html('<div class="ui-notice"{}{}>{}<div class="ui-notice-body">{}</div></div>', toned, role, icon,
                           body)


@register.tag
def notice(parser, token):
    tone, options = _options(parser, token.split_contents()[1:], 'notice')
    unknown = set(options) - {'role', 'as'}
    if tone is None or unknown:
        raise template.TemplateSyntaxError('notice takes a tone and the options role= and as=')
    body = parser.parse(('endnotice',))
    parser.delete_first_token()
    return NoticeNode(tone, options, body)


@register.inclusion_tag('ui/_notices.html')
def notices(said, most=listprops.IN_SIGHT):
    """`{% notices list %}`: what needs a person today, over the page's work: notices of core.listprops.notice, in any order."""
    found = listprops.over(said or (), most)
    more = found['noticesMore']
    after = more['after'] if more else len(found['notices'])
    return {'shown': found['notices'][:after], 'behind': found['notices'][after:], 'more': more}


@register.filter
def titled(title, text):
    """`{% how title|titled:text %}`: a part of the explanation under the name of what it explains."""
    return title, text


@register.inclusion_tag('ui/_how.html')
def how(*parts, figures=True):
    """`{% how words %}`: what explains the table or plate it stands under: each part a text, a (title, text), or a part of
    core.listprops.how; lists of them are taken apart. `figures=False`: what the page is for, not how a figure is worked out."""
    said = []
    for part in parts:
        for each in part if isinstance(part, list) else [part]:
            title, text = each if isinstance(each, tuple) else ('', each)
            said.append(each if isinstance(each, dict) else listprops.how(text, title, figures))
    return {'how': listprops.explained((), said)}
