#!/usr/bin/env node
const fs = require('fs');
const os = require('os');
const path = require('path');

function arg(name, def) {
    const i = process.argv.indexOf(name);
    return i > 0 && process.argv[i + 1] ? process.argv[i + 1] : def;
}

function has(name) {
    return process.argv.includes(name);
}

function loadPlaywright() {
    const dirs = [process.env.PLAYWRIGHT_DIR, process.cwd(), __dirname].filter(Boolean);
    for (const dir of dirs) {
        for (const pkg of ['playwright-core', 'playwright']) {
            try {
                return require(require.resolve(pkg, { paths: [dir] }));
            } catch (e) {
            }
        }
    }
    console.error('ERROR: playwright-core is not installed. Run: npm i playwright-core (in a work folder) and run this script from there.');
    process.exit(4);
}

function findChrome() {
    const candidates = [
        process.env.CHROME_PATH,
        '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
        '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
        '/usr/bin/google-chrome',
        '/usr/bin/google-chrome-stable',
        '/usr/bin/chromium',
        '/usr/bin/chromium-browser',
        '/usr/bin/microsoft-edge',
        'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
        'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
        'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe'
    ].filter(Boolean);
    return candidates.find(p => fs.existsSync(p));
}

async function banner(page, text, color) {
    try {
        await page.evaluate(([t, c]) => {
            let el = document.getElementById('__ezylogin_cli_banner');
            if (!el) {
                el = document.createElement('div');
                el.id = '__ezylogin_cli_banner';
                el.style.cssText = 'position:fixed;inset-inline:0;bottom:0;z-index:2147483647;padding:12px 16px;' +
                    'font:600 15px/1.4 sans-serif;color:#fff;text-align:center;unicode-bidi:plaintext';
                document.body.appendChild(el);
            }
            el.style.background = c;
            el.textContent = t;
        }, [text, color || '#1d4ed8']);
    } catch (e) {
    }
}

(async () => {
    const base = (arg('--base-url', '') || '').replace(/\/+$/, '');
    if (!base) {
        console.error('usage: node enable_cli_browser.js --base-url https://admin.example.com [--target admin|user|both] [--timeout 600]');
        process.exit(1);
    }
    const target = arg('--target', 'admin');
    const timeoutMs = parseInt(arg('--timeout', '600'), 10) * 1000;
    const fields = target === 'both'
        ? ['allowAdminCliLogin', 'allowUserCliLogin']
        : [target === 'user' ? 'allowUserCliLogin' : 'allowAdminCliLogin'];
    const settingsUrl = base + '/ezylogin/settings/regular';
    const { chromium } = loadPlaywright();
    const executablePath = findChrome();
    if (!executablePath) {
        console.error('ERROR: Chrome/Edge not found. Set CHROME_PATH to the browser executable.');
        process.exit(4);
    }
    const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'ezylogin-cli-browser-'));
    const context = await chromium.launchPersistentContext(profile, {
        executablePath,
        headless: false,
        viewport: null,
        args: ['--no-first-run', '--no-default-browser-check']
    });
    let exitCode = 0;
    try {
        const page = context.pages()[0] || await context.newPage();
        await page.goto(settingsUrl, { waitUntil: 'domcontentloaded' });
        console.log('Browser opened at ' + settingsUrl + '. Waiting for the user to sign in...');
        const deadline = Date.now() + timeoutMs;
        let ready = false;
        let lastNavigate = 0;
        while (Date.now() < deadline) {
            if (await page.$('#' + fields[0])) {
                ready = true;
                break;
            }
            const onLoginPage = await page.$('input[type="password"], input[name="code"], input[name="otp"]');
            if (onLoginPage) {
                await banner(page, 'Please sign in to the admin (the AI does not see your password). It continues automatically after you sign in.');
            } else if (Date.now() - lastNavigate > 5000) {
                lastNavigate = Date.now();
                await page.goto(settingsUrl, { waitUntil: 'domcontentloaded' }).catch(() => {});
                if (!(await page.$('#' + fields[0])) && !(await page.$('input[type="password"]'))) {
                    const code = await page.evaluate(() => document.title).catch(() => '');
                    await banner(page, 'Waiting for the EzyLogin settings page... (' + code + ')', '#b45309');
                }
            }
            await page.waitForTimeout(1500);
        }
        if (!ready) {
            const notFound = (await page.content()).match(/404|not found/i);
            console.error(notFound
                ? 'ERROR: EzyLogin settings page not found: EzyLogin is probably not installed/active, or this admin has no permission for it.'
                : 'ERROR: timed out waiting for sign in.');
            exitCode = 3;
            return;
        }
        let changed = false;
        for (const f of fields) {
            const box = await page.$('#' + f);
            if (!box) {
                console.error('ERROR: checkbox #' + f + ' not found (EzyLogin version too old? update EzyLogin).');
                exitCode = 3;
                return;
            }
            if (!(await box.isChecked())) {
                await box.scrollIntoViewIfNeeded();
                await box.check();
                changed = true;
            }
        }
        if (!changed) {
            await banner(page, 'CLI login is already enabled. Nothing to change.', '#15803d');
            console.log('ALREADY_ENABLED ' + fields.join(','));
            await page.waitForTimeout(3000);
            return;
        }
        await banner(page, 'Enabling CLI login and saving the settings...');
        const [resp] = await Promise.all([
            page.waitForResponse(r => r.url().includes('/ezylogin/api/v1/settings/regular'), { timeout: 30000 }),
            page.click('#saveLoginRegularSettingsButton')
        ]);
        if (resp.status() >= 400) {
            await banner(page, 'Saving failed: HTTP ' + resp.status(), '#b91c1c');
            console.error('ERROR: saving failed HTTP ' + resp.status() + ' ' + (await resp.text()).slice(0, 300));
            exitCode = 2;
            await page.waitForTimeout(5000);
            return;
        }
        await banner(page, 'CLI login enabled. You can close this window.', '#15803d');
        console.log('ENABLED ' + fields.join(','));
        await page.waitForTimeout(has('--hold') ? 15000 : 4000);
    } finally {
        await context.close().catch(() => {});
        fs.rmSync(profile, { recursive: true, force: true });
        process.exit(exitCode);
    }
})().catch(e => {
    console.error('ERROR: ' + (e && e.message ? e.message : e));
    process.exit(1);
});
