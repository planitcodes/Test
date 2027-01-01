const { chromium } = require('playwright-core');
const fs = require('fs');
const path = require('path');
const ROOT = path.resolve(__dirname, '..');

// Find whatever Chromium this machine has.
function chromePath() {
  if (process.env.CHROME_PATH) return process.env.CHROME_PATH;
  const roots = ['/opt/pw-browsers'];
  for (const r of roots) {
    if (!fs.existsSync(r)) continue;
    for (const d of fs.readdirSync(r).filter(x => x.startsWith('chromium-'))) {
      for (const sub of ['chrome-linux64/chrome', 'chrome-linux/chrome']) {
        const c = path.join(r, d, sub);
        if (fs.existsSync(c)) return c;
      }
    }
  }
  return undefined;   // let playwright use its own download
}

(async () => {
  const b = await chromium.launch({ executablePath: chromePath(), args: ['--no-sandbox'] });
  let fails = 0;
  const note = m => { fails++; console.log('  FAIL ' + m); };

  // 1. every web page, both themes, desktop + phone
  const web = ['index', 'early', 'teaser', 'privacy', 'terms', 'emails', '404', 'cards'];
  const jobs = [];
  for (const scheme of ['light', 'dark']) {
    for (const name of web) {
      for (const w of [1440, 390]) jobs.push(async () => {
        const ctx = await b.newContext({ viewport: { width: w, height: 900 }, colorScheme: scheme });
        const p = await ctx.newPage();
        const errs = [];
        p.on('pageerror', e => errs.push(String(e)));
        p.on('console', m => { if (m.type() === 'error' && !/ERR_CONNECTION|favicon/.test(m.text())) errs.push(m.text()); });
        await p.goto('file://' + ROOT + '/' + name + '.html', { waitUntil: 'networkidle' });
        await p.waitForTimeout(700);
        const ov = await p.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
        if (ov > 0) note(name + ' ' + scheme + ' @' + w + ' overflows ' + ov + 'px');
        if (errs.length) note(name + ' ' + scheme + ' @' + w + ' js: ' + errs[0]);
        await ctx.close();
      });
    }
  }
  // pages do not depend on each other, so check four at a time
  await Promise.all([0, 1, 2, 3].map(async () => { while (jobs.length) await jobs.shift()(); }));
  console.log('web pages: ' + (web.length * 4) + ' combinations checked');

  // 2. print documents — page count and nothing clipped
  const docs = [
    { file: 'playbook', expect: 16 },
    { file: 'flight-plan-template', expect: 5 },
    { file: 'teaser', expect: 1 },
  ];
  for (const d of docs) {
    const ctx = await b.newContext({ viewport: { width: 1100, height: 1400 } });
    const p = await ctx.newPage();
    await p.goto('file://' + ROOT + '/' + d.file + '.html', { waitUntil: 'networkidle' });
    await p.waitForTimeout(1400);
    const r = await p.evaluate(() => {
      const sel = document.querySelectorAll('.page').length ? '.page' : '.sheet';
      const els = [...document.querySelectorAll(sel)];
      return {
        count: els.length,
        clipped: els.map((pg, i) => {
          const body = pg.querySelector('.pbody') || pg;
          return body.scrollHeight - body.clientHeight > 1 ? i + 1 : null;
        }).filter(Boolean),
      };
    });
    if (r.count !== d.expect) note(d.file + ' has ' + r.count + ' pages, expected ' + d.expect);
    if (r.clipped.length) note(d.file + ' clipped on page(s) ' + r.clipped.join(','));
    await ctx.close();
  }
  console.log('print documents: ' + docs.length + ' checked');

  // 3. the booking buttons must be disabled while the URLs are empty
  const ctx = await b.newContext();
  const p = await ctx.newPage();
  await p.goto('file://' + ROOT + '/index.html', { waitUntil: 'networkidle' });
  await p.waitForTimeout(1200);
  for (const id of ['playbookBtn', 'qualifierBtn', 'bookBtn']) {
    const v = await p.getAttribute('#' + id, 'aria-disabled');
    if (v !== 'true') note(id + ' is not disabled while its URL is empty');
  }
  // estimator still live
  await p.fill('#apt', 'ord');
  await p.click('button[data-cabin="first"]');
  await p.waitForTimeout(250);
  const saved = await p.textContent('#oSaved');
  if (!/^\$[\d,]+$/.test(saved.trim())) note('estimator output looks wrong: ' + saved);
  console.log('booking buttons disabled, estimator live (' + saved.trim() + ' for 2x first)');
  // 4. the early-access buttons must open the interest form
  await p.goto('file://' + ROOT + '/early.html', { waitUntil: 'networkidle' });
  for (const id of ['heroCta', 'closeCta']) {
    const href = await p.getAttribute('#' + id, 'href');
    if (!/^https:\/\/(docs\.google\.com\/forms|forms\.gle)\//.test(href)) note(id + ' does not link to the interest form');
  }
  console.log('early-access buttons linked');
  // 4b. cards: a button is live only when that card has both a link and a check date
  await p.goto('file://' + ROOT + '/cards.html', { waitUntil: 'networkidle' });
  const cards = await p.evaluate(() => window.SAV_CARDS.map((c, i) => {
    const a = document.querySelectorAll('.tk .btn')[i];
    return { name: c.name, ready: window.SAV_READY(c), live: !!a.href && a.getAttribute('aria-disabled') !== 'true' };
  }));
  for (const c of cards) if (c.ready !== c.live) note(c.name + ': button state does not match its data');
  // and no story text may spill out of its column
  await p.setViewportSize({ width: 1080, height: 1920 });
  for (let i = 1; i <= cards.length; i++) {
    await p.goto('file://' + ROOT + '/story.html?card=' + i, { waitUntil: 'networkidle' });
    await p.evaluate(() => document.fonts.ready);
    const bad = await p.evaluate(() => {
      const box = s => document.querySelector(s).getBoundingClientRect();
      // measure the text itself; the ticket's punched notches overhang on purpose
      const spills = [...document.querySelectorAll('.tk > div')].some(d => {
        const col = d.getBoundingClientRect();
        const r = document.createRange();
        r.selectNodeContents(d);
        return [...r.getClientRects()].some(t => t.left < col.left || t.right > col.right || t.top < col.top || t.bottom > col.bottom);
      });
      const face = document.querySelector('.face');
      return spills || face.scrollWidth > face.clientWidth || face.scrollHeight > face.clientHeight ||
        box('.head').bottom > box('.tk').top || box('.paid').bottom > 1318 || box('.terms').bottom > 1620;
    });
    if (bad) note('story ' + i + ' has text outside its space');
  }
  console.log('cards: ' + cards.length + ' checked, ' + cards.filter(c => c.live).length + ' live');
  await b.close();

  // 5. static assets
  const minSize = { 'robots.txt': 60, 'sitemap.xml': 300 };   // text files are legitimately tiny
  for (const f of ['robots.txt', 'sitemap.xml', 'og-image.png', 'savvyaviator-teaser.pdf',
                   'savvyaviator-playbook.pdf', 'savvyaviator-playbook.docx',
                   'flight-plan-template.pdf', 'flight-plan-template.docx']) {
    const s = fs.statSync(ROOT + '/' + f);
    const floor = minSize[f] ?? 5000;
    if (s.size < floor) note(f + ' is suspiciously small (' + s.size + ' bytes)');
  }
  console.log('assets present');

  console.log(fails === 0 ? '\nALL CHECKS PASSED' : '\n' + fails + ' PROBLEM(S)');
})();
