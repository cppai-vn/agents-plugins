# Site content on EzyPlatform (EzyArticle + Freestyle)

Everything the visitor sees on a Freestyle site is content stored in the database, edited through the admin API. No file in a plugin or theme folder is ever changed.

## How a Freestyle page is assembled

| Part | Stored as | Workspace folder |
|---|---|---|
| Home page `/` | the page with slug `home` (if there is none, Freestyle shows its default home) | `~/ezy-site/pages/home/` |
| Any page `/<slug>` | an EzyArticle post with `postType` `PAGE` (inside the theme layout) or `STANDALONE_PAGE` (a complete HTML document of its own, no theme header/footer) | `~/ezy-site/pages/<slug>/` |
| Header, footer | fragments `common/header`, `common/footer` (content + head + foot parts) | `~/ezy-site/fragments/common/header/` |
| Site-wide CSS / JS | fragments `common/styles`, `common/scripts` | `~/ezy-site/fragments/common/styles/` |
| Blog post `/<slug>` | post with `postType` `POST` | `~/ezy-site/posts/<slug>/` |
| Images, files | media library, served at `<web>/api/v1/media/<name>` | `~/ezy-site/media/` (only to upload from) |
| Menus | EzyArticle menus (`/ezyarticle/api/v1/menus`); a header fragment can be linked to a menu | change them in the admin (**EzyArticle → Menus**) or through the API after reading the code |

Freestyle has a layout setting (**Freestyle → Settings**, `DEFAULT` or `EMPTY`). In `DEFAULT`, pages can also show a side menu. Check the setting before deciding where navigation goes.

Before building, run `content-list` to see what exists, and `content-pull` the header/footer to keep the site consistent.

## Folder format

```
meta.json          {"slug": "about", "title": "...", "summary": "...", "postType": "PAGE", "contentType": "HTML", "status": "DRAFT"}
content.html       the body HTML (for STANDALONE_PAGE: the full <!doctype html> document)
head.html          optional, extra <head> markup for this item (additionalHead)
foot.html          optional, scripts before </body> (additionalFoot)
content.en.html    translation of content.html for language "en" (same structure, translated text)
meta.en.json       {"title": "..."} for "en"
head.en.html, foot.en.html   optional translated parts
```

For a fragment, `meta.json` has `"pageFragmentPageName": "common", "pageFragmentName": "header", "postType": "FRAGMENT"` instead of `slug`.

Optional `meta.json` keys: `featuredImageName` (a media name), `terms` (category/tag names), `priority`.

## Rules and gotchas (verified on live sites)

- `contentType` must be `THYMELEAF` if the HTML uses `th:*`, `ezy:*`, `#messages` or `ezyfunctions`. With `HTML` they show up as raw text (`web-check` flags them).
- The server stores **one** `summary` for all languages. Put translated SEO text in the localized `<meta>` tags of `head.<lang>.html`.
- Translations are saved one request per language with `"language": "<code>"` (`content-push` does this). Without it the default language is overwritten.
- Saving a page that is already `PUBLISHED` as `DRAFT` only stores a revision: the live page does not change until you push with `--publish`.
- A removed page still renders the theme's "not found" page with HTTP 200, so check the text, not the status.
- A header fragment linked to a menu keeps the link only through the admin. After pushing `common/header`, open the site and check that the menu still shows. If it does not, re-link it in **EzyArticle → Page fragments** (or ask the user) and note it.
- Media: English file names without spaces or accents. PNG/JPG/WebP (SVG is rejected by default). Use `?v=<number>` after replacing a file so browsers reload it. Make `og:image` a 1200×630 PNG/JPG.
- Do not embed big images as data URLs: every page gets heavy and the image is duplicated per language.
- Delete nothing. To take a page down, ask the user first, then set `"status": "DRAFT"` and push. Never call the delete API unless the user explicitly asks; it moves posts to the Trash.

## Design checklist for every page

- Mobile first: no horizontal scroll at 390 px (`browser.js check` measures it), readable font sizes, buttons at least 44 px tall.
- Works right-to-left (logical CSS properties like `margin-inline-start`, `text-align: start`) if the site has Arabic or Hebrew.
- Contrast at least 4.5:1, alt text on images, one clear call to action per screen.
- Fast: lazy-load images below the fold, at most two web fonts, no huge libraries for small effects.
- Consistent with the header/footer and colors already on the site, unless the user asked for a new look.

## Showing live data (GraphQL)

With GraphQL active and its docs on, read the schema (`api GET /api/v1/graphql/schema.graphql --web`), then fetch data from the page with `fetch('/graphql', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({query, variables})})`. Use this for product lists, prices and latest posts, so the page never shows stale numbers. Test the query first with `api POST /graphql --web --json '{"query":"..."}'`.
