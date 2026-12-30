// UI smoke test for the two extra sources: the add-on tier list and character-info.
// Runs the userscript in jsdom against a hand-built page (tier list) or a stubbed
// fetch payload (character-info), then checks copy / filter / download wiring.
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const root = path.join(__dirname, '..');
const readJson = (name) => JSON.parse(fs.readFileSync(path.join(root, '.cache', `${name}.json`), 'utf8'));

let failures = 0;
function check(label, condition, detail) {
  if (condition) console.log(`OK   ${label}`);
  else {
    failures += 1;
    console.log(`FAIL ${label}${detail ? ` — ${detail}` : ''}`);
  }
}

const tick = (ms = 250) => new Promise((resolve) => setTimeout(resolve, ms));

function boot({ url, html, fetchMap }) {
  const dom = new JSDOM(html, { url, runScripts: 'outside-only', pretendToBeVisual: true });
  const { window } = dom;
  const state = { clipboard: '', downloads: [] };

  window.fetch = (request) => {
    const key = String(request);
    if (!(key in fetchMap)) return Promise.resolve({ ok: false, status: 404 });
    const body = fetchMap[key];
    return Promise.resolve({
      ok: true,
      json: () => Promise.resolve(typeof body === 'function' ? body() : body),
      text: () => Promise.resolve(String(body)),
    });
  };

  Object.defineProperty(window.navigator, 'clipboard', {
    configurable: true,
    value: { writeText: (text) => ((state.clipboard = text), Promise.resolve()) },
  });
  window.URL.createObjectURL = () => 'blob:test';
  window.URL.revokeObjectURL = () => {};
  window.HTMLAnchorElement.prototype.click = function () {
    state.downloads.push(this.download);
  };

  window.eval(fs.readFileSync(path.join(root, 'otz-export.user.js'), 'utf8'));

  const $ = (sel) => window.document.querySelector(sel);
  const click = (sel) => $(sel).dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
  const type = (sel, value) => {
    const input = $(sel);
    input.value = value;
    input.dispatchEvent(new window.Event('input', { bubbles: true }));
  };
  const choose = (value) => {
    const select = $('[data-el="select"]');
    select.value = value;
    select.dispatchEvent(new window.Event('change', { bubbles: true }));
  };

  return { window, $, click, type, choose, state };
}

/* ---------------------------------------------------------- add-on tier list */

const describe = (text) => encodeURIComponent(`<b>${text}</b>`);

const tierHtml = `<!doctype html><html><head></head><body>
  <div class="killerGroup">
    <div class="killer"><img src="./public/killers/trapper.png" alt="Trapper"></div>
    <div class="addons">
      <div class="addon-back strongest">
        <div class="addon" data-comment="&lt;b&gt; Bloody Coil&lt;/b&gt; &nbsp; : &nbsp; Passively injures any healthy Survivor that disarms a trap.">
          <img src="./public/addons/trapper_bloody_coil.png" alt="Bloody Coil">
        </div>
        <div class="addon-desc" data-comment="${describe('Passively injures healthy Survivors.')}"></div>
      </div>
      <div class="addon-back good">
        <div class="addon" data-comment="&lt;b&gt; Tar Bottle&lt;/b&gt; : &nbsp; Darkens traps.">
          <img src="./public/addons/trapper_tar_bottle.png" alt="Tar Bottle">
        </div>
        <div class="addon-desc" data-comment="${describe('Traps become darker.')}"></div>
      </div>
      <div class="addon-back detrimental">
        <div class="addon" data-comment="&lt;b&gt; Venomous Concoction&lt;/b&gt; : &nbsp; Bad.">
          <img src="./public/addons/trapper_venomous.png" alt="Venomous Concoction">
        </div>
        <div class="addon-desc" data-comment="${describe('Slows you down.')}"></div>
      </div>
    </div>
  </div>
  <div class="killerGroup">
    <div class="killer"><img src="./public/killers/hillbilly.png" alt="Hillbilly"></div>
    <div class="addons">
      <div class="addon-back good">
        <div class="addon" data-comment="&lt;b&gt; Thompson's Mix&lt;/b&gt; : &nbsp; Longer chainsaw.">
          <img src="./public/addons/billy_thompson.png" alt="Thompson's Mix">
        </div>
        <div class="addon-desc" data-comment="${describe('Longer chainsaw sprint.')}"></div>
      </div>
    </div>
  </div>
  <div class="killerGroup">
    <div class="killer"><img src="./public/killers/springtrap.png" alt="Springtrap,Animatronic"></div>
    <div class="addons">
      <div class="addon-back decent">
        <div class="addon" data-comment="&lt;b&gt; Rusty Gear&lt;/b&gt; : &nbsp; Meh.">
          <img src="./public/addons/springtrap_rusty_gear.png" alt="Rusty Gear">
        </div>
        <div class="addon-desc" data-comment="${describe('Slightly better Gears.')}"></div>
      </div>
    </div>
  </div>
</body></html>`;

