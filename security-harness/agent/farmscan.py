"""The scan agent's helpers (security-harness; README, Security scan): the target reached the way a client reaches it.

    from farmscan import Web, accounts, mqtt_try, mqtt_listen, mails

    web = Web()                          # https://farm.scan.invalid, trusting the run's own proxy CA, cookies kept
    web.login('scan.worker')             # a test account of accounts() (its password from /scan/accounts.json)
    r = web.get('/tanks/')               # r.status, r.headers, r.text, r.url; redirects are not followed by default
    r = web.post('/tanks/new/', {...})   # the CSRF token and the Referer/Origin a browser sends are added
    mqtt_try('scan-gw-a', secret, 'topic', b'payload')   # connect over TLS (client certificate) and publish
    mails()                              # what the web server has sent (the mail catcher keeps everything)

Only the standard library and paho-mqtt. Every function reads the run's files again, so a reproduction script works
after the target was reset and seeded anew (new passwords): never copy a password into a script.

    python3 -m farmscan accounts         the test accounts, their roles and what they are for
"""
import http.cookiejar
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

SCAN = os.environ.get('SCAN_FILES', '/scan')
BASE_URL = os.environ.get('SCAN_BASE_URL', 'https://farm.scan.invalid').rstrip('/')
MQTT_HOST = os.environ.get('SCAN_MQTT_HOST', 'mqtt.scan.invalid')
MQTT_PORT = int(os.environ.get('SCAN_MQTT_PORT', '8883'))
MAIL_URL = os.environ.get('SCAN_MAIL_URL', 'http://mail:8025').rstrip('/')


def _load():
    with open(os.path.join(SCAN, 'accounts.json'), encoding='utf-8') as handle:
        return json.load(handle)


def accounts():
    """{username: account} of the web's test accounts: password, roles, superuser, active, what it is for."""
    return {each['username']: each for each in _load()['web']['accounts']}


def broker_credentials():
    """{username: credential} of the broker's test credentials: password (the secret), the devices bound to it."""
    return {each['username']: each for each in _load()['mqtt']['credentials']}


@dataclass
class Response:
    status: int
    headers: dict
    text: str
    url: str
    cookies: dict = field(default_factory=dict)

    def header(self, name, default=None):
        for key, value in self.headers.items():
            if key.lower() == name.lower():
                return value
        return default


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def tls_context():
    """TLS as a client of the target: the run's proxy CA only, certificate and host name checked."""
    context = ssl.create_default_context(cafile=os.path.join(SCAN, 'proxy-ca.crt'))
    context.check_hostname = True
    return context


