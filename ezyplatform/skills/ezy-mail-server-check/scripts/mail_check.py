#!/usr/bin/env python3
import argparse
import base64
import importlib.util
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

API = '/mail-server/api/v1'
MAIL_PORTS = [25, 587, 465, 143, 993]
PORT_NAMES = {25: 'SMTP (receive)', 587: 'Submission', 465: 'SMTPS', 143: 'IMAP', 993: 'IMAPS'}

HINTS = [
    (r'spamhaus|blocked using|listed at|blocklist|blacklist|\bRBL\b|\bPBL\b',
     'The sending IP is on a block list (often Spamhaus PBL for VPS/residential ranges). Check https://check.spamhaus.org and request removal, or send through an SMTP relay transport.'),
    (r'not authorized to send email directly|NotAuthorizedError',
     'Gmail refuses this IP: usually missing/mismatched PTR (reverse DNS), an IP in a dynamic/PBL range, or no reputation yet. Set PTR to the mail hostname, delist the IP, then retry; or use an SMTP relay.'),
    (r'PTR|reverse DNS|rDNS|reverse lookup',
     'The receiver requires reverse DNS: ask the VPS provider to set PTR <ip> -> <mail hostname>, and make the hostname resolve back to the same IP.'),
    (r'\bSPF\b',
     'SPF failed: the SPF record must allow the IP the server sends from (e.g. "v=spf1 mx ~all" only works if the MX host resolves to the sending IP; otherwise add ip4:<ip>).'),
    (r'DKIM',
     'DKIM problem: the DNS TXT <selector>._domainkey.<domain> must match the key shown in the admin (some DNS panels split long values; that is fine).'),
    (r'DMARC',
     'DMARC rejected the message: SPF or DKIM must pass and be aligned with the From domain.'),
    (r'greylist|try again later|temporar|4\.7\.0|4\.2\.0|451|421',
     'Temporary refusal (greylisting/rate limit): the queue retries automatically; check again in 5-30 minutes.'),
    (r'5\.1\.1|user unknown|no such user|does not exist|recipient rejected|mailbox unavailable',
     'The recipient address does not exist on the receiving server.'),
    (r'timed out|timeout|connection refused|connect failed|unreachable|cannot connect|No route',
     'Cannot connect to the receiver on port 25: the VPS provider probably blocks outbound port 25. Ask them to open it, or add an SMTP relay transport (e.g. a mail provider on port 587).'),
    (r'TLS|certificate|handshake',
     'TLS problem with the receiver: check the server clock and Java version; the receiver may require a modern TLS version.'),
]


def find_ezylogin():
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [os.environ.get('EZYLOGIN_PY')]
    roots = [os.path.join(here, '..', '..')]
    for home_dir in ('.claude/skills', '.agents/skills', '.codex/skills', '.cursor/skills', '.gemini/skills'):
        roots.append(os.path.join(os.path.expanduser('~'), home_dir))
    for root in roots:
        for name in ('ezy-login', 'ezyplatform-ezylogin-cli-login', 'ezylogin-cli'):
            candidates.append(os.path.join(root, name, 'scripts', 'ezylogin.py'))
    for c in candidates:
        if c and os.path.isfile(c):
            return os.path.abspath(c)
    print('ERROR: ezylogin.py not found. Install the "EzyPlatform EzyLogin CLI Login" skill '
          '(folder ezy-login next to this skill) or set EZYLOGIN_PY=/path/to/ezylogin.py.',
          file=sys.stderr)
    sys.exit(4)


def load_ezylogin():
    path = find_ezylogin()
    spec = importlib.util.spec_from_file_location('ezylogin', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.SITE_MODE = 'admin'
    return mod


EZ = None
TIMEOUT = 120


def api(base, method, path, body=None, raw=False):
    data = json.dumps(body).encode() if body is not None else None
    st, txt, ctype = EZ.call(base, method, API + path, data, 'application/json' if data else None, TIMEOUT)
    if raw:
        return st, txt
    if 'json' not in (ctype or ''):
        return st, None
    try:
        return st, json.loads(txt) if txt else None
    except ValueError:
        return st, None


def items_of(data):
    if isinstance(data, dict) and 'items' in data:
        return data['items']
    return data if isinstance(data, list) else []


def fmt_time(ms):
    if not ms:
        return '-'
    return time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(ms / 1000))


def hint_for(text):
    out = []
    for pattern, hint in HINTS:
        if text and re.search(pattern, text, re.I) and hint not in out:
            out.append(hint)
    return out


