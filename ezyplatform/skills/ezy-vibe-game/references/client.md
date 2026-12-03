# Client: the game on Vibe Game

Vibe Game (`https://github.com/youngmonkeys/vibe-game`) is a C++20 / SDL3 base project: the engine in `lib/vibe/` (namespace `vibe`), a small sample game in `src/`. One code base builds for the browser (WebAssembly over WebSocket), macOS, iOS, Android, Windows and Linux (EzyFox TCP, optional UDP, encrypted). It already does the EzyPlatform login, the game master lookup and the EzyFox session. Its `README.md` and `docs/project-structure.md` are the rules; read both fully before coding and follow them over anything here.

## Workspace layout

```
<workspace>/
├── vibe-game/                  git clone of the library, its own folder, never edited for one game
└── <project>/                  the EzyPlatform Maven project (ezydev create)
    ├── <project>-socket-app/ ... the server modules
    ├── docs/protocol.md        commands and JSON fields, shared by server and client
    └── <project>-client/       the game client, its own CMake project
        ├── CMakeLists.txt
        ├── CMakePresets.json
        ├── cmake/VibeGameDir.cmake
        ├── config/configs.json
        ├── src/                game code only (scenes, nodes, net/GameProtocol.h)
        ├── assets/             png, ogg, ttf, json, packed as /assets
        ├── platform/           only files that replace an engine default (icons, web shell)
        ├── tools/              asset generators, run scripts
        ├── tests/
        └── docs/game-design.md
```

Clone once: `git clone https://github.com/youngmonkeys/vibe-game.git <workspace>/vibe-game`. If it already exists, `git -C <workspace>/vibe-game pull --ff-only` and say which commit the game uses.

## The client project

`vgame.py client-init` creates it: `CMakeLists.txt` with `vibe_add_game(<Target> ... ZONE game APP <socket app>)`, `cmake/VibeGameDir.cmake` (engine found by `-DVIBE_GAME_DIR`, the `VIBE_GAME_DIR` environment variable, then `../../vibe-game` from the client), the library's presets (Windows toolchain taken from the library through `VIBE_TOOLCHAIN`), `config/configs.json` (`{"http": "http://localhost:8080"}`), and the sample `src/`. `APP` must equal the socket app module name. Other `configs.json` fields (`tcpUrl`, `webSocketUrl`, `udpUsage`, `autoLogin`...) are in the vibe-game README; `-DVIBE_CONFIG_FILE=` picks another file (production URL).

Build and run the untouched sample first (`vgame.py build` + `run`): it proves the toolchain and the server chain before any game code.

## Write the game

- Entry: `vibe::createGame()` returns your `vibe::Game`; `createInitialScene` gives the first scene. Scenes on `context.scenes` (`replace`, `push`, `pop`).
- Typical scenes: Title (Play button = quick play, or login), Connecting (status text, retry), Lobby or matchmaking (online), Play, Result. Pause as an overlay scene.
- Gameplay in `fixedUpdate` (40 Hz fixed step), drawing in `render(alpha)` with interpolation, network drained in `frameStart` (`session.update()`) and flushed in `frameEnd` (`session.flush()`). Nothing blocks the frame.
- Input through `vibe::input::ActionMap` (keys by physical key, gamepad, touch). Every platform the user picked needs a control that works there: touch buttons or drag on phones and in mobile browsers.
- `vibe::Node` trees for things made of parts; `SpriteNode` for textures.
- Network:
  - `src/net/GameProtocol.h`: `GameAppMessages` and `GameHttpMessages`, the lists of your decoded message structs.
  - One `vibe::net::Protocol` built once: `command<T>(name, decoder)` for each server command in `docs/protocol.md`, `stream<T>` for high-rate state where only the newest counts.
  - Request structs with `kCommand` and `encode()` for what the client sends, `session.send(...)`.
  - Handlers with `session.messages().on(...)`, kept in `vibe::net::Subscriptions`.
  - Login chain: `session.quickPlay()` (or `login`) → `onLoggedIn` → `requestGameServers()` → `selectServer(id)` → `onSessionReady` → first game command. The sample `src/PlayScene.cpp` shows it.
- Never show raw error text to the player (`vibe::net::userMessage(failed)`), never log tokens.
- No `#ifdef` for platforms in game code; platform differences belong to the engine.
- `vibe::ui::Ui` needs the art and fonts of the game it came from (see "What is not generic yet" in the README); for a new game draw your own UI with the renderer (rects, nine-slice, sprites, text) unless you also ship those files.

## Assets

User files: copy into `assets/` in clear folders (`assets/sprites/`, `assets/audio/`, `assets/fonts/`), converted to what the engine reads: PNG images (atlases for many frames), Ogg Vorbis music and effects, TTF fonts. Check the licence of anything downloaded; prefer the user's own files or CC0.

No files: generate them, and keep the generator in `tools/` so the user can regenerate or replace them:

