#!/usr/bin/env python3
import argparse
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

SKILLS = {
    "ezyplatform-install": "https://ezyplatform.com/api/v1/skill-library/skills/cai-dat-ezyplatform/download",
    "ezyplatform-develop": "https://ezyplatform.com/api/v1/skill-library/skills/phat-trien-theme-va-plugin-ezyplatform/download",
}
VIBE_GAME_GIT = "https://github.com/youngmonkeys/vibe-game.git"
IS_WINDOWS = os.name == "nt"
ERROR_PATTERN = re.compile(r"(\bERROR\b|Exception|Caused by:)")
SECRET_PATTERN = re.compile(r"(?i)((?:access)?token|password|secret)([\"']?\s*[=:]\s*[\"']?|\s+)[A-Za-z0-9._\-+/]{16,}")
LONG_HEX = re.compile(r"\b[0-9a-fA-F]{40,}\b")


def redact(text):
    text = SECRET_PATTERN.sub(lambda m: m.group(1) + m.group(2) + "***", text)
    return LONG_HEX.sub("***", text)


def out(key, value):
    print(f"RESULT_{key}={value}")


def need(code, message):
    print(f"NEED {code}: {message}")
    sys.exit(3)


def die(message):
    print(f"ERROR: {message}", file=sys.stderr)
    sys.exit(1)


def log(message):
    print(f"... {message}", file=sys.stderr, flush=True)


def ezy_home(arg=None):
    candidates = [arg, os.environ.get("EZYPLATFORM_HOME"),
                  str(Path.home() / "ezyplatform" / "ezyplatform"), "C:\\ezyplatform\\ezyplatform"]
    for c in candidates:
        if c and (Path(c) / ("cli.bat" if IS_WINDOWS else "cli.sh")).exists():
            return Path(c)
    need("ezyplatform_home", "EzyPlatform not found: set EZYPLATFORM_HOME, pass --home, or run through `ezydev run`")


def read_props(path):
    props = {}
    try:
        for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                props[k.strip()] = v.strip()
    except OSError:
        pass
    return props


def web_url(home):
    port = read_props(home / "web" / "settings" / "config.properties").get("server.port", "8080")
    return f"http://localhost:{port}"


def admin_url(home):
    port = read_props(home / "admin" / "settings" / "config.properties").get("server.port", "9090")
    return f"http://localhost:{port}"


def socket_ports(home):
    ports = {"tcp": 3005, "udp": 2611, "websocket": 2208}
    path = home / "socket" / "settings" / "ezy-settings.xml"
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        return ports
    ns = {"s": root.tag.split("}")[0].strip("{")} if root.tag.startswith("{") else {}
    prefix = "s:" if ns else ""
    for key, tag in (("tcp", "socket"), ("udp", "udp"), ("websocket", "web-socket")):
        node = root.find(f"{prefix}{tag}/{prefix}port", ns)
        if node is not None and node.text and node.text.strip().isdigit():
            ports[key] = int(node.text.strip())
    return ports


def port_open(port, host="127.0.0.1"):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


def wait_ports(ports, timeout):
    end = time.time() + timeout
    while time.time() < end:
        if all(port_open(p) for p in ports):
            return True
        time.sleep(2)
    return False


def pid_alive(pid):
    if IS_WINDOWS:
        r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True)
        return str(pid) in r.stdout
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def error_lines(path, start_offset=0, limit=12):
    try:
        with open(path, "rb") as f:
            f.seek(start_offset)
            text = f.read().decode("utf-8", errors="replace")
    except OSError:
        return []
    seen, lines = set(), []
    for line in text.splitlines():
        if ERROR_PATTERN.search(line):
            key = redact(re.sub(r"^\S+ \S+ ", "", line.strip()))[:220]
            if key not in seen:
                seen.add(key)
                lines.append(key)
    return lines[-limit:]


def file_size(path):
    try:
        return Path(path).stat().st_size
    except OSError:
        return 0


def run_cli(home, command):
    cli = ["cmd", "/c", "cli.bat", command] if IS_WINDOWS else ["sh", "cli.sh", command]
    return subprocess.run(cli, cwd=home, capture_output=True, text=True)


