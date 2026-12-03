# Changelog — ezyplatform plugin

Users receive an update only when `version` in `.claude-plugin/plugin.json` changes; bump it for every release and record the change here.

## 0.7.0 — 2026-12-03

- Add 8 skills adapted from the official EzyPlatform Skill Library with portable ${CLAUDE_SKILL_DIR} paths: ezy-login, ezy-mail-server-check, ezy-vps, ezy-vibe-game, ezy-landing-page, ezy-publish-skill, ezy-install, and ezy-reset-admin-password
- Update ezy-new check to validate all configured environments (skipping unconfigured placeholders, honoring EZY_ENV, and handling inactive EzyArticle responses)
- Update ezy-guide, ezy-develop, ezy-new template, READMEs, and plugin/marketplace manifests to index all 20 skills

## 0.6.0 — 2026-11-20

- Add three skills adapted from the official EzyPlatform Skill Library with portable `${CLAUDE_SKILL_DIR}` paths: `ezy-develop` (theme & plugin development with `ezydev.sh`/`ezydev.ps1`), `ezy-admin-customize` (admin UI customization via EzySupport with desktop-mode example), and `ezy-market-submit` (plugin/theme submission & release to ezyplatform.com)
- Update `ezy-guide`, `ezy-new` project template, READMEs, and plugin/marketplace manifests to index the new skills

## 0.5.0 — 2026-10-22

- Rename the ezy-init skill to ezy-new (script ezy_new.py); it creates a new site project. The ezy CLI uses "ezy init" for machine setup

## 0.4.0 — 2026-10-11

- New ezy-mail skill (delivery health, mail templates, Contact Us settings and form test); ezy-publish remove to Trash with undo; ezy-sync pull-all lists server pages; shared list_posts/trash_posts/set_posts_status/site_languages; gotchas 12-18 and endpoints for posts list/trash, EzyMail, EzySupport Contact Us; skill suggestions must name the exact file

## 0.3.0 — 2026-10-10

- ezy-sync: local-only draft pages no longer abort pull-all or count as drift
- ezy-sync: discover-pages finds and pulls pages linked from local HTML
- ezy-sync: pull-all --skip-placeholders leaves out empty theme fragments

## 0.2.3 — 2026-10-10

- Add scripts/release_plugin.py: one-step version bump, CHANGELOG entry, strict validation, commit, push and local plugin refresh for maintainers
- ezy-guide improvement loop points maintainers to the release script

## 0.2.2 — 2026-10-10

- `ezy-guide`: correct the update note — installed plugins run from a per-version cache, also for local-folder marketplaces, so a version bump plus `plugin update` is required before a new session sees changes.

## 0.2.1 — 2026-10-10

- `ezy-guide`: maintainers are told that edited skills load only in a new session, and the release steps (version bump, CHANGELOG, marketplace update) are part of the improvement loop.

## 0.2.0 — 2026-10-10

- SKILL.md files reference bundled scripts through `${CLAUDE_SKILL_DIR}`, so the same files work as a plugin and as a copied `.claude/skills` / `.agents/skills` folder.
- Version is declared only in `plugin.json` (removed from the marketplace entry).
- CI validates the marketplace and plugin manifests and the Python scripts on every push and pull request.

## 0.1.0 — 2026-10-10

- First release: `ezy-guide`, `ezy-init`, `ezy-sync`, `ezy-author`, `ezy-media`, `ezy-i18n`, `ezy-publish`, `ezy-verify` and the shared `ezy-shared` library.
