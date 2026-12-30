// UI smoke test: runs the userscript inside jsdom against a stubbed page + data.
// Verifies panel creation, data loading, copy/download wiring, style toggle, filter, pick.
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const root = path.join(__dirname, '..');
const read = (name) => JSON.parse(fs.readFileSync(path.join(root, '.cache', `${name}.json`), 'utf8'));
const files = {
  '/data/builds.json': read('builds'),
  '/data/profiles.json': read('profiles'),
  '/data/scrape.json': read('meta'),
};

const dom = new JSDOM(
  `<!doctype html><html><head></head><body><div id="root"><h1>Killers</h1><h2>The Trapper</h2><div class="card">builds…</div></div></body></html>`,
  { url: 'https://otzdarva-builds.com/killers', runScripts: 'outside-only', pretendToBeVisual: true }
);
const { window } = dom;
const { document } = window;

window.fetch = (url) => {
  const key = String(url);
  if (!(key in files)) return Promise.resolve({ ok: false, status: 404 });
  return Promise.resolve({ ok: true, json: () => Promise.resolve(files[key]) });
};

let clipboard = '';
Object.defineProperty(window.navigator, 'clipboard', {
  configurable: true,
  value: { writeText: (text) => ((clipboard = text), Promise.resolve()) },
});
window.URL.createObjectURL = () => 'blob:test';
const downloads = [];
window.HTMLAnchorElement.prototype.click = function () {
  downloads.push(this.download);
};

window.eval(fs.readFileSync(path.join(root, 'otz-export.user.js'), 'utf8'));

const $ = (sel) => document.querySelector(sel);
const click = (sel) => $(sel).dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
const tick = (ms = 250) => new Promise((resolve) => setTimeout(resolve, ms));

let failures = 0;
function check(label, condition, detail) {
  if (condition) {
    console.log(`OK   ${label}`);
  } else {
    failures += 1;
    console.log(`FAIL ${label}${detail ? ` — ${detail}` : ''}`);
  }
}

(async () => {
  check('panel injected', Boolean($('#otz-export-panel')));
  check('hotkey hint present', ($('#otz-export-panel').textContent || '').includes('Alt+E'));

  click('[data-act="copy"]');
  await tick(400);
  check('copy writes markdown', clipboard.startsWith('# Universal Builds'), clipboard.slice(0, 40));
  check('patch label filled', /\d+\.\d+/.test($('[data-el="patch"]').textContent || ''), $('[data-el="patch"]').textContent);

  click('[data-act="style"]');
  click('[data-act="copy"]');
  await tick(400);
  check('full style includes perk text', clipboard.includes('### Corrupt Intervention'), clipboard.slice(0, 60));

  const filter = $('[data-el="filter"]');
  filter.value = 'billy';
  filter.dispatchEvent(new window.Event('input', { bubbles: true }));
  const optionValues = Array.from($('[data-el="select"]').options).map((o) => o.value);
  check('filter narrows the list', optionValues.length > 0 && optionValues.length < 5, optionValues.join('|'));
  check('filter finds alias', optionValues.includes('killers::The Hillbilly'), optionValues.join('|'));

  filter.value = '';
  filter.dispatchEvent(new window.Event('input', { bubbles: true }));
  $('[data-el="select"]').value = 'killers::The Trapper';
  $('[data-el="select"]').dispatchEvent(new window.Event('change', { bubbles: true }));
  click('[data-act="copyJson"]');
  await tick(400);
  let parsed = null;
  try {
    parsed = JSON.parse(clipboard);
  } catch (err) {
    parsed = null;
  }
  check('json copy parses', Boolean(parsed && parsed.name === 'The Trapper'), clipboard.slice(0, 40));

  click('[data-act="pick"]');
  await tick(200);
  check('pick selects a visible character', (($('[data-el="status"]').textContent || '').startsWith('Selected')), $('[data-el="status"]').textContent);

  click('[data-act="downloadAll"]');
  await tick(300);
  check('whole-library download named', downloads.includes('otz-builds-all.md'), downloads.join('|'));

  click('[data-act="download"]');
  await tick(300);
  check('per-character download named', downloads.includes('otz-builds-the-trapper.md'), downloads.join('|'));

  console.log(failures === 0 ? '\nUI SMOKE PASS' : `\n${failures} UI check(s) failed`);
  process.exit(failures === 0 ? 0 : 1);
})();
