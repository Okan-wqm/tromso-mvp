#!/usr/bin/env python3
"""Whether every place of the proxy that asks the web server keeps account of the bodies it takes in, read from the
configuration as nginx itself has it (`nginx -T` on standard input: deploy/ci/stack.sh smoke; core.tests_deploy gives it the
templates). A body waits in a space of a fixed size, and one address may never fill it. So for each location with a proxy_pass
(or another ..._pass):

- a request that is no GET or HEAD, whatever its method, counts (limit_conn, by a key that is never empty for one);
- a GET or HEAD that says it brings a body is refused;
- every other GET or HEAD goes on, before anything else is done, from a named place that takes no body worth keeping (no
  more than nginx holds in memory), and that asks whatever the location asks of who may come (allow, deny, auth): the
  location's own rules are not reached.

A location that takes no body worth keeping itself is in order as it is. Prints a line per location; exit 1 when one is not in
order. Standard library only."""
import fnmatch
import posixpath
import re
import sys

TOKEN = re.compile(r'''\s+|\#[^\n]*|(?P<quoted>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|(?P<mark>[{};])'''
                   r'''|(?P<word>(?:\$\{\w+\}|\\.|[^\s{};\\])+)''', re.S)
METHODS = ('GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS', 'PROPFIND', 'ANYTHING')
WHO = ('allow', 'deny', 'satisfy', 'auth_basic', 'auth_basic_user_file', 'auth_request')
UNITS = {'': 1, 'k': 1024, 'm': 1024 ** 2, 'g': 1024 ** 3}
DEFAULTS = {'client_max_body_size': '1m', 'client_body_buffer_size': '16k'}


def parse(text):
    """[(words, None or the block's own list)] of one file."""
    stack, words, at = [[]], [], 0
    while at < len(text):
        found = TOKEN.match(text, at)
        if not found:
            raise ValueError(f'not read: {text[at:at + 40]!r}')
        at = found.end()
        if found['quoted']:
            words.append(found['quoted'][1:-1])
        elif found['word']:
            words.append(found['word'])
        elif found['mark'] == ';':
            stack[-1].append((words, None))
            words = []
        elif found['mark'] == '{':
            block = []
            stack[-1].append((words, block))
            stack.append(block)
            words = []
        elif found['mark']:
            stack.pop()
    return stack[0]


def whole(files, block):
    """The block with what it includes in place, at every depth."""
    done = []
    for words, inner in block:
        if words[0] == 'include':
            path = posixpath.join('/etc/nginx', words[1])
            for name in sorted(files):
                if fnmatch.fnmatchcase(name, path):
                    done += whole(files, files[name])
        else:
            done.append((words, None if inner is None else whole(files, inner)))
    return done


def read(dump):
    """`nginx -T`: the main file with every other in its place."""
    parts = re.split(r'(?m)^# configuration file (\S+):$', dump)
    files = {name: parse(text) for name, text in zip(parts[1::2], parts[2::2])}
    return whole(files, files[parts[1]])


def values(block, name):
    return [words[1:] for words, _inner in block if words[0] == name]


def asks(block):
    """Whether the location sends its requests on, in an `if` of its own too."""
    return any(words[0].endswith('_pass') or words[0] in ('if', 'limit_except') and asks(inner) for words, inner in block)


def size(text):
    number, unit = re.fullmatch(r'(\d+)([kmg]?)', text.lower()).groups()
    return int(number) * UNITS[unit]


