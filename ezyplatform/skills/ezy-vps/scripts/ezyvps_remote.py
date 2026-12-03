#!/usr/bin/env python3
import argparse
import base64
import datetime
import glob
import gzip
import json
import mimetypes
import os
import pwd
import re
import secrets
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

VERSION = '0.1.0'
USER_AGENT = 'ezyplatform-vps/' + VERSION + ' (Python)'
MARKET_URL = os.environ.get('EZY_MARKET_URL', 'https://ezyplatform.com')
HELPER_DIR = os.path.join(os.path.expanduser('~'), '.ezyvps')
STATE_FILE = os.path.join(HELPER_DIR, 'state.json')
JOBS_DIR = os.path.join(HELPER_DIR, 'jobs')
DOCKER_HOME = '/app/ezyplatform'
SAVE_SIMPLY_API = '/ezyarticle/api/v1/posts/save-simply'
EXIT_NEED = 3
MODULE_FOLDERS = {
    'admin-plugin': 'admin/plugins',
    'web-plugin': 'web/plugins',
    'theme': 'web/themes',
    'socket-plugin': 'socket/plugins',
    'socket-app': 'socket/apps',
}
TARGETS = ('admin', 'web', 'socket')
CONFIG_PATHS = (
    'settings', 'admin/settings', 'web/settings', 'socket/settings',
    'admin/vm-options.txt', 'web/vm-options.txt', 'socket/vm-options.txt', '.runtime',
)
SECRET_NAMES = ('setup.properties', 'encryption-keys.txt', 'platform-key.txt', '.env', 'secrets.env',
                'mysql-root.cnf', 'privkey.pem', 'credentials.json')
HOME_CANDIDATE_GLOBS = (
    '/root/ezyplatform*', '/root/*/ezyplatform', '/home/*/ezyplatform*', '/home/*/*/ezyplatform',
    '/opt/ezyplatform*', '/opt/*/ezyplatform', '/srv/ezyplatform*', '/srv/*/ezyplatform',
    '/app/ezyplatform', '/var/www/ezyplatform*', '/var/www/*/ezyplatform', '/usr/local/ezyplatform*',
)
INPUT = {}
CHECKED_TOKEN = []


def out(key, value):
    print('%s=%s' % (key, value), flush=True)


def need(code, message):
    print('NEED %s: %s' % (code, message), flush=True)
    sys.exit(EXIT_NEED)


def die(message):
    print('ERROR: ' + message, file=sys.stderr, flush=True)
    sys.exit(1)


def now_stamp():
    return datetime.datetime.now().strftime('%Y%m%d-%H%M%S')


def run(cmd, timeout=120, input_bytes=None, env=None, cwd=None):
    try:
        proc = subprocess.run(cmd, input=input_bytes, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              timeout=timeout, env=env, cwd=cwd)
        return proc.returncode, proc.stdout.decode('utf-8', errors='replace')
    except FileNotFoundError:
        return 127, '%s: not found' % cmd[0]
    except subprocess.TimeoutExpired:
        return 124, 'timeout after %ss' % timeout


def sh(script, timeout=120):
    return run(['bash', '-c', script], timeout=timeout)


def load_state():
    try:
        with open(STATE_FILE, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state):
    os.makedirs(HELPER_DIR, exist_ok=True)
    os.chmod(HELPER_DIR, 0o700)
    tmp = STATE_FILE + '.tmp'
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, STATE_FILE)


def parse_properties(text):
    values = {}
    for line in (text or '').splitlines():
        line = line.strip()
        if not line or line.startswith('#') or line.startswith('!'):
            continue
        key, sep, value = line.partition('=')
        if sep:
            values[key.strip()] = value.strip()
    return values


def is_root():
    return os.geteuid() == 0


def backup_root():
    root = '/var/backups/ezyplatform' if is_root() else os.path.join(os.path.expanduser('~'), 'ezyplatform-backups')
    os.makedirs(root, exist_ok=True)
    os.chmod(root, 0o700)
    return root


# ---------------------------------------------------------------- detection

def docker_available():
    return shutil.which('docker') is not None


def docker_containers():
    if not docker_available():
        return []
    code, text = run(['docker', 'ps', '-a', '--format',
                      '{{.Names}}\t{{.Image}}\t{{.State}}\t{{.Label "com.docker.compose.project"}}'
                      '\t{{.Label "com.docker.compose.service"}}'])
    if code != 0:
        return []
    items = []
    for line in text.splitlines():
        parts = line.split('\t')
        if len(parts) >= 5:
            items.append({'name': parts[0], 'image': parts[1], 'state': parts[2],
                          'project': parts[3], 'service': parts[4]})
    return items


def java_process_homes():
    homes = {}
    for pid in os.listdir('/proc'):
        if not pid.isdigit():
            continue
        try:
            with open('/proc/%s/cmdline' % pid, 'rb') as f:
                cmdline = f.read().replace(b'\0', b' ').decode('utf-8', errors='replace')
        except OSError:
            continue
        target = None
        for t, cls in (('admin', 'admin.AdminStartup'), ('web', 'web.WebStartup'), ('socket', 'socket.SocketStartup')):
            if 'org.youngmonkeys.ezyplatform.' + cls in cmdline:
                target = t
        if not target:
            continue
        try:
            cwd = os.readlink('/proc/%s/cwd' % pid)
        except OSError:
            continue
        if os.path.isfile(os.path.join(cwd, 'cli.sh')):
            homes.setdefault(cwd, []).append(target)
    return homes


def is_home(path):
    return os.path.isfile(os.path.join(path, 'cli.sh')) and os.path.isdir(os.path.join(path, 'admin'))


def native_candidates():
    found = []
    for pattern in HOME_CANDIDATE_GLOBS:
        for path in sorted(glob.glob(pattern)):
            for p in (path, os.path.join(path, 'ezyplatform')):
                p = os.path.realpath(p)
                if is_home(p) and p not in found:
                    found.append(p)
    return found


def installer_dir_of(home):
    parent = os.path.dirname(home)
    if os.path.isfile(os.path.join(parent, '.ezy', 'state.env')) and os.path.isfile(os.path.join(parent, 'ezyplatform-ctl.sh')):
        return parent
    return ''


def docker_host_port(container, port):
    code, text = run(['docker', 'port', container, '%s/tcp' % port])
    if code != 0:
        return ''
    for line in text.splitlines():
        m = re.search(r':(\d+)\s*$', line.strip())
        if m:
            return m.group(1)
    return ''


def detect(args=None, refresh=False):
    state = load_state()
    forced = getattr(args, 'home', None) if args else None
    if state.get('mode') and not refresh and not forced:
        return state
    info = {'candidates': []}
    running = java_process_homes()
    natives = list(running.keys()) + [p for p in native_candidates() if p not in running]
    containers = [c for c in docker_containers()
                  if 'ezyplatform' in c['image'] and 'mysql' not in c['image'] and 'mariadb' not in c['image']]
    for p in natives:
        info['candidates'].append('native:' + p + (' (running %s)' % ','.join(running[p]) if p in running else ''))
    for c in containers:
        info['candidates'].append('docker:' + c['name'] + ' (' + c['state'] + ')')
    choice = None
    if forced:
        if forced.startswith('docker:'):
            name = forced[len('docker:'):]
            choice = next((('docker', c) for c in containers if c['name'] == name), None)
        else:
            p = os.path.realpath(forced)
            if is_home(p):
                choice = ('native', p)
        if not choice:
            die('%s is not an EzyPlatform home or container' % forced)
    else:
        if running:
            choice = ('native', list(running.keys())[0])
        else:
            live = [c for c in containers if c['state'] == 'running']
            if live:
                choice = ('docker', live[0])
            elif natives:
                choice = ('native', natives[0])
            elif containers:
                choice = ('docker', containers[0])
    if not choice:
        state = {'mode': '', 'candidates': info['candidates']}
        save_state(state)
        return state
    state = {'candidates': info['candidates']}
    if choice[0] == 'native':
        home = choice[1]
        st = os.stat(home)
        state.update({'mode': 'native', 'home': home, 'owner': pwd.getpwuid(st.st_uid).pw_name,
                      'installer_dir': installer_dir_of(home)})
    else:
        c = choice[1]
        state.update({'mode': 'docker', 'home': DOCKER_HOME, 'container': c['name'],
                      'compose_project': c['project'], 'owner': 'root', 'installer_dir': ''})
    save_state(state)
    admin_port = parse_properties(h_read('admin/settings/config.properties')).get('server.port') or '9090'
    web_port = parse_properties(h_read('web/settings/config.properties')).get('server.port') or '8080'
    if state['mode'] == 'docker':
        state['container_admin_port'] = admin_port
        state['container_web_port'] = web_port
        admin_port = docker_host_port(state['container'], admin_port) or admin_port
        web_port = docker_host_port(state['container'], web_port) or web_port
    state['admin_port'] = admin_port
    state['web_port'] = web_port
    save_state(state)
    return state


def S():
    st = load_state()
    if not st.get('mode'):
        st = detect(refresh=True)
    if not st.get('mode'):
        need('ezyplatform_missing', 'no EzyPlatform found on this VPS: install it (install-platform) or pass --home <folder>')
    return st


# ---------------------------------------------------------------- home access

def owner_prefix(st):
    owner = st.get('owner') or 'root'
    if st['mode'] == 'native' and is_root() and owner != 'root' and shutil.which('runuser'):
        return ['runuser', '-u', owner, '--']
    return []


def java_env_script(st):
    if st['mode'] != 'native':
        return ''
    inst = st.get('installer_dir')
    if inst and os.path.isdir(os.path.join(inst, 'jdk')):
        for root, dirs, files in os.walk(os.path.join(inst, 'jdk')):
            if os.path.basename(root) == 'bin' and 'java' in files:
                jh = os.path.dirname(root)
                return 'export JAVA_HOME=%s; export PATH="$JAVA_HOME/bin:$PATH"; ' % shlex.quote(jh)
    return ''


def h_path(st, rel):
    return os.path.join(st['home'], rel) if rel else st['home']


def h_read(rel, binary=False):
    st = load_state()
    if st['mode'] == 'docker':
        try:
            proc = subprocess.run(['docker', 'exec', st['container'], 'cat', DOCKER_HOME + '/' + rel],
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60)
        except subprocess.TimeoutExpired:
            return b'' if binary else ''
        data = proc.stdout if proc.returncode == 0 else b''
        return data if binary else data.decode('utf-8', errors='replace')
    try:
        with open(h_path(st, rel), 'rb') as f:
            data = f.read()
        return data if binary else data.decode('utf-8', errors='replace')
    except OSError:
        return b'' if binary else ''


def h_shell(st, script, timeout=900):
    if st['mode'] == 'docker':
        return run(['docker', 'exec', st['container'], 'sh', '-c', 'cd %s && %s' % (DOCKER_HOME, script)], timeout=timeout)
    full = java_env_script(st) + 'cd %s && %s' % (shlex.quote(st['home']), script)
    return run(owner_prefix(st) + ['bash', '-lc', full], timeout=timeout)


def h_list(st, rel):
    if st['mode'] == 'docker':
        code, text = run(['docker', 'exec', st['container'], 'sh', '-c', 'ls -1 %s 2>/dev/null' % shlex.quote(DOCKER_HOME + '/' + rel)])
        return [x for x in text.split() if x] if code == 0 else []
    try:
        return sorted(os.listdir(h_path(st, rel)))
    except OSError:
        return []


def cli(st, command, timeout=900):
    print('RUN cli %s' % command, flush=True)
    return h_shell(st, 'bash cli.sh %s' % shlex.quote(command), timeout=timeout)


def installed_modules(st):
    items = []
    for mtype, rel in MODULE_FOLDERS.items():
        for name in h_list(st, rel):
            props = parse_properties(h_read('%s/%s/module.properties' % (rel, name)))
            if props:
                items.append((name, mtype, props.get('version', '?')))
    return items


# ---------------------------------------------------------------- http

