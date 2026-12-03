#!/usr/bin/env python3
import argparse
import base64
import hashlib
import http.server
import json
import mimetypes
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser

CRED_FILE = os.path.expanduser('~/.ezyplatform/credentials.json')
CLIENT_NAME = 'ezylogin-cli'
USER_AGENT = 'ezylogin-cli/1.1'
LOGIN_TIMEOUT = 600
ADMIN_EXCHANGE_PATH = '/ezylogin/api/v1/cli/me/token'
WEB_EXCHANGE_PATH = '/ezylogin/api/v1/cli/token'

SITE_MODE = None


def die(message, code=1):
    print('ERROR: ' + message, file=sys.stderr)
    sys.exit(code)


def norm_base(base):
    base = base.strip().rstrip('/')
    if not base.startswith('http://') and not base.startswith('https://'):
        base = 'https://' + base
    return base


def is_admin(base):
    if SITE_MODE == 'admin':
        return True
    if SITE_MODE == 'web':
        return False
    host = urllib.parse.urlparse(base).netloc
    return host.startswith('admin.') or '-admin.' in host or base.endswith('/admin')


def b64url(data):
    return base64.urlsafe_b64encode(data).decode().rstrip('=')


def read_creds():
    try:
        with open(CRED_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def write_creds(creds):
    os.makedirs(os.path.dirname(CRED_FILE), exist_ok=True)
    fd = os.open(CRED_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        json.dump(creds, f, indent=2)
    os.chmod(CRED_FILE, 0o600)


def load_token(base):
    entry = read_creds().get(base)
    return entry.get('accessToken') if isinstance(entry, dict) else None


def save_token(base, token, expired_at=None):
    creds = read_creds()
    creds[base] = {
        'accessToken': token,
        'accessTokenExpiredAt': expired_at,
        'savedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
    }
    write_creds(creds)


def remove_token(base):
    creds = read_creds()
    if base in creds:
        del creds[base]
        write_creds(creds)
        return True
    return False


def raw_request(base, method, path, body=None, ctype=None, token=None, timeout=900, fail=True):
    r = urllib.request.Request(base + path, data=body, method=method)
    r.add_header('User-Agent', USER_AGENT)
    if token:
        r.add_header('Authorization', 'Bearer ' + token)
    if ctype:
        r.add_header('Content-Type', ctype)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, resp.read().decode(errors='replace'), resp.headers.get('Content-Type', '')
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors='replace'), e.headers.get('Content-Type', '') if e.headers else ''
    except (urllib.error.URLError, OSError) as e:
        if fail:
            die('cannot reach %s: %s' % (base, getattr(e, 'reason', e)))
        return 0, str(getattr(e, 'reason', e)), ''


def probe_path(base):
    return '/api/v1/admins/me' if is_admin(base) else '/api/v1/me/media/list?limit=1'


def token_works(base, token):
    if not token:
        return False
    st, _, _ = raw_request(base, 'GET', probe_path(base), token=token)
    return st not in (401, 403)


def cli_status(base, path):
    st, txt, ctype = raw_request(base, 'POST', path, b'{}', 'application/json', timeout=60, fail=False)
    if st == 0:
        return 'unreachable', txt
    if 'json' not in ctype:
        return 'not-ezyplatform', 'HTTP %d %s' % (st, ctype or 'no content type')
    if st == 403 and 'cliLogin' in txt:
        return 'disabled', txt
    if st == 400:
        return 'enabled', txt
    if st == 404:
        return 'not-installed', txt
    return 'unknown', 'HTTP %d %s' % (st, txt[:200])


class CallbackHandler(http.server.BaseHTTPRequestHandler):

    def log_message(self, *args):
        pass

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        if url.path != '/callback':
            self.send_response(404)
            self.end_headers()
            return
        q = urllib.parse.parse_qs(url.query)
        code = (q.get('code') or [None])[0]
        state = (q.get('state') or [None])[0]
        ok = code and state == self.server.expected_state
        self.send_response(200 if ok else 400)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.end_headers()
        title = 'Logged in' if ok else 'Login failed'
        msg = 'You can close this tab and return to the terminal.' if ok else 'Invalid state or missing code. Run the login command again.'
        self.wfile.write(('<!doctype html><meta charset="utf-8"><title>%s</title>'
                          '<body style="font-family:sans-serif;text-align:center;padding:48px">'
                          '<h2>%s</h2><p>%s</p></body>' % (title, title, msg)).encode())
        if ok:
            self.server.code = code


def login(base, force=False, open_browser=True):
    old = load_token(base)
    if not force and token_works(base, old):
        print('Already logged in to %s (token still valid).' % base)
        return old
    token_path = ADMIN_EXCHANGE_PATH if is_admin(base) else WEB_EXCHANGE_PATH
    status, detail = cli_status(base, token_path)
    if status == 'disabled':
        die('CLI login is disabled on %s (cliLogin: notAllowed). Enable it in the admin: EzyLogin > Regular settings.' % base, 3)
    if status == 'not-installed':
        die('EzyLogin is not installed (or not active) on %s: %s returns 404.' % (base, token_path), 3)
    if status in ('unreachable', 'not-ezyplatform'):
        die('%s does not look like an EzyPlatform site (%s: %s).' % (base, status, detail), 3)
    verifier = b64url(secrets.token_bytes(32))
    challenge = b64url(hashlib.sha256(verifier.encode()).digest())
    state = b64url(secrets.token_bytes(16))
    server = http.server.HTTPServer(('127.0.0.1', 0), CallbackHandler)
    server.expected_state = state
    server.code = None
    server.timeout = 1
    redirect_uri = 'http://127.0.0.1:%d/callback' % server.server_address[1]
    query = urllib.parse.urlencode({
        'client_name': CLIENT_NAME,
        'redirect_uri': redirect_uri,
        'state': state,
        'code_challenge': challenge,
        'code_challenge_method': 'S256',
    })
    url = '%s/ezylogin/cli/authorize?%s' % (base, query)
    print('Approve the CLI login for %s in the browser.' % base)
    print('If the browser does not open, visit this URL yourself:\n' + url)
    print('On the approval page, check that the tool name is %s and the result address is %s, then click Approve.'
          % (CLIENT_NAME, redirect_uri))
    sys.stdout.flush()
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    deadline = time.time() + LOGIN_TIMEOUT
    while server.code is None and time.time() < deadline:
        server.handle_request()
    server.server_close()
    if server.code is None:
        die('login timed out after %d seconds' % LOGIN_TIMEOUT, 3)
    body = json.dumps({'code': server.code, 'codeVerifier': verifier, 'redirectUri': redirect_uri}).encode()
    st, txt, _ = raw_request(base, 'POST', token_path, body, 'application/json')
    if st == 403 and 'cliLogin' in txt:
        die('CLI login is disabled on %s (cliLogin: notAllowed).' % base, 3)
    if st >= 400:
        die('token exchange failed: HTTP %d %s' % (st, txt[:300]), 3)
    data = json.loads(txt)
    expired = data.get('accessTokenExpiredAt')
    save_token(base, data['accessToken'], expired)
    when = time.strftime('%Y-%m-%d %H:%M', time.localtime(expired / 1000)) if expired else 'unknown'
    print('Logged in. Token saved to %s (mode 600), expires at %s.' % (CRED_FILE, when))
    return data['accessToken']


def call(base, method, path, body=None, ctype=None, timeout=900):
    token = load_token(base)
    if not token:
        token = login(base)
    st, txt, ct = raw_request(base, method, path, body, ctype, token, timeout)
    if st == 401:
        print('Token expired or revoked, logging in again...', file=sys.stderr)
        token = login(base, force=True)
        st, txt, ct = raw_request(base, method, path, body, ctype, token, timeout)
    return st, txt, ct


def multipart(fields, files):
    boundary = '----ezylogin' + uuid.uuid4().hex
    parts = []
    for k, v in fields.items():
        parts.append(('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (boundary, k, v)).encode())
    for k, (fname, data, ctype) in files.items():
        parts.append(('--%s\r\nContent-Disposition: form-data; name="%s"; filename="%s"\r\n'
                      'Content-Type: %s\r\n\r\n' % (boundary, k, fname, ctype)).encode() + data + b'\r\n')
    parts.append(('--%s--\r\n' % boundary).encode())
    return b''.join(parts), 'multipart/form-data; boundary=' + boundary


def output(st, txt, ctype=''):
    print('HTTP %d' % st)
    try:
        print(json.dumps(json.loads(txt), ensure_ascii=False, indent=2))
    except ValueError:
        if 'html' in ctype and st == 200:
            print('(HTML page returned: the path is probably not an API, check the plugin prefix, e.g. /<plugin>/api/v1/...)')
        else:
            print(txt)
    if st >= 400:
        sys.exit(2)


def cmd_status(a):
    admin = cli_status(a.base_url, ADMIN_EXCHANGE_PATH)
    web = cli_status(a.base_url, WEB_EXCHANGE_PATH)
    print('site: %s' % a.base_url)
    print('admin CLI login (POST %s): %s' % (ADMIN_EXCHANGE_PATH, admin[0]))
    print('web CLI login   (POST %s): %s' % (WEB_EXCHANGE_PATH, web[0]))
    if admin[0] in ('enabled', 'disabled'):
        print('=> this is an EzyPlatform ADMIN site with EzyLogin installed; CLI login is %s.' % admin[0])
    elif web[0] in ('enabled', 'disabled'):
        print('=> this is an EzyPlatform WEB site with EzyLogin installed; CLI login is %s.' % web[0])
    elif 'not-installed' in (admin[0], web[0]):
        print('=> EzyPlatform site, but EzyLogin is not installed or not active (or the CLI login feature is missing: update EzyLogin).')
    else:
        print('=> not reachable or not an EzyPlatform site (%s / %s).' % (admin[1], web[1]))
    token = load_token(a.base_url)
    print('saved token: %s' % ('yes' if token else 'no'))


def cmd_login(a):
    login(a.base_url, a.force, not a.no_browser)


def cmd_logout(a):
    print('Local token removed.' if remove_token(a.base_url) else 'No local token for %s.' % a.base_url)


def cmd_whoami(a):
    token = load_token(a.base_url)
    if not token_works(a.base_url, token):
        print('not logged in to %s (run login)' % a.base_url)
        sys.exit(1)
    entry = read_creds().get(a.base_url) or {}
    expired = entry.get('accessTokenExpiredAt')
    when = time.strftime('%Y-%m-%d %H:%M', time.localtime(expired / 1000)) if expired else 'unknown'
    print('logged in to %s, token expires at %s' % (a.base_url, when))
    if is_admin(a.base_url):
        st, txt, _ = raw_request(a.base_url, 'GET', '/api/v1/admins/me', token=token)
        if st == 200:
            me = json.loads(txt)
            print('admin: %s (%s)' % (me.get('username'), me.get('displayName')))


def cmd_sites(a):
    for base, entry in sorted(read_creds().items()):
        expired = entry.get('accessTokenExpiredAt') if isinstance(entry, dict) else None
        when = time.strftime('%Y-%m-%d %H:%M', time.localtime(expired / 1000)) if expired else 'unknown'
        print('%s  expires: %s' % (base, when))


def cmd_call(a):
    body = None
    ctype = None
    if a.json_file:
        with open(a.json_file, 'rb') as f:
            body = f.read()
        ctype = 'application/json'
    elif a.json is not None:
        body = a.json.encode()
        ctype = 'application/json'
    elif a.form:
        body, ctype = multipart(dict(kv.split('=', 1) for kv in a.form), {})
    st, txt, ct = call(a.base_url, a.method.upper(), a.path, body, ctype)
    output(st, txt, ct)


def cmd_upload(a):
    if not os.path.isfile(a.file):
        die('file not found: ' + a.file)
    ctype = mimetypes.guess_type(a.file)[0] or 'application/octet-stream'
    fields = dict(kv.split('=', 1) for kv in (a.field or []))
    with open(a.file, 'rb') as f:
        body, ct = multipart(fields, {a.name: (os.path.basename(a.file), f.read(), ctype)})
    st, txt, rct = call(a.base_url, 'POST', a.path, body, ct)
    output(st, txt, rct)


def main():
    p = argparse.ArgumentParser(prog='ezylogin.py', description='EzyLogin CLI login + authenticated API calls for EzyPlatform sites')
    sub = p.add_subparsers(dest='cmd', required=True)

    def add(name, fn, help_text):
        sp = sub.add_parser(name, help=help_text)
        sp.add_argument('--base-url', required=True, help='site URL, e.g. https://admin.example.com')
        g = sp.add_mutually_exclusive_group()
        g.add_argument('--admin', action='store_true', help='treat the site as an admin site')
        g.add_argument('--web', action='store_true', help='treat the site as a web (user) site')
        sp.set_defaults(fn=fn)
        return sp

    add('status', cmd_status, 'check (without login) whether EzyLogin is installed and CLI login is enabled')
    lg = add('login', cmd_login, 'log in through the browser')
    lg.add_argument('--force', action='store_true')
    lg.add_argument('--no-browser', action='store_true', help='only print the approval URL')
    add('logout', cmd_logout, 'delete the local token')
    add('whoami', cmd_whoami, 'check the saved token')
    sub.add_parser('sites', help='list sites with a saved token').set_defaults(fn=cmd_sites)
    c = add('call', cmd_call, 'call an API with the saved token')
    c.add_argument('method')
    c.add_argument('path')
    c.add_argument('--json')
    c.add_argument('--json-file')
    c.add_argument('--form', action='append', help='multipart form field key=value (no file)')
    u = add('upload', cmd_upload, 'multipart upload a file')
    u.add_argument('file')
    u.add_argument('--path', default='/api/v1/media/add')
    u.add_argument('--name', default='file')
    u.add_argument('--field', action='append', help='extra form field key=value')

    a = p.parse_args()
    global SITE_MODE
    if getattr(a, 'admin', False):
        SITE_MODE = 'admin'
    elif getattr(a, 'web', False):
        SITE_MODE = 'web'
    if hasattr(a, 'base_url'):
        a.base_url = norm_base(a.base_url)
    a.fn(a)


if __name__ == '__main__':
    main()
