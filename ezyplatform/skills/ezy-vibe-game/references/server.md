# Server: EzyPlatform project for a game

The server is a normal EzyPlatform Maven project created by `ezydev create` (skill ezyplatform-develop). Its own `AGENTS.md` and `SKILL.md` are the coding rules (layers, naming, checkstyle, SQL scripts, i18n); this file only adds what is specific to games. When this file and the installed jars disagree, the jars win: decompile and follow them.

## Modules

| Module | For a game |
|---|---|
| `<name>-socket-app` | The game: commands, rooms, the server loop, rules, results. Runs in the EzyFox socket server, in the zone of its `module.properties` `zone.name` (the SDK creates a zone named after the project, with its settings file in the socket plugin). Its folder name is the EzyFox app name the client opens (`APP` in the client's `vibe_add_game`), `zone.name` is the client's `ZONE`. Ships `ezyfox-server-java-client` in its `lib/` for the ezygame broker client. |
| `<name>-socket-plugin` | Login into the game zone with the ezylogin access token (`listen_events=USER_LOGIN`); the generated `UserLoginController` already does it. Holds the zone settings file. |
| `<name>-web-plugin` | HTTP APIs used by the client outside a match (profile, leaderboard, unlocks). Base URL is the client's `configs.json` `http`. |
| `<name>-admin-plugin` | Admin pages for the game settings, SQL scripts for the game's own tables. |
| `<name>-theme` | Landing page, account pages, and the browser build of the client served from its static folder (for example `/play/`). |
| `<name>-sdk` | Shared code (entities, models, services) the SDK adds when there are two modules or more. |

## Plugins to install

`ezydev link ezylogin ezygame game-master-server` (all free, dependencies come with them). What each gives the game:

| Plugin | Gives |
|---|---|
| `ezylogin` | `POST /ezylogin/api/v1/anonymous/register` (quick play, a guest account the client stores), `POST /ezylogin/api/v1/login`, the access token the socket login checks |
| `game-master-server` | The list of game servers and their instances (`GET /api/v1/game-master-server/game-servers`, `.../game-servers/{id}/instances`), the broker between instances, bots orchestration; admin pages to manage game servers and instances |
| `ezygame` | Game rows, rooms, metrics, achievements, game data bundles, bot framework (`GameBot`, `GameBotManager`); its socket plugin runs in zone `game` and connects the instance to the game master broker |

Optional, only when the design needs them: `ezyaccount` (account pages), `ezychat` (persistent chat), `ecommerce` (shop, orders, payments), `ezyarticle` (landing content).

## Learn the plugins by decompiling

Do this before writing server code, and again whenever an API is unclear. Record findings in `<project>/docs/server-notes.md`.

```
ezydev find-class <SimpleName>           # prints jar!path of every match
ezydev decompile <fully.qualified.Name>  # prints RESULT_FILE (one class) and RESULT_SOURCES (the whole jar)
ezydev tables <plugin>                   # tables and their SQL files
```

Read at least:

| What | Why | Where to start |
|---|---|---|
| Platform socket login | Your socket plugin extends it; it checks the access token the client sends at zone login and fills the user data (user id) | `find-class SocketLoginController`, `find-class SocketUserData` |
| ezygame socket plugin | What it puts in the zone (broker publisher, bot manager), which beans a socket app can borrow from it | `$EZYPLATFORM_HOME/socket/plugins/ezygame/module.properties`, its `PluginEntryLoader`, `find-class EzyGameRoomService`, `find-class GameBotManager` |
| game-master-server web API | What the client reads: game server list, instances, their fields (`host`, `tcpPort`, `udpPort`, `websocketURL`, `status`, `instanceType`) | `find-class` on classes whose names contain `GameServer` and `Instance` in its web plugin jar; read the controllers' `@DoGet` paths |
| game-master-server admin API | How to create the `LOBBY` instance and bind it to this socket (`/game-server-instances/add`, `/socket-instance`) | its admin plugin jar: `AdminApiGameServerInstanceController`, `AdminApiSocketInstanceController`, the request classes |
| game-master-server socket plugin | Zone `game-master-server` (its own zone settings file), broker login, heartbeat, instance status | `$EZYPLATFORM_HOME/socket/plugins/game-master-server/module.properties`, `SocketGameMasterInstanceStatusService` |
| ezylogin anonymous register | Fields of the register answer, the rules that may disable it | its web plugin controllers with `anonymous` in the path; its admin settings pages |

Plugin templates, messages and settings pages are plain files under `$EZYPLATFORM_HOME/{admin,web}/plugins/<plugin>/resources/`: read them for menu names and setting keys.

## Socket plugin: login

```java
@EzyEventHandler(USER_LOGIN)
public class UserLoginController extends SocketLoginController {

    public UserLoginController(
        SocketAdminService adminService,
        SocketUserService userService
    ) {
        super(adminService, userService);
    }
}
```

Check the constructor against the decompiled `SocketLoginController` of the installed version.

## Socket app: the game

Patterns that worked in EzySmashers (verify signatures against the generated project and the jars):

```java
@Data
@EzyObjectBinding
public class MoveRequest {
    private float x;
    private float y;
    private long tick;
}

@AllArgsConstructor
@EzyRequestController
public class GameController extends EzyLoggable {

    private final SocketGameService gameService;
    private final EzyResponseFactory responseFactory;

    @EzyDoHandle(Commands.JOIN)
    public void join(EzyUser user) {
        GameRoomState room = gameService.joinOrCreateRoom(user.getName());
        responseFactory.newObjectResponse()
            .command(Commands.JOINED)
            .param("roomId", room.getId())
            .param("players", room.getPlayerNames())
            .user(user)
            .execute();
    }

    @EzyDoHandle(Commands.MOVE)
    public void move(EzyUser user, MoveRequest request) {
        gameService.applyMove(user.getName(), request);
    }
}
```

- Command names are short strings in one `Commands` class; the same names go into `docs/protocol.md` and the client's `Protocol`.
- Send to many players with `.usernames(collection)`; to one with `.user(user)`; `.encrypted()` for anything private (TCP session key).
- Who is the player: `user.getName()` is the EzyFox user name; the account id is in the platform's `SocketUserData` (`user.getProperty(SocketUserData.class)`). Never trust a player id sent by the client.
- Server loop: one scheduled task per room (or one for all rooms) at a fixed rate (for example 20-40 Hz) that steps the simulation and sends the state; inputs from requests only queue intents. Requests of one session can run on several threads at once: keep room state behind a lock or a single-threaded executor per room.
- Validate every request: ranges, rate (a token bucket per player), state (in a room, alive, cooldown). Drop and log what is invalid; never crash the handler.
- An exception in a handler sends nothing back to the client. Catch your own errors and answer with an error command (`{"code": "ROOM_FULL"}`) so the client can show it.
- Clean up on leave and on disconnect (the `USER_REMOVED` event, or a controller for the platform's user removed event as in the generated project).
- Settings (speeds, room size, round time) in the admin plugin settings or a JSON in the project, read at start; not hard-coded in three places.
- Borrowing ezygame beans in the app: the ezygame socket plugin keeps its `EzyBeanContext` in the plugin context; the app's entry loader can copy singletons from it (`context.getParent().getPluginContext("ezygame").getProperty(EzyBeanContext.class)`), as EzySmashers does. Only do this for the services you use (rooms, metrics, achievements, bundles, bots).

Bots (optional, when nobody else is online): the game master tells instances how many bots to run (`bot.policy`, `bot.start`, `bot.stop` broker messages); ezygame gives `GameBot`/`GameBotManager`; the game writes the bot brain (server-side, same rules as players). Decompile ezygame's `bot` package before starting.

## Game master chain

The client has no socket address in its config: it registers/logs in with ezylogin, reads `GET {http}/api/v1/game-master-server/game-servers` (header `accessToken`), then the server's `LOBBY` instance (`.../game-servers/{id}/instances?instanceType=LOBBY&status=AVAILABLE`), and dials it (WebSocket URL on the web, `host` + `tcpPort` on native), then logs in to zone `game` with the token and opens the game's socket app.

`vgame.py chain` checks all of it and names the missing piece. What must be true:

| Need | How |
|---|---|
| This machine is a game server | The game-master-server admin plugin registers the node as a `GAME_SERVER` when the admin starts |
| It has a `LOBBY` instance | `vgame.py lobby` creates it through the admin API (`POST {admin}/game-master-server/api/v1/game-server-instances/add`, type `LOBBY`, engine `EZYGAME`, the socket ports from `socket/settings/ezy-settings.xml`). The first `EZYGAME` instance on a node is bound to this socket automatically. Or the admin page of the game server, add instance. |
| The instance is `AVAILABLE` | The ezygame socket plugin logs in to the game master broker (zone `game-master-server`) and subscribes the instance; the game master then keeps it `AVAILABLE`. So the socket must run, after the admin has started at least once. |

## Run and check

`ezydev export` restarts admin and web only; the socket is `vgame.py socket start|restart` (through `ezydev run`, it uses `cli.sh`, removes a stale PID file, waits for the ports and prints new error lines). Then `vgame.py logs socket` (no `ClassNotFoundException`, no bean errors, the game app loaded) and `vgame.py chain`.

Faster loop for server code: the project's `*StartupTest` classes start an embedded server with the current code (stop the installed socket first, same ports). The EzySmashers socket startup test builds zone `game` with the app, the ezygame plugin and the game's plugin, plus zone `game-master-server` with its plugin: copy that shape if the generated one lacks it.
