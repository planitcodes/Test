// Export the card stories as 1080 x 1920 PNGs.
//   node scripts/story.js [output folder] [--guide]
const { chromium } = require('playwright-core');
const fs = require('fs');
const path = require('path');
const ROOT = path.resolve(__dirname, '..');
const args = process.argv.slice(2);
const guide = args.includes('--guide');
const out = path.resolve(args.find(a => !a.startsWith('--')) || 'stories');

(async () => {
  fs.mkdirSync(out, { recursive: true });
  const b = await chromium.launch({ executablePath: process.env.CHROME_PATH || undefined, args: ['--no-sandbox'] });
  const p = await b.newPage({ viewport: { width: 1080, height: 1920 } });
  let n = 1;
  for (let i = 1; i <= n; i++) {
    await p.goto('file://' + ROOT + '/story.html?card=' + i + (guide ? '&guide=1' : ''), { waitUntil: 'networkidle' });
    await p.evaluate(() => document.fonts.ready);
    n = await p.evaluate(() => window.SAV_CARDS.length);
    const f = path.join(out, 'story-' + i + (guide ? '-guide' : '') + '.png');
    await p.screenshot({ path: f });
    console.log(f);
  }
  await b.close();
})();
