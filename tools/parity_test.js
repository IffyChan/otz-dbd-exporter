// Parity harness: renders the userscript's Markdown for a fixed set of inputs.
// Usage: node tools/parity_test.js  (writes .test/js-*.md)
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const { JSDOM } = require('jsdom');

const root = path.join(__dirname, '..');
global.DOMParser = new JSDOM('').window.DOMParser;

vm.runInThisContext(fs.readFileSync(path.join(root, 'otz-export.user.js'), 'utf8'), {
  filename: 'otz-export.user.js',
});

const api = global.__otzExport;
if (!api) throw new Error('__otzExport was not exposed by the userscript');

const readJson = (name) => JSON.parse(fs.readFileSync(path.join(root, '.cache', `${name}.json`), 'utf8'));
const readText = (name) => fs.readFileSync(path.join(root, '.cache', name), 'utf8');
const data = { builds: readJson('builds'), profiles: readJson('profiles'), meta: readJson('meta') };

const outDir = path.join(root, '.test');
fs.mkdirSync(outDir, { recursive: true });
const write = (name, text) => fs.writeFileSync(path.join(outDir, name), text, 'utf8');

const pick = (side, name) => (data.profiles[side] || []).find((c) => c.name === name);

for (const [side, name] of [
  ['killers', 'Universal Builds'],
  ['killers', 'The Trapper'],
  ['survivors', 'Solo Survivor'],
]) {
  const char = pick(side, name);
  if (!char) throw new Error(`missing character ${name}`);
  const slug = name.toLowerCase().replace(/[^a-z0-9]+/g, '-');
  for (const style of ['compact', 'full']) {
    write(`js-${slug}-${style}.md`, api.renderCharacter(char, side, { style, data }));
  }
}

write('js-bundle-killers-compact.md', api.renderBundle(data, 'killers', 'compact'));
write('js-perks-killers.md', api.renderPerkIndex(data, 'killers'));

// --- add-on tier list -------------------------------------------------------
const tierDoc = new JSDOM(readText('addon-tierlist.html')).window.document;
const addonData = api.parseAddons(tierDoc);
write('js-addons-trapper-compact.md', api.renderAddons(addonData, { killer: 'Trapper' }));
write('js-addons-trapper-full.md', api.renderAddons(addonData, { killer: 'Trapper', style: 'full' }));
write('js-addons-all-compact.md', api.renderAddons(addonData, {}));

// --- character info ---------------------------------------------------------
const charRoot = api.resolveSveltePayload(readJson('character-info'));
const charData = api.normalizeCharacters(charRoot);
write('js-characters-skull-compact.md', api.renderCharacters(charData, { name: 'The Skull Merchant' }));
write(
  'js-characters-skull-full.md',
  api.renderCharacters(charData, { name: 'The Skull Merchant', style: 'full' })
);
write('js-characters-killers-compact.md', api.renderCharacters(charData, { side: 'killers' }));
write('js-characters-all-compact.md', api.renderCharacters(charData, {}));

console.log('wrote', fs.readdirSync(outDir).length, 'files to .test/');
console.log(`parsed: ${addonData.killers.length} killers / ${addonData.total} add-ons`);
console.log(
  `characters: ${charData.killers.length} killers / ${charData.survivors.length} survivors / ${charData.perks.length} perks`
);