def http(method, url, data=None, headers=None, form=False, timeout=20):
    headers = dict(headers or {})
    body = None
    if data is not None:
        if form:
            body = urllib.parse.urlencode(data).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            body = json.dumps(data).encode()
            headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", errors="replace")
            status = r.status
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        status = e.code
    except (urllib.error.URLError, OSError) as e:
        return 0, str(e)
    try:
        return status, json.loads(raw) if raw else None
    except ValueError:
        return status, raw[:200]


def items_of(answer):
    if isinstance(answer, dict):
        return answer.get("items") or []
    return answer if isinstance(answer, list) else []


def cmd_fetch_skills(args):
    base = Path(args.dir).expanduser() if args.dir else Path.home() / ".ezyplatform" / "ai-skills"
    for name, url in SKILLS.items():
        target = base / name
        if (target / "SKILL.md").exists() and not args.force:
            out(name.upper().replace("-", "_"), target)
            continue
        log(f"downloading {name}")
        tmp = Path(tempfile.mkdtemp())
        archive = tmp / "skill.zip"
        try:
            urllib.request.urlretrieve(url, archive)
        except OSError as e:
            die(f"cannot download {name}: {e}")
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)
        with zipfile.ZipFile(archive) as z:
            for member in z.namelist():
                resolved = (target / member).resolve()
                if not str(resolved).startswith(str(target.resolve())):
                    die(f"unsafe path in {name} archive: {member}")
            z.extractall(target)
        shutil.rmtree(tmp, ignore_errors=True)
        out(name.upper().replace("-", "_"), target)


def socket_status(home):
    ports = socket_ports(home)
    state = {k: port_open(v) for k, v in ports.items() if k != "udp"}
    pid_file = home / "socket" / ".runtime" / "ezyfox_server_instance.pid"
    pid = None
    if pid_file.exists():
        text = pid_file.read_text().strip()
        pid = int(text) if text.isdigit() else None
    return ports, state, pid_file, pid