def resolve_ipv4(host):
    try:
        return sorted({ai[4][0] for ai in socket.getaddrinfo(host, None, socket.AF_INET)})
    except OSError:
        return []


def reverse_dns(ip):
    try:
        return socket.gethostbyaddr(ip)[0].rstrip('.')
    except OSError:
        return None


def tcp_open(host, port, timeout=5):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def external_port_check(ip, ports):
    body = json.dumps({'host': ip, 'ports': ports}).encode()
    req = urllib.request.Request('https://portchecker.io/api/v1/query', data=body, method='POST',
                                 headers={'Content-Type': 'application/json', 'User-Agent': 'mail-server-check/1.0'})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            data = json.loads(r.read().decode())
        return {c['port']: c['status'] for c in data.get('check', [])}
    except Exception as e:
        print('  external port check failed: %s' % e)
        return None


def print_ports(host, ip, external):
    print('\n## Ports of %s (%s)' % (host, ip))
    local_25_blocked = not tcp_open('gmail-smtp-in.l.google.com', 25, 5)
    results = {}
    if external:
        results = external_port_check(ip, MAIL_PORTS) or {}
        source = 'from the Internet (portchecker.io)'
    else:
        for p in MAIL_PORTS:
            results[p] = tcp_open(ip, p)
        source = 'from this computer'
    for p in MAIL_PORTS:
        state = results.get(p)
        print('  %-4d %-15s %s' % (p, PORT_NAMES[p], 'open' if state else ('closed/filtered' if state is False else 'unknown')))
    print('  (checked %s)' % source)
    if not external and local_25_blocked:
        print('  NOTE: this computer cannot reach port 25 of Gmail either: the local network blocks outbound port 25, '
              'so "closed" for port 25 here proves nothing. Use --external-port-check.')
    return results


def cmd_overview(a):
    base = a.base_url
    st, domains = api(base, 'GET', '/domains?limit=50')
    if st != 200 or domains is None:
        print('Mail Server admin API not available on %s (HTTP %s): the Mail Server plugin is not installed/active '
              'or this admin has no permission for it.' % (base, st))
        sys.exit(3)
    domains = items_of(domains)
    print('# Mail Server on %s\n' % base)
    print('## Domains (%d)' % len(domains))
    for d in domains:
        print('  - id=%s %s status=%s verifiedAt=%s catchAll=%s mailboxes=%s' % (
            d.get('id'), d.get('name'), d.get('status'), fmt_time(d.get('verifiedAt')),
            d.get('catchAllAddress') or '-', d.get('mailboxCount')))
    _, mailboxes = api(base, 'GET', '/mailboxes?limit=100')
    mailboxes = items_of(mailboxes)
    print('\n## Mailboxes (%d)' % len(mailboxes))
    for m in mailboxes:
        owner = m.get('ownerAdmin') or m.get('ownerUser') or {}
        print('  - id=%s %s status=%s owner=%s:%s used=%s quota=%s' % (
            m.get('id'), m.get('address'), m.get('status'), m.get('ownerType'),
            owner.get('username') or m.get('ownerId'), m.get('usedBytes'), m.get('quotaBytes') or 'unlimited'))
    _, aliases = api(base, 'GET', '/aliases?limit=100')
    _, lists = api(base, 'GET', '/mailing-lists?limit=100')
    print('\n## Aliases: %d, mailing lists: %d' % (len(items_of(aliases)), len(items_of(lists))))
    for al in items_of(aliases):
        print('  - alias %s' % (al.get('address') or al.get('name') or al))
    _, transports = api(base, 'GET', '/transports')
    transports = items_of(transports)
    print('\n## Transports: %s' % (', '.join('%s(id=%s,%s)' % (t.get('name'), t.get('id'), t.get('type')) for t in transports)
                                   if transports else 'none (DIRECT delivery to the recipient MX on port 25)'))
    _, mine = api(base, 'GET', '/webmail/mailboxes')
    print('\n## Webmail mailboxes owned by this admin: %s' % (
        ', '.join('%s(id=%s)' % (m.get('address'), m.get('id')) for m in items_of(mine)) or 'none'))
    _, counts = api(base, 'GET', '/outbound-queue/status-counts')
    print('\n## Outbound queue: %s' % json.dumps(counts))
    _, queue = api(base, 'GET', '/outbound-queue?limit=%d' % a.queue_limit)
    for q in items_of(queue):
        print('  - #%s %s -> %s [%s] attempts=%s code=%s %s sent=%s' % (
            q.get('id'), q.get('envelopeFrom'), q.get('recipient'), q.get('status'), q.get('attempts'),
            q.get('lastResponseCode') or '-', (q.get('lastError') or '')[:160], fmt_time(q.get('sentAt'))))
        if q.get('status') in ('DEFERRED', 'FAILED'):
            for h in hint_for('%s %s' % (q.get('lastResponseCode'), q.get('lastError'))):
                print('      hint: ' + h)
    st, p25 = api(base, 'POST', '/transports/port-25-check', {})
    print('\n## Outbound port 25 from the server: %s' % (
        ('OK ' + (p25.get('message') or '')) if st == 200 and p25 and p25.get('success')
        else 'BLOCKED/FAILED %s' % json.dumps(p25)))
    if st == 200 and p25 and not p25.get('success'):
        for h in hint_for(p25.get('message') or 'timed out'):
            print('  hint: ' + h)
    mx_hosts = set()
    for d in domains:
        st, dns = api(base, 'POST', '/domains/%s/dns-check' % d.get('id'), {})
        print('\n## DNS of %s: verified=%s status=%s' % (d.get('name'), dns and dns.get('verified'), dns and dns.get('domainStatus')))
        for r in (dns or {}).get('records', []):
            print('  %-6s %-5s %-32s %s%s' % (r.get('name'), r.get('type'), r.get('host'), r.get('status'),
                                            '' if r.get('status') == 'OK' else '  expected: %s  current: %s' % (
                                                r.get('value'), r.get('currentValues'))))
            if r.get('type') == 'MX':
                for v in r.get('currentValues') or []:
                    mx_hosts.add(v.rstrip('.'))
    for host in sorted(mx_hosts):
        ips = resolve_ipv4(host)
        print('\n## Mail host %s -> %s' % (host, ', '.join(ips) or 'NO A RECORD'))
        for ip in ips:
            ptr = reverse_dns(ip)
            fcrdns = ptr and ip in resolve_ipv4(ptr)
            print('  PTR %s -> %s %s' % (ip, ptr or 'MISSING', '(matches)' if ptr and ptr.lower() == host.lower() and fcrdns
                                         else '(does not match the mail host)' if ptr else ''))
            if not ptr:
                print('  hint: ' + HINTS[2][1])
            if not a.skip_ports:
                print_ports(host, ip, a.external_port_check)