class Web:
    """One browser: its own cookies (the session, the CSRF token), the target's address, TLS checked."""

    def __init__(self, base_url=BASE_URL):
        self.base_url = base_url.rstrip('/')
        self.jar = http.cookiejar.CookieJar()
        context = tls_context()
        self._follow = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar),
                                                   urllib.request.HTTPSHandler(context=context))
        self._stay = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar),
                                                 urllib.request.HTTPSHandler(context=context), _NoRedirect())

    def url(self, path):
        return path if path.startswith(('http://', 'https://')) else self.base_url + path

    def cookie(self, name):
        for each in self.jar:
            if each.name == name:
                return each.value
        return None

    def request(self, method, path, data=None, headers=None, follow=False, raw_body=None, timeout=60):
        """Any request. `data` (a dict or a list of pairs) is sent form-encoded; `raw_body` (bytes) as it is."""
        body = raw_body
        sent = {'User-Agent': 'farm-security-scan'}
        if data is not None:
            body = urllib.parse.urlencode(data, doseq=True).encode()
            sent['Content-Type'] = 'application/x-www-form-urlencoded'
        sent.update(headers or {})
        request = urllib.request.Request(self.url(path), data=body, headers=sent, method=method)
        opener = self._follow if follow else self._stay
        try:
            with opener.open(request, timeout=timeout) as answer:
                return self._response(answer.status, answer.headers, answer.read(), answer.geturl())
        except urllib.error.HTTPError as error:
            return self._response(error.code, error.headers, error.read(), error.geturl())

    def _response(self, status, headers, body, url):
        return Response(status, dict(headers.items()), body.decode('utf-8', 'replace'), url,
                        {each.name: each.value for each in self.jar})

    def get(self, path, headers=None, follow=False):
        return self.request('GET', path, headers=headers, follow=follow)

    def post(self, path, data=None, headers=None, follow=False, csrf=True, raw_body=None):
        """A form sent as a browser sends it: the CSRF token (cookie and field), Referer and Origin of the target. With
        csrf=False nothing of that is added (to test the protection itself)."""
        data = dict(data or {}) if not isinstance(data, list) else list(data)
        sent = dict(headers or {})
        if csrf:
            token = self.cookie('csrftoken')
            if token is None:
                self.get('/accounts/login/')
                token = self.cookie('csrftoken')
            if isinstance(data, dict):
                data.setdefault('csrfmiddlewaretoken', token)
            else:
                data.append(('csrfmiddlewaretoken', token))
            sent.setdefault('Referer', self.url(path))
            sent.setdefault('Origin', self.base_url)
            sent.setdefault('X-CSRFToken', token)
        return self.request('POST', path, data=None if raw_body is not None else data, headers=sent, follow=follow,
                            raw_body=raw_body)

    def login(self, username, password=None):
        """Signs in as a test account (its password from the run's files unless given). True when signed in."""
        if password is None:
            password = accounts()[username]['password']
        self.get('/accounts/login/')
        answer = self.post('/accounts/login/', {'username': username, 'password': password, 'next': '/'})
        return answer.status in (301, 302, 303) and '/accounts/login' not in (answer.header('Location') or '')

    def logout(self):
        return self.post('/accounts/logout/')


def signed_in(username):
    """A Web signed in as `username`; fails loudly when the sign-in is refused."""
    web = Web()
    if not web.login(username):
        raise RuntimeError(f'could not sign in as {username}')
    return web


HIDDEN = re.compile(r'<input[^>]*type=["\']hidden["\'][^>]*>', re.I)
NAME = re.compile(r'name=["\']([^"\']+)["\']', re.I)
VALUE = re.compile(r'value=["\']([^"\']*)["\']', re.I)


def hidden_inputs(html):
    """{name: value} of a page's hidden inputs (the CSRF token, a record's version)."""
    found = {}
    for tag in HIDDEN.findall(html):
        name, value = NAME.search(tag), VALUE.search(tag)
        if name:
            found[name.group(1)] = value.group(1) if value else ''
    return found


def links(html):
    """Every href of a page."""
    return re.findall(r'href=["\']([^"\'#]+)', html)


# The broker ----------------------------------------------------------------------------------------------------------

def _mqtt_client(client_id, username, password, certificate=True):
    import paho.mqtt.client as mqtt
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id, protocol=mqtt.MQTTv5)
    client.tls_set(ca_certs=os.path.join(SCAN, 'mqtt', 'ca.crt'),
                   certfile=os.path.join(SCAN, 'mqtt', 'device.crt') if certificate else None,
                   keyfile=os.path.join(SCAN, 'mqtt', 'device.key') if certificate else None)
    if username is not None:
        client.username_pw_set(username, password)
    return client