class HttpResult:
    def __init__(self, status, body, headers=None):
        self.status = status
        self.body = body
        self.headers = headers or {}

    def text(self):
        return self.body.decode('utf-8', errors='replace')

    def json(self):
        try:
            return json.loads(self.text() or 'null')
        except ValueError:
            return None


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPENER = urllib.request.build_opener(NoRedirect)


def call(method, url, body=None, token=None, timeout=60, content_type='application/json'):
    data = None
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode('utf-8')
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header('User-Agent', USER_AGENT)
    req.add_header('Accept', 'application/json, text/html;q=0.9, */*;q=0.8')
    if data is not None:
        req.add_header('Content-Type', content_type)
    if token:
        req.add_header('Authorization', 'Bearer ' + token)
    try:
        with OPENER.open(req, timeout=timeout) as resp:
            return HttpResult(resp.status, resp.read(), dict(resp.headers))
    except urllib.error.HTTPError as e:
        return HttpResult(e.code, e.read() or b'', dict(e.headers or {}))
    except (urllib.error.URLError, socket.timeout, ConnectionError, OSError):
        return HttpResult(0, b'')


def admin_base(st=None):
    st = st or S()
    return 'http://127.0.0.1:%s' % st['admin_port']


def web_base(st=None):
    st = st or S()
    return 'http://127.0.0.1:%s' % st['web_port']


def token():
    t = INPUT.get('token')
    if CHECKED_TOKEN and CHECKED_TOKEN[0] == t:
        return t
    if not t:
        need('login', 'no admin token: run the login command on the local machine')
    res = call('GET', admin_base() + '/api/v1/admins/me', token=t, timeout=20)
    if res.status == 401:
        need('login', 'the saved admin token was rejected (expired or signed out): run login again')
    if res.status == 0:
        need('admin_down', 'the admin does not answer on 127.0.0.1:%s: run status, then service start' % S()['admin_port'])
    CHECKED_TOKEN[:] = [t]
    return t


def api(method, path, body=None, timeout=60, content_type='application/json'):
    return call(method, admin_base() + path, body=body, token=token(), timeout=timeout, content_type=content_type)


def version_tuple(version):
    parts = []
    for p in (version or '').split('.'):
        digits = ''.join(ch for ch in p if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def wait_http(url, seconds):
    start = time.time()
    while time.time() - start < seconds:
        res = call('GET', url, timeout=5)
        if res.status and res.status < 500:
            return True
        time.sleep(3)
    return False


# ---------------------------------------------------------------- probe

def read_os_release():
    try:
        with open('/etc/os-release', encoding='utf-8') as f:
            values = parse_properties(f.read())
        return values.get('PRETTY_NAME', '').strip('"')
    except OSError:
        return 'unknown'


def mem_info():
    values = {}
    try:
        with open('/proc/meminfo', encoding='utf-8') as f:
            for line in f:
                k, _, v = line.partition(':')
                values[k] = int(v.strip().split()[0]) // 1024
    except OSError:
        pass
    return values


def public_ips():
    code, text = run(['hostname', '-I'])
    ips = [x for x in text.split() if re.match(r'^\d+\.\d+\.\d+\.\d+$', x)] if code == 0 else []
    return ips


def listening_ports():
    code, text = run(['ss', '-ltnH'])
    ports = set()
    if code == 0:
        for line in text.splitlines():
            parts = line.split()
            if len(parts) >= 4:
                m = re.search(r':(\d+)$', parts[3])
                if m:
                    ports.add(int(m.group(1)))
    return ports


def nginx_server_names():
    names = []
    for path in glob.glob('/etc/nginx/sites-enabled/*') + glob.glob('/etc/nginx/conf.d/*.conf'):
        try:
            with open(path, encoding='utf-8', errors='replace') as f:
                for m in re.finditer(r'server_name\s+([^;]+);', f.read()):
                    for n in m.group(1).split():
                        if n not in names and n != '_':
                            names.append(n)
        except OSError:
            pass
    return names


def autostart_state(st):
    if st.get('mode') == 'docker':
        code, text = run(['docker', 'inspect', '-f', '{{.HostConfig.RestartPolicy.Name}}', st['container']])
        return 'docker restart=' + (text.strip() or 'none')
    code, text = sh('systemctl list-unit-files 2>/dev/null | grep -i ezyplatform | head -3; '
                    'crontab -l 2>/dev/null | grep -i "@reboot" | grep -i ezy | head -2')
    return 'yes (%s)' % ' '.join(text.split()[:3]) if text.strip() else 'no'


def cmd_probe(args):
    out('os', read_os_release())
    out('arch', os.uname().machine)
    out('user', pwd.getpwuid(os.geteuid()).pw_name)
    mem = mem_info()
    out('ram_mb', mem.get('MemTotal', 0))
    out('ram_free_mb', mem.get('MemAvailable', 0))
    out('swap_mb', mem.get('SwapTotal', 0))
    du = shutil.disk_usage('/')
    out('disk_free_gb', round(du.free / 1024 ** 3, 1))
    out('cpus', os.cpu_count())
    out('ips', ','.join(public_ips()) or 'unknown')
    for tool in ('java', 'mysql', 'mysqld', 'docker', 'nginx', 'certbot', 'ufw', 'curl', 'git'):
        out('has_' + tool, 'yes' if shutil.which(tool) else 'no')
    code, text = sh('java -version 2>&1 | head -1')
    if shutil.which('java'):
        out('java_version', text.strip())
    code, text = sh('systemctl is-active nginx 2>/dev/null')
    out('nginx_active', text.strip() or 'no')
    code, text = sh('ufw status 2>/dev/null | head -1')
    out('firewall', text.strip() or 'unknown')
    out('nginx_domains', ','.join(nginx_server_names()) or 'none')
    out('certificates', ','.join(sorted(os.path.basename(p) for p in glob.glob('/etc/letsencrypt/live/*') if os.path.isdir(p))) or 'none')
    st = detect(args, refresh=True)
    out('ezyplatform_candidates', ' | '.join(st.get('candidates') or []) or 'none')
    if not st.get('mode'):
        out('ezyplatform', 'not_found')
        out('backup_root', backup_root())
        need('ezyplatform_missing', 'EzyPlatform is not installed on this VPS (or not in a usual folder): ask the user, '
             'then install-platform, or pass --home <folder> / --home docker:<container>')
    out('mode', st['mode'])
    out('home', st['home'] if st['mode'] == 'native' else 'docker:%s:%s' % (st['container'], DOCKER_HOME))
    out('owner', st.get('owner'))
    out('installer_dir', st.get('installer_dir') or 'none')
    out('platform_version', parse_properties(h_read('settings/platform.properties')).get('ezyplatform.version', 'unknown'))
    out('admin_port', st['admin_port'])
    out('web_port', st['web_port'])
    ports = listening_ports()
    for t in ('admin', 'web'):
        port = int(st[t + '_port'])
        res = call('GET', 'http://127.0.0.1:%d/' % port, timeout=10)
        out(t + '_status', 'up http_%s' % res.status if res.status else ('listening_no_answer' if port in ports else 'down'))
    out('autostart', autostart_state(st))
    mods = installed_modules(st)
    themes = [n for n, t, v in mods if t == 'theme']
    out('themes', ','.join(themes) or 'none')
    names = sorted(set('%s:%s' % (n, v) for n, t, v in mods))
    out('modules', ','.join(names) or 'none')
    out('backup_root', backup_root())
    existing = sorted(os.listdir(backup_root()))
    out('backups', '%d (latest %s)' % (len(existing), existing[-1]) if existing else '0')
    warnings = []
    if mem.get('MemTotal', 0) < 1800 and mem.get('SwapTotal', 0) < 1024:
        warnings.append('low_ram_no_swap')
    if du.free < 3 * 1024 ** 3 or du.free < du.total * 0.15:
        warnings.append('low_disk')
    if 'no' in autostart_state(st)[:3]:
        warnings.append('no_autostart_after_reboot')
    out('warnings', ','.join(warnings) or 'none')
    print('READY')


def cmd_use_home(args):
    st = detect(args, refresh=True)
    out('mode', st.get('mode') or 'none')
    out('home', st.get('home') or 'none')


# ---------------------------------------------------------------- service control

def clean_stale_pid(st, target):
    port = st['admin_port'] if target == 'admin' else st['web_port'] if target == 'web' else None
    if port and int(port) in listening_ports():
        return
    for name in h_list(st, '%s/.runtime' % target):
        if not name.endswith('.pid'):
            continue
        rel = '%s/.runtime/%s' % (target, name)
        pid = h_read(rel).strip()
        alive = pid.isdigit() and h_shell(st, 'kill -0 %s 2>/dev/null' % pid, timeout=10)[0] == 0
        if not alive:
            h_shell(st, 'rm -f %s' % shlex.quote(rel), timeout=10)
            print('REMOVED stale pid file %s' % rel, flush=True)


def cmd_service(args):
    st = S()
    action = args.action
    targets = list(TARGETS[:2]) if args.target == 'all' else [args.target]
    if st['mode'] == 'docker' and args.target == 'all':
        code, text = run(['docker', action, st['container']], timeout=300)
        print(text.strip()[-800:])
    elif st['mode'] == 'native' and args.target == 'all' and st.get('installer_dir') and action != 'start':
        ctl = os.path.join(st['installer_dir'], 'ezyplatform-ctl.sh')
        if action in ('stop', 'restart'):
            code, text = run(owner_prefix(st) + ['bash', ctl, 'stop'], timeout=300)
            print(text.strip()[-800:])
        if action == 'restart':
            code, text = run(owner_prefix(st) + ['bash', ctl, 'start'], timeout=900)
            print(text.strip()[-800:])
    elif st['mode'] == 'native' and args.target == 'all' and st.get('installer_dir'):
        code, text = run(owner_prefix(st) + ['bash', os.path.join(st['installer_dir'], 'ezyplatform-ctl.sh'), 'start'], timeout=900)
        print(text.strip()[-800:])
    else:
        for t in targets:
            if action in ('start', 'restart'):
                clean_stale_pid(st, t)
            code, text = cli(st, '%s %s' % (action, t))
            print(text.strip()[-600:])
            if t == 'admin' and action != 'stop' and len(targets) > 1:
                wait_http(admin_base(st) + '/', args.timeout)
    if action == 'stop':
        out('RESULT_SERVICE', 'stopped')
        return
    ok_admin = wait_http(admin_base(st) + '/', args.timeout)
    ok_web = wait_http(web_base(st) + '/', 120) if 'web' in targets or args.target == 'all' else True
    out('RESULT_ADMIN', 'up' if ok_admin else 'down')
    if 'web' in targets:
        out('RESULT_WEB', 'up' if ok_web else 'down')
    if not ok_admin or not ok_web:
        die('a server did not come back: run logs admin --errors / logs web --errors')


def cmd_status(args):
    st = S()
    for t in ('admin', 'web'):
        res = call('GET', 'http://127.0.0.1:%s/' % st[t + '_port'], timeout=10)
        out(t, 'up http_%s' % res.status if res.status else 'down')
    out('autostart', autostart_state(st))


def cmd_cli(args):
    st = S()
    code, text = cli(st, args.command)
    print(text.strip()[-4000:])
    sys.exit(code)


def log_file(target):
    return 'logs/%s-server.log' % target


def cmd_logs(args):
    st = S()
    rel = log_file(args.target)
    code, text = h_shell(st, 'tail -n %d %s 2>/dev/null' % (args.lines if not args.errors else 20000, shlex.quote(rel)), timeout=60)
    if not args.errors:
        print(text)
        return
    lines = text.splitlines()
    starts = [i for i, l in enumerate(lines) if re.search(r'Server Started @\d+ms|Started @\d+ms', l)]
    if len(starts) >= 2 and not args.all_runs:
        text = '\n'.join(lines[starts[-2] + 1:])
    seen = []
    pattern = re.compile(r'(\]|^|\s)(ERROR|WARN|SEVERE|FATAL)\s|^Caused by:|^\S+(Exception|Error): ')
    noise = re.compile(r"Duplicate (key|column) name|already exists|Can't DROP")
    for line in text.splitlines():
        if pattern.search(line) and not noise.search(line):
            key = re.sub(r'^\S+ \S+ ', '', line)[:300]
            if key not in seen:
                seen.append(key)
    for line in seen[-args.lines:]:
        print(line)
    out('RESULT_DISTINCT_ERRORS', len(seen))


# ---------------------------------------------------------------- database

def db_params(st):
    props = parse_properties(h_read('settings/setup.properties'))
    env = {}
    if st['mode'] == 'docker':
        code, text = run(['docker', 'inspect', '-f', '{{json .Config.Env}}', st['container']])
        try:
            for item in json.loads(text) if code == 0 else []:
                k, _, v = item.partition('=')
                env[k] = v
        except ValueError:
            pass
    url = env.get('DATASOURCE_JDBC_URL') or props.get('datasource.jdbc_url', '')
    user = env.get('DATASOURCE_USERNAME') or props.get('datasource.username', '')
    password = env.get('DATASOURCE_PASSWORD') or props.get('datasource.password', '')
    m = re.match(r'jdbc:(mysql|mariadb|postgresql)://([^/:?]+)(?::(\d+))?/([^?;]+)', url)
    if not m:
        need('db_unknown', 'cannot read the database address from settings/setup.properties')
    return {'kind': m.group(1), 'host': m.group(2), 'port': m.group(3) or ('5432' if m.group(1) == 'postgresql' else '3306'),
            'db': m.group(4), 'user': user, 'password': password}


def db_runner(st, p):
    if p['kind'] == 'postgresql':
        need('db_postgresql', 'PostgreSQL backup is not automated yet: back up with pg_dump by hand after asking the user')
    if st['mode'] == 'docker':
        if p['host'] in ('localhost', '127.0.0.1'):
            return {'container': st['container'], 'host': '127.0.0.1', 'port': p['port'], 'bin': ''}
        for c in docker_containers():
            if c['state'] == 'running' and (c['name'] == p['host'] or c['service'] == p['host']):
                return {'container': c['name'], 'host': '127.0.0.1', 'port': '3306', 'bin': ''}
        need('db_container', 'cannot find the database container "%s"' % p['host'])
    bin_dir = ''
    inst = st.get('installer_dir')
    if inst and os.path.isfile(os.path.join(inst, 'mysql', 'bin', 'mysqldump')):
        bin_dir = os.path.join(inst, 'mysql', 'bin')
    elif not shutil.which('mysqldump'):
        need('mysqldump', 'mysqldump is missing: ask the user, then apt-get install -y mysql-client (or mariadb-client)')
    host = '127.0.0.1' if p['host'] == 'localhost' else p['host']
    return {'container': '', 'host': host, 'port': p['port'], 'bin': bin_dir}


def with_defaults_file(r, p, fn):
    content = '[client]\nuser=%s\npassword="%s"\nhost=%s\nport=%s\n' % (
        p['user'], p['password'].replace('\\', '\\\\').replace('"', '\\"'), r['host'], r['port'])
    if r['container']:
        path = '/tmp/.ezyvps-%s.cnf' % secrets.token_hex(6)
        run(['docker', 'exec', '-i', r['container'], 'sh', '-c', 'umask 077; cat > %s' % path], input_bytes=content.encode())
        try:
            return fn(path)
        finally:
            run(['docker', 'exec', r['container'], 'rm', '-f', path])
    os.makedirs(HELPER_DIR, exist_ok=True)
    path = os.path.join(HELPER_DIR, '.db-%s.cnf' % secrets.token_hex(6))
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        f.write(content)
    try:
        return fn(path)
    finally:
        os.remove(path)


def db_command(r, tool, cnf, extra):
    binary = os.path.join(r['bin'], tool) if r['bin'] else tool
    cmd = [binary, '--defaults-extra-file=' + cnf] + extra
    if r['container']:
        return ['docker', 'exec', '-i', r['container']] + cmd
    return cmd


def dump_db(st, target_file):
    p = db_params(st)
    r = db_runner(st, p)

    def do(cnf):
        cmd = db_command(r, 'mysqldump', cnf, ['--single-transaction', '--quick', '--routines', '--triggers',
                                               '--no-tablespaces', '--default-character-set=utf8mb4', p['db']])
        with tempfile.TemporaryFile() as errf:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=errf)
            with gzip.open(target_file, 'wb') as gz:
                shutil.copyfileobj(proc.stdout, gz, 1024 * 1024)
            proc.wait()
            errf.seek(0)
            err = errf.read().decode('utf-8', errors='replace')
        err = '\n'.join(l for l in err.splitlines() if 'password on the command line' not in l and 'Deprecated' not in l)
        return proc.returncode, err
    code, err = with_defaults_file(r, p, do)
    if code != 0:
        die('database dump failed: %s' % err.strip()[:500])
    return p['db']


