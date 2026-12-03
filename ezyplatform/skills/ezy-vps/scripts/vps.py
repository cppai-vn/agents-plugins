#!/usr/bin/env python3
import argparse
import base64
import datetime
import hashlib
import http.server
import json
import os
import re
import secrets
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

VERSION = '0.1.0'
USER_AGENT = 'ezyplatform-vps/' + VERSION + ' (Python)'
CLIENT_NAME = 'AI VPS assistant (ezyplatform-vps)'
HERE = os.path.dirname(os.path.abspath(__file__))
REMOTE_SCRIPT = os.path.join(HERE, 'ezyvps_remote.py')
STATE_DIR = os.path.join(os.path.expanduser('~'), '.ezyplatform')
STATE_FILE = os.path.join(STATE_DIR, 'vps.json')
SSH_DIR = os.path.join(os.path.expanduser('~'), '.ssh')
REMOTE_HELPER = '.ezyvps/ezyvps_remote.py'
CLI_TOKEN_API = '/ezylogin/api/v1/cli/me/token'
EXIT_NEED = 3
PASS_THROUGH = (
    'probe', 'use-home', 'status', 'service', 'cli', 'logs', 'backup', 'backups', 'restore', 'cat',
    'market-search', 'plugins', 'plugin-install', 'ezylogin-bootstrap', 'content-list', 'content-pull',
    'content-push', 'content-backups', 'content-restore', 'media-upload', 'web-check', 'site-url',
    'domain-check', 'domain-setup', 'autostart', 'swap', 'job-status', 'sql', 'enable-cli-login', 'set-setting',
    'jars', 'find-class', 'decompile', 'resources',
)


def out(key, value):
    print('%s=%s' % (key, value), flush=True)


def need(code, message):
    print('NEED %s: %s' % (code, message), flush=True)
    sys.exit(EXIT_NEED)


def die(message):
    print('ERROR: ' + message, file=sys.stderr, flush=True)
    sys.exit(1)


def load_state():
    try:
        with open(STATE_FILE, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state):
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = STATE_FILE + '.tmp'
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, STATE_FILE)
    try:
        os.chmod(STATE_FILE, 0o600)
    except OSError:
        pass


def server(args, required=True):
    state = load_state()
    name = getattr(args, 'server', None) or state.get('current')
    entry = state.get('servers', {}).get(name) if name else None
    if not entry and required:
        need('server', 'no VPS connected yet: run connect --host <IP> (ask the user for the VPS IP address)')
    if entry:
        entry = dict(entry, name=name)
    return entry


def ssh_options(entry, control=True):
    opts = ['-i', entry['key'], '-p', str(entry.get('port') or 22),
            '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'StrictHostKeyChecking=accept-new',
            '-o', 'ConnectTimeout=15', '-o', 'ServerAliveInterval=30', '-o', 'ServerAliveCountMax=6',
            '-o', 'LogLevel=ERROR']
    if control and os.name != 'nt':
        opts += ['-o', 'ControlMaster=auto', '-o', 'ControlPath=%s' % os.path.join(SSH_DIR, 'ezyvps-%C'),
                 '-o', 'ControlPersist=15m']
    return opts


def target(entry):
    return '%s@%s' % (entry.get('user') or 'root', entry['host'])


def sudo_prefix(entry):
    return '' if (entry.get('user') or 'root') == 'root' else 'sudo -n '