class Server:
    def __init__(self, http, block):
        self.http, self.block = http, block
        self.maps = {words[2]: (words[1], [w for w, _ in inner]) for words, inner in http if words[0] == 'map'}
        self.places = list(self.locations(block))

    def locations(self, block, around=()):
        for words, inner in block:
            if words[0] == 'location':
                yield words[1:], inner, (*around, inner)
                yield from self.locations(inner, (*around, inner))

    def inherited(self, levels, name):
        """What is in force: the innermost level that says it."""
        for block in (*reversed(levels), self.block, self.http):
            if values(block, name):
                return values(block, name)
        return [[DEFAULTS[name]]] if name in DEFAULTS else []

    def said(self, text, asked):
        """The text with its variables, for a request {variable: value}: a map is worked out as nginx does, the first regex wins."""
        def value(found):
            name = '$' + (found[1] or found[2])
            if name not in self.maps:
                return asked.get(name, 'something')
            source, rows = self.maps[name]
            source, result = self.said(source, asked), ''
            for key, answer in rows:
                if key == 'default':
                    result = answer
            for key, answer in rows:
                if key == source or (key.startswith('~') and re.search(key.lstrip('~*').replace('(?<', '(?P<'), source)):
                    return self.said(answer, asked)
            return self.said(result, asked)
        return re.sub(r'\$(?:\{(\w+)\}|(\w+))', value, text)

    def answers(self, block, asked):
        """What the block's own `if ... return` answers this request, or None."""
        for words, inner in block:
            if words[0] == 'if' and len(inner) == 1 and inner[0][0][0] == 'return':
                left, _equals, right = ' '.join(words[1:]).strip('()').partition(' = ')
                if ' ' not in left and (self.said(left, asked) == right if right else self.said(left, asked) not in ('', '0')):
                    return inner[0][0][1]
        return None

    def keeps_nothing(self, levels):
        most = size(self.inherited(levels, 'client_max_body_size')[0][0])
        return 0 < most <= size(self.inherited(levels, 'client_body_buffer_size')[0][0])

    def wrong(self, levels):
        """What is not in order about one location that asks the web server."""
        if self.keeps_nothing(levels):
            return
        zones = {words[1].split(':')[0].removeprefix('zone='): words[0] for words in values(self.http, 'limit_conn_zone')}
        keys = [zones[zone] for zone, _most in self.inherited(levels, 'limit_conn')]
        for method in METHODS:
            for length in ('', '5'):
                asked = {'$request_method': method, '$content_length': length, '$http_transfer_encoding': ''}
                if method not in ('GET', 'HEAD'):
                    if not any(self.said(key, asked) for key in keys):
                        yield f'{method} is not counted'
                elif length:
                    if self.answers(self.block, asked) is None:
                        yield f'{method} that brings a body is not refused'
                else:
                    yield from (f'{method} {fault}' for fault in self.goes_on(levels, asked))

    def goes_on(self, levels, asked):
        if self.answers(self.block, asked) is not None:
            yield 'is refused though it brings no body'
            return
        status = self.answers(levels[-1], asked)
        target = next((words[-1] for words in values(levels[-1], 'error_page') if status in words[:-1]), None)
        if target is None:
            yield 'stays where bodies have room'
            return
        leaves = next(at for at, (words, _inner) in enumerate(levels[-1]) if words[0] == 'if')
        for block in (self.block, levels[-1][:leaves]):         # what is set after it has left is never read
            asked = {**asked, **{name: value for name, value in values(block, 'set')}}
        place = next((around for name, _inner, around in self.places if name == [self.said(target, asked)]), None)
        if place is None:
            yield f'goes on to {self.said(target, asked)}, which is not there'
        elif not self.keeps_nothing(place):
            yield 'goes on to a place where bodies have room'
        elif any(self.inherited(levels, name) != self.inherited(place, name) for name in WHO):
            yield 'goes on without what the location asks of who may come'


def problems(dump):
    """{location: [what is not in order]} of every location that asks the web server."""
    http = next(inner for words, inner in read(dump) if words[0] == 'http')
    found = {}
    for words, block in http:
        if words[0] == 'server':
            server = Server(http, block)
            for name, inner, around in server.places:
                if asks(inner):
                    found[' '.join(name)] = list(server.wrong(around))
    return found


def main():
    found = problems(sys.stdin.read())
    for name, faults in found.items():
        print(f'FAIL  {name}: {"; ".join(faults)}' if faults else f'ok    {name}: every body is counted or refused')
    if not found:
        print('FAIL  no location asks the web server')
    return 1 if not found or any(found.values()) else 0


if __name__ == '__main__':
    sys.exit(main())
