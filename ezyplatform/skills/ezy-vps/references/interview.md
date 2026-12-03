# Finding out what the user wants

Vibe coders often say "I want to fix my website" without knowing what that means yet. Lead them with concrete options. Ask one group at a time, give an example answer they can accept with "ok", and summarize before moving on. Write the answers to `~/ezy-site/brief.md` on the VPS.

## 1. The site

- What is the website for? (shop, company intro, personal brand, blog, school, restaurant, service booking, community...)
- Who visits it, and what should a visitor do? (call, leave contact details, buy, read, sign up)
- Languages? (Vietnamese only, Vietnamese + English, more)
- Does it already have content (texts, logo, photos) or should you draft it? Never invent prices, testimonials, statistics, certificates or contact details: use placeholders like `[Số điện thoại]` and list them in the report.

Open their current site with `browser.js check --url <web>` and say in two sentences what you see, so they can react to something concrete.

## 2. What to do now: offer a menu

Show the options that fit their answers, three to six of them, for example:

1. **Home page**: a new home with sections (hero, products/services, why us, testimonials if real, contact).
2. **Pages**: about us, services, pricing, contact, policies (privacy, returns, shipping).
3. **Blog / news posts**: write the first posts, categories, a blog list page.
4. **Landing page** for one product or campaign, with a lead form or buy buttons.
5. **Look of the whole site**: header, menu, footer, colors, fonts, logo, favicon.
6. **Contact form** that sends leads to their email and the admin.
7. **Online shop**: products, cart, checkout, payment, delivery.
8. **Members**: sign up, log in, account page.
9. **Own domain + HTTPS**, **translations**, **SEO** (titles, descriptions, sitemap).

Ask them to pick by number. Suggest an order (for a new site: look of the site → home → pages → contact form → domain).

## 3. Details per choice

- **Pages/home**: sections in order, the call to action, the photos they have. Propose an outline first, get a "yes", then build.
- **Posts**: topics, tone, length, who the author is, categories. Draft one, get feedback, then the rest.
- **Look**: show two or three styles in words (e.g. "tối giản trắng xanh", "ấm áp màu kem", "sang trọng đen vàng"). Take colors from their logo if they have one.
- **Contact form**: which fields, who receives the notification email, a thank-you email or not.
- **Shop**: what they sell (physical or digital), how many products, payment methods, delivery.

## 4. Wishes → plugins and themes

Always confirm with `market-search <keyword>` (names, versions and prices change) and read the plugin's market docs before using it.

| Wish | Plugins / theme | Notes |
|---|---|---|
| Base (always) | `freestyle` (theme), `ezyarticle`, `ezylogin`, `ezymail`, `ezysupport`, `ecommerce`, `graphql` | EzyLogin depends on EzyMail; EzySupport gives the contact form, i18n and templates; GraphQL gives pages a query API over the data; E-Commerce provides the product/shop data model |
| Pages, posts, menus, header/footer | `ezyarticle` + `freestyle` | content stored in the DB, see `content.md` |
| Contact form, leads, CRM users from leads | `ezysupport`, `ezymail` | EzyMail sends nothing until a mail service (SMTP or a provider) is set up by the user in **EzyMail → Settings** |
| Online shop | `ecommerce`, `graphql`, `ezylogin`, `ezypayment` (+ `ezydelivery` for shipping, which needs `accounting`) | shop setup in the admin: currency, store, bank account, payment keys typed by the user |
| Members, social login | `ezylogin` | settings in **EzyLogin → Settings** |
| SEO | `ezyseo` | |
| Own domain via the admin UI | `ezysupport` (Nginx/Certbot pages) | this skill can also do it over SSH (`domain-setup`) |
| A ready-made look for a business type | `market-search --type theme <keyword>` (fashion, bakery, shipping, blog...) | switching theme changes the whole site: show the market page and ask first |
| Chat, AI, courses, games, accounting... | `market-search <keyword>` | |

Plugin installs restart the site for 1-3 minutes. Group them and restart once. Back up before installing.

## 5. When the wish needs code

If no plugin, setting or content can do it (a new kind of data with its own admin screens, a custom payment flow), say so plainly: it needs a new plugin built with Java on a build machine (the ezyplatform-develop skill), which this skill does not do on the VPS. Offer the closest thing you can do now with content, GraphQL queries in a page, or existing plugins.
