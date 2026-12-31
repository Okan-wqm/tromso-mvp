#!/usr/bin/env python3
"""The production stack's HTTPS smoke test (deploy/ci/stack.sh smoke), from outside the stack as a browser sees it:

1. plain HTTP is sent to https;
2. the sign-in page answers over TLS with HSTS, the Content-Security-Policy (style-src 'self'), nosniff, DENY framing and
   a Secure CSRF cookie;
3. a static file under its hashed name is kept for a year (immutable), the same file under its plain name is not; the
   sign-in page answers in every language of the program, as the first page does once signed in (5);
4. a TLS handshake for another host name is refused;
5. the first admin signs in (CSRF over https, a Secure HttpOnly session cookie), and every page linked from the home
   page and from those pages answers without a server error, in one look (a link between the looks is not followed);
6. Django's admin is refused from outside its allowed range; submitting the sign-in, password change and reset
   forms is rate limited per client (429), reading them is not; a path with a dot segment is refused. The words sent
   here in queries and as the page before (LEFT_OUT) must be in no log: stack.sh looks for them after this;
7. forms and uploads that are begun and not finished hold no thread of the web server: more of them than it has threads, and
   the sign-in page answers; past its share of them an address is told so (429, in words). A request that only reads and
   brings a body all the same is refused, wherever it goes, and one that brings none is answered as ever;
8. a file of the library goes in through its form and comes out whole, with the application's headers, a part of it by Range
   and nothing when the browser has it already; without a session it does not. The proxy's own address of the uploads
   answers nobody: stack.sh asks for the very file there after this.
Exit 1 on the first failure. Standard library only."""
import argparse
import http.client
import http.cookiejar
import re
import socket
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

failures = []
LEFT_OUT = 'smoke-words-no-log-keeps'
LANGUAGES = ('en', 'nb', 'tr')


def check(condition, what):
    print(('ok    ' if condition else 'FAIL  ') + what)
    if not condition:
        failures.append(what)