def cmd_ports(a):
    ips = resolve_ipv4(a.host) or [a.host]
    for ip in ips:
        print_ports(a.host, ip, a.external_port_check)


def cmd_send_test(a):
    st, res = api(a.base_url, 'POST', '/transports/%d/test' % a.transport, {'fromAddress': a.sender, 'toAddress': a.to})
    print('HTTP %s %s' % (st, json.dumps(res, ensure_ascii=False)))
    if st == 200 and res:
        if res.get('success'):
            print('RESULT: accepted by the receiver (%s). Ask the recipient to check Inbox AND Spam.' % res.get('responseCode'))
        else:
            print('RESULT: refused (%s)' % res.get('responseCode'))
            for h in hint_for('%s %s' % (res.get('responseCode'), res.get('message'))):
                print('  hint: ' + h)
    elif st == 400:
        print('fromAddress must be an ACTIVE mailbox on this server; toAddress must be a valid address.')
    sys.exit(0 if st == 200 and res and res.get('success') else 2)


def cmd_queue(a):
    _, counts = api(a.base_url, 'GET', '/outbound-queue/status-counts')
    print('status counts: %s' % json.dumps(counts))
    _, queue = api(a.base_url, 'GET', '/outbound-queue?limit=%d' % a.limit)
    for q in items_of(queue):
        print('#%s %s -> %s [%s] attempts=%s next=%s code=%s %s' % (
            q.get('id'), q.get('envelopeFrom'), q.get('recipient'), q.get('status'), q.get('attempts'),
            fmt_time(q.get('nextAttemptAt')), q.get('lastResponseCode') or '-', q.get('lastError') or ''))
        for h in hint_for('%s %s' % (q.get('lastResponseCode'), q.get('lastError'))) if q.get('status') != 'SENT' else []:
            print('   hint: ' + h)


