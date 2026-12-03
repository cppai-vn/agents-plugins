# EzyPlatform plugin

Agent skills that let you manage an [EzyPlatform](https://ezyplatform.com) / EzyArticle site, install and administer EzyPlatform locally or on a VPS, build landing pages, Java themes, plugins, and games, customize the admin UI, diagnose mail servers, and publish plugins, themes, or AI skills to the EzyPlatform marketplace by talking to your coding agent ("vibe coding" for EzyPlatform).

Bộ skill giúp quản trị site EzyPlatform / EzyArticle, cài đặt và vận hành EzyPlatform trên máy hoặc VPS, xây dựng landing page, theme, plugin và game, tuỳ biến giao diện trang quản trị, kiểm tra mail server, và đưa plugin/theme/AI skill lên chợ EzyPlatform bằng cách trò chuyện với AI agent. [Hướng dẫn tiếng Việt ↓](#tiếng-việt)

| Skill | What it does |
|---|---|
| `ezy-guide` | Start here: picks the right skill and workflow, safety rules, verified platform gotchas |
| `ezy-new` | Creates a new site project like the EzyArticle VS Code "Create Project" command and walks you through getting the admin access token |
| `ezy-sync` | Compares local files with the server, pulls pages/fragments (incl. translations), `pull-all` |
| `ezy-author` | Writes and redesigns pages, fragments and themes (HTML/Thymeleaf/CSS/JS), light/dark, multilingual |
| `ezy-media` | Uploads/replaces media library files, visibility, cache-busted URLs |
| `ezy-i18n` | Diffs and pushes UI message translations (only changed keys) |
| `ezy-publish` | Dry-run plan → backup → per-language publish → verify → one-command rollback; remove to Trash with undo |
| `ezy-mail` | EzyMail delivery health, mail templates, EzySupport Contact Us settings and end-to-end form test |
| `ezy-verify` | Local preview with fragments inlined, live checks (status, unrendered markers, expected text) |
| `ezy-install` | Installs, starts, stops, checks, or removes local EzyPlatform (native MySQL + JDK 8, or Docker) |
| `ezy-reset-admin-password` | Resets a forgotten EzyPlatform admin password (BCrypt) directly in the database (native or Docker) |
| `ezy-login` | Signs in to any EzyPlatform admin or website from the CLI via EzyLogin browser approval (OAuth + PKCE) |
| `ezy-mail-server-check` | End-to-end Mail Server plugin diagnostics (DNS MX/SPF/DKIM/DMARC, PTR, ports, queue, test mail) |
| `ezy-vps` | Builds and edits an EzyPlatform website directly on an Ubuntu VPS over SSH (backup, Nginx, SSL, content, plugins) |
| `ezy-landing-page` | Builds a standalone landing page via guided interview (brand brief, lead form, E-Commerce checkout) |
| `ezy-develop` | End-to-end EzyPlatform theme & plugin development (JDK 8, Maven, SDK setup, market plugin lookup & linking, export, decompile) |
| `ezy-vibe-game` | End-to-end 2D/3D single-player or multiplayer game development on EzyPlatform + Vibe Game (C++/SDL3) |
| `ezy-admin-customize` | Customizes the EzyPlatform admin UI (CSS/JS head & foot via EzySupport API, backup/rollback, desktop-mode example) |
| `ezy-market-submit` | Submits and releases plugins & themes to the ezyplatform.com marketplace via EzyLogin CLI login |
| `ezy-publish-skill` | Scans, packs, and publishes AI skills to `ezyplatform.com/ezyai/skill-library` |

All writes to your site run as a dry run first and need your explicit approval. Tokens stay local (`environment.json` or `~/.ezyplatform/`, mode 600) and are never printed.

## Requirements

- For site management (`ezy-new`–`ezy-verify`): an EzyPlatform admin account and its access token
- For `ezy-login`, `ezy-mail-server-check`, `ezy-vps`, `ezy-landing-page`, `ezy-admin-customize`, `ezy-market-submit`, `ezy-publish-skill`: browser approval via EzyLogin CLI login (no password copied)
- For `ezy-develop`, `ezy-vibe-game`: native local EzyPlatform install (`ezy-install` + `ezydev setup` install JDK 8, Maven, SDK and dev libraries automatically)
- Python 3.9+ (scripts use only the standard library)
- Optional: Node.js + `playwright-core` (for browser-assisted checks in `ezy-login` / `ezy-vps`), the [EzyArticle VS Code extension](https://marketplace.visualstudio.com/items?itemName=youngmonkeys.ezyarticle)

## Install

The same repository is a plugin marketplace named `cppai` for every agent below. Install it once per agent you use; each agent keeps its own copy, so updates are per agent too. Start a new session after installing or updating — skills load at session start.

| Agent | Install | Update |
|---|---|---|
| Claude Code | `/plugin marketplace add cppai-vn/agents-plugins`<br>`/plugin install ezyplatform@cppai` | `/plugin marketplace update cppai`<br>`/plugin update ezyplatform@cppai` |
| Codex CLI / app | `codex plugin marketplace add cppai-vn/agents-plugins`<br>`codex plugin add ezyplatform@cppai` (or `/plugins` in the TUI) | `codex plugin marketplace upgrade cppai` |
| GitHub Copilot CLI | `copilot plugin marketplace add cppai-vn/agents-plugins`<br>`copilot plugin install ezyplatform@cppai` | `copilot plugin marketplace update cppai`<br>`copilot plugin update ezyplatform` |
| Cursor | **Customize** → **From GitHub Repository** → `https://github.com/cppai-vn/agents-plugins` → install **ezyplatform** (project or user scope). Teams: add the repo under Dashboard → Plugins & MCPs → Team Marketplaces | Reinstall, or enable Auto Refresh on a team marketplace |
| oh-my-pi (`omp`) | `omp plugin marketplace add cppai-vn/agents-plugins`<br>`omp plugin install ezyplatform@cppai` (or `/marketplace` in the TUI) | `omp plugin marketplace update cppai`<br>`omp plugin upgrade ezyplatform@cppai` |

Skills appear namespaced in agents that support it (e.g. `ezyplatform:ezy-guide`). Only Claude Code fills in `${CLAUDE_SKILL_DIR}` in the skill instructions; the other agents follow the note at the top of each `SKILL.md` and use the folder that contains it.

Install in only one way per agent: the plugin, or a copied `skills/` folder (below), not both — otherwise the agent sees every skill twice.

### Agents without plugins, or a pinned copy

Agents that read skill folders but not plugins (OpenCode, Factory Droid, Kiro, Roo, Windsurf, …) — copy the `skills/` folder into your site project:

```bash
git clone https://github.com/cppai-vn/agents-plugins.git agents-plugins
mkdir -p .claude/skills && cp -R agents-plugins/ezyplatform/skills/ezy-* .claude/skills/      # Claude Code
mkdir -p .agents/skills && cp -R agents-plugins/ezyplatform/skills/ezy-* .agents/skills/      # agents reading .agents/skills
```

Keep `ezy-shared` next to the other skills; every script imports it.

## Quick start

1. Open an empty folder for your site in your agent and say: *"Create a new EzyPlatform project for https://admin.example.com"* — `ezy-new` creates `environment.json`, `AGENTS.md`, `README.md`, starter folders and `.gitignore`.
2. Get your token: open `https://admin.example.com/admins/me`, reveal **Access Token** (confirm with your password) and paste it into `environment.json` → the `"default": true` entry → `admin_access_token`. Do not paste it into the chat.
3. Say *"Check the EzyPlatform setup"* — the agent validates the connection and shows your role and site URL.
4. Say *"Pull the site content"*, then describe the change you want, e.g. *"Redesign the home page in a modern dark style, keep Vietnamese and English in sync"*. The agent previews, asks before publishing, publishes with a backup and verifies the live site.

## Safety

- `environment.json` is git-ignored and created with `chmod 600`; the token carries the full rights of its admin account — prefer a dedicated admin with content/media rights only, and regenerate the token if it leaks.
- Publishing only updates existing posts; every publish stores a backup in `.artifacts/backups/` and prints a rollback command.
- Never publish personal data from source documents (ID numbers, registration scans).

## Contributing

The skills improve from real use: after each operation the agent suggests concrete skill changes. Open an issue or pull request with the suggestion and its evidence. Verified platform behaviour lives in `skills/ezy-guide/references/platform-gotchas.md` (inside `ezyplatform/`).

Developed and tested on [cpp.ai.vn](https://cpp.ai.vn).

## License

MIT — see [LICENSE](../LICENSE). The starter templates in `skills/ezy-new/templates/` come from the EzyArticle VS Code extension by YoungMonkeys (MIT); see `skills/ezy-new/templates/NOTICE.md`. The `ezy-install`, `ezy-reset-admin-password`, `ezy-login`, `ezy-mail-server-check`, `ezy-vps`, `ezy-landing-page`, `ezy-develop`, `ezy-vibe-game`, `ezy-admin-customize`, `ezy-market-submit`, and `ezy-publish-skill` skills are adapted from the official [EzyPlatform Skill Library](https://ezyplatform.com/ezyai/skill-library) by YoungMonkeys.

---

## Tiếng Việt

**Cài đặt:** repo này là marketplace `cppai` dùng chung cho các agent có cơ chế plugin. Cài riêng cho từng agent bạn dùng, sau khi cài hoặc cập nhật thì mở session mới.

| Agent | Cài | Cập nhật |
|---|---|---|
| Claude Code | `/plugin marketplace add cppai-vn/agents-plugins`<br>`/plugin install ezyplatform@cppai` | `/plugin marketplace update cppai`<br>`/plugin update ezyplatform@cppai` |
| Codex CLI / app | `codex plugin marketplace add cppai-vn/agents-plugins`<br>`codex plugin add ezyplatform@cppai` (hoặc `/plugins` trong TUI) | `codex plugin marketplace upgrade cppai` |
| GitHub Copilot CLI | `copilot plugin marketplace add cppai-vn/agents-plugins`<br>`copilot plugin install ezyplatform@cppai` | `copilot plugin marketplace update cppai`<br>`copilot plugin update ezyplatform` |
| Cursor | **Customize** → **From GitHub Repository** → `https://github.com/cppai-vn/agents-plugins` → cài **ezyplatform**. Team: thêm repo ở Dashboard → Plugins & MCPs → Team Marketplaces | Cài lại, hoặc bật Auto Refresh cho team marketplace |
| oh-my-pi (`omp`) | `omp plugin marketplace add cppai-vn/agents-plugins`<br>`omp plugin install ezyplatform@cppai` (hoặc `/marketplace` trong TUI) | `omp plugin marketplace update cppai`<br>`omp plugin upgrade ezyplatform@cppai` |

Mỗi agent chỉ cài một kiểu: hoặc plugin, hoặc chép thư mục skill, không cả hai (nếu không skill sẽ hiện hai lần).

Agent không có plugin (OpenCode, Droid, Kiro, Roo, Windsurf…): chép thư mục `skills/ezy-*` vào `.claude/skills/` hoặc `.agents/skills/` của dự án site, nhớ giữ cả `ezy-shared`.

**Bắt đầu:**

1. Mở một thư mục trống cho site và nói: *"Khởi tạo dự án EzyPlatform cho https://admin.example.com"*.
2. Lấy token: vào `https://admin.example.com/admins/me`, bấm hiện **Access Token** (nhập mật khẩu), rồi tự dán vào `environment.json` → mục `"default": true` → `admin_access_token`. Không dán token vào khung chat.
3. Nói *"Kiểm tra cấu hình EzyPlatform"* để agent xác nhận kết nối.
4. Nói *"Kéo nội dung site về"*, rồi mô tả thay đổi bạn muốn. Agent sẽ xem trước, hỏi trước khi publish, sao lưu và kiểm tra site thật sau khi publish.

**An toàn:** mọi thao tác ghi lên site đều chạy thử trước và cần bạn duyệt; token chỉ nằm trong máy bạn, không bị in ra.