def ssh(entry, remote_cmd, input_bytes=None, timeout=900, capture=True):
    cmd = ['ssh'] + ssh_options(entry) + [target(entry), remote_cmd]
    try:
        if capture:
            proc = subprocess.run(cmd, input=input_bytes, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
            return proc.returncode, proc.stdout.decode('utf-8', errors='replace')
        proc = subprocess.run(cmd, input=input_bytes, timeout=timeout)
        return proc.returncode, ''
    except subprocess.TimeoutExpired:
        return 124, 'timeout after %ss' % timeout


def file_sha(path):
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


def ensure_helper(entry):
    sha = file_sha(REMOTE_SCRIPT)
    code, text = ssh(entry, 'command -v python3 >/dev/null || echo NO_PYTHON; sha256sum ~/%s 2>/dev/null' % REMOTE_HELPER, timeout=60)
    if code == 255:
        need('ssh', 'cannot reach the VPS over SSH (%s): check that it is on and run connect again' % text.strip()[:200])
    if 'NO_PYTHON' in text:
        need('python3', 'python3 is missing on the VPS: ask the user, then run: sh -- "apt-get update && apt-get install -y python3"')
    if sha not in text:
        with open(REMOTE_SCRIPT, 'rb') as f:
            data = f.read()
        code, text = ssh(entry, 'mkdir -p ~/.ezyvps && chmod 700 ~/.ezyvps && cat > ~/%s && chmod 700 ~/%s' % (REMOTE_HELPER, REMOTE_HELPER),
                         input_bytes=data, timeout=120)
        if code != 0:
            die('cannot upload the helper to the VPS: %s' % text[-300:])


def remote(entry, argv, payload=None, timeout=3600):
    ensure_helper(entry)
    payload = dict(payload or {})
    tokens = load_state().get('tokens', {})
    tok = tokens.get(entry['name'])
    if tok and (not tok.get('expiredAt') or tok['expiredAt'] / 1000 > time.time()):
        payload.setdefault('token', tok['accessToken'])
    helper = '"$HOME"/%s' % REMOTE_HELPER
    cmd = '%spython3 %s --input %s' % (sudo_prefix(entry), helper, ' '.join(shlex.quote(a) for a in argv))
    proc = subprocess.Popen(['ssh'] + ssh_options(entry) + [target(entry), cmd], stdin=subprocess.PIPE)
    try:
        proc.communicate(json.dumps(payload).encode('utf-8'), timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        die('the VPS command did not finish within %ss' % timeout)
    return proc.returncode


# ---------------------------------------------------------------- connect

def key_path(name):
    return os.path.join(SSH_DIR, 'ezyvps_%s' % re.sub(r'[^a-zA-Z0-9_-]', '_', name))


def cmd_connect(args):
    state = load_state()
    name = args.name or args.host
    entry = state.get('servers', {}).get(name, {})
    entry.update({'host': args.host, 'user': args.user or entry.get('user') or 'root',
                  'port': args.port or entry.get('port') or 22})
    key = args.key or entry.get('key') or key_path(name)
    entry['key'] = os.path.expanduser(key)
    os.makedirs(SSH_DIR, mode=0o700, exist_ok=True)
    if not os.path.isfile(entry['key']):
        if args.key:
            die('%s does not exist' % entry['key'])
        if not shutil.which('ssh-keygen'):
            need('ssh_client', 'OpenSSH is missing on this computer (Windows: Settings > Apps > Optional features > OpenSSH Client)')
        code = subprocess.run(['ssh-keygen', '-t', 'ed25519', '-N', '', '-C', 'ezyplatform-vps-' + name, '-f', entry['key']],
                              stdout=subprocess.DEVNULL).returncode
        if code != 0:
            die('ssh-keygen failed')
        out('created_key', entry['key'])
    state.setdefault('servers', {})[name] = entry
    state['current'] = name
    save_state(state)
    entry = dict(entry, name=name)
    code, text = ssh(entry, 'echo EZYVPS_OK; id -un; (sudo -n true 2>/dev/null && echo SUDO_OK) || true', timeout=40)
    out('server', name)
    out('host', '%s@%s:%s' % (entry['user'], entry['host'], entry['port']))
    if code != 0 or 'EZYVPS_OK' not in text:
        with open(entry['key'] + '.pub', encoding='utf-8') as f:
            pub = f.read().strip()
        out('ssh', 'denied' if 'denied' in text.lower() else 'failed: ' + text.strip()[:200])
        out('PUBLIC_KEY', pub)
        out('ONE_LINER', "mkdir -p ~/.ssh && chmod 700 ~/.ssh && echo '%s' >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys" % pub)
        out('SSH_COPY_ID', 'ssh-copy-id -i %s.pub -p %s %s@%s' % (entry['key'], entry['port'], entry['user'], entry['host']))
        need('ssh_key', 'the VPS does not accept this computer yet: guide the user with references/ssh-access.md '
             '(add PUBLIC_KEY in the VPS provider panel, or paste ONE_LINER in the provider web console, or run SSH_COPY_ID '
             'in their own Terminal and type the VPS password there), then run connect again')
    user = text.split()[1] if len(text.split()) > 1 else entry['user']
    if user != 'root' and 'SUDO_OK' not in text:
        need('sudo', 'user %s has no password-less sudo: connect as root, or ask the user to run on the VPS: '
             'echo "%s ALL=(ALL) NOPASSWD:ALL" | sudo tee /etc/sudoers.d/ezyvps' % (user, user))
    ensure_helper(entry)
    out('ssh', 'ok')
    out('ssh_config', write_ssh_config(entry))
    print('READY')


SSH_CONFIG_MARK = '# ezyplatform-vps:'


def write_ssh_config(entry):
    alias = 'ezyvps-%s' % re.sub(r'[^a-zA-Z0-9_-]', '_', entry['name'])
    config = os.path.join(SSH_DIR, 'config')
    try:
        with open(config, encoding='utf-8') as f:
            text = f.read()
    except OSError:
        text = ''
    block = ('\n%s %s\nHost %s\n    HostName %s\n    User %s\n    Port %s\n    IdentityFile %s\n'
             '    IdentitiesOnly yes\n    ServerAliveInterval 30\n' % (
                 SSH_CONFIG_MARK, alias, alias, entry['host'], entry.get('user') or 'root',
                 entry.get('port') or 22, entry['key']))
    if re.search(r'^Host\s+%s\s*$' % re.escape(alias), text, re.M):
        if block.strip() in text:
            return 'unchanged (ssh %s)' % alias
        return 'kept: a "Host %s" block already exists in %s and was not changed' % (alias, config)
    if text:
        backup = config + '.bak-ezyvps-' + datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
        shutil.copy2(config, backup)
    fd = os.open(config, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, 'a', encoding='utf-8') as f:
        f.write(block)
    return 'added (ssh %s)' % alias


def cmd_servers(args):
    state = load_state()
    for name, e in sorted(state.get('servers', {}).items()):
        tok = state.get('tokens', {}).get(name)
        print('%s%s %s@%s:%s admin_url=%s token=%s' % ('* ' if name == state.get('current') else '  ', name, e.get('user'),
              e.get('host'), e.get('port'), e.get('admin_url') or '-', 'yes' if tok else 'no'))


def cmd_use(args):
    state = load_state()
    if args.name not in state.get('servers', {}):
        die('unknown server %s' % args.name)
    state['current'] = args.name
    save_state(state)
    out('current', args.name)


def cmd_set_url(args):
    state = load_state()
    entry = server(args)
    e = state['servers'][entry['name']]
    if args.admin:
        e['admin_url'] = args.admin.rstrip('/')
    if args.web:
        e['web_url'] = args.web.rstrip('/')
    save_state(state)
    out('admin_url', e.get('admin_url') or '-')
    out('web_url', e.get('web_url') or '-')


# ---------------------------------------------------------------- shell / files

def cmd_sh(args):
    entry = server(args)
    parts = list(args.command)
    if parts and parts[0] == '--':
        parts = parts[1:]
    command = ' '.join(parts)
    if not command:
        die('give the command after --')
    full = sudo_prefix(entry) + 'bash -lc %s' % shlex.quote(command) if sudo_prefix(entry) else command
    code, text = ssh(entry, full, timeout=args.timeout)
    print(text[-args.max_output:] if len(text) > args.max_output else text, end='')
    sys.exit(code)


def cmd_write(args):
    entry = server(args)
    if args.from_file:
        with open(args.from_file, 'rb') as f:
            data = f.read()
    else:
        data = sys.stdin.buffer.read()
    sys.exit(remote(entry, ['write', args.path], {'data_b64': base64.b64encode(data).decode()}))


def read_arg(value, path):
    if path:
        with open(path, 'rb') as f:
            return f.read()
    return (value or '').encode('utf-8')


def cmd_replace(args):
    entry = server(args)
    old = read_arg(args.old, args.old_file)
    new = read_arg(args.new, args.new_file)
    if not old:
        die('give --old or --old-file')
    argv = ['replace', args.path] + (['--all'] if args.all else [])
    sys.exit(remote(entry, argv, {'old_b64': base64.b64encode(old).decode(), 'new_b64': base64.b64encode(new).decode()}))


def cmd_put(args):
    entry = server(args)
    if not os.path.isfile(args.local):
        die('%s does not exist' % args.local)
    remote_path = args.remote
    with open(args.local, 'rb') as f:
        data = f.read()
    q = shlex.quote(remote_path) if not remote_path.startswith('~/') else '"$HOME"/' + shlex.quote(remote_path[2:])
    code, text = ssh(entry, '%sbash -c %s' % (sudo_prefix(entry), shlex.quote('mkdir -p "$(dirname %s)" && cat > %s' % (q, q))),
                     input_bytes=data, timeout=1800)
    if code != 0:
        die('upload failed: %s' % text[-300:])
    out('RESULT_PUT', '%s -> %s (%d bytes)' % (args.local, remote_path, len(data)))


def cmd_get(args):
    entry = server(args)
    local = os.path.expanduser(args.local)
    if os.path.exists(local) and not args.force:
        die('%s exists; use --force' % local)
    os.makedirs(os.path.dirname(os.path.abspath(local)), exist_ok=True)
    q = shlex.quote(args.remote)
    cmd = ['ssh'] + ssh_options(entry) + [target(entry), '%scat %s' % (sudo_prefix(entry), q)]
    with open(local + '.part', 'wb') as f:
        code = subprocess.run(cmd, stdout=f).returncode
    if code != 0:
        os.remove(local + '.part')
        die('download failed')
    os.replace(local + '.part', local)
    out('RESULT_GET', '%s -> %s (%d bytes)' % (args.remote, local, os.path.getsize(local)))


def cmd_backup_download(args):
    entry = server(args)
    name = os.path.basename(args.name.rstrip('/'))
    dest = os.path.expanduser(args.dest or os.path.join('~', 'EzyPlatformBackups', entry['name']))
    os.makedirs(dest, exist_ok=True)
    local = os.path.join(dest, name + '.tar')
    root_expr = '/var/backups/ezyplatform'
    remote_cmd = '%sbash -c %s' % (sudo_prefix(entry), shlex.quote('cd %s && tar cf - %s' % (root_expr, shlex.quote(name))))
    print('DOWNLOADING %s to %s' % (name, local), flush=True)
    with open(local + '.part', 'wb') as f:
        code = subprocess.run(['ssh'] + ssh_options(entry) + [target(entry), remote_cmd], stdout=f).returncode
    if code != 0:
        os.remove(local + '.part')
        die('download failed')
    os.replace(local + '.part', local)
    os.chmod(local, 0o600)
    out('RESULT_LOCAL_COPY', '%s (%d MB)' % (local, os.path.getsize(local) // 1048576))


def cmd_job_start(args):
    entry = server(args)
    sys.exit(remote(entry, ['job-start', args.name, args.command]))


def cmd_install_platform(args):
    entry = server(args)
    if not os.path.isfile(args.installer):
        die('%s does not exist: find install.sh of the ezyplatform-install skill' % args.installer)
    with open(args.installer, 'rb') as f:
        data = f.read()
    code, text = ssh(entry, 'mkdir -p ~/.ezyvps && cat > ~/.ezyvps/install.sh && chmod 700 ~/.ezyvps/install.sh', input_bytes=data)
    if code != 0:
        die('upload failed: %s' % text[-300:])
    opts = ['--dir', args.dir, '--admin-user', args.admin_user, '--admin-email', args.admin_email, '--lang', args.lang]
    if args.docker:
        opts.append('--docker')
    command = 'bash "$HOME"/.ezyvps/install.sh install ' + ' '.join(shlex.quote(o) for o in opts)
    password = os.environ.get('EZY_ADMIN_PASSWORD', '')
    payload = {'env': {'EZY_ADMIN_PASSWORD': password}} if password else {}
    rc = remote(entry, ['job-start', 'install-platform', command], payload)
    if rc == 0:
        print('NEXT: job-status install-platform every 1-2 minutes until finished (MySQL + JDK + EzyPlatform, 5-15 minutes)')
    sys.exit(rc)


# ---------------------------------------------------------------- tunnel / login

def probe_port(port):
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(('127.0.0.1', port)) == 0


def free_local_port(preferred):
    for port in range(preferred, preferred + 50):
        if not probe_port(port):
            return port
    die('no free local port near %d' % preferred)


def remote_ports(entry):
    code, text = ssh(entry, "%ssh -c 'cat ~/.ezyvps/state.json 2>/dev/null'" % sudo_prefix(entry), timeout=30)
    try:
        st = json.loads(text)
        return st.get('admin_port') or '9090', st.get('web_port') or '8080'
    except ValueError:
        need('probe', 'run probe first so the admin/web ports on the VPS are known')


def open_tunnel(entry):
    admin_port, web_port = remote_ports(entry)
    state = load_state()
    tun = state.get('tunnels', {}).get(entry['name'])
    if tun and probe_port(tun['admin']):
        return tun
    la = free_local_port(19090)
    lw = free_local_port(18080 if la != 18080 else 18081)
    opts = ssh_options(entry, control=False) + ['-o', 'ExitOnForwardFailure=yes', '-f', '-N',
                                                '-L', '127.0.0.1:%d:127.0.0.1:%s' % (la, admin_port),
                                                '-L', '127.0.0.1:%d:127.0.0.1:%s' % (lw, web_port)]
    code = subprocess.run(['ssh'] + opts + [target(entry)]).returncode
    if code != 0:
        die('cannot open the SSH tunnel')
    for _ in range(20):
        if probe_port(la):
            break
        time.sleep(0.3)
    tun = {'admin': la, 'web': lw}
    state.setdefault('tunnels', {})[entry['name']] = tun
    save_state(state)
    return tun


def cmd_tunnel(args):
    entry = server(args)
    if args.stop:
        subprocess.run(['pkill', '-f', '%s .*-N -L' % re.escape(entry['key'])])
        state = load_state()
        state.get('tunnels', {}).pop(entry['name'], None)
        save_state(state)
        out('RESULT_TUNNEL', 'stopped')
        return
    tun = open_tunnel(entry)
    out('ADMIN_URL', 'http://127.0.0.1:%d' % tun['admin'])
    out('WEB_URL', 'http://127.0.0.1:%d' % tun['web'])
    print('NOTE: these addresses work only on this computer while the tunnel is open')


def http_call(method, url, body=None, timeout=30):
    data = json.dumps(body).encode('utf-8') if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header('User-Agent', USER_AGENT)
    req.add_header('Accept', 'application/json')
    if data is not None:
        req.add_header('Content-Type', 'application/json')
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read() or b''
    except (urllib.error.URLError, socket.timeout, ConnectionError, OSError):
        return 0, b''


def login_base(entry, args):
    if entry.get('admin_url') and not args.tunnel:
        status, _ = http_call('POST', entry['admin_url'] + CLI_TOKEN_API, body={}, timeout=15)
        if status:
            return entry['admin_url']
    return 'http://127.0.0.1:%d' % open_tunnel(entry)['admin']


def cmd_login(args):
    entry = server(args)
    base = login_base(entry, args)
    status, body = http_call('POST', base + CLI_TOKEN_API, body={})
    out('login_via', base)
    if status == 0:
        need('admin_down', 'the admin does not answer: run status / service start all')
    if status == 404:
        need('ezylogin_missing', 'EzyLogin is not installed or not active: run ezylogin-bootstrap (dry run, then --yes after the user agrees)')
    if status == 401:
        need('ezylogin_outdated', 'EzyLogin is too old for CLI login: plugin-install ezylogin is impossible without a token, '
             'so run cli "update-modules ezylogin" then cli run-update, then service restart all')
    if status == 403:
        need('admin_cli_login_disabled', 'open %s/ezylogin/settings/regular, tick "Allow admins to sign in from the command line (CLI)" '
             '(VI: "Cho phép quản trị viên đăng nhập từ dòng lệnh (CLI)") and save' % base)
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode('ascii')).digest()).decode('ascii').rstrip('=')
    expected_state = secrets.token_urlsafe(24)
    result = {}
    done = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != '/callback':
                self.send_response(404)
                self.end_headers()
                return
            q = urllib.parse.parse_qs(parsed.query)
            ok = q.get('state', [''])[0] == expected_state and q.get('code')
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.end_headers()
            msg = 'Signed in. You can close this tab.' if ok else 'Sign in failed. Go back to your AI assistant.'
            self.wfile.write(('<!doctype html><meta charset="utf-8"><body style="font-family:sans-serif;padding:40px">%s</body>' % msg).encode())
            if ok:
                result['code'] = q['code'][0]
            else:
                result['error'] = 'state'
            done.set()

    httpd = http.server.HTTPServer(('127.0.0.1', 0), Handler)
    redirect_uri = 'http://127.0.0.1:%d/callback' % httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = base + '/ezylogin/cli/authorize?' + urllib.parse.urlencode({
        'client_name': CLIENT_NAME, 'redirect_uri': redirect_uri, 'state': expected_state,
        'code_challenge': challenge, 'code_challenge_method': 'S256'})
    print('OPEN_URL=' + url, flush=True)
    try:
        opened = webbrowser.open(url)
    except Exception:
        opened = False
    print('BROWSER_OPENED=%s' % ('yes' if opened else 'no'), flush=True)
    print('WAITING: the user signs in and clicks Approve (up to %ds)' % args.timeout, flush=True)
    finished = done.wait(args.timeout)
    httpd.shutdown()
    if not finished:
        die('no approval within %ds; run login again' % args.timeout)
    if result.get('error'):
        die('state mismatch; run login again')
    status, body = http_call('POST', base + CLI_TOKEN_API, body={
        'code': result['code'], 'codeVerifier': verifier, 'redirectUri': redirect_uri})
    data = json.loads(body.decode() or '{}') if status == 200 else {}
    if not data.get('accessToken'):
        die('token exchange failed: HTTP %s' % status)
    state = load_state()
    state.setdefault('tokens', {})[entry['name']] = {'accessToken': data['accessToken'],
                                                     'expiredAt': data.get('accessTokenExpiredAt'),
                                                     'savedAt': int(time.time() * 1000)}
    save_state(state)
    out('RESULT_LOGIN', 'ok')
    if data.get('accessTokenExpiredAt'):
        out('RESULT_EXPIRES_AT', datetime.datetime.fromtimestamp(data['accessTokenExpiredAt'] / 1000).isoformat(timespec='minutes'))


def cmd_logout(args):
    entry = server(args)
    state = load_state()
    removed = state.get('tokens', {}).pop(entry['name'], None)
    save_state(state)
    out('RESULT_LOGOUT', 'removed' if removed else 'none')


def cmd_api(args):
    entry = server(args)
    body = None
    if args.json_file:
        with open(args.json_file, 'rb') as f:
            body = f.read()
    elif args.json:
        body = args.json.encode('utf-8')
    payload = {'body_b64': base64.b64encode(body).decode()} if body is not None else {}
    argv = ['api', args.method, args.path, '--timeout', str(args.timeout)] + (['--web'] if args.web else [])
    sys.exit(remote(entry, argv, payload))


def cmd_open(args):
    entry = server(args)
    base = entry.get('admin_url') if not args.tunnel and entry.get('admin_url') else 'http://127.0.0.1:%d' % open_tunnel(entry)['admin']
    if args.web:
        base = entry.get('web_url') if not args.tunnel and entry.get('web_url') else 'http://127.0.0.1:%d' % open_tunnel(entry)['web']
    url = base + (args.path or '/')
    webbrowser.open(url)
    out('OPENED', url)


# ---------------------------------------------------------------- main

def main():
    parser = argparse.ArgumentParser(prog='vps.py', description='Manage EzyPlatform on a VPS over SSH')
    parser.add_argument('--server', help='saved server name (default: the current one)')
    sub = parser.add_subparsers(dest='command')

    def add(name, fn=None):
        p = sub.add_parser(name, add_help=fn is not None)
        p.set_defaults(fn=fn)
        return p

    p = add('connect', cmd_connect)
    p.add_argument('--host', required=True)
    p.add_argument('--user')
    p.add_argument('--port', type=int)
    p.add_argument('--name')
    p.add_argument('--key')
    add('servers', cmd_servers)
    p = add('use', cmd_use)
    p.add_argument('name')
    p = add('set-url', cmd_set_url)
    p.add_argument('--admin')
    p.add_argument('--web')
    p = add('sh', cmd_sh)
    p.add_argument('--timeout', type=int, default=900)
    p.add_argument('--max-output', type=int, default=20000)
    p.add_argument('command', nargs=argparse.REMAINDER)
    p = add('write', cmd_write)
    p.add_argument('path')
    p.add_argument('--from-file')
    p = add('replace', cmd_replace)
    p.add_argument('path')
    p.add_argument('--old')
    p.add_argument('--new')
    p.add_argument('--old-file')
    p.add_argument('--new-file')
    p.add_argument('--all', action='store_true')
    p = add('put', cmd_put)
    p.add_argument('local')
    p.add_argument('remote')
    p = add('get', cmd_get)
    p.add_argument('remote')
    p.add_argument('local')
    p.add_argument('--force', action='store_true')
    p = add('backup-download', cmd_backup_download)
    p.add_argument('name')
    p.add_argument('--dest')
    p = add('job-start', cmd_job_start)
    p.add_argument('name')
    p.add_argument('command')
    p = add('install-platform', cmd_install_platform)
    p.add_argument('--installer', required=True)
    p.add_argument('--dir', default='/opt/ezyplatform')
    p.add_argument('--admin-user', default='admin')
    p.add_argument('--admin-email', required=True)
    p.add_argument('--lang', default='vi')
    p.add_argument('--docker', action='store_true')
    p = add('tunnel', cmd_tunnel)
    p.add_argument('--stop', action='store_true')
    p = add('login', cmd_login)
    p.add_argument('--timeout', type=int, default=600)
    p.add_argument('--tunnel', action='store_true')
    add('logout', cmd_logout)
    p = add('api', cmd_api)
    p.add_argument('method')
    p.add_argument('path')
    p.add_argument('--json')
    p.add_argument('--json-file')
    p.add_argument('--web', action='store_true')
    p.add_argument('--timeout', type=int, default=120)
    p = add('open', cmd_open)
    p.add_argument('--path')
    p.add_argument('--web', action='store_true')
    p.add_argument('--tunnel', action='store_true')
    for name in PASS_THROUGH:
        sub.add_parser(name, add_help=False)

    argv = sys.argv[1:]
    global_server = None
    if len(argv) >= 2 and argv[0] == '--server':
        global_server = argv[1]
        argv = argv[2:]
    if argv and argv[0] in PASS_THROUGH:
        ns = argparse.Namespace(server=global_server)
        entry = server(ns)
        sys.exit(remote(entry, argv))
    args = parser.parse_args(([] if not global_server else ['--server', global_server]) + argv)
    if not getattr(args, 'fn', None):
        parser.print_help()
        sys.exit(1)
    args.fn(args)


if __name__ == '__main__':
    main()
