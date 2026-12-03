# Lessons from EzySmashers

EzySmashers is an online 2D brawler built exactly this way (EzyPlatform socket app + vibe-game client on six platforms). These are the traps it hit. Check this list before the first test run and whenever a link of the chain fails.

## Server and deploy

- **Fresh install, first run (Crystal Isles test, 2026-11-30)**: the socket target is disabled (`vgame.py socket start` enables it); ezylogin refuses guest register with 403 until `ezylogin_allow_anonymous_user` is true (`vgame.py prepare`); the SDK zone allows usernames of 36 characters while guest names are 41 (widen to 64); the generated poms need the `data-backup` and `logs-monitor` plugins; the ezygame socket plugin skips its broker client (`skip configuration class ...SocketEzyGameMessageClientConfig due to missing class dependency: com/tvd12/ezyfoxserver/client/...`) unless the socket app ships `ezyfox-server-java-client`, and then the `LOBBY` instance never becomes `AVAILABLE`.
- **Checkstyle** of generated projects refuses one-letter field names (`x`, `y`): use `posX`, `posY`.

- **The socket server is separate.** `ezydev export` restarts admin and web only. Start the socket with `cli.sh "start socket"` from `$EZYPLATFORM_HOME` (through `ezydev run` for JDK 8). `socket/console.sh` misses the plugins' `lib/` folders and every app fails with `ClassNotFoundException`.
- **Stale PID file.** After a crash or `kill -9`, `socket/.runtime/ezyfox_server_instance.pid` stays; `cli.sh "start socket"` then says it started but starts nothing. Delete the PID file when its process is gone, start again, wait for the socket ports.
- **The web answers before the socket is ready.** Wait for the TCP/WebSocket ports, not only for HTTP.
- **An exception in a request handler sends nothing back**: no reply, no error, no close. The client waits forever. Catch errors in the handlers and answer with an error command, and give every client request that expects an answer a timeout (about 10 s) with a message and a retry.
- **One session's requests run on several threads.** Two inputs sent together can be handled out of order. Keep a per-room lock or executor, carry a tick in movement inputs, and make the server tolerant (reconcile) instead of assuming order.
- **Request size limit.** The socket closes the session for any request over `max-request-size` in `socket/settings/ezy-settings.xml` (EzySmashers ran with 2048 bytes; read the real value), TCP and WebSocket. Batch inputs by bytes, keep messages small.
- **Idle users.** A client that vanishes without leaving stays on the server until `user-max-idle-time` (15 s in zone `game`). Send a leave command on quit (`SDL_EVENT_TERMINATING` / page unload) and clean up rooms on user removal.
- **Game master token.** The socket app talks to the game master with the admin access token. If room or instance calls fail with 401 (`AdminAccessTokenExpiredException` in the admin log), log in to the admin once to refresh it, then restart the socket.
- **Instances go `SHUTTING_DOWN` on every admin start**, and come back `AVAILABLE` only when the socket's ezygame plugin logs in to the game master broker again. After restarting the admin, check the `LOBBY` instance status before blaming the client.
- **The server list needs a live server**: `adminStatus` `RUNNING` and a recent heartbeat. An empty list in the client means the game master chain, not the client.
- **SQL scripts run once per file name.** To change a table that already exists, add a new `alter` script; editing the old file does nothing.
- **Fresh install, no default web language**: theme pages answer 500 (`Locale.<init>` NPE) until a default web language is set (ezyplatform-develop troubleshooting).
- **Never trust the client.** EzySmashers added server checks for movement speed, attack cooldown, hit range, one hit per victim per swing, pickup range, chat rate, and flagged violations. A hit/score sent by the client is a proposal the server verifies.
- **Server-side randomness and timers.** Spawns, drops, round timers and results are decided on the server and sent to everyone; clients only draw them.

## Protocol and network client

- Login is HTTP first (ezylogin), then the game master lookup, then the socket with the access token. The socket rejects a session without it. The header for the game master API is `accessToken`, not `Authorization`.
- A WebSocket instance URL without a path needs `/ws` (the engine adds it); the local WebSocket port is 2208.
- Local UDP is off. Use TCP (native) or the WebSocket (web) first; turn `udpUsage` on only after everything works, and only on native builds.
- Never log tokens, passwords or full request headers, even in debug builds: logs get pasted.
- Never show the server's raw error text to the player.
- A local web server may answer an unknown path with 200 and an HTML page: decoders must check the body is the JSON they expect.
- Do not re-send every unacknowledged input each step on a reliable socket: it only costs bandwidth and can exceed the request size limit.
- Show positions of remote players by interpolating between the last two server states; predict only the local player and reconcile with a threshold.
- If the client simulates the same movement as the server, use the same step, the same float type and the same formula; `-ffast-math` or a different order of operations drifts.

## Client and platforms

- Read assets only through the engine (SDL IO). `fopen` fails on Android and inside the web preload package.
- Web: browsers keep audio suspended until the first click or key; start music after a user action. A hidden tab stops the frame loop (no steps, no sends); on return restart the clock instead of catching up.
- Web: rebuild with `--clean-first` after asset changes; hard reload the page (or disable cache) after a rebuild.
- Web: Emscripten's stack is small (64 KB): do not keep many big message structs on the stack.
- Web: iPhone cannot hide the address bar or go fullscreen in a page; plan the layout for it. iOS mutes Web Audio when the silent switch is on.
- Mobile: touch controls are required (no keyboard), respect safe areas, landscape lock where the game needs it.
- Every scene drawn with interpolation must also be stepped on every screen that draws it, or things shake.
- Phones, VMs and other computers cannot reach this computer's `localhost`. Use the LAN IP (and allow it in the firewall), `adb reverse` for Android over USB, or an SSH reverse tunnel for a VM.
- Windows/Linux GUI apps launched from an SSH session do not show on the desktop: start them in the logged-in user's session.
- Keep the vibe-game clone on a known commit; an engine change goes into vibe-game first (shared by every game), never as a local patch inside the game.

## Process

- Get one platform fully playable end to end before the next.
- Write `docs/game-design.md`, `docs/protocol.md` and `docs/server-notes.md` as you go: the next session (or the next agent) starts from them, not from the chat.
- When something new about the server or a plugin is learned (by decompiling or by a failure), add it to `docs/server-notes.md` in the same change.
- Test the chain link by link (server running → register → server list → instance → socket → app → game commands) and fix the first broken link; most "client bugs" in EzySmashers were a missing link on the server side.