def enable_socket_target(home):
    info = home / ".runtime" / "socket" / "info.txt"
    try:
        data = json.loads(info.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if data.get("enable") is True:
        return
    info.parent.mkdir(parents=True, exist_ok=True)
    data.update({"type": "SOCKET", "enable": True})
    info.write_text(json.dumps(data), encoding="utf-8")
    log("enabled the socket target (a fresh EzyPlatform has the socket server disabled)")


def cmd_socket(args):
    home = ezy_home(args.home)
    log_path = home / "logs" / "socket-server.log"
    ports, state, pid_file, pid = socket_status(home)
    if args.action in ("stop", "restart"):
        run_cli(home, "stop socket")
        end = time.time() + 60
        while time.time() < end and (port_open(ports["tcp"]) or (pid and pid_alive(pid))):
            time.sleep(1)
        if pid_file.exists() and not (pid and pid_alive(pid)):
            pid_file.unlink()
        if args.action == "stop":
            out("SOCKET", "stopped")
            return
    if args.action in ("start", "restart"):
        if port_open(ports["tcp"]):
            out("SOCKET", "already_running")
        else:
            if pid_file.exists() and not (pid and pid_alive(pid)):
                pid_file.unlink()
                log("removed a stale socket PID file")
            if not shutil.which("java"):
                need("jdk8", "java is not on PATH: run this command through `ezydev run`")
            enable_socket_target(home)
            offset = file_size(log_path)
            log("starting the socket server")
            result = run_cli(home, "start socket")
            if "disabled" in (result.stdout or ""):
                die("the CLI still says the socket target is disabled: enable it in the admin (Servers)")
            if not wait_ports([ports["tcp"], ports["websocket"]], args.timeout):
                for line in error_lines(log_path, offset):
                    print(f"LOG {line}")
                die(f"socket ports {ports['tcp']}/{ports['websocket']} did not open, log: {log_path}")
            time.sleep(3)
            for line in error_lines(log_path, offset):
                print(f"LOG {line}")
            out("SOCKET", "started")
    ports, state, pid_file, pid = socket_status(home)
    out("SOCKET_TCP", f"{ports['tcp']} {'open' if state['tcp'] else 'closed'}")
    out("SOCKET_WEBSOCKET", f"{ports['websocket']} {'open' if state['websocket'] else 'closed'}")
    out("SOCKET_UDP", ports["udp"])
    out("SOCKET_LOG", log_path)
    out("SOCKET_APPS", ",".join(sorted(p.name for p in (home / "socket" / "apps").iterdir() if p.is_dir())))


def cmd_logs(args):
    home = ezy_home(args.home)
    path = home / "logs" / f"{args.server}-server.log"
    size = file_size(path)
    lines = error_lines(path, max(0, size - args.bytes), args.limit)
    for line in lines:
        print(f"LOG {line}")
    out("LOG_FILE", path)
    out("ERROR_LINES", len(lines))


def guest_token(http_url):
    status, answer = http("POST", f"{http_url}/ezylogin/api/v1/anonymous/register")
    if status == 0:
        need("web_down", f"{http_url} does not answer: run `ezydev restart`")
    if status == 404:
        need("ezylogin", "anonymous register is missing: `ezydev link ezylogin` then `ezydev export`")
    if status >= 300 or not isinstance(answer, dict) or not answer.get("username"):
        need("register", f"anonymous register answered HTTP {status}: run `vgame.py prepare` (allows guest login)")
    out("REGISTER", "ok")
    status, answer = http("POST", f"{http_url}/ezylogin/api/v1/login",
                          {"username": answer["username"], "password": answer.get("password", "")}, form=True)
    token = answer.get("accessToken") if isinstance(answer, dict) else None
    if status >= 300 or not token:
        need("login", f"login answered HTTP {status}: check ezylogin settings and web-server.log")
    out("LOGIN", "ok")
    return token


def cmd_chain(args):
    home = ezy_home(args.home)
    http_url = (args.http or web_url(home)).rstrip("/")
    ports, state, _, _ = socket_status(home)
    if not state["tcp"]:
        need("socket_down", "the socket server is not running: `vgame.py socket start` through `ezydev run`")
    out("SOCKET", "running")
    token = guest_token(http_url)
    headers = {"accessToken": token}
    status, answer = http("GET", f"{http_url}/api/v1/game-master-server/game-servers?limit=50", headers=headers)
    if status == 404:
        need("game_master", "game master API missing: `ezydev link game-master-server` then `ezydev export`")
    servers = items_of(answer)
    if status >= 300 or not servers:
        need("no_game_server", "no game server listed: restart the admin (`ezydev restart`), then `vgame.py socket restart`")
    out("GAME_SERVERS", len(servers))
    found = None
    for server in servers:
        sid = server.get("id")
        status, answer = http("GET", f"{http_url}/api/v1/game-master-server/game-servers/{sid}/instances"
                                     f"?instanceType=LOBBY&status=AVAILABLE&limit=10", headers=headers)
        instances = items_of(answer)
        if instances:
            found = (server, instances[0])
            break
    if not found:
        need("no_lobby_instance", "no AVAILABLE LOBBY instance: run `vgame.py prepare`, then `vgame.py socket restart`")
    server, instance = found
    out("GAME_SERVER", f"{server.get('id')} {server.get('displayName', '')}".strip())
    out("LOBBY", f"host={instance.get('host')} tcpPort={instance.get('tcpPort')} "
                 f"udpPort={instance.get('udpPort')} websocketURL={instance.get('websocketURL')}")
    out("CHAIN", "ok")


def admin_token(base, args):
    token = os.environ.get("EZYPLATFORM_ADMIN_TOKEN")
    if token:
        return token
    password = os.environ.get("EZY_ADMIN_PASSWORD")
    if not password:
        need("admin_password", "set EZY_ADMIN_PASSWORD (the admin password, passed only in the environment) "
                               "or EZYPLATFORM_ADMIN_TOKEN")
    status, answer = http("POST", f"{base}/api/v1/login", {"username": args.admin_user, "password": password})
    token = answer.get("accessToken") if isinstance(answer, dict) else None
    if status >= 300 or not token:
        need("admin_login", f"admin login answered HTTP {status}: wrong username/password, or 2FA is on")
    return token


GUEST_SETTINGS = (
    "ezylogin_allow_anonymous_user",
    "ezylogin_allow_user_login",
    "ezylogin_allow_user_get_socket_access_token",
)


def ensure_true_setting(base, headers, name):
    status, answer = http("GET", f"{base}/api/v1/settings/names/{name}", headers=headers)
    current = answer.get("value") if isinstance(answer, dict) else None
    if status < 300 and str(current).lower() == "true":
        return "already"
    body = {"name": name, "value": "true", "dataType": "BOOLEAN", "changeLastUpdateTime": True}
    if status < 300 and isinstance(answer, dict) and answer.get("id"):
        status, answer = http("PUT", f"{base}/api/v1/settings/{name}/update", body, headers=headers)
    else:
        status, answer = http("POST", f"{base}/api/v1/settings/add", body, headers=headers)
    if status >= 300:
        die(f"cannot set {name}: HTTP {status} {answer}")
    return "enabled"


def cmd_prepare(args):
    home = ezy_home(args.home)
    base = (args.admin or admin_url(home)).rstrip("/")
    headers = {"Authorization": f"Bearer {admin_token(base, args)}"}
    for name in GUEST_SETTINGS:
        out(f"SETTING_{name.upper()}", ensure_true_setting(base, headers, name))
    api = f"{base}/game-master-server/api/v1"
    status, answer = http("GET", f"{api}/game-servers?limit=50", headers=headers)
    if status == 404:
        need("game_master", "game-master-server admin plugin missing: `ezydev link game-master-server`, `ezydev export`")
    servers = items_of(answer)
    if status >= 300 or not servers:
        need("no_game_server", f"no game server in the admin (HTTP {status}): restart the admin with `ezydev restart`")
    for server in servers:
        status, answer = http("GET", f"{api}/game-server-instances?serverId={server.get('id')}"
                                     f"&instanceType=LOBBY&limit=10", headers=headers)
        existing = items_of(answer)
        if existing:
            inst = existing[0]
            out("LOBBY_INSTANCE", f"exists id={inst.get('id')} status={inst.get('status')}")
            return
    ports = socket_ports(home)
    host = args.public_host or "localhost"
    body = {
        "instanceType": "LOBBY",
        "tcpPort": ports["tcp"],
        "udpPort": ports["udp"],
        "websocketURL": f"ws://{host}:{ports['websocket']}/ws",
        "maxPlayers": args.max_players,
        "engineType": "EZYGAME",
        "metadata": {},
    }
    status, answer = http("POST", f"{api}/game-server-instances/add", body, headers=headers)
    if status >= 300:
        die(f"creating the LOBBY instance answered HTTP {status}: {answer}")
    out("LOBBY_INSTANCE", f"created id={answer.get('id') if isinstance(answer, dict) else answer}")
    print("NEXT restart the socket (`vgame.py socket restart`) so it binds the instance, then `vgame.py chain`")


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


VIBE_GAME_DIR_CMAKE = """include_guard(GLOBAL)

if(DEFINED ENV{VIBE_GAME_DIR} AND NOT "$ENV{VIBE_GAME_DIR}" STREQUAL "")
    set(_vibe_game_dir_default "$ENV{VIBE_GAME_DIR}")
else()
    set(_vibe_game_dir_default "%s")
endif()
set(VIBE_GAME_DIR "${_vibe_game_dir_default}" CACHE PATH "Vibe Game base project")
cmake_path(ABSOLUTE_PATH VIBE_GAME_DIR NORMALIZE)
if(NOT EXISTS "${VIBE_GAME_DIR}/cmake/VibeGame.cmake")
    message(FATAL_ERROR "VIBE_GAME_DIR does not hold the Vibe Game base project: ${VIBE_GAME_DIR}")
endif()

if(VIBE_TOOLCHAIN AND NOT CMAKE_TOOLCHAIN_FILE)
    set(CMAKE_TOOLCHAIN_FILE "${VIBE_GAME_DIR}/cmake/toolchains/${VIBE_TOOLCHAIN}.cmake")
endif()
"""

CMAKE_LISTS = """cmake_minimum_required(VERSION 3.25)
include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/VibeGameDir.cmake")
project(%(target)s VERSION 0.1.0 LANGUAGES C CXX)
include("${VIBE_GAME_DIR}/cmake/VibeGame.cmake")

vibe_add_game(%(target)s
    NAME %(name)s
    ORG %(org)s
    ID %(id)s
    BUNDLE_ID %(bundle)s
    ZONE %(zone)s
    APP %(app)s)
"""


def cmd_client_init(args):
    project = Path(args.project).expanduser().resolve()
    if not project.is_dir():
        die(f"project folder not found: {project}")
    client = Path(args.client).expanduser().resolve() if args.client else project / f"{project.name}-client"
    if client.exists() and any(client.iterdir()):
        die(f"client folder already exists and is not empty: {client}")
    vibe = Path(args.vibe_dir).expanduser().resolve() if args.vibe_dir else project.parent / "vibe-game"
    if not (vibe / "cmake" / "VibeGame.cmake").exists():
        if vibe.exists() and any(vibe.iterdir()):
            die(f"{vibe} exists but is not vibe-game")
        log(f"cloning vibe-game into {vibe}")
        r = subprocess.run(["git", "clone", "--depth", "1", VIBE_GAME_GIT, str(vibe)], capture_output=True, text=True)
        if r.returncode != 0:
            die(f"git clone failed: {r.stderr.strip()[-300:]}")
    target = re.sub(r"[^A-Za-z0-9]", "", args.name) or "Game"
    app = args.app or project.name
    zone = args.zone
    if not zone:
        for props in project.glob("*-socket-app/module.properties"):
            zone = read_props(props).get("zone.name")
            break
    zone = zone or "game"
    org = args.org or "mycompany"
    game_id = re.sub(r"[^a-z0-9]", "", target.lower())
    bundle = args.bundle_id or f"com.{re.sub(r'[^a-z0-9]', '', org.lower()) or 'mycompany'}.{game_id}"
    shutil.copytree(vibe / "src", client / "src")
    shutil.copytree(vibe / "config", client / "config")
    (client / "assets").mkdir(parents=True, exist_ok=True)
    (client / "assets" / ".gitkeep").touch()
    for folder in ("tools", "docs", "platform", "tests"):
        (client / folder).mkdir(exist_ok=True)
    write(client / "config" / "configs.json", json.dumps({"http": args.http}, indent=4) + "\n")
    presets = json.loads((vibe / "CMakePresets.json").read_text(encoding="utf-8"))
    for preset in presets.get("configurePresets", []):
        tool = preset.get("toolchainFile", "")
        if "${sourceDir}/cmake/toolchains/" in tool:
            preset.pop("toolchainFile")
            name = Path(tool).stem
            preset.setdefault("cacheVariables", {})["VIBE_TOOLCHAIN"] = name
    write(client / "CMakePresets.json", json.dumps(presets, indent=4) + "\n")
    if vibe == client.parent.parent / "vibe-game":
        default_dir = "${CMAKE_CURRENT_LIST_DIR}/../../../vibe-game"
    else:
        default_dir = vibe.as_posix()
    write(client / "cmake" / "VibeGameDir.cmake", VIBE_GAME_DIR_CMAKE % default_dir)
    write(client / "CMakeLists.txt", CMAKE_LISTS % {"target": target, "name": target, "org": org,
                                                    "id": game_id, "bundle": bundle, "app": app,
                                                    "zone": zone})
    write(client / ".gitignore", "build/\nCMakeUserPresets.json\ntools/.venv/\n")
    commit = subprocess.run(["git", "-C", str(vibe), "rev-parse", "--short", "HEAD"],
                            capture_output=True, text=True).stdout.strip()
    out("CLIENT_DIR", client)
    out("VIBE_GAME_DIR", vibe)
    out("VIBE_GAME_COMMIT", commit or "unknown")
    out("TARGET", target)
    out("APP", app)
    out("ZONE", zone)
    out("BUNDLE_ID", bundle)
    print(f"NEXT read {vibe}/README.md and {vibe}/docs/project-structure.md, then `vgame.py build <preset>`")


def find_emsdk():
    for c in (os.environ.get("EMSDK"), str(Path.home() / "emsdk"), str(Path.home() / "ezyplatform-dev" / "emsdk")):
        if c and (Path(c) / "emsdk_env.sh").exists():
            return Path(c)
    return None


def emsdk_env(emsdk):
    shell = f'. "{emsdk}/emsdk_env.sh" >/dev/null 2>&1 && env'
    r = subprocess.run(["bash", "-c", shell], capture_output=True, text=True)
    env = dict(os.environ)
    for line in r.stdout.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            env[k] = v
    return env


def cmd_emsdk(args):
    emsdk = find_emsdk()
    if emsdk and not args.force:
        out("EMSDK", emsdk)
        return
    emsdk = Path(args.dir).expanduser() if args.dir else Path.home() / "emsdk"
    if not emsdk.exists():
        log("cloning emsdk")
        subprocess.run(["git", "clone", "--depth", "1", "https://github.com/emscripten-core/emsdk.git", str(emsdk)],
                       check=True, capture_output=True)
    for step in ("install", "activate"):
        log(f"emsdk {step} {args.version} (several minutes the first time)")
        r = subprocess.run([str(emsdk / "emsdk"), step, args.version], capture_output=True, text=True)
        if r.returncode != 0:
            die(f"emsdk {step} failed: {r.stderr.strip()[-400:] or r.stdout.strip()[-400:]}")
    out("EMSDK", emsdk)


def client_dir(args):
    c = Path(args.client).expanduser().resolve() if args.client else Path.cwd()
    if not (c / "CMakeLists.txt").exists() or not (c / "cmake" / "VibeGameDir.cmake").exists():
        die(f"not a vibe-game client folder: {c} (pass --client)")
    return c


def target_name(client):
    m = re.search(r"project\((\w+)", (client / "CMakeLists.txt").read_text(encoding="utf-8"))
    return m.group(1) if m else "Game"


def build_env(preset):
    env = dict(os.environ)
    if preset.startswith("web"):
        emsdk = find_emsdk()
        if not emsdk:
            need("emsdk", "no emsdk: `vgame.py emsdk` installs it")
        env = emsdk_env(emsdk)
    if preset.startswith("android") and not (env.get("ANDROID_NDK_HOME") and env.get("ANDROID_HOME")):
        need("android_sdk", "set ANDROID_HOME and ANDROID_NDK_HOME (install the Android SDK + NDK with the user's OK)")
    if preset.startswith("windows") and not IS_WINDOWS and not shutil.which("x86_64-w64-mingw32-g++"):
        need("mingw", "MinGW missing: `brew install mingw-w64` (macOS) or `sudo apt-get install -y mingw-w64` (Linux)")
    if preset.startswith("linux") and not shutil.which("ninja"):
        need("ninja", "ninja missing: `sudo apt-get install -y ninja-build` (with the user's OK)")
    return env


def compiler_errors(text, limit=25):
    lines, seen = [], set()
    for line in text.splitlines():
        if re.search(r"(error[:\s]|Error \d|CMake Error|undefined reference|ld: )", line) and line not in seen:
            seen.add(line)
            lines.append(line.strip()[:300])
    return lines[:limit]


def cmd_build(args):
    client = client_dir(args)
    preset = args.preset
    env = build_env(preset)
    build = client / "build" / preset
    log_file = client / "build" / f"{preset}.log"
    log_file.parent.mkdir(parents=True, exist_ok=True)
    steps = []
    if args.fresh or not (build / "CMakeCache.txt").exists():
        configure = ["cmake", "--preset", preset]
        if args.fresh:
            configure.append("--fresh")
        if preset.startswith("web") and env.get("EMSDK_NODE"):
            configure.append(f"-DCMAKE_CROSSCOMPILING_EMULATOR={env['EMSDK_NODE']}")
        steps.append(configure)
    compile_cmd = ["cmake", "--build", str(build), "--parallel"]
    if args.clean:
        compile_cmd.append("--clean-first")
    steps.append(compile_cmd)
    with open(log_file, "w", encoding="utf-8") as logf:
        for step in steps:
            log(" ".join(step[:3]) + " (the first configure downloads dependencies, several minutes)")
            r = subprocess.run(step, cwd=client, env=env, capture_output=True, text=True)
            logf.write(r.stdout + r.stderr)
            if r.returncode != 0:
                for line in compiler_errors(r.stdout + r.stderr) or (r.stdout + r.stderr).strip().splitlines()[-15:]:
                    print(f"BUILD {line}")
                out("BUILD_LOG", log_file)
                die(f"{step[1]} failed for {preset}")
    out("BUILD", "ok")
    out("BUILD_DIR", build)
    out("BUILD_LOG", log_file)


def free_port(start):
    for port in range(start, start + 50):
        if not port_open(port):
            return port
    die("no free port for the web server")


def detach(cmd, cwd, log_path, env=None):
    logf = open(log_path, "w")
    kwargs = {"cwd": cwd, "stdout": logf, "stderr": subprocess.STDOUT, "env": env}
    if IS_WINDOWS:
        kwargs["creationflags"] = 0x00000008 | 0x00000200
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(cmd, **kwargs)


def tail(path, lines=25):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace").splitlines()[-lines:]
    except OSError:
        return []


def cmd_run(args):
    client = client_dir(args)
    preset = args.preset
    name = target_name(client)
    build = client / "build" / preset
    run_log = client / "build" / f"{args.log_name or preset + '-run'}.log"
    extra = args.args.split() if args.args else []
    if preset.startswith("web"):
        page = build / f"{name}.html"
        if not page.exists():
            die(f"{page} missing: build first")
        port = free_port(args.port)
        detach([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "-d", str(build)],
               build, run_log)
        url = f"http://localhost:{port}/{name}.html"
        time.sleep(1)
        if not args.no_open:
            webbrowser.open(url)
        out("URL", url)
        out("SERVER_LOG", run_log)
        return
    if preset.startswith("mac"):
        binary = build / f"{name}.app" / "Contents" / "MacOS" / name
        if not binary.exists():
            die(f"{binary} missing: build first")
        detach([str(binary)] + extra, build, run_log)
    elif preset.startswith("linux"):
        binary = build / name / name
        if not binary.exists():
            die(f"{binary} missing: build first")
        detach([str(binary)] + extra, binary.parent, run_log)
    elif preset.startswith("ios"):
        app = next(build.rglob(f"{name}.app"), None)
        if not app:
            die(f"{name}.app missing under {build}: build first")
        bundle = re.search(r"BUNDLE_ID\s+(\S+)", (client / "CMakeLists.txt").read_text()).group(1)
        devices = json.loads(subprocess.run(["xcrun", "simctl", "list", "devices", "available", "-j"],
                                            capture_output=True, text=True).stdout or "{}").get("devices", {})
        all_devices = [d for runtime in devices.values() for d in runtime]
        booted = [d for d in all_devices if d.get("state") == "Booted"]
        device = (booted or [d for d in all_devices if "iPhone" in d.get("name", "")] or [None])[0]
        if not device:
            need("ios_simulator", "no iPhone simulator: install an iOS runtime in Xcode > Settings > Components")
        if device.get("state") != "Booted":
            subprocess.run(["xcrun", "simctl", "boot", device["udid"]], capture_output=True)
        subprocess.run(["open", "-a", "Simulator"], capture_output=True)
        subprocess.run(["xcrun", "simctl", "install", device["udid"], str(app)], check=True, capture_output=True)
        detach(["xcrun", "simctl", "launch", "--console-pty", "--terminate-running-process", device["udid"], bundle] + extra,
               build, run_log)
        out("DEVICE", device.get("name"))
    elif preset.startswith("android"):
        apk = build / f"{name}.apk"
        if not apk.exists():
            die(f"{apk} missing: build first")
        if not shutil.which("adb"):
            need("adb", "adb missing: add $ANDROID_HOME/platform-tools to PATH")
        devices = [l.split()[0] for l in subprocess.run(["adb", "devices"], capture_output=True, text=True)
                   .stdout.splitlines()[1:] if l.strip().endswith("device")]
        if not devices:
            need("android_device", "no phone: plug it in with USB debugging on and accept the prompt on the phone")
        home = ezy_home(args.home)
        ports = socket_ports(home)
        web_port = urllib.parse.urlparse(web_url(home)).port
        for p in (web_port, ports["tcp"], ports["websocket"]):
            subprocess.run(["adb", "reverse", f"tcp:{p}", f"tcp:{p}"], capture_output=True)
        r = subprocess.run(["adb", "install", "-r", str(apk)], capture_output=True, text=True)
        if r.returncode != 0:
            die(f"adb install failed: {r.stderr.strip()[-300:]}")
        bundle = re.search(r"BUNDLE_ID\s+(\S+)", (client / "CMakeLists.txt").read_text()).group(1)
        subprocess.run(["adb", "logcat", "-c"], capture_output=True)
        subprocess.run(["adb", "shell", "am", "start", "-n", f"{bundle}/org.youngmonkeys.vibe.VibeActivity"],
                       capture_output=True)
        detach(["adb", "logcat", "-v", "brief", "SDL:V", "SDL/APP:V", "*:E"], build, run_log)
        out("DEVICE", devices[0])
    elif preset.startswith("windows"):
        folder = build / name
        out("WINDOWS_FOLDER", folder)
        print("NEXT copy this folder to a Windows machine or VM and start the .exe on its desktop")
        return
    else:
        die(f"unknown preset family: {preset}")
    time.sleep(args.wait)
    for line in tail(run_log):
        print(f"APP {redact(line)}")
    out("RUN_LOG", run_log)


def cmd_app_log(args):
    client = client_dir(args)
    run_log = client / "build" / f"{args.preset}-run.log"
    lines = tail(run_log, args.lines)
    if args.grep:
        lines = [l for l in lines if re.search(args.grep, l)]
    for line in lines:
        print(f"APP {redact(line)}")
    out("RUN_LOG", run_log)


def main():
    p = argparse.ArgumentParser(prog="vgame.py", description="EzyPlatform + Vibe Game helpers")
    p.add_argument("--home", help="EZYPLATFORM_HOME (default: env, then ~/ezyplatform/ezyplatform)")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("fetch-skills", help="download ezyplatform-install and ezyplatform-develop")
    s.add_argument("--dir")
    s.add_argument("--force", action="store_true")
    s.set_defaults(func=cmd_fetch_skills)

    s = sub.add_parser("socket", help="start/stop/restart/status of the EzyFox socket server")
    s.add_argument("action", choices=["start", "stop", "restart", "status"])
    s.add_argument("--timeout", type=int, default=240)
    s.set_defaults(func=cmd_socket)

    s = sub.add_parser("logs", help="error lines of a server log")
    s.add_argument("server", choices=["socket", "admin", "web"])
    s.add_argument("--bytes", type=int, default=400000)
    s.add_argument("--limit", type=int, default=15)
    s.set_defaults(func=cmd_logs)

    s = sub.add_parser("chain", help="check guest register, login, game servers, LOBBY instance")
    s.add_argument("--http")
    s.set_defaults(func=cmd_chain)

    s = sub.add_parser("prepare", aliases=["lobby"],
                       help="admin side: allow guest login + socket token, create the LOBBY instance if missing")
    s.add_argument("--admin")
    s.add_argument("--admin-user", default="admin")
    s.add_argument("--public-host")
    s.add_argument("--max-players", type=int, default=1000)
    s.set_defaults(func=cmd_prepare)

    s = sub.add_parser("client-init", help="create the game client from vibe-game (clones it if missing)")
    s.add_argument("--project", required=True, help="the EzyPlatform project folder")
    s.add_argument("--name", required=True, help="display name of the game")
    s.add_argument("--app", help="socket app name (default: project folder name)")
    s.add_argument("--zone", help="EzyFox zone (default: zone.name of <project>-socket-app/module.properties)")
    s.add_argument("--org")
    s.add_argument("--bundle-id")
    s.add_argument("--client")
    s.add_argument("--vibe-dir")
    s.add_argument("--http", default="http://localhost:8080")
    s.set_defaults(func=cmd_client_init)

    s = sub.add_parser("emsdk", help="install the Emscripten SDK for browser builds")
    s.add_argument("--dir")
    s.add_argument("--version", default="latest")
    s.add_argument("--force", action="store_true")
    s.set_defaults(func=cmd_emsdk)

    for name, func in (("build", cmd_build), ("run", cmd_run), ("app-log", cmd_app_log)):
        s = sub.add_parser(name)
        s.add_argument("preset", help="web-debug, mac-debug, ios-sim-debug, android-debug, windows-debug, linux-debug")
        s.add_argument("--client", help="client folder (default: current folder)")
        if name == "build":
            s.add_argument("--fresh", action="store_true")
            s.add_argument("--clean", action="store_true", help="--clean-first (web after asset changes)")
        if name == "run":
            s.add_argument("--port", type=int, default=8000)
            s.add_argument("--no-open", action="store_true")
            s.add_argument("--wait", type=int, default=8)
            s.add_argument("--args", default="", help="extra arguments for the app, e.g. \"--autoplay\"")
            s.add_argument("--log-name", help="run log name, to run several instances side by side")
        if name == "app-log":
            s.add_argument("--lines", type=int, default=60)
            s.add_argument("--grep")
        s.set_defaults(func=func)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