def restore_db(st, source_file):
    p = db_params(st)
    r = db_runner(st, p)

    def do(cnf):
        cmd = db_command(r, 'mysql', cnf, ['--default-character-set=utf8mb4', p['db']])
        with tempfile.TemporaryFile() as errf:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=errf)
            with gzip.open(source_file, 'rb') as gz:
                shutil.copyfileobj(gz, proc.stdin, 1024 * 1024)
            proc.stdin.close()
            proc.wait()
            errf.seek(0)
            err = errf.read().decode('utf-8', errors='replace')
        return proc.returncode, err
    code, err = with_defaults_file(r, p, do)
    if code != 0:
        die('database restore failed: %s' % err.strip()[:500])


# ---------------------------------------------------------------- backup / restore

def tar_from_home(st, rels, target_file, exclude=()):
    if st['mode'] == 'docker':
        existing = [r for r in rels if run(['docker', 'exec', st['container'], 'test', '-e', DOCKER_HOME + '/' + r])[0] == 0]
        if not existing:
            return False
        ex = ' '.join('--exclude=%s' % shlex.quote(e) for e in exclude)
        cmd = ['docker', 'exec', st['container'], 'sh', '-c',
               'cd %s && tar czf - %s %s' % (DOCKER_HOME, ex, ' '.join(shlex.quote(r) for r in existing))]
        with open(target_file, 'wb') as f:
            proc = subprocess.run(cmd, stdout=f, stderr=subprocess.PIPE)
        return proc.returncode == 0
    existing = [r for r in rels if os.path.exists(h_path(st, r))]
    if not existing:
        return False
    cmd = ['tar', 'czf', target_file] + ['--exclude=%s' % e for e in exclude] + ['-C', st['home']] + existing
    code, text = run(cmd, timeout=7200)
    if code not in (0, 1):
        die('tar failed: %s' % text[-400:])
    return True


def human_size(n):
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or unit == 'GB':
            return '%.1f %s' % (n, unit) if unit != 'B' else '%d B' % n
        n /= 1024.0


def dir_size(path):
    code, text = run(['du', '-sb', path], timeout=600)
    try:
        return int(text.split()[0])
    except (ValueError, IndexError):
        return 0


