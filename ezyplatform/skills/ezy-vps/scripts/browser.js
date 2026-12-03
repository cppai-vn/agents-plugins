#!/usr/bin/env node
const fs = require('fs');
const os = require('os');
const path = require('path');

const WORK_DIR = process.env.EZYVPS_BROWSER_DIR || path.join(os.homedir(), '.ezyplatform', 'vps-browser');
const PROFILE_DIR = path.join(WORK_DIR, 'profile');
const DEFAULT_SHOTS = path.join(WORK_DIR, 'shots');

function loadPlaywright() {
  try {
    return require(path.join(WORK_DIR, 'node_modules', 'playwright-core'));
  } catch (e) {
    console.log('NEED playwright: run: mkdir -p ' + WORK_DIR + ' && cd ' + WORK_DIR +
      ' && npm init -y >/dev/null && npm i playwright-core@1.48.2 --silent');
    process.exit(3);
  }
}

function findChrome() {
  const candidates = [
    process.env.E2E_CHROME,
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/usr/bin/google-chrome', '/usr/bin/google-chrome-stable', '/usr/bin/chromium', '/usr/bin/chromium-browser',
    'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
    path.join(os.homedir(), 'AppData', 'Local', 'Google', 'Chrome', 'Application', 'chrome.exe'),
  ].filter(Boolean);
  const found = candidates.find(p => fs.existsSync(p));
  if (!found) {
    console.log('NEED chrome: Google Chrome is not installed on this computer: ask the user to install it, or set E2E_CHROME');
    process.exit(3);
  }
  return found;
}

function parseArgs(argv) {
  const args = { _: [], url: [], expect: [], lang: [] };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (!a.startsWith('--')) { args._.push(a); continue; }
    const key = a.slice(2);
    const next = argv[i + 1];
    const takesValue = next !== undefined && !next.startsWith('--');
    const value = takesValue ? next : true;
    if (takesValue) i++;
    if (Array.isArray(args[key])) args[key].push(value); else args[key] = value;
  }
  return args;
}

const sleep = ms => new Promise(r => setTimeout(r, ms));

async function createSession(options) {
  const { chromium } = loadPlaywright();
  fs.mkdirSync(PROFILE_DIR, { recursive: true });
  const context = await chromium.launchPersistentContext(PROFILE_DIR, {
    executablePath: findChrome(),
    headless: !!options.headless,
    viewport: null,
    locale: options.locale || 'vi-VN',
    args: ['--window-size=1440,960', '--window-position=40,40'],
  });
  await context.addInitScript(() => {
    const show = () => {
      let v; try { v = JSON.parse(sessionStorage.getItem('ezyvpsBanner') || 'null'); } catch (e) {}
      if (!v || !document.body) return;
      let d = document.getElementById('ezyvps-banner');
      if (!d) {
        d = document.createElement('div');
        d.id = 'ezyvps-banner';
        d.style.cssText = 'position:fixed;left:50%;transform:translateX(-50%);bottom:18px;z-index:2147483647;color:#fff;' +
          'padding:10px 18px;border-radius:8px;font:600 15px/1.4 -apple-system,system-ui,sans-serif;' +
          'box-shadow:0 6px 20px rgba(0,0,0,.35);max-width:90vw;pointer-events:none;text-align:center';
        document.body.appendChild(d);
      }
      d.textContent = v[0];
      d.style.background = v[1];
    };
    window.__ezyvpsShow = show;
    document.addEventListener('DOMContentLoaded', show);
  });
  const page = context.pages()[0] || await context.newPage();
  const consoleErrors = [];
  const failedRequests = [];
  page.on('console', m => { if (m.type() === 'error') consoleErrors.push(m.text().slice(0, 300)); });
  page.on('pageerror', e => consoleErrors.push(String(e.message || e).slice(0, 300)));
  page.on('response', r => { if (r.status() >= 400) failedRequests.push(r.status() + ' ' + r.url().slice(0, 200)); });
  page.on('dialog', d => d.accept().catch(() => {}));
  const outDir = options.shots || DEFAULT_SHOTS;
  const results = [];

  const banner = async (text, color = '#1f2937') => {
    console.log('▶ ' + text);
    await page.evaluate(([t, c]) => {
      try { sessionStorage.setItem('ezyvpsBanner', JSON.stringify([t, c])); } catch (e) {}
      window.__ezyvpsShow && window.__ezyvpsShow();
    }, [text, color]).catch(() => {});
  };

  const go = async url => {
    const res = await page.goto(url, { waitUntil: 'commit', timeout: 15000 });
    await page.waitForLoadState('domcontentloaded', { timeout: 3000 }).catch(() => {});
    await page.waitForLoadState('load', { timeout: 3000 }).catch(() => {});
    return res;
  };

  const shot = async name => {
    fs.mkdirSync(outDir, { recursive: true });
    await page.evaluate(() => { const d = document.getElementById('ezyvps-banner'); if (d) d.style.visibility = 'hidden'; }).catch(() => {});
    const file = path.join(outDir, name.replace(/[^a-zA-Z0-9_.-]+/g, '_') + '.png');
    await page.screenshot({ path: file, fullPage: true }).catch(() => {});
    await page.evaluate(() => { const d = document.getElementById('ezyvps-banner'); if (d) d.style.visibility = 'visible'; }).catch(() => {});
    console.log('SHOT=' + file);
    return file;
  };

  const check = async (name, fn) => {
    await banner('🧪 ' + name);
    try {
      await fn();
      results.push({ name, ok: true });
      console.log('PASS ' + name);
      await banner('✅ ' + name, '#15803d');
    } catch (e) {
      const msg = String(e.message || e).split('\n')[0];
      results.push({ name, ok: false, msg });
      console.log('FAIL ' + name + ': ' + msg);
      await banner('❌ ' + name + ': ' + msg, '#b91c1c');
      await shot('fail-' + results.length);
    }
    await sleep(600);
  };

  const withViewport = async (size, fn) => {
    await page.setViewportSize(size);
    try { await fn(); } finally { await page.setViewportSize({ width: 1366, height: 860 }); }
  };

  return { context, page, banner, go, shot, check, withViewport, results, consoleErrors, failedRequests, outDir, sleep };
}

