"""The level of a part's heading, from where the page stands. The same template is a page (its name is the `h1`) or a dialog on
the page it was opened from (its name is an `h2`: templates/modal_base.html), so a part's heading written as an `h3` skipped a
level on every page: whoever moves by headings heard a part was missing.

    {% heading "panel-title" id="plan-title" %}{{ title }}{% endheading %}        h2 on a page, h3 in a dialog
    {% heading "panel-title" id="section-" of=section.key %}…{% endheading %}     the id in two parts
    {% heading "section-title" sub=1 %}{% trans "Columns" %}{% endheading %}      a part of that part: one level down

It looks the same at every level: an `h2` of it is `as-h3` (static/css/base.css). A part that always stands under an `h2` (a
plate's table, a drawer's section) writes its own `h3`. The islands' is frontend/islands/ui/Heading.tsx."""
from django import template
from django.utils.html import format_html

from core.crud import is_modal

register = template.Library()


class HeadingNode(template.Node):
    def __init__(self, classes, options, body):
        self.classes, self.options, self.body = classes, options, body

    def render(self, context):
        base, request = context.get('base_template'), context.get('request')
        in_dialog = base == 'modal_base.html' if base else request is not None and is_modal(request)
        level = (3 if in_dialog else 2) + int(self.options['sub'].resolve(context) if 'sub' in self.options else 0)
        classes = ' '.join(filter(None, [self.classes.resolve(context), 'as-h3' if level == 2 else '']))
        name = ''.join(str(self.options[each].resolve(context)) for each in ('id', 'of') if each in self.options)
        anchor = format_html(' id="{}"', name) if name else ''
        marked = format_html(' class="{}"', classes) if classes else ''
        return format_html('<h{}{}{}>{}</h{}>', level, marked, anchor, self.body.render(context), level)


@register.tag
def heading(parser, token):
    _tag, classes, *rest = token.split_contents()
    options = dict(each.split('=', 1) for each in rest)
    if set(options) - {'id', 'of', 'sub'}:
        raise template.TemplateSyntaxError('{% heading "classes" id=… of=… sub=1 %}')
    body = parser.parse(('endheading',))
    parser.delete_first_token()
    return HeadingNode(parser.compile_filter(classes), {name: parser.compile_filter(value) for name, value in options.items()}, body)