def list_messages(base, mailbox, folder, limit):
    st, data = api(base, 'GET', '/webmail/mailboxes/%d/messages?folder=%s&limit=%d' % (mailbox, folder, limit))
    if st != 200:
        print('HTTP %s: the mailbox must exist and be owned by the admin who logged in (webmail only shows your own mailboxes).' % st)
        sys.exit(2)
    return items_of(data)


def cmd_inbox(a):
    for m in list_messages(a.base_url, a.mailbox, a.folder, a.limit):
        print('id=%s %s from=%s subject=%s size=%s seen=%s' % (
            m.get('id'), fmt_time(m.get('receivedAt')), m.get('fromAddress'), m.get('subject'), m.get('sizeBytes'), m.get('seen')))


def cmd_wait_inbox(a):
    known = {m.get('id') for m in list_messages(a.base_url, a.mailbox, a.folder, 50)}
    print('Waiting up to %ds for a new message in mailbox %d/%s (current: %d)...' % (a.timeout, a.mailbox, a.folder, len(known)))
    sys.stdout.flush()
    deadline = time.time() + a.timeout
    while time.time() < deadline:
        time.sleep(a.interval)
        for m in list_messages(a.base_url, a.mailbox, a.folder, 50):
            if m.get('id') not in known:
                print('NEW id=%s %s from=%s subject=%s' % (m.get('id'), fmt_time(m.get('receivedAt')), m.get('fromAddress'), m.get('subject')))
                return
    print('TIMEOUT: nothing new arrived.')
    sys.exit(3)


def fetch_raw(base, mailbox, message):
    st, txt = api(base, 'GET', '/webmail/mailboxes/%d/messages/%d/raw' % (mailbox, message), raw=True)
    if st != 200:
        print('HTTP %s: cannot read the raw message.' % st)
        sys.exit(2)
    return txt


def split_headers(raw):
    raw = raw.replace('\r\n', '\n')
    head, _, body = raw.partition('\n\n')
    headers = []
    for line in head.split('\n'):
        if line[:1] in (' ', '\t') and headers:
            headers[-1] += '\r\n' + line
        elif ':' in line:
            headers.append(line)
    return headers, body


def cmd_headers(a):
    headers, _ = split_headers(fetch_raw(a.base_url, a.mailbox, a.message))
    wanted = ('from', 'to', 'cc', 'subject', 'date', 'message-id', 'return-path', 'received', 'authentication-results',
              'received-spf', 'arc-authentication-results', 'dkim-signature', 'x-spam-status', 'x-spam-flag')
    for h in headers:
        name = h.split(':', 1)[0].strip().lower()
        if name in wanted:
            text = re.sub(r'\r\n[ \t]+', ' ', h)
            if name == 'dkim-signature':
                text = re.sub(r'\b(b|bh)=[^;]+', r'\1=...', text)
            print(text)


def relaxed_header(h):
    name, value = h.split(':', 1)
    value = re.sub(r'\r\n', '', value)
    value = re.sub(r'[ \t]+', ' ', value).strip()
    return name.strip().lower() + ':' + value