- Images: a Python script (Pillow; `python3 -m pip install --user Pillow` in a venv under `tools/.venv`) that draws the sprites, tiles, background, buttons and icons from the design's style and palette at 2x size. Shapes with outlines, shading and a consistent palette look far better than flat rectangles. Write one atlas PNG per group plus a JSON of frame rectangles if animation is needed.
- Fonts: use an open font (for example from Google Fonts, OFL) downloaded into `assets/fonts/` with its licence file, or the renderer's debug text for a first version.
- Sounds: optional for the first version. Generate short effects as WAV with Python (`wave` + math) and convert to OGG with `ffmpeg` when it is installed; otherwise ship without sound and put it on the "later" list.
- App icons: replace the engine defaults by putting files at the same paths under the client's `platform/` (for example `platform/web/icon-512.png`).

Show the user a preview of the generated art (open the PNG) before building on it, and ask if the style is right.

## Build and run per platform

`vgame.py build <preset>` configures when needed and builds (`--fresh` after moving vibe-game, `--clean` after asset changes on the web); `vgame.py run <preset>` starts it and shows the first log lines; `vgame.py app-log <preset> --grep ...` reads more. The engine logs every session step (register, login, game servers, connecting, ready) and every decode failure.

| Platform | Preset | Toolchain (ask before large installs) | What `run` does |
|---|---|---|---|
| Browser | `web-debug` | `vgame.py emsdk` (emsdk in `~/emsdk`, Python 3.10+) | Serves the build over HTTP on 8000+, opens the page; read the browser console for client logs |
| macOS | `mac-debug` | Xcode command line tools, CMake 3.25+ | Starts the app binary, log in `build/<preset>-run.log` |
| iOS Simulator | `ios-sim-debug` | Full Xcode with an iOS simulator runtime | Boots an iPhone simulator, installs, launches with console |
| Android | `android-debug` | Android SDK (platform-tools, build-tools, a platform) + NDK + JDK 17+, `ANDROID_HOME`, `ANDROID_NDK_HOME` | `adb reverse` of the web and socket ports, install, start, `logcat` to the run log |
| Windows | `windows-debug` | macOS: `brew install mingw-w64`; Linux: `mingw-w64` | Prints the folder to copy to a Windows machine or VM |
| Linux | `linux-debug` | `build-essential cmake ninja-build libssl-dev libcurl4-openssl-dev` + SDL3 X11/Wayland dev packages | Starts the binary |

Notes:

- The first configure downloads SDL3 and other pinned dependencies: several minutes.
- After moving the vibe-game clone or changing `VIBE_GAME_DIR`, configure again with `--fresh`.
- Web: a changed or added asset does not relink the page; build with `--clean-first` (or delete the `.html`) so the `.data` package is rebuilt.
- Web: the page at `localhost:8000` calls the web API at `localhost:8080`. If the browser blocks it (CORS), serve the build from the theme's static folder instead (copy it into `<project>-theme/src/main/resources/static/play/`, `ezydev export`, open `{http}/play/<Name>.html`).
- Release builds refuse `http://` and `ws://` URLs: use debug builds against the local server.
- Phones and other machines cannot reach `localhost` of this computer: use the LAN IP in `configs.json` (and the socket's instance URLs), a tunnel, or `adb reverse`.

## Test until it is playable

Make the game drivable without a person, so you can test it yourself:

- Read dev flags from `context.hasArgument(...)` in `createInitialScene`: `--autoplay` starts quick play at once, `--bot` also plays by itself (walks to the nearest goal, presses the main action). Pass them with `vgame.py run <preset> --args=--bot` (note the `=`), and run several copies with `--log-name bot1`, `--log-name bot2` for multiplayer.
- Web: the engine's `platform/web/shell.js` only turns a few URL parameters into arguments. Copy it to `<client>/platform/web/shell.js` and add yours (`if (query.has('bot')) { programArguments.push('--bot'); }`), then `vgame.py build web-debug --fresh` (platform overrides are picked at configure time). Test headless: `"<Chrome>" --headless=new --user-data-dir=<tmp> --enable-logging=stderr --v=0 "<URL>?bot"` for ~30 s, then grep the `CONSOLE` lines.
- Log one line for each milestone of the game (`joined as ...`, round start/end) so `vgame.py app-log` can confirm it.
- To look at the result on macOS, screenshot only the game window, never the whole screen (it shows the user's other apps): `osascript -e 'tell application "System Events" to tell (last process whose name is "<Target>") to get {position, size} of window 1'`, then `screencapture -x -R x,y,w,h out.png`, then `sips -Z 1200 out.png` before reading it.

1. The sample login works on the first platform (proves the server chain).
2. Your Title → Connecting → first game command works.
3. Single player: play a full round by driving input (a dev hook in a `DEV_DIRS` folder, or a key sequence) and reach the result screen.
4. Multiplayer: two clients at once (two browser tabs, or a browser and the native app), both see each other move, a hit/score on one shows on the other, the round ends for both, leaving cleans up on the server.
5. Kill the server mid-game: the client shows a message and can retry, it does not freeze.
6. Then the user plays.