(async () => {
  {
    const t = boot({ url: 'https://otz-addon-tierlist.pages.dev/', html: tierHtml, fetchMap: {} });
    check('tierlist: panel injected', Boolean(t.$('#otz-export-panel')));
    check(
      'tierlist: panel labelled add-ons',
      (t.$('.otz-title').textContent || '').includes('add-ons'),
      t.$('.otz-title').textContent
    );
    check('tierlist: no perk-index button', !t.$('[data-act="copyExtra"]'));

    t.click('[data-act="copy"]');
    await tick(400);
    check(
      'tierlist: copy defaults to the first killer',
      t.state.clipboard.startsWith('# Trapper — Otz add-on tier list'),
      t.state.clipboard.slice(0, 60)
    );
    check(
      'tierlist: header counts add-ons',
      (t.$('[data-el="patch"]').textContent || '') === '5 add-ons',
      t.$('[data-el="patch"]').textContent
    );

    t.click('[data-act="style"]');
    t.click('[data-act="copy"]');
    await tick(400);
    check('tierlist: full style adds Otz comment', t.state.clipboard.includes('Otz: Passively injures'));
    check(
      'tierlist: full style adds in-game text',
      t.state.clipboard.includes('Passively injures healthy Survivors.')
    );
    check('tierlist: tier heading present', t.state.clipboard.includes('S — strongest (1)'));

    t.type('[data-el="filter"]', 'billy');
    const options = Array.from(t.$('[data-el="select"]').options).map((o) => o.value);
    check('tierlist: filter narrows to one killer', options.length === 1, options.join('|'));
    check('tierlist: filter matches Hillbilly', options[0] === 'killers::Hillbilly', options.join('|'));

    t.type('[data-el="filter"]', '');
    t.type('[data-el="filter"]', 'animatronic');
    const aliasOptions = Array.from(t.$('[data-el="select"]').options).map((o) => o.value);
    check(
      'tierlist: aliases from the alt are searchable',
      aliasOptions.length === 1 && aliasOptions[0] === 'killers::Springtrap',
      aliasOptions.join('|')
    );
    t.choose('killers::Springtrap');
    t.click('[data-act="copy"]');
    await tick(400);
    check(
      'tierlist: alias-comma name is not shown raw',
      t.state.clipboard.startsWith('# Springtrap — Otz add-on tier list'),
      t.state.clipboard.slice(0, 70)
    );

    t.type('[data-el="filter"]', '');
    t.choose('killers::Trapper');
    t.click('[data-act="copyJson"]');
    await tick(400);
    let parsed = null;
    try {
      parsed = JSON.parse(t.state.clipboard);
    } catch (err) {
      parsed = null;
    }
    check(
      'tierlist: json has name + addons',
      Boolean(parsed && parsed.name === 'Trapper' && parsed.addons.length === 3),
      t.state.clipboard.slice(0, 60)
    );

    t.click('[data-act="copyAll"]');
    await tick(400);
    check(
      'tierlist: copy-all covers every killer',
      t.state.clipboard.startsWith("# Otz's Killer Add-on Tier List (all killers)"),
      t.state.clipboard.slice(0, 70)
    );
    check('tierlist: copy-all includes Hillbilly', t.state.clipboard.includes("Thompson's Mix"));
    check(
      'tierlist: entities are decoded',
      !t.state.clipboard.includes('&#39;') && !t.state.clipboard.includes('&amp;')
    );

    t.click('[data-act="downloadAll"]');
    await tick(300);
    check('tierlist: library download named', t.state.downloads.includes('otz-addons-all.md'), t.state.downloads.join('|'));

    t.click('[data-act="download"]');
    await tick(300);
    check(
      'tierlist: per-killer download named',
      t.state.downloads.includes('otz-addons-trapper.md'),
      t.state.downloads.join('|')
    );
  }

  /* ---------------------------------------------------------- character info */
  {
    const payload = readJson('character-info');
    const t = boot({
      url: 'https://otzdarva.com/dbd/character-info',
      html: '<!doctype html><html><head></head><body><h1>Character info</h1></body></html>',
      fetchMap: { 'https://otzdarva.com/dbd/character-info/__data.json': payload },
    });

    check('characters: panel injected', Boolean(t.$('#otz-export-panel')));
    check(
      'characters: panel labelled characters',
      (t.$('.otz-title').textContent || '').includes('characters'),
      t.$('.otz-title').textContent
    );

    t.click('[data-act="copy"]');
    await tick(600);
    check(
      'characters: first copy renders a character',
      t.state.clipboard.startsWith('# ') && t.state.clipboard.includes("— Otz character info"),
      t.state.clipboard.slice(0, 70)
    );

    t.type('[data-el="filter"]', 'skull');
    const options = Array.from(t.$('[data-el="select"]').options).map((o) => o.value);
    check(
      'characters: filter finds the Skull Merchant',
      options.includes('killers::The Skull Merchant'),
      options.join('|')
    );

    t.choose('killers::The Skull Merchant');
    t.click('[data-act="copy"]');
    await tick(600);
    check(
      'characters: copy renders the character',
      t.state.clipboard.startsWith('# The Skull Merchant — Otz character info'),
      t.state.clipboard.slice(0, 70)
    );
    check('characters: facts include difficulty', t.state.clipboard.includes('Difficulty:'));
    check('characters: header counts characters', /^\d+ characters$/.test(t.$('[data-el="patch"]').textContent || ''), t.$('[data-el="patch"]').textContent);

    t.click('[data-act="style"]');
    t.click('[data-act="copy"]');
    await tick(600);
    check("characters: full style adds Otz's take", t.state.clipboard.includes("**Otz's take**"));
    check('characters: full style adds guides', t.state.clipboard.includes('Guide:') || t.state.clipboard.includes('Add-on breakdown:'));

    t.click('[data-act="copyAll"]');
    await tick(600);
    check(
      'characters: copy-all covers everyone',
      t.state.clipboard.startsWith("# Otz's Dead by Daylight character info"),
      t.state.clipboard.slice(0, 70)
    );

    t.click('[data-act="download"]');
    await tick(300);
    check(
      'characters: per-character download named',
      t.state.downloads.includes('otz-characters-the-skull-merchant.md'),
      t.state.downloads.join('|')
    );

    t.click('[data-act="downloadAll"]');
    await tick(300);
    check(
      'characters: library download named',
      t.state.downloads.includes('otz-characters-all.md'),
      t.state.downloads.join('|')
    );
  }

  console.log(failures === 0 ? '\nSOURCES UI PASS' : `\n${failures} check(s) failed`);
  process.exit(failures === 0 ? 0 : 1);
})();