function withLang(url, lang) {
  if (!lang) return url;
  return url + (url.includes('?') ? '&' : '?') + 'lang=' + encodeURIComponent(lang);
}

async function cmdCheck(args) {
  if (!args.url.length) { console.log('ERROR: give --url'); process.exit(1); }
  const s = await createSession(args);
  const langs = args.lang.length ? args.lang : [null];
  try {
    await s.page.setViewportSize({ width: 1366, height: 860 });
    for (const url of args.url) {
      for (const lang of langs) {
        const target = withLang(url, lang);
        const label = new URL(url).pathname.replace(/\//g, '_') || 'home';
        await s.check('Mở ' + target, async () => {
          const before = s.consoleErrors.length;
          const res = await s.go(target);
          const status = res ? res.status() : 0;
          if (status >= 400) throw new Error('HTTP ' + status);
          const html = await s.page.content();
          const visible = html.replace(/<(script|style)\b[\s\S]*?<\/\1>/gi, '');
          for (const marker of ['ezy:replace', 'ezy:block', 'th:text', '${', '#{']) {
            if (visible.includes(marker)) throw new Error('unrendered ' + marker);
          }
          for (const text of args.expect) {
            if (!html.includes(text)) throw new Error('missing "' + text + '"');
          }
          await s.shot('desktop' + label + (lang ? '_' + lang : ''));
          if (s.consoleErrors.length > before) console.log('CONSOLE_ERRORS ' + s.consoleErrors.slice(before).join(' | '));
        });
        if (!args['no-mobile']) {
          await s.withViewport({ width: 390, height: 844 }, async () => {
            await s.check('Mobile ' + target, async () => {
              await s.go(target);
              const overflow = await s.page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
              await s.shot('mobile' + label + (lang ? '_' + lang : ''));
              if (overflow > 4) throw new Error('horizontal scroll ' + overflow + 'px on a 390px screen');
            });
          });
        }
      }
    }
  } finally {
    const failed = s.results.filter(r => !r.ok);
    console.log('RESULT: ' + (s.results.length - failed.length) + '/' + s.results.length + ' passed');
    failed.forEach(r => console.log('  FAILED ' + r.name + ': ' + r.msg));
    if (s.failedRequests.length) console.log('HTTP_ERRORS ' + [...new Set(s.failedRequests)].slice(0, 20).join(' | '));
    console.log('SHOTS_DIR=' + s.outDir);
    await s.banner(failed.length ? '❌ Có ' + failed.length + ' lỗi, AI đang xem lại' : '✅ Kiểm tra xong', failed.length ? '#b91c1c' : '#15803d');
    await sleep(Number(args.hold || 4000));
    await s.context.close();
    process.exitCode = failed.length ? 1 : 0;
  }
}

async function cmdOpen(args) {
  const url = args.url[0];
  if (!url) { console.log('ERROR: give --url'); process.exit(1); }
  const s = await createSession(args);
  await s.go(url);
  if (args.message) await s.banner(String(args.message), '#1d4ed8');
  const hold = Number(args.hold || 600000);
  const start = Date.now();
  let closed = false;
  s.context.on('close', () => { closed = true; });
  while (!closed && Date.now() - start < hold) {
    if (args['until-url'] && s.page.url().includes(String(args['until-url']))) break;
    if (args['until-text']) {
      const html = await s.page.content().catch(() => '');
      if (html.includes(String(args['until-text']))) break;
    }
    await sleep(1000);
  }
  console.log('FINAL_URL=' + (closed ? 'window closed' : s.page.url()));
  if (!closed) await s.context.close();
}

async function cmdRun(args) {
  const file = args._[1];
  if (!file) { console.log('ERROR: node browser.js run <steps.js>'); process.exit(1); }
  const steps = require(path.resolve(file));
  const s = await createSession(args);
  try {
    await s.page.setViewportSize({ width: 1366, height: 860 });
    await steps(s);
  } finally {
    const failed = s.results.filter(r => !r.ok);
    console.log('RESULT: ' + (s.results.length - failed.length) + '/' + s.results.length + ' passed');
    failed.forEach(r => console.log('  FAILED ' + r.name + ': ' + r.msg));
    console.log('SHOTS_DIR=' + s.outDir);
    await sleep(Number(args.hold || 4000));
    await s.context.close();
    process.exitCode = failed.length ? 1 : 0;
  }
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  const command = args._[0];
  if (command === 'check') return cmdCheck(args);
  if (command === 'open') return cmdOpen(args);
  if (command === 'run') return cmdRun(args);
  console.log('usage: node browser.js check --url U [--url U2] [--expect TEXT] [--lang vi --lang en] [--no-mobile] [--shots DIR] [--hold ms]\n' +
    '       node browser.js open --url U [--message TEXT] [--until-url PART | --until-text TEXT] [--hold ms]\n' +
    '       node browser.js run steps.js   (module.exports = async ({ page, go, banner, check, shot, withViewport }) => {...})');
  process.exit(1);
}

main().catch(e => { console.log('ERROR: ' + (e.message || e)); process.exit(1); });