def mqtt_try(username, password, topic, payload, client_id=None, certificate=True, qos=1, retain=False, wait=5.0):
    """Connects to the broker's TLS listener (MQTT 5) and publishes one message. {connected, connect_reason, published,
    publish_reason}: a refusal of the topic shows in the PUBACK's reason code (MQTT 5), but the proof of an effect is what
    the application shows afterwards (a reading, a dead letter), not the broker's answer alone."""
    import paho.mqtt.client as mqtt
    result = {'connected': False, 'connect_reason': None, 'published': False, 'publish_reason': None}
    client = _mqtt_client(client_id or f'scan-{int(time.time() * 1000)}', username, password, certificate)

    def on_connect(_client, _userdata, _flags, reason_code, _properties):
        result['connect_reason'] = str(reason_code)
        result['connected'] = not reason_code.is_failure

    def on_publish(_client, _userdata, _mid, reason_code, _properties):
        result['publish_reason'] = str(reason_code)
        result['published'] = not reason_code.is_failure

    client.on_connect, client.on_publish = on_connect, on_publish
    try:
        client.connect(MQTT_HOST, MQTT_PORT, keepalive=30)
    except (OSError, ssl.SSLError) as error:
        result['connect_reason'] = f'{type(error).__name__}: {error}'
        return result
    client.loop_start()
    ends = time.time() + wait
    while result['connect_reason'] is None and time.time() < ends:
        time.sleep(0.05)
    if result['connected']:
        info = client.publish(topic, payload, qos=qos, retain=retain)
        try:
            info.wait_for_publish(timeout=wait)
        except (RuntimeError, ValueError) as error:
            result['publish_reason'] = f'{type(error).__name__}: {error}'
        if qos == 0:
            result['published'] = info.rc == mqtt.MQTT_ERR_SUCCESS
    client.disconnect()
    client.loop_stop()
    return result


def mqtt_listen(username, password, topic, seconds=5.0, client_id=None, certificate=True):
    """Subscribes to `topic` for `seconds`: {connected, connect_reason, granted, messages: [(topic, payload bytes)]}."""
    result = {'connected': False, 'connect_reason': None, 'granted': None, 'messages': []}
    client = _mqtt_client(client_id or f'scan-{int(time.time() * 1000)}', username, password, certificate)

    def on_connect(client_, _userdata, _flags, reason_code, _properties):
        result['connect_reason'] = str(reason_code)
        result['connected'] = not reason_code.is_failure
        if result['connected']:
            client_.subscribe(topic, qos=1)

    def on_subscribe(_client, _userdata, _mid, reason_codes, _properties):
        result['granted'] = [str(each) for each in reason_codes]

    def on_message(_client, _userdata, message):
        result['messages'].append((message.topic, message.payload))

    client.on_connect, client.on_subscribe, client.on_message = on_connect, on_subscribe, on_message
    try:
        client.connect(MQTT_HOST, MQTT_PORT, keepalive=30)
    except (OSError, ssl.SSLError) as error:
        result['connect_reason'] = f'{type(error).__name__}: {error}'
        return result
    client.loop_start()
    time.sleep(seconds)
    client.disconnect()
    client.loop_stop()
    return result


# The mail catcher ----------------------------------------------------------------------------------------------------

def _mail_api(path):
    with urllib.request.urlopen(MAIL_URL + path, timeout=30) as answer:
        return json.loads(answer.read().decode())


def mails(limit=50):
    """The newest mails the web server sent: [{id, to, subject, created, text}] (the text read for each)."""
    found = []
    for message in _mail_api(f'/api/v1/messages?limit={int(limit)}').get('messages', []):
        whole = _mail_api(f'/api/v1/message/{message["ID"]}')
        found.append({'id': message['ID'], 'to': [each.get('Address') for each in message.get('To') or []],
                      'subject': message.get('Subject'), 'created': message.get('Created'),
                      'text': whole.get('Text') or ''})
    return found


def mail_links(address):
    """The links in the newest mail to `address` (an invitation's or a password reset's)."""
    for mail in mails():
        if address in mail['to']:
            return re.findall(r'https?://\S+', mail['text'])
    return []


if __name__ == '__main__':
    if sys.argv[1:2] == ['accounts']:
        data = _load()
        for each in data['web']['accounts']:
            state = 'active' if each['active'] else 'INACTIVE'
            admin = ', platform admin' if each['superuser'] else ''
            print(f'{each["username"]}: {", ".join(each["roles"]) or "no role"}{admin}; {state}. {each["purpose"]}')
        for each in data['mqtt']['credentials']:
            print(f'broker credential {each["username"]}: devices {", ".join(each["devices"]) or "none"}')
    else:
        print(__doc__)