def make_backup(st, label, full=False, with_db=True):
    root = backup_root()
    name = '%s-%s' % (now_stamp(), re.sub(r'[^a-zA-Z0-9_-]+', '-', label or 'manual').strip('-')[:40])
    target = os.path.join(root, name)
    free = shutil.disk_usage(root).free
    if full and st['mode'] == 'native':
        size = dir_size(st['home'])
        if size * 1.2 > free:
            need('disk_full', 'not enough free disk for a full backup (%d MB needed, %d MB free): ask the user which old '
                 'backups in %s may be deleted' % (size // 1048576, free // 1048576, root))
    if free < 512 * 1048576:
        need('disk_full', 'less than 512 MB free in %s: ask the user which old backups may be deleted' % root)
    os.makedirs(target, mode=0o700)
    manifest = {'name': name, 'label': label, 'createdAt': datetime.datetime.now().isoformat(timespec='seconds'),
                'mode': st['mode'], 'home': st['home'], 'container': st.get('container'), 'parts': []}
    print('BACKUP %s' % target, flush=True)
    if with_db:
        print('DUMPING database (can take a few minutes)', flush=True)
        manifest['database'] = dump_db(st, os.path.join(target, 'db.sql.gz'))
        manifest['parts'].append('db')
    if tar_from_home(st, list(CONFIG_PATHS), os.path.join(target, 'config.tar.gz'), exclude=('*.pid',)):
        manifest['parts'].append('config')
    with open(os.path.join(target, 'modules.txt'), 'w', encoding='utf-8') as f:
        for n, t, v in installed_modules(st):
            f.write('%s %s %s\n' % (n, t, v))
    if os.path.isdir('/etc/nginx'):
        code, text = run(['tar', 'czf', os.path.join(target, 'nginx.tar.gz'), '-C', '/', 'etc/nginx'])
        if code in (0, 1):
            manifest['parts'].append('nginx')
    if full:
        print('ARCHIVING the whole EzyPlatform folder (logs excluded, can take a while)', flush=True)
        if tar_from_home(st, ['.'], os.path.join(target, 'home.tar.gz'), exclude=('./logs', './logs/*', '*.pid')):
            manifest['parts'].append('home')
    with open(os.path.join(target, 'manifest.json'), 'w', encoding='utf-8') as f:
        json.dump(manifest, f, indent=2)
    for fn in os.listdir(target):
        os.chmod(os.path.join(target, fn), 0o600)
    out('RESULT_BACKUP', target)
    out('RESULT_PARTS', ','.join(manifest['parts']))
    out('RESULT_SIZE', human_size(dir_size(target)))
    return target


def cmd_backup(args):
    st = S()
    make_backup(st, args.label, full=args.full, with_db=not args.no_db)


def cmd_backups(args):
    root = backup_root()
    items = sorted(os.listdir(root))
    for name in items:
        path = os.path.join(root, name)
        if not os.path.isdir(path) or name in ('content', 'files'):
            continue
        parts = []
        try:
            with open(os.path.join(path, 'manifest.json'), encoding='utf-8') as f:
                parts = json.load(f).get('parts', [])
        except (OSError, ValueError):
            pass
        print('%s parts=%s size=%s' % (name, ','.join(parts), human_size(dir_size(path))))
    for sub in ('content', 'files'):
        p = os.path.join(root, sub)
        if os.path.isdir(p):
            print('%s/ %d items size=%s' % (sub, len(os.listdir(p)), human_size(dir_size(p))))
    out('backup_root', root)
    out('disk_free_gb', round(shutil.disk_usage(root).free / 1024 ** 3, 1))


def resolve_backup(name):
    root = backup_root()
    path = os.path.join(root, name) if not name.startswith('/') else name
    if not os.path.isfile(os.path.join(path, 'manifest.json')):
        die('%s is not a backup made by this skill (run backups)' % path)
    return path


def cmd_restore(args):
    st = S()
    path = resolve_backup(args.name)
    with open(os.path.join(path, 'manifest.json'), encoding='utf-8') as f:
        manifest = json.load(f)
    part = args.part
    if part not in manifest.get('parts', []):
        die('backup %s has no part "%s" (parts: %s)' % (manifest['name'], part, ','.join(manifest.get('parts', []))))
    out('restore_from', path)
    out('part', part)
    out('backup_created_at', manifest.get('createdAt'))
    effect = {
        'db': ('replaces every table that is in the backup with its content at %s: everything written to them after '
               'that is lost; tables created later (plugins installed after the backup) are kept as they are'
               % manifest.get('createdAt')),
        'config': 'overwrites the settings folders (settings, admin/web/socket settings, active module lists) and restarts',
        'nginx': 'overwrites /etc/nginx, checks it and reloads nginx',
        'home': 'overwrites every file of the EzyPlatform folder (modules, settings, uploads) and restarts',
    }[part]
    out('effect', effect)
    if not args.yes:
        print('DRY_RUN: nothing changed. Tell the user exactly what is lost, get an explicit yes, then run again with --yes')
        return
    print('SAFETY BACKUP before restoring', flush=True)
    make_backup(st, 'before-restore-' + part, full=(part == 'home'), with_db=(part in ('db', 'home')))
    if part == 'db':
        restore_db(st, os.path.join(path, 'db.sql.gz'))
    elif part in ('config', 'home'):
        archive = os.path.join(path, 'config.tar.gz' if part == 'config' else 'home.tar.gz')
        if st['mode'] == 'docker':
            with open(archive, 'rb') as f:
                proc = subprocess.run(['docker', 'exec', '-i', st['container'], 'tar', 'xzf', '-', '-C', DOCKER_HOME],
                                      stdin=f, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            if proc.returncode != 0:
                die('extract failed: %s' % proc.stdout.decode('utf-8', errors='replace')[-400:])
        else:
            code, text = run(['tar', 'xzf', archive, '-C', st['home']] + (['--same-owner'] if is_root() else []), timeout=7200)
            if code != 0:
                die('extract failed: %s' % text[-400:])
    elif part == 'nginx':
        code, text = run(['tar', 'xzf', os.path.join(path, 'nginx.tar.gz'), '-C', '/'])
        code, text = run(['nginx', '-t'])
        if code != 0:
            die('restored nginx config does not pass nginx -t: %s (the safety backup can be restored)' % text[-400:])
        run(['systemctl', 'reload', 'nginx'])
    out('RESULT_RESTORED', part)
    if part in ('db', 'config', 'home'):
        print('NEXT: run service restart all so the servers read the restored data')


# ---------------------------------------------------------------- files

def guard_path(st, path, write):
    real = os.path.realpath(path)
    if st.get('mode') == 'native':
        for rel in MODULE_FOLDERS.values():
            base = os.path.realpath(os.path.join(st['home'], rel))
            if real.startswith(base + os.sep) and write:
                need('module_file', '%s belongs to an installed plugin/theme. Module files are signed and must never change '
                     '(the change is treated as tampering and is lost on the next update). Change the site through '
                     'content (pages, fragments, posts, menus, settings, media) or build a separate plugin instead.' % path)
    base = os.path.basename(real)
    if not write and (base in SECRET_NAMES or '/.ezy/' in real or real.startswith('/etc/letsencrypt/')
                      or real.startswith('/etc/ssh/') or '/.ssh/' in real or real.startswith('/etc/shadow')):
        need('secret_file', '%s holds secrets and is never printed' % path)
    return real


def resolve_file(st, path):
    if path.startswith('home:'):
        st = S()
        if st['mode'] == 'docker':
            die('home: files of a Docker install can be read (cat) but not written here: change the site through content and the admin API')
        return os.path.join(st['home'], path[len('home:'):].lstrip('/'))
    return os.path.expanduser(path)


def backup_file(real):
    if not os.path.isfile(real):
        return ''
    target = os.path.join(backup_root(), 'files', now_stamp(), real.lstrip('/'))
    os.makedirs(os.path.dirname(target), exist_ok=True)
    shutil.copy2(real, target)
    return target


def cmd_cat(args):
    st = load_state()
    if args.path.startswith('home:') and S()['mode'] == 'docker':
        rel = args.path[len('home:'):].lstrip('/')
        guard_path({}, '/' + rel, write=False)
        lines = h_read(rel).splitlines()
    else:
        real = guard_path(st, resolve_file(st, args.path), write=False)
        try:
            with open(real, encoding='utf-8', errors='replace') as f:
                lines = f.read().splitlines()
        except OSError as e:
            die(str(e))
    start = max(1, args.start)
    end = min(len(lines), args.end) if args.end else len(lines)
    for i in range(start - 1, end):
        print('%6d\t%s' % (i + 1, lines[i]))
    out('LINES', '%d-%d of %d' % (start, end, len(lines)))


def write_atomic(real, data):
    os.makedirs(os.path.dirname(real) or '.', exist_ok=True)
    mode = os.stat(real).st_mode & 0o777 if os.path.exists(real) else 0o644
    owner = (os.stat(real).st_uid, os.stat(real).st_gid) if os.path.exists(real) else None
    tmp = real + '.ezyvps-tmp'
    with open(tmp, 'wb') as f:
        f.write(data)
    os.chmod(tmp, mode)
    if owner and is_root():
        os.chown(tmp, owner[0], owner[1])
    os.replace(tmp, real)


def cmd_write(args):
    st = load_state()
    real = guard_path(st, resolve_file(st, args.path), write=True)
    data = base64.b64decode(INPUT.get('data_b64', ''))
    saved = backup_file(real)
    write_atomic(real, data)
    out('RESULT_WRITTEN', '%s (%d bytes)' % (real, len(data)))
    out('RESULT_PREVIOUS', saved or 'none (new file)')


def cmd_replace(args):
    st = load_state()
    real = guard_path(st, resolve_file(st, args.path), write=True)
    old = base64.b64decode(INPUT.get('old_b64', '')).decode('utf-8')
    new = base64.b64decode(INPUT.get('new_b64', '')).decode('utf-8')
    try:
        with open(real, encoding='utf-8') as f:
            text = f.read()
    except OSError as e:
        die(str(e))
    count = text.count(old)
    if count == 0:
        die('old text not found in %s' % real)
    if count > 1 and not args.all:
        die('old text found %d times in %s: give more context or use --all' % (count, real))
    saved = backup_file(real)
    write_atomic(real, (text.replace(old, new) if args.all else text.replace(old, new, 1)).encode('utf-8'))
    out('RESULT_REPLACED', '%d in %s' % (count if args.all else 1, real))
    out('RESULT_PREVIOUS', saved)


# ---------------------------------------------------------------- plugins / market

def market_project(name):
    res = call('GET', MARKET_URL + '/api/v1/released-projects/' + urllib.parse.quote(name), timeout=30)
    return res.json() if res.status == 200 else None


def strip_html(text):
    return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', text or '')).strip()


def cmd_market_search(args):
    q = {'keyword': args.keyword or '', 'lastPage': 'false', 'limit': str(args.limit)}
    if args.type:
        q['moduleType'] = args.type
    res = call('GET', MARKET_URL + '/api/v1/released-projects?' + urllib.parse.urlencode(q), timeout=30)
    if res.status != 200:
        die('market search failed: HTTP %s' % res.status)
    items = (res.json() or {}).get('items') or []
    for it in items:
        latest = (it.get('latestVersion') or {}).get('name') or '?'
        price = it.get('price') or 0
        print('%s | %s | %s | v%s | %s | %s' % (
            it.get('name'), it.get('displayName'), ','.join(it.get('includeModuleTypes') or []), latest,
            'free' if not price else price, strip_html(it.get('shortDescription'))[:160]))
    out('RESULT_COUNT', len(items))


def project_status(name):
    res = api('GET', '/api/v1/projects/' + urllib.parse.quote(name))
    if res.status == 403:
        return {'error': 'forbidden'}
    if res.status == 404:
        return {'installed': False}
    if res.status != 200:
        return {'error': 'http_%s' % res.status}
    version = (res.json() or {}).get('version')
    t = api('GET', '/api/v1/projects/%s/module-types' % urllib.parse.quote(name))
    a = api('GET', '/api/v1/projects/%s/module-types?active=true' % urllib.parse.quote(name))
    return {'installed': True, 'version': version,
            'module_types': (t.json() if t.status == 200 else []) or [],
            'active_types': (a.json() if a.status == 200 else []) or []}


def action_of(st, market):
    latest = ((market or {}).get('latestVersion') or {}).get('name')
    if not st.get('installed'):
        return 'install'
    if latest and version_tuple(st['version']) < version_tuple(latest):
        return 'upgrade'
    if set(st['module_types']) - set(st['active_types']):
        return 'activate'
    return 'none'


def cmd_plugins(args):
    todo = []
    for name in args.names:
        st = project_status(name)
        if st.get('error') == 'forbidden':
            need('plugin_permission', 'this admin account cannot manage plugins: sign in with a super admin')
        market = market_project(name) or {}
        price = market.get('price') or 0
        action = action_of(st, market)
        print('%s installed=%s version=%s latest=%s active=%s price=%s ACTION=%s' % (
            name, 'yes' if st.get('installed') else 'no', st.get('version') or '-',
            (market.get('latestVersion') or {}).get('name') or 'unknown',
            ','.join(st.get('active_types') or []) or 'none', 'free' if not price else price, action))
        if action != 'none':
            todo.append(name)
    out('TODO', ','.join(todo) or 'none')


DEPENDENCY_ERRORS = ('projectMissingDependencies', 'projectInactiveDependencies', 'projectNeedToUpdateDependencies')


def dependency_names(data):
    names = []
    if isinstance(data, dict):
        for key in DEPENDENCY_ERRORS:
            for item in data.get(key) or []:
                name = item.get('projectName') if isinstance(item, dict) else item
                if name and name not in names:
                    names.append(str(name))
    return names


def install_project(name, args, version=None, chain=()):
    if name in chain:
        die('dependency loop: %s' % ' -> '.join(chain + (name,)))
    market = market_project(name)
    if not market:
        die('%s is not on the market %s' % (name, MARKET_URL))
    if (market.get('price') or 0) and not args.paid_ok:
        need('paid_plugin', '%s costs %s: never buy for the user; ask first' % (name, market.get('price')))
    version = version or (market.get('latestVersion') or {}).get('name')
    before = project_status(name)
    if before.get('error') == 'forbidden':
        need('plugin_permission', 'this admin account cannot install plugins: use a super admin account')
    if before.get('installed') and version_tuple(before.get('version')) >= version_tuple(version):
        out('RESULT_INSTALL_%s' % name, 'already_%s' % before.get('version'))
    else:
        print('INSTALLING %s %s from %s' % (name, version, MARKET_URL), flush=True)
        res = api('POST', '/api/v1/projects/%s/%s/install?marketUrl=%s' % (
            urllib.parse.quote(name), urllib.parse.quote(version), urllib.parse.quote(MARKET_URL)), body=b'', timeout=900)
        if res.status not in (200, 204):
            die('install %s failed: HTTP %s %s' % (name, res.status, res.text()[:300]))
        after = project_status(name)
        if not after.get('installed') or version_tuple(after.get('version')) < version_tuple(version):
            die('the admin did not install %s %s: read logs admin --errors' % (name, version))
        out('RESULT_INSTALL_%s' % name, after.get('version'))
    module_types = market.get('includeModuleTypes') or before.get('module_types') or []
    for attempt in range(6):
        print('ACTIVATING %s (%s)' % (name, ','.join(module_types)), flush=True)
        res = api('POST', '/api/v1/projects/%s/activate' % urllib.parse.quote(name),
                  body={'moduleTypes': module_types, 'restart': False}, timeout=180)
        if res.status in (0, 200, 204):
            return module_types
        deps = dependency_names(res.json()) if res.status == 403 else []
        if not deps:
            die('activate %s failed: HTTP %s %s' % (name, res.status, res.text()[:300]))
        print('DEPENDENCIES of %s: %s' % (name, ','.join(deps)), flush=True)
        for dep in deps:
            install_project(dep, args, chain=chain + (name,))
    die('activate %s still fails after installing its dependencies' % name)


def cmd_plugin_install(args):
    st = S()
    types = install_project(args.name, args, version=args.version)
    if args.no_restart:
        out('RESULT_RESTART_NEEDED', 'true')
        return
    print('RESTARTING admin and web (1-3 minutes)', flush=True)
    api('POST', '/api/v1/projects/%s/activate' % urllib.parse.quote(args.name),
        body={'moduleTypes': types, 'restart': True}, timeout=180)
    time.sleep(8)
    if not wait_http(admin_base(st) + '/', args.timeout):
        die('the admin did not come back: logs admin --errors')
    wait_http(web_base(st) + '/', 180)
    after = project_status(args.name)
    out('RESULT_VERSION', after.get('version'))
    out('RESULT_ACTIVE_TYPES', ','.join(after.get('active_types') or []) or 'none')


def module_dependencies(st, name):
    deps = []
    for mtype, rel in MODULE_FOLDERS.items():
        props = parse_properties(h_read('%s/%s/module.properties' % (rel, name)))
        for dep in (props.get('dependencies') or '').split(','):
            dep = dep.strip()
            if dep and dep not in deps:
                deps.append(dep)
    return deps


def cli_install_with_dependencies(st, name, chain=()):
    if name in chain:
        return
    if not [t for n, t, v in installed_modules(st) if n == name]:
        code, text = cli(st, 'install %s' % name)
        print(text.strip()[-300:])
    types = [t for n, t, v in installed_modules(st) if n == name]
    if not types:
        die('%s was not installed: read the output above' % name)
    for dep in module_dependencies(st, name):
        print('DEPENDENCY of %s: %s' % (name, dep), flush=True)
        cli_install_with_dependencies(st, dep, chain + (name,))
    for t in types:
        code, text = cli(st, 'activate %s %s' % (t, name))
        print(text.strip()[-200:])
    out('RESULT_CLI_INSTALLED_%s' % name, ','.join(types))


def cmd_ezylogin_bootstrap(args):
    st = S()
    probe = call('POST', admin_base(st) + '/ezylogin/api/v1/cli/me/token', body={}, timeout=20)
    out('ezylogin_probe', probe.status)
    if probe.status in (400, 403):
        out('RESULT_EZYLOGIN', 'already_active')
        return
    if not args.yes:
        print('DRY_RUN: installs EzyLogin from the market with the EzyPlatform CLI on the VPS, activates it and restarts '
              'admin and web (1-3 minutes). Run again with --yes after the user agrees')
        return
    cli_install_with_dependencies(st, 'ezylogin')
    args.target, args.action = 'all', 'restart'
    cmd_service(args)


# ---------------------------------------------------------------- content

def read_text(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def read_opt(path):
    return read_text(path) if os.path.isfile(path) else ''


def write_text(path, text):
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)


def load_meta(folder, lang=None):
    path = os.path.join(folder, 'meta.%s.json' % lang if lang else 'meta.json')
    if not os.path.isfile(path):
        return {}
    try:
        return json.loads(read_text(path) or '{}')
    except ValueError:
        die('%s is not valid JSON' % path)


def region_file(folder, region, lang=None):
    return os.path.join(folder, '%s.%s.html' % (region, lang) if lang else '%s.html' % region)


def get_post_by_slug(slug, lang=None):
    q = '?i18n_lang=' + urllib.parse.quote(lang) if lang else ''
    res = api('GET', '/ezyarticle/api/v1/post-by-slug/' + urllib.parse.quote(slug) + q)
    if res.status == 404:
        return None
    if res.status == 403:
        need('content_permission', 'this admin account cannot manage EzyArticle posts')
    if res.status != 200:
        die('cannot read %s: HTTP %s %s' % (slug, res.status, res.text()[:300]))
    return res.json() or {}


def get_fragment(page, name, lang=None):
    res = api('GET', '/ezyarticle/api/v1/pages/%s/fragments/%s' % (urllib.parse.quote(page), urllib.parse.quote(name)))
    if res.status == 404:
        return None
    if res.status != 200:
        die('cannot read fragment %s/%s: HTTP %s %s' % (page, name, res.status, res.text()[:300]))
    data = res.json() or {}
    if lang and data.get('id'):
        r2 = api('GET', '/ezyarticle/api/v1/posts/%s?i18n_lang=%s' % (data['id'], urllib.parse.quote(lang)))
        if r2.status == 200:
            return r2.json() or {}
    return data


def get_item(meta, lang=None):
    if meta.get('pageFragmentPageName') and meta.get('pageFragmentName'):
        return get_fragment(meta['pageFragmentPageName'], meta['pageFragmentName'], lang)
    return get_post_by_slug(meta['slug'], lang)


def site_langs():
    res = api('GET', '/api/v1/settings')
    items = ((res.json() or {}).get('items') or []) if res.status == 200 else []
    settings = {it.get('name'): it.get('value') for it in items if isinstance(it, dict)}
    langs = []
    try:
        raw = settings.get('web_languages')
        for it in json.loads(raw) if isinstance(raw, str) else (raw or []):
            code = it.get('code') if isinstance(it, dict) else it
            if code:
                langs.append(str(code))
    except (ValueError, TypeError):
        pass
    return settings.get('web_default_language') or '', langs


def cmd_content_list(args):
    token_value = token()
    next_token = ''
    count = 0
    while True:
        q = {'limit': '50'}
        if next_token:
            q['nextPageToken'] = next_token
        res = call('GET', admin_base() + '/ezyarticle/api/v1/posts?' + urllib.parse.urlencode(q), token=token_value)
        if res.status != 200:
            die('list failed: HTTP %s %s' % (res.status, res.text()[:300]))
        data = res.json() or {}
        for it in data.get('items') or []:
            if args.type and it.get('postType') != args.type:
                continue
            print('%s | %s | %s | %s | %s' % (it.get('id'), it.get('postType'), it.get('status'), it.get('slug'),
                                              (it.get('title') or '')[:80]))
            count += 1
        next_token = (data.get('pageToken') or {}).get('next') or data.get('nextPageToken')
        if not next_token or not data.get('items') or (data.get('continuation') or {}).get('hasNext') is False:
            break
    res = api('GET', '/ezyarticle/api/v1/pages/fragments')
    if res.status == 200 and isinstance(res.json(), dict):
        for page, names in sorted(res.json().items()):
            print('fragments %s: %s' % (page, ','.join(names) if isinstance(names, list) else names))
    out('RESULT_COUNT', count)


def cmd_content_pull(args):
    folder = os.path.expanduser(args.dir)
    if args.fragment:
        page, _, name = args.fragment.partition('/')
        meta = {'kind': 'fragment', 'pageFragmentPageName': page, 'pageFragmentName': name, 'postType': 'FRAGMENT'}
    else:
        meta = {'slug': args.slug}
    item = get_item(meta, args.lang)
    if item is None:
        out('RESULT_PULL', 'not_found')
        return
    for region, key in (('content', 'content'), ('head', 'additionalHead'), ('foot', 'additionalFoot')):
        target = region_file(folder, region, args.lang)
        value = item.get(key) or ''
        if os.path.exists(target) and not args.force and read_text(target).strip() != value.strip():
            die('%s differs from the server; pull with --force to overwrite (the local edit is lost)' % target)
        if value or region == 'content':
            write_text(target, value)
    if not args.lang:
        old = load_meta(folder)
        for key in ('slug', 'title', 'summary', 'postType', 'contentType', 'status', 'pageFragmentPageName', 'pageFragmentName'):
            if item.get(key) not in (None, ''):
                old[key] = item[key]
        old.update({k: v for k, v in meta.items() if v})
        old.setdefault('kind', 'fragment' if old.get('pageFragmentName') else ('post' if old.get('postType') in ('POST', 'BLOG', 'NEWS') else 'page'))
        write_text(os.path.join(folder, 'meta.json'), json.dumps(old, ensure_ascii=False, indent=2) + '\n')
    else:
        write_text(os.path.join(folder, 'meta.%s.json' % args.lang),
                   json.dumps({'title': item.get('title') or ''}, ensure_ascii=False, indent=2) + '\n')
    out('RESULT_PULL', 'ok id=%s status=%s' % (item.get('id'), item.get('status')))
    out('RESULT_DIR', folder)


def folder_langs(folder):
    langs = []
    for name in sorted(os.listdir(folder)):
        m = re.match(r'^(content|head|foot)\.([a-zA-Z_-]+)\.html$', name)
        if m and m.group(2) not in langs:
            langs.append(m.group(2))
    return langs


def build_body(folder, meta, lang):
    loc = load_meta(folder, lang) if lang else {}
    body = {
        'title': loc.get('title', meta.get('title')) or meta.get('slug') or meta.get('pageFragmentName') or '',
        'summary': loc.get('summary', meta.get('summary')) or '',
        'content': read_opt(region_file(folder, 'content', lang)) or read_opt(region_file(folder, 'content')),
        'additionalHead': read_opt(region_file(folder, 'head', lang)) or read_opt(region_file(folder, 'head')),
        'additionalFoot': read_opt(region_file(folder, 'foot', lang)) or read_opt(region_file(folder, 'foot')),
        'contentType': meta.get('contentType') or 'HTML',
        'status': meta.get('status') or 'DRAFT',
        'postType': meta.get('postType') or 'PAGE',
    }
    if meta.get('pageFragmentPageName'):
        body['pageFragmentPageName'] = meta['pageFragmentPageName']
        body['pageFragmentName'] = meta['pageFragmentName']
        body['postType'] = 'FRAGMENT'
    else:
        body['slug'] = meta['slug']
    for key in ('featuredImageName', 'terms', 'priority'):
        if meta.get(key):
            body[key] = meta[key]
    if lang:
        body['language'] = lang
    return body


def content_key(meta):
    if meta.get('pageFragmentPageName'):
        return 'fragment-%s-%s' % (meta['pageFragmentPageName'], meta['pageFragmentName'])
    return '%s-%s' % ((meta.get('postType') or 'page').lower(), meta['slug'])


def backup_content(meta, langs):
    target = os.path.join(backup_root(), 'content', '%s-%s' % (now_stamp(), content_key(meta)))
    saved = False
    for lang in [None] + langs:
        item = get_item(meta, lang)
        if item is None:
            continue
        os.makedirs(target, mode=0o700, exist_ok=True)
        write_text(os.path.join(target, 'item.%s.json' % lang if lang else 'item.json'),
                   json.dumps(item, ensure_ascii=False, indent=2))
        saved = True
    if saved:
        write_text(os.path.join(target, 'meta.json'), json.dumps(meta, ensure_ascii=False, indent=2))
    return target if saved else ''


def save_simply(body):
    publish = body.get('status') == 'PUBLISHED'
    res = api('POST', SAVE_SIMPLY_API + ('?publish=true' if publish else ''), body=body, timeout=120)
    if res.status == 403:
        need('content_permission', 'this admin account cannot save EzyArticle posts')
    if res.status >= 500:
        meta = {'slug': body.get('slug'), 'pageFragmentPageName': body.get('pageFragmentPageName'),
                'pageFragmentName': body.get('pageFragmentName')}
        after = get_item(meta, body.get('language'))
        if after and (after.get('content') or '').strip() == (body.get('content') or '').strip():
            print('WARNING: HTTP %s %s, but the content WAS saved (id=%s status=%s): a side step on the server failed '
                  '(often post history or a schema mismatch). Read logs admin --errors and tell the user; do not retry '
                  'in a loop' % (res.status, res.text()[:200], after.get('id'), after.get('status')))
            return after
    if res.status not in (200, 204):
        die('save failed (%s): HTTP %s %s' % (body.get('language') or 'default', res.status, res.text()[:400]))
    return res.json() or {}


def cmd_content_push(args):
    folder = os.path.expanduser(args.dir)
    meta = load_meta(folder)
    if not meta.get('slug') and not meta.get('pageFragmentName'):
        die('%s/meta.json needs "slug" (page/post) or "pageFragmentPageName" + "pageFragmentName" (fragment)' % folder)
    if not os.path.isfile(region_file(folder, 'content')):
        die('%s is missing' % region_file(folder, 'content'))
    if args.publish:
        meta = dict(meta, status='PUBLISHED')
    langs = [args.lang] if args.lang else folder_langs(folder)
    plan = langs if args.lang else [None] + langs
    existing = get_item(meta)
    out('item', content_key(meta))
    out('server', 'exists id=%s status=%s' % (existing.get('id'), existing.get('status')) if existing else 'new')
    out('languages', ','.join(l or 'default' for l in plan))
    out('status', meta.get('status') or 'DRAFT')
    if existing and existing.get('status') == 'PUBLISHED' and meta.get('status') != 'PUBLISHED':
        print('NOTE: the server version is PUBLISHED; saving as DRAFT only stores a revision, the live page stays as it is')
    if not args.yes:
        print('DRY_RUN: nothing saved; show the plan to the user and run again with --yes')
        return
    saved = backup_content(meta, [l for l in plan if l]) if existing else ''
    for lang in plan:
        data = save_simply(build_body(folder, meta, lang))
        out('RESULT_SAVED_%s' % (lang or 'default'), 'id=%s status=%s' % (data.get('id'), data.get('status')))
    out('RESULT_BACKUP', saved or 'none (new item)')
    if not meta.get('pageFragmentName'):
        res = api('GET', '/api/v1/settings/web-url')
        web = res.text().strip().strip('"').rstrip('/') if res.status == 200 else ''
        if web:
            path = '/' + meta['slug'] if meta['slug'] != 'home' else '/'
            host = urllib.parse.urlparse(web).hostname or ''
            if host in ('localhost', '127.0.0.1'):
                out('RESULT_URL_ON_VPS', web + path)
                print('NOTE: the site address saved in the admin is local to the VPS: open it on this computer through '
                      'the tunnel (vps.py tunnel -> WEB_URL + %s) or set up a domain' % path)
            else:
                out('RESULT_URL', web + path)
        out('RESULT_PREVIEW_PATH', '/ezyarticle/pages/%s/preview' % urllib.parse.quote(meta['slug']))


def cmd_content_backups(args):
    root = os.path.join(backup_root(), 'content')
    items = sorted(os.listdir(root)) if os.path.isdir(root) else []
    for name in items:
        if not args.match or args.match in name:
            print(name)
    out('content_backup_root', root)


def cmd_content_restore(args):
    root = os.path.join(backup_root(), 'content')
    source = os.path.join(root, args.name) if not args.name.startswith('/') else args.name
    if not os.path.isfile(os.path.join(source, 'item.json')):
        die('%s is not a content backup (run content-backups)' % source)
    meta = json.loads(read_text(os.path.join(source, 'meta.json')))
    files = sorted(f for f in os.listdir(source) if f.startswith('item') and f.endswith('.json'))
    out('restore_from', source)
    out('item', content_key(meta))
    out('files', ','.join(files))
    if not args.yes:
        print('DRY_RUN: run again with --yes after the user agrees (the current server version is backed up first)')
        return
    langs = [f[len('item.'):-len('.json')] for f in files if f != 'item.json']
    out('RESULT_SAFETY_BACKUP', backup_content(meta, langs) or 'none')
    for name in files:
        item = json.loads(read_text(os.path.join(source, name)))
        lang = name[len('item.'):-len('.json')] if name != 'item.json' else None
        body = {
            'title': item.get('title') or '', 'summary': item.get('summary') or '',
            'content': item.get('content') or '', 'additionalHead': item.get('additionalHead') or '',
            'additionalFoot': item.get('additionalFoot') or '', 'contentType': item.get('contentType') or 'HTML',
            'status': item.get('status') or 'DRAFT', 'postType': item.get('postType') or meta.get('postType') or 'PAGE',
        }
        if meta.get('pageFragmentPageName'):
            body.update({'pageFragmentPageName': meta['pageFragmentPageName'], 'pageFragmentName': meta['pageFragmentName'],
                         'postType': 'FRAGMENT'})
        else:
            body['slug'] = item.get('slug') or meta.get('slug')
        if lang:
            body['language'] = lang
        save_simply(body)
        out('RESULT_RESTORED', name)


def cmd_media_upload(args):
    t = token()
    for path in args.files:
        path = os.path.expanduser(path)
        if not os.path.isfile(path):
            die('%s does not exist on the VPS' % path)
        name = os.path.basename(path)
        if any(ch.isspace() for ch in name) or any(ord(ch) > 127 for ch in name):
            die('%s: use an English file name without accents or spaces' % name)
        res = call('GET', admin_base() + '/api/v1/media/%s/contains' % urllib.parse.quote(name), token=t)
        exists = res.status == 200 and (res.json() or {}).get('contains')
        if exists and not args.replace:
            out('media ' + name, 'exists (use --replace to overwrite)')
            continue
        with open(path, 'rb') as f:
            data = f.read()
        boundary = '----EzyVps' + secrets.token_hex(12)
        mime = mimetypes.guess_type(name)[0] or 'application/octet-stream'
        body = ('--%s\r\nContent-Disposition: form-data; name="file"; filename="%s"\r\nContent-Type: %s\r\n\r\n'
                % (boundary, name, mime)).encode('utf-8') + data + ('\r\n--%s--\r\n' % boundary).encode('utf-8')
        url = admin_base() + ('/api/v1/media/%s/replace-by-name' % urllib.parse.quote(name) if exists
                              else '/api/v1/media/add?notPublic=false')
        res = call('POST', url, body=body, token=t, timeout=300, content_type='multipart/form-data; boundary=' + boundary)
        if res.status not in (200, 204):
            die('upload %s failed: HTTP %s %s' % (name, res.status, res.text()[:300]))
        out('media ' + name, '%s url=/api/v1/media/%s?v=%d' % ('replaced' if exists else 'added', name, int(time.time())))


def cmd_api(args):
    body = None
    if INPUT.get('body_b64'):
        body = base64.b64decode(INPUT['body_b64'])
    base = web_base() if args.web else admin_base()
    res = call(args.method.upper(), base + args.path, body=body, token=None if args.web else token(), timeout=args.timeout)
    out('HTTP', res.status)
    data = res.json()
    print(json.dumps(data, ensure_ascii=False, indent=2) if data is not None else res.text()[:20000])
    if res.status >= 400 or res.status == 0:
        sys.exit(2)


def cmd_web_check(args):
    st = S()
    failed = False
    for path in args.path or ['/']:
        res = call('GET', web_base(st) + path, timeout=30)
        html = res.text() if res.status == 200 else ''
        problems = []
        if res.status != 200:
            loc = res.headers.get('Location') or res.headers.get('location') or ''
            problems.append('http_%s%s' % (res.status, ' -> ' + loc if loc else ''))
        visible = re.sub(r'(?is)<(script|style)\b.*?</\1>', '', html)
        for marker in ('ezy:replace', 'ezy:block', 'th:text', '#{', '${'):
            if marker in visible:
                problems.append('unrendered %s' % marker)
        for text in args.expect or []:
            if text not in html:
                problems.append('missing "%s"' % text)
        if re.search(r'<title>[^<]*(not found|404)', html, re.I):
            problems.append('looks like the not-found page')
        out('page ' + path, 'ok' if not problems else '; '.join(problems))
        failed = failed or bool(problems)
    if failed:
        sys.exit(1)


def cmd_site_url(args):
    t = token()
    res = call('GET', admin_base() + '/api/v1/settings/current-server-urls', token=t)
    current = res.json() if res.status == 200 and isinstance(res.json(), dict) else {}
    old_web = call('GET', admin_base() + '/api/v1/settings/web-url', token=t).text().strip()
    out('web_url_now', old_web or 'none')
    if not args.web and not args.admin:
        return
    if args.web:
        out('web_url_new', args.web)
    if args.admin:
        out('admin_url_new', args.admin)
    if not args.yes:
        print('DRY_RUN: run again with --yes after the user agrees')
        return
    if args.web:
        r = call('PUT', admin_base() + '/api/v1/settings/set-web-urls', token=t,
                 body={'webUrl': args.web.rstrip('/'), 'currentServerWebUrl': current.get('webUrl') or ''})
        if r.status not in (200, 204):
            die('set web URL failed: HTTP %s %s' % (r.status, r.text()[:300]))
        out('RESULT_WEB_URL', args.web)
    if args.admin:
        r = call('PUT', admin_base() + '/api/v1/settings/set-admin-url', token=t,
                 body={'adminUrl': args.admin.rstrip('/'), 'currentServerAdminUrl': current.get('adminUrl') or ''})
        if r.status not in (200, 204):
            die('set admin URL failed: HTTP %s %s' % (r.status, r.text()[:300]))
        out('RESULT_ADMIN_URL', args.admin)


# ---------------------------------------------------------------- database read / settings

READ_ONLY_SQL = re.compile(r'^\s*(select|show|describe|desc|explain)\b', re.I)
CFR_URL = 'https://github.com/leibnitz27/cfr/releases/download/0.152/cfr-0.152.jar'
SRC_ROOT = '/tmp/ezyvps-src'


def db_query(st, sql, batch=True):
    p = db_params(st)
    r = db_runner(st, p)

    def do(cnf):
        extra = ['--default-character-set=utf8mb4'] + (['--batch'] if batch else ['--table']) + ['-e', sql, p['db']]
        cmd = db_command(r, 'mysql', cnf, extra)
        return run(cmd, timeout=300)
    return with_defaults_file(r, p, do)


def cmd_sql(args):
    st = S()
    if not READ_ONLY_SQL.match(args.query) or ';' in args.query.strip().rstrip(';'):
        need('sql_write', 'only one SELECT/SHOW/DESCRIBE/EXPLAIN is allowed here. Data changes go through the admin API; '
             'a direct write needs a backup, the user\'s explicit OK and set-setting (settings) or a reviewed script')
    if re.search(r'\b(password|secret|token|private_key|access_key)\b', args.query, re.I) and not args.allow_sensitive:
        need('sql_sensitive', 'the query reads a sensitive column: select other columns (never print passwords or tokens)')
    code, text = db_query(st, args.query, batch=not args.table)
    lines = text.splitlines()
    print('\n'.join(lines[:args.limit]))
    if len(lines) > args.limit:
        out('TRUNCATED', '%d of %d lines' % (args.limit, len(lines)))
    sys.exit(0 if code == 0 else 1)


def sql_quote(value):
    return "'" + value.replace('\\', '\\\\').replace("'", "''") + "'"


def get_setting_row(st, name):
    code, text = db_query(st, "SELECT data_type, setting_value FROM ezy_settings WHERE setting_name = %s" % sql_quote(name))
    if code != 0:
        die('cannot read setting %s: %s' % (name, text[-300:]))
    lines = text.splitlines()
    if len(lines) < 2:
        return None
    data_type, _, value = lines[1].partition('\t')
    return {'data_type': data_type, 'value': value}


def set_setting(st, name, value, data_type, label):
    before = get_setting_row(st, name)
    folder = os.path.join(backup_root(), 'settings')
    os.makedirs(folder, mode=0o700, exist_ok=True)
    saved = os.path.join(folder, '%s-%s.json' % (now_stamp(), name))
    write_text(saved, json.dumps({'setting_name': name, 'before': before, 'after': value, 'label': label}, indent=2))
    os.chmod(saved, 0o600)
    sql = ("INSERT INTO ezy_settings (setting_name, data_type, setting_value, created_at, updated_at) "
           "VALUES (%s, %s, %s, NOW(), NOW()) ON DUPLICATE KEY UPDATE setting_value = VALUES(setting_value), "
           "updated_at = NOW()") % (sql_quote(name), sql_quote(data_type), sql_quote(value))
    p = db_params(st)
    r = db_runner(st, p)

    def do(cnf):
        return run(db_command(r, 'mysql', cnf, ['--default-character-set=utf8mb4', '-e', sql, p['db']]), timeout=120)
    code, text = with_defaults_file(r, p, do)
    if code != 0:
        die('cannot write setting %s: %s' % (name, text[-300:]))
    out('RESULT_SETTING', '%s=%s (before: %s)' % (name, value, before['value'] if before else 'not set'))
    out('RESULT_SETTING_BACKUP', saved)


def cmd_enable_cli_login(args):
    st = S()
    before = get_setting_row(st, 'ezylogin_allow_admin_cli_login')
    out('ezylogin_allow_admin_cli_login', before['value'] if before else 'not set')
    if before and before['value'].strip().lower() == 'true':
        out('RESULT_SETTING', 'already enabled')
        return
    set_setting(st, 'ezylogin_allow_admin_cli_login', 'true', 'BOOLEAN', 'enable admin CLI login')
    probe = call('POST', admin_base(st) + '/ezylogin/api/v1/cli/me/token', body={}, timeout=20)
    out('RESULT_PROBE', 'enabled' if probe.status == 400 else 'http_%s' % probe.status)


def cmd_set_setting(args):
    st = S()
    before = get_setting_row(st, args.name)
    out('setting', args.name)
    out('before', before['value'][:200] if before else 'not set')
    out('after', args.value[:200])
    if not args.yes:
        print('DRY_RUN: prefer the admin API/UI for settings; run again with --yes only when the user agreed '
              '(the previous value is saved to <backups>/settings/)')
        return
    set_setting(st, args.name, args.value, args.data_type or (before['data_type'] if before else 'STRING'), 'set-setting')


# ---------------------------------------------------------------- learn the code: jars, resources, decompile

def all_jars(st, module=None):
    rels = []
    folders = ['lib', 'admin/lib', 'web/lib', 'socket/lib'] if not module else []
    for mtype, rel in MODULE_FOLDERS.items():
        for name in h_list(st, rel):
            if not module or name == module:
                folders.append('%s/%s/lib' % (rel, name))
    for folder in folders:
        for f in h_list(st, folder):
            if f.endswith('.jar'):
                rels.append(folder + '/' + f)
    return rels


def local_jar(st, rel):
    if st['mode'] == 'native':
        return h_path(st, rel)
    target = os.path.join(SRC_ROOT, '.jars', rel)
    if not os.path.isfile(target):
        os.makedirs(os.path.dirname(target), exist_ok=True)
        code, text = run(['docker', 'cp', '%s:%s/%s' % (st['container'], DOCKER_HOME, rel), target], timeout=300)
        if code != 0:
            die('cannot copy %s out of the container: %s' % (rel, text[-200:]))
    return target


def cmd_jars(args):
    st = S()
    for rel in all_jars(st, args.module):
        if not args.match or args.match.lower() in rel.lower():
            print(rel)


def cmd_find_class(args):
    import zipfile
    st = S()
    pattern = re.compile(args.pattern, re.I)
    found = 0
    for rel in all_jars(st, args.module):
        name = os.path.basename(rel)
        in_module = rel.split('/')[1:2] in (['plugins'], ['themes'], ['apps'])
        if not args.all_jars and not in_module and not name.startswith('ezy'):
            continue
        try:
            with zipfile.ZipFile(local_jar(st, rel)) as z:
                for n in z.namelist():
                    if n.endswith('.class') and '$' not in n and pattern.search(n):
                        print('%s  %s' % (n[:-6].replace('/', '.'), rel))
                        found += 1
                        if found >= args.limit:
                            out('TRUNCATED', 'first %d matches' % args.limit)
                            return
        except (zipfile.BadZipFile, OSError):
            continue
    out('RESULT_MATCHES', found)


def find_java(st):
    if shutil.which('java'):
        return shutil.which('java')
    inst = st.get('installer_dir')
    if inst:
        for root, dirs, files in os.walk(os.path.join(inst, 'jdk')):
            if os.path.basename(root) == 'bin' and 'java' in files:
                return os.path.join(root, 'java')
    return ''


def ensure_cfr():
    path = os.path.join(HELPER_DIR, 'tools', 'cfr.jar')
    if os.path.isfile(path) and os.path.getsize(path) > 100000:
        return path
    os.makedirs(os.path.dirname(path), exist_ok=True)
    print('DOWNLOADING CFR decompiler (2 MB) to %s' % path, flush=True)
    req = urllib.request.Request(CFR_URL, headers={'User-Agent': USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp, open(path + '.part', 'wb') as f:
            shutil.copyfileobj(resp, f)
    except (urllib.error.URLError, OSError) as e:
        die('cannot download CFR: %s' % e)
    os.replace(path + '.part', path)
    return path


def cmd_decompile(args):
    st = S()
    cfr = ensure_cfr()
    jar_rels = [args.jar] if args.jar else []
    if not jar_rels:
        import zipfile
        entry = args.target.replace('.', '/')
        for rel in all_jars(st, args.module):
            try:
                with zipfile.ZipFile(local_jar(st, rel)) as z:
                    if any(n.startswith(entry) for n in z.namelist()):
                        jar_rels.append(rel)
            except (zipfile.BadZipFile, OSError):
                continue
    if not jar_rels:
        die('no jar contains %s: use find-class first' % args.target)
    java = find_java(st)
    for rel in jar_rels[:3]:
        jar = local_jar(st, rel)
        outdir = os.path.join(SRC_ROOT, os.path.basename(rel)[:-4])
        os.makedirs(outdir, exist_ok=True)
        filt = '^' + re.escape(args.target)
        cmd_tail = ['--jarfilter', filt, '--outputdir', outdir, '--silent', 'true']
        if java:
            code, text = run([java, '-jar', cfr, jar] + cmd_tail, timeout=900)
        elif st['mode'] == 'docker':
            run(['docker', 'cp', cfr, '%s:/tmp/cfr.jar' % st['container']])
            run(['docker', 'exec', st['container'], 'mkdir', '-p', '/tmp/ezyvps-src-out'])
            code, text = run(['docker', 'exec', st['container'], 'java', '-jar', '/tmp/cfr.jar', DOCKER_HOME + '/' + rel,
                              '--jarfilter', filt, '--outputdir', '/tmp/ezyvps-src-out', '--silent', 'true'], timeout=900)
            run(['docker', 'cp', '%s:/tmp/ezyvps-src-out/.' % st['container'], outdir])
        else:
            need('java', 'no java on the VPS to run the decompiler')
        files = []
        for root, dirs, names in os.walk(outdir):
            files += [os.path.join(root, n) for n in names if n.endswith('.java')]
        out('RESULT_DECOMPILED %s' % rel, '%s (%d java files)' % (outdir, len(files)))
    print('NEXT: read the sources with cat <file> (grep with sh -- grep -rn ... %s)' % SRC_ROOT)


def cmd_resources(args):
    import zipfile
    st = S()
    shown = 0
    pattern = re.compile(args.match or '.', re.I)
    for mtype, rel in MODULE_FOLDERS.items():
        if args.module not in h_list(st, rel):
            continue
        code, text = h_shell(st, 'cd %s/%s && find resources -type f 2>/dev/null | head -2000' % (rel, args.module), timeout=60)
        for line in text.splitlines():
            if pattern.search(line):
                print('%s/%s/%s' % (rel, args.module, line))
                shown += 1
    if args.in_jars:
        for rel in all_jars(st, args.module):
            try:
                with zipfile.ZipFile(local_jar(st, rel)) as z:
                    for n in z.namelist():
                        if not n.endswith('/') and not n.endswith('.class') and pattern.search(n):
                            print('%s!/%s' % (rel, n))
                            shown += 1
                            if args.extract:
                                target = os.path.join(SRC_ROOT, os.path.basename(rel)[:-4], n)
                                os.makedirs(os.path.dirname(target), exist_ok=True)
                                with z.open(n) as src, open(target, 'wb') as dst:
                                    shutil.copyfileobj(src, dst)
            except (zipfile.BadZipFile, OSError):
                continue
    out('RESULT_COUNT', shown)
    print('NOTE: read a file with cat home:<path> (native) or cat %s/<jar>/<path> after --extract' % SRC_ROOT)


# ---------------------------------------------------------------- domain / nginx / ssl

def resolve_ips(domain):
    try:
        return sorted(set(ai[4][0] for ai in socket.getaddrinfo(domain, None, socket.AF_INET)))
    except socket.gaierror:
        return []


def server_ips():
    ips = public_ips()
    res = call('GET', 'https://api.ipify.org', timeout=10)
    if res.status == 200 and re.match(r'^\d+\.\d+\.\d+\.\d+$', res.text().strip()):
        ips.append(res.text().strip())
    return sorted(set(ips))


def cmd_domain_check(args):
    mine = server_ips()
    out('server_ips', ','.join(mine))
    bad = []
    for d in args.domains:
        ips = resolve_ips(d)
        ok = bool(ips) and all(ip in mine for ip in ips)
        out('dns ' + d, '%s -> %s' % ('ok' if ok else 'NOT_POINTING', ','.join(ips) or 'none'))
        if not ok:
            bad.append(d)
    if bad:
        need('dns', 'add an A record for %s pointing to %s at the domain registrar, wait 5-30 minutes, check again'
             % (', '.join(bad), mine[-1] if mine else 'the VPS IP'))


NGINX_TEMPLATE = """# managed by ezyplatform-vps
server {
    listen 80;
    listen [::]:80;
    server_name %(domain)s;
    client_max_body_size 200m;
    location / {
        proxy_pass http://127.0.0.1:%(port)s;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_read_timeout 300s;
    }
}
"""


def cmd_domain_setup(args):
    st = S()
    pairs = []
    if args.web:
        pairs.append((args.web, st['web_port']))
    if args.admin:
        pairs.append((args.admin, st['admin_port']))
    if not pairs:
        die('give --web <domain> and/or --admin <domain>')
    existing = nginx_server_names()
    missing_pkgs = [p for p, b in (('nginx', 'nginx'), ('certbot', 'certbot')) if not shutil.which(b)]
    if shutil.which('certbot') and not glob.glob('/usr/lib/python3*/dist-packages/certbot_nginx'):
        missing_pkgs.append('python3-certbot-nginx')
    out('missing_packages', ','.join(missing_pkgs) or 'none')
    for domain, port in pairs:
        ips = resolve_ips(domain)
        out('dns ' + domain, ','.join(ips) or 'none')
        conflict = domain in existing and not os.path.isfile('/etc/nginx/sites-available/ezyplatform-%s.conf' % domain)
        out('nginx ' + domain, 'CONFLICT: already configured elsewhere' if conflict else 'will proxy to 127.0.0.1:%s' % port)
        if conflict:
            need('nginx_conflict', '%s already has an nginx config not made by this skill (maybe EzySupport): '
                 'do not overwrite it; show it to the user and decide together' % domain)
    out('ssl', 'certbot --nginx with email %s' % (args.email or 'MISSING'))
    if not args.yes:
        print('DRY_RUN: nothing changed. Explain the plan (packages to install, domains, SSL) to the user and run '
              'again with --yes --install-packages if packages are missing')
        return
    if not args.email:
        die('--email is required for Let\'s Encrypt')
    if missing_pkgs:
        if not args.install_packages:
            need('packages', 'missing %s: ask the user, then add --install-packages' % ','.join(missing_pkgs))
        code, text = sh('export DEBIAN_FRONTEND=noninteractive; apt-get update -q && apt-get install -y -q nginx certbot python3-certbot-nginx', timeout=1200)
        if code != 0:
            die('apt-get failed: %s' % text[-600:])
    if os.path.isdir('/etc/nginx'):
        code, text = run(['tar', 'czf', os.path.join(backup_root(), 'nginx-before-%s.tar.gz' % now_stamp()), '-C', '/', 'etc/nginx'])
    for domain, port in pairs:
        avail = '/etc/nginx/sites-available/ezyplatform-%s.conf' % domain
        write_atomic(avail, (NGINX_TEMPLATE % {'domain': domain, 'port': port}).encode())
        link = '/etc/nginx/sites-enabled/ezyplatform-%s.conf' % domain
        if not os.path.exists(link):
            os.symlink(avail, link)
    code, text = run(['nginx', '-t'])
    if code != 0:
        for domain, port in pairs:
            for p in ('/etc/nginx/sites-enabled/ezyplatform-%s.conf' % domain,):
                if os.path.islink(p):
                    os.remove(p)
        die('nginx -t failed, the new configs were disabled again: %s' % text[-600:])
    run(['systemctl', 'reload', 'nginx'])
    out('RESULT_NGINX', 'reloaded')
    if shutil.which('ufw'):
        code, text = sh('ufw status | head -1')
        if 'active' in text and 'inactive' not in text:
            sh('ufw allow 80/tcp; ufw allow 443/tcp')
    for domain, port in pairs:
        ips = resolve_ips(domain)
        if not ips or not any(ip in server_ips() for ip in ips):
            out('RESULT_SSL ' + domain, 'skipped: DNS does not point to this VPS yet')
            continue
        code, text = run(['certbot', '--nginx', '-d', domain, '--redirect', '--agree-tos', '-m', args.email,
                          '--non-interactive'], timeout=600)
        out('RESULT_SSL ' + domain, 'ok' if code == 0 else 'failed: ' + text.strip().splitlines()[-1][:300] if text.strip() else 'failed')
    print('NEXT: site-url --web https://<web domain> --admin https://<admin domain> (dry run, then --yes), then web-check')


# ---------------------------------------------------------------- autostart / swap

def systemd_escape(command):
    return command.replace('%', '%%').replace('$', '$$')


def cmd_autostart(args):
    st = S()
    out('autostart', autostart_state(st))
    if args.action == 'status':
        return
    if st['mode'] == 'docker':
        out('plan', 'docker update --restart unless-stopped %s' % st['container'])
    else:
        out('plan', 'systemd unit ezyplatform.service (user %s, starts admin then web at boot, cleans stale pid files)' % st['owner'])
    if not args.yes:
        print('DRY_RUN: run again with --yes after the user agrees')
        return
    if st['mode'] == 'docker':
        code, text = run(['docker', 'update', '--restart', 'unless-stopped', st['container']])
        out('RESULT_AUTOSTART', 'ok' if code == 0 else text.strip())
        return
    home = st['home']
    inst = st.get('installer_dir')
    if inst:
        start = 'bash %s start' % shlex.quote(os.path.join(inst, 'ezyplatform-ctl.sh'))
        stop = 'bash %s stop' % shlex.quote(os.path.join(inst, 'ezyplatform-ctl.sh'))
    else:
        start = ('cd %s && for f in admin/.runtime/*.pid web/.runtime/*.pid socket/.runtime/*.pid; do '
                 '[ -f "$f" ] && ! kill -0 "$(cat "$f")" 2>/dev/null && rm -f "$f"; done; '
                 'bash cli.sh "start admin" && sleep 40 && bash cli.sh "start web"') % shlex.quote(home)
        stop = 'cd %s && bash cli.sh "stop web"; bash cli.sh "stop admin"' % shlex.quote(home)
    unit = """[Unit]
Description=EzyPlatform (managed by ezyplatform-vps)
After=network-online.target mysql.service mariadb.service
Wants=network-online.target

[Service]
Type=oneshot
RemainAfterExit=yes
User=%s
ExecStart=/bin/bash -lc %s
ExecStop=/bin/bash -lc %s
TimeoutStartSec=900

[Install]
WantedBy=multi-user.target
""" % (st['owner'], systemd_escape(shlex.quote(java_env_script(st) + start)),
       systemd_escape(shlex.quote(java_env_script(st) + stop)))
    write_atomic('/etc/systemd/system/ezyplatform.service', unit.encode())
    code, text = sh('systemctl daemon-reload && systemctl enable ezyplatform.service')
    out('RESULT_AUTOSTART', 'enabled' if code == 0 else text.strip()[-300:])


def cmd_swap(args):
    mem = mem_info()
    out('ram_mb', mem.get('MemTotal', 0))
    out('swap_mb', mem.get('SwapTotal', 0))
    if args.action == 'status':
        return
    if mem.get('SwapTotal', 0) > 0:
        out('RESULT_SWAP', 'already has swap')
        return
    out('plan', 'create /swapfile %s and enable it at boot' % args.size)
    if not args.yes:
        print('DRY_RUN: run again with --yes after the user agrees')
        return
    code, text = sh('fallocate -l %s /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile && '
                    '(grep -q "^/swapfile" /etc/fstab || echo "/swapfile none swap sw 0 0" >> /etc/fstab)' % shlex.quote(args.size))
    out('RESULT_SWAP', 'ok' if code == 0 else text.strip()[-300:])


# ---------------------------------------------------------------- jobs (long installs)

def cmd_job_start(args):
    os.makedirs(JOBS_DIR, mode=0o700, exist_ok=True)
    name = re.sub(r'[^a-zA-Z0-9_-]', '', args.name)
    log = os.path.join(JOBS_DIR, name + '.log')
    rc = os.path.join(JOBS_DIR, name + '.rc')
    for p in (rc,):
        if os.path.exists(p):
            os.remove(p)
    env = dict(os.environ)
    for k, v in (INPUT.get('env') or {}).items():
        env[k] = v
    script = '%s; echo $? > %s' % (args.command, shlex.quote(rc))
    with open(log, 'wb') as f:
        proc = subprocess.Popen(['setsid', 'bash', '-c', script], stdout=f, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, env=env, cwd=args.cwd or HELPER_DIR, start_new_session=True)
    with open(os.path.join(JOBS_DIR, name + '.pid'), 'w') as f:
        f.write(str(proc.pid))
    out('RESULT_JOB', '%s started pid=%s log=%s' % (name, proc.pid, log))


def cmd_job_status(args):
    name = re.sub(r'[^a-zA-Z0-9_-]', '', args.name)
    log = os.path.join(JOBS_DIR, name + '.log')
    rc = os.path.join(JOBS_DIR, name + '.rc')
    if not os.path.exists(log):
        die('no job %s' % name)
    if os.path.exists(rc):
        out('job', 'finished exit=%s' % read_text(rc).strip())
    else:
        out('job', 'running')
    code, text = run(['tail', '-n', str(args.lines), log])
    print(text)


# ---------------------------------------------------------------- main

def main():
    global INPUT
    parser = argparse.ArgumentParser(prog='ezyvps_remote.py')
    parser.add_argument('--input', action='store_true')
    sub = parser.add_subparsers(dest='command')

    def add(name, fn):
        p = sub.add_parser(name)
        p.set_defaults(fn=fn)
        return p

    p = add('probe', cmd_probe)
    p.add_argument('--home')
    p = add('use-home', cmd_use_home)
    p.add_argument('--home', required=True)
    add('status', cmd_status)
    p = add('service', cmd_service)
    p.add_argument('action', choices=['start', 'stop', 'restart'])
    p.add_argument('target', choices=['all', 'admin', 'web', 'socket'])
    p.add_argument('--timeout', type=int, default=600)
    p = add('cli', cmd_cli)
    p.add_argument('command')
    p = add('logs', cmd_logs)
    p.add_argument('target', choices=TARGETS)
    p.add_argument('--lines', type=int, default=120)
    p.add_argument('--errors', action='store_true')
    p.add_argument('--all-runs', action='store_true')
    p = add('backup', cmd_backup)
    p.add_argument('--label', default='manual')
    p.add_argument('--full', action='store_true')
    p.add_argument('--no-db', action='store_true')
    add('backups', cmd_backups)
    p = add('restore', cmd_restore)
    p.add_argument('name')
    p.add_argument('--part', required=True, choices=['db', 'config', 'nginx', 'home'])
    p.add_argument('--yes', action='store_true')
    p = add('cat', cmd_cat)
    p.add_argument('path')
    p.add_argument('--start', type=int, default=1)
    p.add_argument('--end', type=int, default=0)
    p = add('write', cmd_write)
    p.add_argument('path')
    p = add('replace', cmd_replace)
    p.add_argument('path')
    p.add_argument('--all', action='store_true')
    p = add('market-search', cmd_market_search)
    p.add_argument('keyword', nargs='?', default='')
    p.add_argument('--type', choices=list(MODULE_FOLDERS.keys()))
    p.add_argument('--limit', type=int, default=20)
    p = add('plugins', cmd_plugins)
    p.add_argument('names', nargs='+')
    p = add('plugin-install', cmd_plugin_install)
    p.add_argument('name')
    p.add_argument('--version')
    p.add_argument('--no-restart', action='store_true')
    p.add_argument('--paid-ok', action='store_true')
    p.add_argument('--timeout', type=int, default=600)
    p = add('ezylogin-bootstrap', cmd_ezylogin_bootstrap)
    p.add_argument('--yes', action='store_true')
    p.add_argument('--timeout', type=int, default=600)
    p = add('content-list', cmd_content_list)
    p.add_argument('--type')
    p = add('content-pull', cmd_content_pull)
    p.add_argument('--slug')
    p.add_argument('--fragment')
    p.add_argument('--dir', required=True)
    p.add_argument('--lang')
    p.add_argument('--force', action='store_true')
    p = add('content-push', cmd_content_push)
    p.add_argument('--dir', required=True)
    p.add_argument('--lang')
    p.add_argument('--publish', action='store_true')
    p.add_argument('--yes', action='store_true')
    p = add('content-backups', cmd_content_backups)
    p.add_argument('--match')
    p = add('content-restore', cmd_content_restore)
    p.add_argument('name')
    p.add_argument('--yes', action='store_true')
    p = add('media-upload', cmd_media_upload)
    p.add_argument('files', nargs='+')
    p.add_argument('--replace', action='store_true')
    p = add('api', cmd_api)
    p.add_argument('method')
    p.add_argument('path')
    p.add_argument('--web', action='store_true')
    p.add_argument('--timeout', type=int, default=120)
    p = add('web-check', cmd_web_check)
    p.add_argument('--path', action='append')
    p.add_argument('--expect', action='append')
    p = add('site-url', cmd_site_url)
    p.add_argument('--web')
    p.add_argument('--admin')
    p.add_argument('--yes', action='store_true')
    p = add('sql', cmd_sql)
    p.add_argument('query')
    p.add_argument('--limit', type=int, default=200)
    p.add_argument('--table', action='store_true')
    p.add_argument('--allow-sensitive', action='store_true')
    add('enable-cli-login', cmd_enable_cli_login)
    p = add('set-setting', cmd_set_setting)
    p.add_argument('name')
    p.add_argument('value')
    p.add_argument('--data-type')
    p.add_argument('--yes', action='store_true')
    p = add('jars', cmd_jars)
    p.add_argument('--module')
    p.add_argument('--match')
    p = add('find-class', cmd_find_class)
    p.add_argument('pattern')
    p.add_argument('--module')
    p.add_argument('--limit', type=int, default=100)
    p.add_argument('--all-jars', action='store_true')
    p = add('decompile', cmd_decompile)
    p.add_argument('target')
    p.add_argument('--jar')
    p.add_argument('--module')
    p = add('resources', cmd_resources)
    p.add_argument('module')
    p.add_argument('--match')
    p.add_argument('--in-jars', action='store_true')
    p.add_argument('--extract', action='store_true')
    p = add('domain-check', cmd_domain_check)
    p.add_argument('domains', nargs='+')
    p = add('domain-setup', cmd_domain_setup)
    p.add_argument('--web')
    p.add_argument('--admin')
    p.add_argument('--email')
    p.add_argument('--install-packages', action='store_true')
    p.add_argument('--yes', action='store_true')
    p = add('autostart', cmd_autostart)
    p.add_argument('action', choices=['status', 'enable'])
    p.add_argument('--yes', action='store_true')
    p = add('swap', cmd_swap)
    p.add_argument('action', choices=['status', 'enable'])
    p.add_argument('--size', default='2G')
    p.add_argument('--yes', action='store_true')
    p = add('job-start', cmd_job_start)
    p.add_argument('name')
    p.add_argument('command')
    p.add_argument('--cwd')
    p = add('job-status', cmd_job_status)
    p.add_argument('name')
    p.add_argument('--lines', type=int, default=40)

    args = parser.parse_args()
    if not getattr(args, 'fn', None):
        parser.print_help()
        sys.exit(1)
    if args.input:
        raw = sys.stdin.read()
        try:
            INPUT = json.loads(raw) if raw.strip() else {}
        except ValueError:
            die('bad input')
    args.fn(args)


if __name__ == '__main__':
    main()
