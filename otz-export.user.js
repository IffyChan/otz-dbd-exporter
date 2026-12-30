// ==UserScript==
// @name         Otzdarva DBD Exporter (builds, add-ons, characters)
// @namespace    https://github.com/IffyChan/otz-dbd-exporter
// @version      2.1.0
// @description  Export Otzdarva's Dead by Daylight builds, add-on tier list, and character info as Markdown or JSON.
// @author       IffyChan
// @homepageURL  https://github.com/IffyChan/otz-dbd-exporter
// @supportURL   https://github.com/IffyChan/otz-dbd-exporter/issues
// @downloadURL  https://raw.githubusercontent.com/IffyChan/otz-dbd-exporter/main/otz-export.user.js
// @updateURL    https://raw.githubusercontent.com/IffyChan/otz-dbd-exporter/main/otz-export.user.js
// @match        https://otzdarva-builds.com/*
// @match        https://www.otzdarva-builds.com/*
// @match        https://otz-addon-tierlist.pages.dev/*
// @match        https://otzdarva.com/dbd/*
// @run-at       document-idle
// @grant        none
// @noframes
// ==/UserScript==

(function () {
  'use strict';

  const BUILD_BASE = 'https://otzdarva-builds.com';
  const TIER_URL = 'https://otz-addon-tierlist.pages.dev/';
  const CHARINFO_URL = 'https://otzdarva.com/dbd/character-info/__data.json';
  const TIER_SCALE = [
    ['strongest', 'S'],
    ['good', 'A'],
    ['decent', 'B'],
    ['almost-no-effect', 'C'],
    ['detrimental', 'D'],
  ];
  const panelId = 'otz-export-panel';
  const storeKey = 'otz-export:style';

  /* ------------------------------------------------------------------ utils */

  const pad = (n) => String(n).padStart(2, '0');
  const today = () => {
    const d = new Date();
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  };

  function slugify(value) {
    return (
      (value || '')
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, '-')
        .replace(/^-+|-+$/g, '') || 'item'
    );
  }

  const normName = (value) => String(value || '').trim().toLowerCase().replace(/^the\s+/, '');

  function patchLabel(data) {
    const other = (data.meta && data.meta.other) || {};
    const patch = other.patchNumber || 'unknown';
    const stamp = Number(other.scrapeRequestUNIX) || 0;
    let when = '';
    if (stamp > 0) {
      const d = new Date(stamp * 1000);
      when = ` (${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())})`;
    }
    return `patch ${patch}${when}`;
  }

  /* ------------------------------------------------- DBD wiki HTML → Markdown */

  function cleanup(text) {
    return text
      .replace(/\u00a0/g, ' ')
      .replace(/[ \t]+\n/g, '\n')
      .replace(/[ \t]{2,}/g, ' ')
      .replace(/\n{3,}/g, '\n\n')
      .replace(/\*\*(\s*)\*\*/g, '$1')
      .trim();
  }

  function htmlToMd(html) {
    if (!html) return '';
    if (typeof DOMParser === 'undefined') {
      return cleanup(String(html).replace(/<[^>]+>/g, ' '));
    }
    const doc = new DOMParser().parseFromString(String(html), 'text/html');
    const out = [];
    const open = [];
    const muted = { '*': 0, '**': 0 };
    const BLOCK = new Set(['p', 'div', 'ul', 'ol', 'li', 'h1', 'h2', 'h3', 'table', 'tr']);

    const push = (m) => {
      if (open.length) muted[m] += 1;
      else {
        out.push(m);
        open.push(m);
      }
    };
    const pop = (m) => {
      if (muted[m] > 0) {
        muted[m] -= 1;
        return;
      }
      out.push(m);
      if (open[open.length - 1] === m) open.pop();
    };

    const walk = (node) => {
      for (const child of Array.from(node.childNodes)) {
        if (child.nodeType === 3) {
          out.push(child.nodeValue);
          continue;
        }
        if (child.nodeType !== 1) continue;
        const tag = child.tagName.toLowerCase();
        if (tag === 'script' || tag === 'style') continue;
        if (tag === 'br' || tag === 'p' || tag === 'div') out.push('\n');
        else if (tag === 'li') out.push('\n- ');
        else if (tag === 'ul' || tag === 'ol' || tag === 'tr') out.push('\n');
        else if (tag === 'b' || tag === 'strong') push('**');
        else if (tag === 'i' || tag === 'em') push('*');

        walk(child);

        if (BLOCK.has(tag)) out.push('\n');
        else if (tag === 'b' || tag === 'strong') pop('**');
        else if (tag === 'i' || tag === 'em') pop('*');
      }
    };

    walk(doc.body);
    return cleanup(out.join(''));
  }

  /* ------------------------------------------------------- builds renderers */

  function perkLine(perk) {
    const owner = String(perk.obtainment || '').trim();
    let line = `- **${perk.name}**${owner ? ` (${owner})` : ''}`;
    const alts = (perk.alts || []).map((a) => a.name).filter(Boolean);
    if (alts.length) line += ` · alt: ${alts.join(', ')}`;
    return line;
  }

  function perkDetails(perk, level) {
    const head = '#'.repeat(Math.min(level, 6));
    const owner = String(perk.obtainment || '').trim();
    const lines = [`${head} ${perk.name}${owner ? ` — ${owner}` : ''}`];
    const body = htmlToMd(perk.description);
    if (body) lines.push('', body);
    for (const alt of perk.alts || []) {
      const altOwner = String(alt.obtainment || '').trim();
      const altBody = htmlToMd(alt.description);
      lines.push('', `*alt:* **${alt.name || '?'}**${altOwner ? ` (${altOwner})` : ''}`);
      if (altBody) lines.push('', altBody);
    }
    return lines;
  }

  function renderCharacter(char, side, opts) {
    const options = Object.assign({ style: 'compact', level: 1, notes: true, data: null }, opts || {});
    const hashes = '#'.repeat(Math.min(options.level, 6));
    const sideLabel = side === 'killers' ? 'Killer' : 'Survivor';
    const aliases = (char.aliases || []).filter((a) => a !== char.name);
    const builds = char.builds || [];

    const meta = [`Source: ${BUILD_BASE}/${side}`, `Side: ${sideLabel}`];
    if (options.data) meta.push(patchLabel(options.data));
    meta.push(`Exported: ${today()}`);
    if (aliases.length) meta.push(`Also known as: ${aliases.join(', ')}`);
    meta.push(`Builds: ${builds.length}`);

    const lines = [
      `${hashes} ${char.name} — Otzdarva ${sideLabel.toLowerCase()} builds`,
      '',
      meta.join(' · '),
      '',
    ];

    builds.forEach((build, index) => {
      lines.push(
        `${'#'.repeat(Math.min(options.level + 1, 6))} ${index + 1}. ${build.name || 'unnamed build'}`,
        ''
      );
      const perks = build.perks || [];
      perks.forEach((perk) => lines.push(perkLine(perk)));
      if (options.notes && (build.notes || []).length) {
        lines.push('', '**Notes**');
        build.notes.forEach((note) => lines.push(`- ${note}`));
      }
      if (options.style === 'full') {
        perks.forEach((perk) => {
          lines.push('');
          lines.push(...perkDetails(perk, options.level + 2));
        });
      }
      lines.push('');
    });

    return `${lines.join('\n').trim()}\n`;
  }

  function renderBundle(data, side, style) {
    const sides = side ? [side] : ['killers', 'survivors'];
    let title = 'Otzdarva Builds — Dead by Daylight';
    if (side) title += side === 'killers' ? ' — killers' : ' — survivors';
    const total = sides.reduce(
      (sum, s) => sum + (data.profiles[s] || []).reduce((n, c) => n + (c.builds || []).length, 0),
      0
    );
    const chars = sides.reduce((sum, s) => sum + (data.profiles[s] || []).length, 0);
    const lines = [
      `# ${title}`,
      '',
      `Source: ${BUILD_BASE} · ${patchLabel(data)} · exported ${today()}`,
      `Scope: ${chars} archetypes/characters, ${total} builds, style=${style}`,
      '',
      'Format: each build lists its 4 perks with the character that unlocks the perk in',
      "parentheses, then alternative perks and Otzdarva's notes.",
      '',
    ];
    for (const s of sides) {
      for (const char of data.profiles[s] || []) {
        lines.push(renderCharacter(char, s, { style, level: 2, data }));
      }
    }
    return `${lines.join('\n').trim()}\n`;
  }

  function renderPerkIndex(data, side) {
    const sides = side ? [side] : ['killers', 'survivors'];
    const lines = [
      '# DBD perk index (Otzdarva Builds mirror)',
      '',
      `${patchLabel(data)} · exported ${today()}`,
      '',
    ];
    for (const s of sides) {
      const perks = ((data.meta[s] || {}).perks || []).slice().sort((a, b) => {
        const left = a.name.toLowerCase();
        const right = b.name.toLowerCase();
        return left < right ? -1 : left > right ? 1 : 0;
      });
      lines.push(`## ${s.charAt(0).toUpperCase()}${s.slice(1)} perks (${perks.length})`, '');
      for (const perk of perks) {
        const owner = String(perk.obtainment || '').trim();
        lines.push(`### ${perk.name}${owner ? ` — ${owner}` : ''}`, '');
        const body = htmlToMd(perk.description);
        if (body) lines.push(body, '');
      }
    }
    return `${lines.join('\n').trim()}\n`;
  }

  /* ------------------------------------------------------- add-on tier list */

  const decodeAttr = (value) => {
    if (!value) return '';
    try {
      return decodeURIComponent(value);
    } catch (err) {
      return value;
    }
  };

  function parseAddons(root) {
    const killers = [];
    for (const group of Array.from(root.querySelectorAll('.killerGroup'))) {
      const killerImg = group.querySelector('.killer img');
      const killerName = ((killerImg && killerImg.getAttribute('alt')) || '').trim();
      const addons = [];
      for (const card of Array.from(group.querySelectorAll('.addon-back'))) {
        const tier = Array.from(card.classList).find((c) => c !== 'addon-back') || '';
        const img = card.querySelector('img[src*="/addons/"]');
        const name = ((img && img.getAttribute('alt')) || '').trim();
        const commentNode = card.querySelector('.addon[data-comment]');
        const descNode = card.querySelector('.addon-desc[data-comment]');
        if (!name) continue;
        addons.push({
          name,
          tier,
          comment: (commentNode && commentNode.getAttribute('data-comment')) || '',
          description: decodeAttr(descNode && descNode.getAttribute('data-comment')),
        });
      }
      if (killerName && addons.length) {
        const parts = killerName
          .split(',')
          .map((part) => part.trim())
          .filter(Boolean);
        if (parts.length) killers.push({ name: parts[0], aliases: parts.slice(1), addons });
      }
    }
    return { killers, total: killers.reduce((n, k) => n + k.addons.length, 0) };
  }

  // Otz's comments open with the add-on's own name in bold ("** Bloody Coil** : ...").
  function stripSelfTitle(text, name) {
    if (!text) return '';
    const escaped = String(name).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    return text.replace(new RegExp(`^\\*\\*\\s*${escaped}\\s*\\*\\*\\s*:\\s*`, 'i'), '').trim();
  }

  const killerNames = (entry) => [entry.name, ...(entry.aliases || [])];

  function renderAddons(data, opts) {
    const options = Object.assign({ style: 'compact', killer: null, level: 1 }, opts || {});
    let killers = data.killers || [];
    if (options.killer) {
      const wanted = normName(options.killer);
      const exact = killers.filter((k) =>
        killerNames(k).some((n) => normName(n) === wanted)
      );
      killers = exact.length
        ? exact
        : killers.filter((k) => killerNames(k).some((n) => normName(n).includes(wanted)));
      if (!killers.length) throw new Error(`no add-on list for ${options.killer}`);
    }
    const head = '#'.repeat(Math.min(options.level, 6));
    const title =
      killers.length === 1
        ? `${killers[0].name} — Otz add-on tier list`
        : "Otz's Killer Add-on Tier List (all killers)";
    const count = killers.reduce((n, k) => n + k.addons.length, 0);
    const scope =
      killers.length === 1 ? `${count} add-ons` : `${killers.length} killers, ${count} add-ons`;
    const lines = [
      `${head} ${title}`,
      '',
      `Source: ${TIER_URL} · Exported: ${today()} · ${scope}`,
      '',
      'Scale: S = strongest, A = good, B = decent, C = almost no effect, D = detrimental.',
      'Within a tier, add-ons are ordered best to worst (left to right on the site).',
      '',
    ];

    for (const entry of killers) {
      const addons = entry.addons || [];
      lines.push(
        `${'#'.repeat(Math.min(options.level + 1, 6))} ${entry.name} (${addons.length} add-ons)`,
        ''
      );
      for (const [slug, letter] of TIER_SCALE) {
        const group = addons.filter((a) => a.tier === slug);
        if (!group.length) continue;
        lines.push(
          `${'#'.repeat(Math.min(options.level + 2, 6))} ${letter} — ${slug.replace(/-/g, ' ')} (${group.length})`,
          ''
        );
        group.forEach((addon, index) => {
          if (options.style === 'full') {
            lines.push(
              `${'#'.repeat(Math.min(options.level + 3, 6))} ${index + 1}. ${addon.name}`,
              ''
            );
            const comment = stripSelfTitle(htmlToMd(addon.comment), addon.name);
            if (comment) lines.push(`Otz: ${comment}`, '');
            const description = htmlToMd(addon.description);
            if (description) lines.push(description, '');
          } else {
            lines.push(`- **${addon.name}**`);
          }
        });
        if (options.style !== 'full') lines.push('');
      }
    }
    return `${lines.join('\n').trim()}\n`;
  }

  /* -------------------------------------------------------- character info */

  function resolveDevalue(array, index, memo) {
    const store = memo || {};
    if (index in store) return store[index];
    const value = array[index];
    if (value && typeof value === 'object' && !Array.isArray(value)) {
      const out = {};
      store[index] = out;
      for (const [key, ref] of Object.entries(value)) {
        out[key] = typeof ref === 'number' ? resolveDevalue(array, ref, store) : ref;
      }
      return out;
    }
    if (Array.isArray(value)) {
      const items = [];
      store[index] = items;
      for (const ref of value) {
        items.push(typeof ref === 'number' ? resolveDevalue(array, ref, store) : ref);
      }
      return items;
    }
    store[index] = value;
    return value;
  }

  function resolveSveltePayload(payload) {
    for (const node of (payload && payload.nodes) || []) {
      if (node && node.type === 'data' && node.data) return resolveDevalue(node.data, 0, {});
    }
    return null;
  }

  function portableText(blocks) {
    if (!blocks) return '';
    const out = [];
    for (const block of blocks) {
      if (!block || block._type !== 'block') continue;
      const marks = new Map((block.markDefs || []).map((m) => [m._key, m]));
      const parts = [];
      for (const child of block.children || []) {
        let text = child.text || '';
        if (text.trim() !== '---') {
          for (const mark of child.marks || []) {
            if (mark === 'strong') text = `**${text}**`;
            else if (mark === 'em') text = `*${text}*`;
            else if (marks.has(mark) && marks.get(mark).href) {
              text = `[${text}](${marks.get(mark).href})`;
            }
          }
        }
        parts.push(text);
      }
      const line = parts.join('').trim();
      if (line && line !== '---') out.push(line);
    }
    return out.join('\n\n');
  }

  function normalizeCharacters(root) {
    const perks = new Map((root.perks || []).filter((p) => p._id).map((p) => [p._id, p]));
    const out = {
      section: root.section || {},
      killers: [],
      survivors: [],
      perks: Array.from(perks.values()),
    };
    for (const side of ['killers', 'survivors']) {
      const list = ((root.characters || {})[side] || []).map((record) =>
        Object.assign({}, record, {
          perkData: (record.perks || [])
            .map((ref) => (ref && perks.get(ref._ref)) || null)
            .filter(Boolean),
        })
      );
      list.sort((a, b) => (a.inGameOrder || 0) - (b.inGameOrder || 0));
      out[side] = list;
    }
    return out;
  }

  function characterFacts(entry) {
    const facts = [];
    if (entry.difficulty) facts.push(`Difficulty: ${entry.difficulty}`);
    if (entry.speed) facts.push(`Speed: ${entry.speed}`);
    if (entry.terrorRadius) facts.push(`Terror radius: ${entry.terrorRadius}`);
    if (entry.stealth) facts.push(`Stealth rating: ${entry.stealth}`);
    if (entry.loudnessHealthy || entry.loudnessInjured) {
      facts.push(
        `Loudness: ${entry.loudnessHealthy || '?'} (healthy) / ${entry.loudnessInjured || '?'} (injured)`
      );
    }
    if (entry.unlockPriority !== undefined && entry.unlockPriority !== null) {
      facts.push(`Unlock priority: ${entry.unlockPriority}`);
    }
    if (entry.availableIn || entry.cost) {
      facts.push(`Available in: ${[entry.availableIn, entry.cost].filter(Boolean).join(' · ')}`);
    }
    if (entry.licensed !== undefined) facts.push(`Licensed: ${entry.licensed ? 'yes' : 'no'}`);
    return facts;
  }

  function renderCharacters(data, opts) {
    const options = Object.assign({ style: 'compact', side: null, level: 1, name: null }, opts || {});
    const sides = options.side ? [options.side] : ['killers', 'survivors'];
    let entries = [];
    for (const s of sides) for (const c of data[s] || []) entries.push({ side: s, char: c });
    if (options.name) {
      const wanted = normName(options.name);
      entries = entries.filter(
        (e) => normName(e.char.name) === wanted || normName(e.char.name).includes(wanted)
      );
      if (!entries.length) throw new Error(`no character matches ${options.name}`);
    }

    const head = '#'.repeat(Math.min(options.level, 6));
    const title =
      options.name && entries.length
        ? `${entries[0].char.name} — Otz character info`
        : "Otz's Dead by Daylight character info";
    const lines = [
      `${head} ${title}`,
      '',
      `Source: https://otzdarva.com/dbd/character-info · Exported: ${today()} · ` +
        `${entries.length} character${entries.length === 1 ? '' : 's'}`,
      '',
      "Perk score = the site's ranking value (1–999); higher numbers rank higher in",
      "Otz's perk ordering.",
      '',
    ];
    const intro = portableText((data.section || {}).description);
    if (intro && !options.name) {
      lines.push('> ' + intro.replace(/\n\n/g, '\n> '), '');
    }

    for (const entry of entries) {
      const label = entry.side === 'killers' ? 'Killer' : 'Survivor';
      lines.push(
        `${'#'.repeat(Math.min(options.level + 1, 6))} ${entry.char.name} (${label})`,
        ''
      );
      characterFacts(entry.char).forEach((fact) => lines.push(`- ${fact}`));
      const perks = entry.char.perkData || [];
      if (perks.length && options.style === 'compact') {
        lines.push(`- Perks: ${perks.map((p) => `${p.name} (${p.value})`).join(', ')}`);
      } else if (perks.length) {
        lines.push('', '**Perks**');
        perks.forEach((p) => lines.push(`- ${p.name} — score ${p.value}`));
      }
      lines.push('');
      const take = portableText(entry.char.otzdarvaComment);
      if (take) lines.push("**Otz's take**", '', take, '');
      if (options.style === 'full') {
        const links = [];
        if (entry.char.mostRecentGuideUrl) links.push(`- Guide: ${entry.char.mostRecentGuideUrl}`);
        if (entry.char.addOnBreakdownUrl) {
          links.push(`- Add-on breakdown: ${entry.char.addOnBreakdownUrl}`);
        }
        if (links.length) lines.push(...links, '');
      }
    }
    return `${lines.join('\n').trim()}\n`;
  }

  /* ------------------------------------------------------------- adapters */

  const adapters = {
    builds: {
      id: 'builds',
      label: 'builds',
      hosts: ['otzdarva-builds.com', 'www.otzdarva-builds.com'],
      async load() {
        const [builds, profiles, meta] = await Promise.all(
          ['/data/builds.json', '/data/profiles.json', '/data/scrape.json'].map((url) =>
            fetch(url).then((res) => {
              if (!res.ok) throw new Error(`${url} → HTTP ${res.status}`);
              return res.json();
            })
          )
        );
        return { builds, profiles, meta };
      },
      header: (data) => patchLabel(data),
      entries: (data) =>
        ['killers', 'survivors'].flatMap((side) =>
          (data.profiles[side] || []).map((char) => ({
            side,
            name: char.name,
            aliases: char.aliases || [],
            count: (char.builds || []).length,
            char,
          }))
        ),
      lookup: (data, side, name) =>
        (data.profiles[side] || []).find((char) => char.name === name) || null,
      renderOne: (data, found, style) => renderCharacter(found.char, found.side, { style, data }),
      renderAll: (data, style) => renderBundle(data, null, style),
      renderExtra: (data) => renderPerkIndex(data, null),
      json: (found) =>
        JSON.stringify(
          {
            side: found.side,
            name: found.char.name,
            aliases: found.char.aliases,
            builds: found.char.builds,
          },
          null,
          2
        ),
      extraLabel: 'Copy perk index',
      allLabel: 'Copy all builds',
      fileBase: 'otz-builds',
    },

    addons: {
      id: 'addons',
      label: 'add-ons',
      hosts: ['otz-addon-tierlist.pages.dev'],
      async load() {
        let data = parseAddons(document);
        if (data.killers.length < 2) {
          const html = await fetch('/').then((res) => res.text());
          data = parseAddons(new DOMParser().parseFromString(html, 'text/html'));
        }
        if (!data.killers.length) throw new Error('no add-on cards on this page');
        return data;
      },
      header: (data) => `${data.total} add-ons`,
      entries: (data) =>
        data.killers.map((killer) => ({
          side: 'killers',
          name: killer.name,
          aliases: killer.aliases || [],
          count: killer.addons.length,
          killer,
        })),
      lookup: (data, side, name) => data.killers.find((k) => k.name === name) || null,
      renderOne: (data, found, style) => renderAddons(data, { style, killer: found.killer.name }),
      renderAll: (data, style) => renderAddons(data, { style }),
      renderExtra: null,
      json: (found) => JSON.stringify(found.killer, null, 2),
      extraLabel: null,
      allLabel: 'Copy all add-ons',
      fileBase: 'otz-addons',
    },

    characters: {
      id: 'characters',
      label: 'characters',
      hosts: ['otzdarva.com'],
      async load() {
        const payload = await fetch(CHARINFO_URL).then((res) => {
          if (!res.ok) throw new Error(`${CHARINFO_URL} → HTTP ${res.status}`);
          return res.json();
        });
        const root = resolveSveltePayload(payload);
        if (!root) throw new Error('unexpected character-info payload');
        return normalizeCharacters(root);
      },
      header: (data) => `${(data.killers || []).length + (data.survivors || []).length} characters`,
      entries: (data) =>
        ['killers', 'survivors'].flatMap((side) =>
          (data[side] || []).map((char) => ({
            side,
            name: char.name,
            aliases: [],
            count: (char.perkData || []).length,
            char,
          }))
        ),
      lookup: (data, side, name) => (data[side] || []).find((c) => c.name === name) || null,
      renderOne: (data, found, style) => renderCharacters(data, { style, name: found.char.name }),
      renderAll: (data, style) => renderCharacters(data, { style }),
      renderExtra: null,
      json: (found) => JSON.stringify(Object.assign({ side: found.side }, found.char), null, 2),
      extraLabel: null,
      allLabel: 'Copy all characters',
      fileBase: 'otz-characters',
    },
  };

  const hostAdapter =
    typeof location === 'undefined'
      ? null
      : Object.values(adapters).find((adapter) => adapter.hosts.includes(location.hostname)) || null;

  globalThis.__otzExport = {
    htmlToMd,
    renderCharacter,
    renderBundle,
    renderPerkIndex,
    renderAddons,
    renderCharacters,
    parseAddons,
    resolveDevalue,
    resolveSveltePayload,
    portableText,
    normalizeCharacters,
    patchLabel,
  };

  if (typeof document === 'undefined' || !hostAdapter) return;

  /* --------------------------------------------------------------- clipboard */

  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch (err) {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.cssText = 'position:fixed;left:-9999px;top:0';
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand('copy');
      ta.remove();
      return ok;
    }
  }

  function download(filename, text, mime) {
    const blob = new Blob([text], { type: `${mime || 'text/markdown'};charset=utf-8` });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
  }

  /* -------------------------------------------------------------------- state */

  const state = {
    data: null,
    loading: null,
    style: localStorage.getItem(storeKey) === 'full' ? 'full' : 'compact',
    character: null,
  };
  let els = null;

  async function loadData() {
    if (state.data) return state.data;
    if (!state.loading) {
      state.loading = hostAdapter
        .load()
        .then((data) => {
          state.data = data;
          return data;
        })
        .catch((err) => {
          state.loading = null;
          throw err;
        });
    }
    return state.loading;
  }

  function allEntries() {
    return state.data ? hostAdapter.entries(state.data) : [];
  }

  function findEntry(query) {
    if (!state.data) return null;
    const q = String(query || '').trim().toLowerCase();
    if (!q) return null;
    const entries = allEntries();
    const exact = entries.find(
      (e) => e.name.toLowerCase() === q || (e.aliases || []).some((a) => a.toLowerCase() === q)
    );
    if (exact) return exact;
    const wanted = normName(q);
    return (
      entries.find((e) => normName(e.name) === wanted) ||
      entries.find((e) => normName(e.name).includes(wanted)) ||
      null
    );
  }

  /* ----------------------------------------------------------------------- ui */

  const css = `
#${panelId}, #${panelId} * { box-sizing: border-box; font-family: system-ui, -apple-system, "Segoe UI", sans-serif; }
#${panelId} {
  position: fixed; right: 18px; bottom: 18px; width: 322px; z-index: 2147483000;
  background: hsl(220, 6%, 9%); color: hsl(220, 10%, 92%);
  border: 1px solid hsl(220, 8%, 20%); border-radius: 12px;
  box-shadow: 0 12px 32px rgba(0,0,0,.55); font-size: 12.5px; line-height: 1.45;
}
#${panelId} .otz-head {
  display: flex; align-items: center; gap: 8px; padding: 9px 11px;
  border-bottom: 1px solid hsl(220, 8%, 18%); cursor: pointer; user-select: none;
}
#${panelId} .otz-title { font-weight: 650; letter-spacing: .2px; flex: 1; }
#${panelId} .otz-patch { color: hsl(220, 8%, 58%); font-size: 11px; }
#${panelId} .otz-body { padding: 10px 11px 12px; display: grid; gap: 9px; max-height: 66vh; overflow: auto; }
#${panelId}.otz-collapsed .otz-body { display: none; }
#${panelId} input[type=text], #${panelId} select {
  width: 100%; background: hsl(220, 8%, 14%); color: inherit;
  border: 1px solid hsl(220, 8%, 24%); border-radius: 7px; padding: 6px 8px; font-size: 12.5px;
}
#${panelId} input[type=text]:focus, #${panelId} select:focus { outline: 1px solid hsl(210, 80%, 55%); }
#${panelId} .otz-row { display: flex; gap: 6px; }
#${panelId} button {
  flex: 1; background: hsl(220, 8%, 17%); color: inherit; cursor: pointer;
  border: 1px solid hsl(220, 8%, 25%); border-radius: 7px; padding: 6px 8px;
  font-size: 12px; font-weight: 550; transition: background .12s, border-color .12s;
}
#${panelId} button:hover { background: hsl(220, 9%, 22%); border-color: hsl(220, 9%, 34%); }
#${panelId} button.otz-primary { background: hsl(210, 72%, 40%); border-color: hsl(210, 72%, 48%); }
#${panelId} button.otz-primary:hover { background: hsl(210, 72%, 46%); }
#${panelId} .otz-label { color: hsl(220, 8%, 58%); font-size: 10.5px; text-transform: uppercase; letter-spacing: .6px; }
#${panelId} .otz-hint { color: hsl(220, 8%, 52%); font-size: 11px; }
#${panelId} .otz-status { color: hsl(140, 45%, 62%); font-size: 11px; min-height: 14px; }
#${panelId} .otz-status.otz-err { color: hsl(0, 62%, 66%); }
#${panelId} .otz-sep { height: 1px; background: hsl(220, 8%, 17%); margin: 1px 0; }
`;

  function buildPanel() {
    if (document.getElementById(panelId)) return null;

    const styleTag = document.createElement('style');
    styleTag.textContent = css;
    document.head.appendChild(styleTag);

    const root = document.createElement('div');
    root.id = panelId;
    const extraButton = hostAdapter.renderExtra
      ? `<div class="otz-row">
          <button data-act="copyExtra">${hostAdapter.extraLabel}</button>
          <button data-act="downloadExtra">.md</button>
        </div>`
      : '';
    root.innerHTML = `
      <div class="otz-head" data-act="toggle">
        <span class="otz-title">Otz Export · ${hostAdapter.label}</span>
        <span class="otz-patch" data-el="patch"></span>
      </div>
      <div class="otz-body">
        <div>
          <div class="otz-label">Filter</div>
          <input type="text" data-el="filter" placeholder="nurse, trapper, billy…" />
        </div>
        <div>
          <div class="otz-label">Entry</div>
          <select data-el="select"></select>
        </div>
        <div class="otz-row">
          <button data-act="style" data-el="styleBtn">Compact</button>
          <button data-act="pick">Pick current page</button>
        </div>
        <div class="otz-row">
          <button class="otz-primary" data-act="copy">Copy Markdown</button>
          <button data-act="download">.md</button>
        </div>
        <div class="otz-row">
          <button data-act="copyJson">Copy JSON</button>
          <button data-act="downloadJson">.json</button>
        </div>
        <div class="otz-sep"></div>
        <div class="otz-label">Whole library</div>
        <div class="otz-row">
          <button data-act="copyAll">${hostAdapter.allLabel}</button>
          <button data-act="downloadAll">.md</button>
        </div>
        ${extraButton}
        <div class="otz-status" data-el="status"></div>
        <div class="otz-hint">Alt+E opens this panel · Alt+Shift+C copies the selection</div>
      </div>
    `;
    document.body.appendChild(root);

    els = {
      root,
      patch: root.querySelector('[data-el="patch"]'),
      filter: root.querySelector('[data-el="filter"]'),
      select: root.querySelector('[data-el="select"]'),
      styleBtn: root.querySelector('[data-el="styleBtn"]'),
      status: root.querySelector('[data-el="status"]'),
    };

    root.addEventListener('click', onClick);
    els.filter.addEventListener('input', renderOptions);
    els.select.addEventListener('change', () => {
      state.character = els.select.value;
    });
    renderOptions();
    syncStyleButton();
    return root;
  }

  function setStatus(text, isError) {
    if (!els) return;
    els.status.textContent = text || '';
    els.status.classList.toggle('otz-err', Boolean(isError));
  }

  function syncStyleButton() {
    if (!els) return;
    els.styleBtn.textContent = state.style === 'full' ? 'Full + texts' : 'Compact';
    els.styleBtn.title =
      state.style === 'full'
        ? 'Includes perk/add-on descriptions and comments (more tokens)'
        : 'Names, alternatives, stats and notes only';
  }

  function renderOptions() {
    if (!els || !state.data) return;
    const q = els.filter.value.trim().toLowerCase();
    const previous = state.character || els.select.value;
    const entries = allEntries().filter((entry) => {
      if (!q) return true;
      return [entry.name, ...(entry.aliases || [])].join(' ').toLowerCase().includes(q);
    });

    const groups = new Map();
    for (const entry of entries) {
      const key = entry.side === 'killers' ? 'Killers' : 'Survivors';
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(entry);
    }

    const frag = document.createDocumentFragment();
    for (const [label, items] of groups) {
      const group = document.createElement('optgroup');
      group.label = label;
      for (const entry of items) {
        const opt = document.createElement('option');
        opt.value = `${entry.side}::${entry.name}`;
        opt.textContent = `${entry.name} (${entry.count})`;
        group.appendChild(opt);
      }
      frag.appendChild(group);
    }
    els.select.textContent = '';
    els.select.appendChild(frag);
    if (previous) {
      const values = Array.from(els.select.options).map((o) => o.value);
      if (values.includes(previous)) els.select.value = previous;
    }
    state.character = els.select.value;
  }

  function selectedEntry() {
    const value = els.select.value;
    if (!value || !state.data) return null;
    const [side, name] = value.split('::');
    const item = hostAdapter.lookup(state.data, side, name);
    if (!item) return null;
    const entry = allEntries().find((e) => e.side === side && e.name === name) || { side, name };
    return Object.assign({ side, name }, entry, { item });
  }

  function detectVisibleEntry() {
    if (!state.data) return null;
    const byName = new Map();
    for (const entry of allEntries()) {
      byName.set(normName(entry.name), entry);
      for (const alias of entry.aliases || []) byName.set(normName(alias), entry);
    }
    const middle = window.innerHeight / 2;
    let best = null;
    for (const node of document.querySelectorAll(
      'h1, h2, h3, h4, h5, [class*="name"], [class*="title"]'
    )) {
      const entry = byName.get(normName(node.textContent));
      if (!entry) continue;
      const rect = node.getBoundingClientRect();
      if (rect.bottom < 0 || rect.top > window.innerHeight) continue;
      const distance = Math.abs(rect.top - middle);
      if (!best || distance < best.distance) best = { entry, distance };
    }
    if (best) return best.entry;
    const path = location.pathname.replace(/\/+$/, '');
    if (path === '/killers') return findEntry('Universal Builds');
    if (path === '/survivors') return findEntry('Solo Survivor');
    return null;
  }

  async function withData(action) {
    try {
      setStatus('Loading site data…');
      await loadData();
      setStatus('');
      return await action();
    } catch (err) {
      setStatus(`Error: ${err.message}`, true);
      return null;
    }
  }

  async function onClick(event) {
    const btn = event.target.closest('[data-act]');
    if (!btn) return;
    const act = btn.dataset.act;
    if (act === 'toggle') {
      els.root.classList.toggle('otz-collapsed');
      return;
    }

    await withData(async () => {
      if (!els.patch.textContent) els.patch.textContent = hostAdapter.header(state.data);
      if (!state.character) renderOptions();

      const found = selectedEntry();
      const base = found ? `${hostAdapter.fileBase}-${slugify(found.name)}` : hostAdapter.fileBase;

      if (act === 'style') {
        state.style = state.style === 'full' ? 'compact' : 'full';
        localStorage.setItem(storeKey, state.style);
        syncStyleButton();
        return;
      }

      if (act === 'pick') {
        const guess = detectVisibleEntry();
        if (guess) {
          els.select.value = `${guess.side}::${guess.name}`;
          state.character = els.select.value;
          setStatus(`Selected ${guess.name}`);
        } else {
          setStatus('No entry detected on this page — pick one above', true);
        }
        return;
      }

      if (act === 'copy' || act === 'download' || act === 'copyJson' || act === 'downloadJson') {
        if (!found) {
          setStatus('Pick an entry first', true);
          return;
        }
        const isJson = act.endsWith('Json');
        const text = isJson
          ? hostAdapter.json(found)
          : hostAdapter.renderOne(state.data, found, state.style);
        const fileName = isJson ? `${base}.json` : `${base}.md`;
        if (act.startsWith('copy')) {
          if (await copyText(text)) setStatus(`Copied ${text.length.toLocaleString()} chars`);
          else setStatus('Clipboard blocked by the browser', true);
        } else {
          download(fileName, text, isJson ? 'application/json' : 'text/markdown');
          setStatus(`Saved ${fileName}`);
        }
        return;
      }

      if (act === 'copyAll' || act === 'downloadAll') {
        const text = hostAdapter.renderAll(state.data, state.style);
        if (act === 'copyAll') {
          if (await copyText(text)) {
            setStatus(`Copied everything (${text.length.toLocaleString()} chars)`);
          } else setStatus('Clipboard blocked by the browser', true);
        } else {
          download(`${hostAdapter.fileBase}-all.md`, text);
          setStatus(`Saved ${hostAdapter.fileBase}-all.md`);
        }
        return;
      }

      if (act === 'copyExtra' || act === 'downloadExtra') {
        const text = hostAdapter.renderExtra(state.data);
        if (act === 'copyExtra') {
          if (await copyText(text)) setStatus(`Copied index (${text.length.toLocaleString()} chars)`);
          else setStatus('Clipboard blocked by the browser', true);
        } else {
          download(`${hostAdapter.fileBase}-index.md`, text);
          setStatus('Saved index');
        }
      }
    });
  }

  function addHotkeys() {
    window.addEventListener('keydown', (event) => {
      if (!event.altKey || event.ctrlKey || event.metaKey) return;
      const key = event.key.toLowerCase();
      if (key === 'e') {
        event.preventDefault();
        if (els) els.root.classList.toggle('otz-collapsed');
        return;
      }
      if (key === 'c' && event.shiftKey) {
        event.preventDefault();
        buildPanel();
        const found = selectedEntry();
        if (!found) {
          setStatus('Pick an entry first', true);
          return;
        }
        const text = hostAdapter.renderOne(state.data, found, state.style);
        copyText(text).then((ok) =>
          setStatus(ok ? `Copied ${found.name}` : 'Clipboard blocked by the browser', !ok)
        );
      }
    });
  }

  buildPanel();
  addHotkeys();
})();