def cmd_dkim_verify(a):
    raw = fetch_raw(a.base_url, a.mailbox, a.message)
    headers, body = split_headers(raw)
    sig = next((h for h in headers if h.lower().startswith('dkim-signature:')), None)
    if not sig:
        print('No DKIM-Signature header in this message.')
        sys.exit(2)
    tags = {}
    for part in re.sub(r'\s', '', sig.split(':', 1)[1]).split(';'):
        if '=' in part:
            k, v = part.split('=', 1)
            tags[k] = v
    if tags.get('c', 'simple/simple') != 'relaxed/relaxed' or tags.get('a') != 'rsa-sha256':
        print('Only rsa-sha256 relaxed/relaxed is supported here (got a=%s c=%s).' % (tags.get('a'), tags.get('c')))
        sys.exit(2)
    lines = [re.sub(r'[ \t]+', ' ', line).rstrip(' \t') for line in body.split('\n')]
    canon_body = '\r\n'.join(lines).rstrip('\r\n') + '\r\n'
    import hashlib
    bh = base64.b64encode(hashlib.sha256(canon_body.encode()).digest()).decode()
    print('domain=%s selector=%s' % (tags.get('d'), tags.get('s')))
    print('body hash: %s' % ('OK' if bh == tags.get('bh') else 'MISMATCH (computed %s, header %s)' % (bh, tags.get('bh'))))
    available = list(headers)
    signed = ''
    for name in tags['h'].split(':'):
        for h in reversed(available):
            if h.split(':', 1)[0].strip().lower() == name.lower():
                signed += relaxed_header(h) + '\r\n'
                available.remove(h)
                break
    signed += re.sub(r'(;\s*b=)[^;]*', r'\1', relaxed_header(sig))
    _, domains = api(a.base_url, 'GET', '/domains?limit=100')
    key = next((d.get('dkimPublicKey') for d in items_of(domains) if (d.get('name') or '').lower() == tags.get('d', '').lower()), None)
    if not key:
        print('Public key of %s not found in the admin; verify it with the DNS TXT %s._domainkey.%s.' % (tags.get('d'), tags.get('s'), tags.get('d')))
        sys.exit(2)
    with tempfile.TemporaryDirectory() as tmp:
        pem = os.path.join(tmp, 'pub.pem')
        with open(pem, 'w') as f:
            f.write('-----BEGIN PUBLIC KEY-----\n')
            for i in range(0, len(key), 64):
                f.write(key[i:i + 64] + '\n')
            f.write('-----END PUBLIC KEY-----\n')
        with open(os.path.join(tmp, 'sig.bin'), 'wb') as f:
            f.write(base64.b64decode(tags['b']))
        with open(os.path.join(tmp, 'data.txt'), 'wb') as f:
            f.write(signed.encode())
        try:
            out = subprocess.run(['openssl', 'dgst', '-sha256', '-verify', pem, '-signature',
                                  os.path.join(tmp, 'sig.bin'), os.path.join(tmp, 'data.txt')],
                                 capture_output=True, text=True)
            print('signature: %s' % ('OK' if out.returncode == 0 else 'FAILED %s' % (out.stdout + out.stderr).strip()))
        except FileNotFoundError:
            print('signature: not checked (openssl not installed)')


def main():
    p = argparse.ArgumentParser(prog='mail_check.py', description='Check an EzyPlatform Mail Server installation through the admin API')
    sub = p.add_subparsers(dest='cmd', required=True)

    def add(name, fn, help_text, site=True):
        sp = sub.add_parser(name, help=help_text)
        if site:
            sp.add_argument('--base-url', required=True, help='admin URL, e.g. https://admin.example.com')
        sp.set_defaults(fn=fn)
        return sp

    o = add('overview', cmd_overview, 'domains, mailboxes, queue, DNS check, port 25, PTR, ports')
    o.add_argument('--queue-limit', type=int, default=10)
    o.add_argument('--external-port-check', action='store_true', help='ask portchecker.io to test the mail ports from the Internet')
    o.add_argument('--skip-ports', action='store_true')
    pt = add('ports', cmd_ports, 'test the mail ports of a host', site=False)
    pt.add_argument('host')
    pt.add_argument('--external-port-check', action='store_true')
    s = add('send-test', cmd_send_test, 'send a test mail now (synchronous) and show the receiver answer')
    s.add_argument('--from', dest='sender', required=True, help='an ACTIVE mailbox address on this server')
    s.add_argument('--to', required=True)
    s.add_argument('--transport', type=int, default=0, help='transport id, 0 = DIRECT')
    q = add('queue', cmd_queue, 'outbound queue with hints')
    q.add_argument('--limit', type=int, default=20)
    i = add('inbox', cmd_inbox, 'list messages of a mailbox folder')
    i.add_argument('--mailbox', type=int, required=True)
    i.add_argument('--folder', default='INBOX')
    i.add_argument('--limit', type=int, default=20)
    w = add('wait-inbox', cmd_wait_inbox, 'wait until a new message arrives')
    w.add_argument('--mailbox', type=int, required=True)
    w.add_argument('--folder', default='INBOX')
    w.add_argument('--timeout', type=int, default=600)
    w.add_argument('--interval', type=int, default=10)
    h = add('headers', cmd_headers, 'show delivery/authentication headers of a message')
    h.add_argument('--mailbox', type=int, required=True)
    h.add_argument('--message', type=int, required=True)
    d = add('dkim-verify', cmd_dkim_verify, 'verify the DKIM signature of a message signed by this server')
    d.add_argument('--mailbox', type=int, required=True)
    d.add_argument('--message', type=int, required=True)

    a = p.parse_args()
    global EZ
    if hasattr(a, 'base_url'):
        EZ = load_ezylogin()
        a.base_url = EZ.norm_base(a.base_url)
    a.fn(a)


if __name__ == '__main__':
    main()