class Keep(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None                         # a redirect is a result to look at, not to follow


def unfinished_uploads(host, context, get):
    """Section 7: a phone that lost its link in the middle of an upload, many times over."""
    def begin(path):
        connection = context.wrap_socket(socket.create_connection((host, 443), timeout=10), server_hostname=host)
        connection.sendall((f'POST {path} HTTP/1.1\r\nHost: {host}\r\nContent-Type: application/x-www-form-urlencoded\r\n'
                            'Content-Length: 1000000\r\n\r\ntitle=').encode())
        return connection

    def answer(connection):
        connection.settimeout(2)
        try:
            return connection.recv(4096).decode('utf-8', 'replace')
        except TimeoutError:
            return ''                       # the proxy waits for the rest

    for path, allowed in (('/knowledge/library/new/', 4), ('/tasks/new/', 20)):
        begun = [begin(path) for _ in range(allowed + 4)]
        try:
            answers = [answer(connection) for connection in begun]
            refused = [text for text in answers if text.startswith('HTTP/1.1 429')]
            check(answers.count('') == allowed and len(refused) == 4 and all('<h1>' in text for text in refused),
                  f'{path}: of {len(begun)} begun and not finished {allowed} are waited for, 4 are refused in words '
                  f'({answers.count("")} and {len(refused)})')
            started = time.monotonic()
            status = get(f'https://{host}/accounts/login/')[0]
            took = time.monotonic() - started
            check(status == 200 and took < 10, f'the sign-in page answers meanwhile ({status} in {took:.1f} s)')
        finally:
            for connection in begun:
                connection.close()


def reading_with_a_body(host, context):
    """Section 7: no page reads the body of a GET or a HEAD, so none is taken in (deploy/ci/proxy_bodies.py)."""
    def status(method, path, body, **headers):
        connection = http.client.HTTPSConnection(host, context=context, timeout=30)
        try:
            connection.request(method, path, body=body, headers=headers, encode_chunked='Transfer-Encoding' in headers)
            return connection.getresponse().status
        finally:
            connection.close()

    for path in ('/', '/accounts/login/', '/knowledge/library/', '/admin/'):
        plain = {method: status(method, path, None) for method in ('GET', 'HEAD')}
        for method, usual in plain.items():
            found = (status(method, path, b'x' * 2000), status(method, path, iter([b'x' * 2000]), **{'Transfer-Encoding': 'chunked'}),
                     status(method, path, iter([]), **{'Transfer-Encoding': 'chunked'}))
            wanted = (413, 403 if path == '/admin/' else 413, usual)
            check(usual in (200, 302, 403) and found == wanted,
                  f'{method} {path}: {usual}; with a body {found[0]} and {found[1]}, with an empty one {found[2]}')


def library_file(base, get, token, stranger):
    """Section 8: the proxy sends what the application names (core/sendfile.py). `stranger`: an opener without the session."""
    text = '%PDF-1.4\n' + 'smoke test\n' * 5000 + '%%EOF\n'
    fields = {'csrfmiddlewaretoken': token, 'title': 'Smoke test file', 'language': '', 'year': ''}
    body = ''.join(f'--smoke\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
                   for name, value in fields.items())
    body += ('--smoke\r\nContent-Disposition: form-data; name="file"; filename="smoke.pdf"\r\n'
             f'Content-Type: application/pdf\r\n\r\n{text}\r\n--smoke--\r\n')
    form = f'{base}/knowledge/library/new/'
    status = get(form, body.encode(), {'Referer': form, 'Content-Type': 'multipart/form-data; boundary=smoke'})[0]
    check(status == 302, f'a PDF is saved in the library ({status})')
    found = re.search(r'/knowledge/library/[0-9a-f-]{36}/', get(f'{base}/knowledge/library/?q=Smoke+test+file')[2])
    check(found is not None, 'the library lists it')
    if not found:
        return
    address = f'{base}{found.group(0)}file/'
    status, headers, sent = get(address)
    check(status == 200 and sent == text, f'its file comes out whole ({status}, {len(sent)} of {len(text)} bytes)')
    for name, wanted in (('Content-Type', 'application/pdf'), ('Content-Disposition', 'inline; filename="smoke.pdf"'),
                         ('Cache-Control', 'private, no-cache'), ('X-Content-Type-Options', 'nosniff'),
                         ('X-Frame-Options', 'DENY')):
        check(headers.get(name) == wanted, f'{name}: {headers.get(name)}')
    for name in ('Content-Security-Policy', 'Strict-Transport-Security', 'Referrer-Policy', 'Vary'):
        check(bool(headers.get(name)), f'{name}: {headers.get(name)}')
    check('X-Accel-Redirect' not in headers, 'where it is stored is not told')
    tag = headers.get('ETag') or ''
    status, headers, rest = get(address, None, {'Range': 'bytes=20000-', 'If-Range': tag})
    check(status == 206 and rest == text[20000:],
          f'the rest of it after a lost link ({status}, {headers.get("Content-Range")})')
    check(get(address, None, {'If-None-Match': tag})[0] == 304, 'opened again it is not sent again')
    status = get(address, None, {'Range': 'bytes=0-4'}, stranger)[0]
    check(status == 302, f'without a session it is not sent, nor a part of it ({status})')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--host', required=True)
    parser.add_argument('--ca', required=True)
    parser.add_argument('--user', required=True)
    parser.add_argument('--password-file', required=True)
    parser.add_argument('--max-pages', type=int, default=250)
    options = parser.parse_args()
    base = f'https://{options.host}'
    context = ssl.create_default_context(cafile=options.ca)
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=context),
                                         urllib.request.HTTPCookieProcessor(jar), Keep())

    def get(url, data=None, headers=None, opener=opener):
        request = urllib.request.Request(url, data=data, headers=headers or {})
        try:
            with opener.open(request, timeout=60) as response:
                return response.status, response.headers, response.read().decode('utf-8', 'replace')
        except urllib.error.HTTPError as error:
            return error.code, error.headers, error.read().decode('utf-8', 'replace')

    print('== 1. http to https')
    status, headers, _ = get(f'http://{options.host}/accounts/login/')
    check(status == 301 and headers.get('Location') == f'{base}/accounts/login/',
          f'http answers 301 to https ({status} {headers.get("Location")})')

    print('== 2. the sign-in page and its headers')
    status, headers, page = get(f'{base}/accounts/login/')
    check(status == 200, f'the sign-in page answers 200 over TLS ({status})')
    check((headers.get('Strict-Transport-Security') or '').startswith('max-age='),
          f'HSTS: {headers.get("Strict-Transport-Security")}')
    csp = headers.get('Content-Security-Policy') or ''
    check("style-src 'self'" in csp and "script-src 'self' 'nonce-" in csp and "frame-ancestors 'none'" in csp,
          f'the Content-Security-Policy is the application\'s: {csp}')
    check(headers.get('X-Content-Type-Options') == 'nosniff', 'X-Content-Type-Options: nosniff')
    check(headers.get('X-Frame-Options') == 'DENY', 'X-Frame-Options: DENY')
    check(any(c.name == 'csrftoken' and c.secure for c in jar), 'the CSRF cookie is Secure')
    check('Server' not in headers or 'nginx/' not in headers['Server'], f'no server version: {headers.get("Server")}')

    print('== 3. static files')
    hashed = re.findall(r'(?:href|src)="(/static/[^"?]+\.[0-9a-f]{12}\.(?:css|js|svg))"', page)
    check(bool(hashed), f'the sign-in page names static files under hashed names ({len(hashed)})')
    if hashed:
        status, headers, _ = get(base + hashed[0])
        check(status == 200 and headers.get('Cache-Control') == 'public, max-age=31536000, immutable',
              f'{hashed[0]}: {status}, Cache-Control {headers.get("Cache-Control")}')
        plain = re.sub(r'\.[0-9a-f]{12}(\.\w+)$', r'\1', hashed[0])
        status, headers, _ = get(base + plain)
        check(status == 200 and headers.get('Cache-Control') == 'no-cache',
              f'{plain}: {status}, Cache-Control {headers.get("Cache-Control")}')
    check('/static/js/' in page or 'importmap' in page, 'the import map is on the page')
    status, _, _ = get(f'{base}/media/anything.pdf')
    check(status == 404, f'/media/ is never served by the proxy ({status})')

    for language in LANGUAGES:              # its catalog is read by the program's own user, which did not make it
        stranger = urllib.request.build_opener(urllib.request.HTTPSHandler(context=context), Keep())
        status, _, said = get(f'{base}/accounts/login/', None, {'Accept-Language': language}, stranger)
        check(status == 200 and f'<html lang="{language}"' in said, f'the sign-in page answers in {language} ({status})')

    print('== 4. another host name')
    try:
        with socket.create_connection(('127.0.0.1', 443), timeout=10) as raw:
            other = ssl.create_default_context(cafile=options.ca)
            other.check_hostname = False
            with other.wrap_socket(raw, server_hostname='another-host.invalid'):
                refused = False
    except ssl.SSLError:
        refused = True
    check(refused, 'a TLS handshake for another host name is refused')

    print('== 5. sign-in and the pages')
    password = open(options.password_file, encoding='utf-8').read().strip()
    token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page)
    check(token is not None, 'the sign-in form carries its CSRF token')
    form = urllib.parse.urlencode({'username': options.user, 'password': password,
                                   'csrfmiddlewaretoken': token.group(1) if token else ''}).encode()
    status, headers, body = get(f'{base}/accounts/login/', form,
                                {'Referer': f'{base}/accounts/login/', 'Content-Type': 'application/x-www-form-urlencoded'})
    check(status == 302, f'the admin signs in ({status} to {headers.get("Location")})')
    session = [c for c in jar if c.name == 'sessionid']
    check(bool(session) and session[0].secure
          and any(session[0].has_nonstandard_attr(name) for name in ('HttpOnly', 'httponly')),
          'the session cookie is Secure and HttpOnly')
    seen, queue, errors, statuses = set(), ['/'], [], {}
    # never a way between the looks (the user menu's ?ui=…, core.ui.switch_url): the crawl stays in the look it began in
    skip = re.compile(r'^/(static|media|admin)/|logout|/delete|/void|\.(pdf|csv|xlsx|ics|zip)$|[?&]ui=')
    while queue and len(seen) < options.max_pages:
        path = queue.pop(0)
        if path in seen:
            continue
        seen.add(path)
        status, headers, body = get(base + path)
        statuses[status] = statuses.get(status, 0) + 1
        if status >= 500:
            errors.append(f'{status} {path}')
        if status == 200 and path.count('/') <= 4 and 'text/html' in (headers.get('Content-Type') or ''):
            for link in re.findall(r'href="(/[^"#]*)"', body):
                link = link.replace('&amp;', '&')
                if not skip.search(link) and link not in seen:
                    queue.append(link)
    print(f'pages opened: {len(seen)}, answers: {dict(sorted(statuses.items()))}')
    switched = sorted(path for path in seen if re.search(r'[?&]ui=', path))
    check(not switched and not [c for c in jar if c.name == 'ui'],
          'the crawl opened no way between the looks and stayed in one (no ui cookie)'
          + (f': {switched[:3]}' if switched else ''))
    check(len(seen) >= 20, f'the crawl reached at least 20 pages ({len(seen)})')
    check(not errors, 'no page answered with a server error' + (f': {errors}' if errors else ''))
    check(statuses.get(200, 0) >= 20, f'at least 20 pages answered 200 ({statuses.get(200, 0)})')

    for language in LANGUAGES:
        status, _, said = get(f'{base}/', None, {'Accept-Language': language})
        check(status == 200 and f'<html lang="{language}"' in said, f'the first page answers in {language} ({status})')

    print("== 6. Django's admin and the rate limits")
    status, _, _ = get(f'{base}/admin/')
    check(status == 403, f'/admin/ is refused from outside PROXY_ADMIN_ALLOW ({status})')
    reads = [get(f'{base}/accounts/password_reset/')[0] for _ in range(12)]
    check(set(reads) == {200}, f'reading the reset page is not limited: {reads}')
    # submitted forms are counted (without a CSRF token Django refuses them, 403, and sends no mail)
    posts = [get(f'{base}/accounts/password_reset/', b'email=nobody%40farm.ci.invalid',
                 {'Content-Type': 'application/x-www-form-urlencoded'})[0] for _ in range(25)]
    check(429 in posts and 403 in posts, f'submitting the reset form is limited per client: {posts}')
    # the same allowance, used up just now, is the sign-in's and the password change's
    for path in ('login', 'password_change'):
        status = get(f'{base}/accounts/{path}/', b'x=1', {'Content-Type': 'application/x-www-form-urlencoded'})[0]
        check(status == 429, f'/accounts/{path}/ counts on the same allowance ({status})')

    for path in ('/x/../tasks/', '/x/%2E%2e/tasks/', '/tasks/./'):
        status = get(base + path)[0]
        check(status == 400, f'a path with a dot segment is refused ({status})')
    before = {'Referer': f'{base}/tasks/?q={LEFT_OUT}'}
    status = get(f'{base}/knowledge/library/?q={LEFT_OUT}+a/../b', None, before)[0]
    check(status == 200, f'dots in what is searched for are not ({status})')
    status = get(f'{base}/tasks/new/?q={LEFT_OUT}', b'x', {**before, 'Content-Length': '4000000'})[0]
    check(status == 413, f'a form over 3 MB is refused ({status})')

    print('== 7. uploads that are not finished')
    unfinished_uploads(options.host, context, get)
    reading_with_a_body(options.host, context)

    print('== 8. a file of the library')
    library_file(base, get, next((cookie.value for cookie in jar if cookie.name == 'csrftoken'), ''),
                 urllib.request.build_opener(urllib.request.HTTPSHandler(context=context), Keep()))

    if failures:
        print(f'smoke: {len(failures)} check(s) failed')
        sys.exit(1)
    print('smoke: every check passed')


if __name__ == '__main__':
    try:
        main()
    except (OSError, http.client.HTTPException) as error:
        print(f'smoke: {error}')
        sys.exit(1)
