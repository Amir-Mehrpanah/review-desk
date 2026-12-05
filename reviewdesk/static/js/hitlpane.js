// The human-in-the-loop items: the "To decide" list, an item's detail panel with
// its places and the verdict buttons (Approve, Revise with feedback, Withdraw),
// and going to an item's place (exact source lines selected, their SyncTeX rects
// highlighted in the PDF). Items come from the bundle's hitl.json (reviewdesk/hitl.py):
// the JSON format gives `where` places; the text format gives `refs` and `pages`.
import { h, sendOnCtrlEnter } from './dom.js';

export const HITL_SHOWN = 10;  // the first unsettled items of the file only; the next ones move up as items are settled

const BADGE = { approve: ['Approved', 'ok'], revise: ['Revise requested', 'warn'] };

// app: {S, select, isSelected, threadsOn, commentChip, threadView, composer, act,
//       openFile, goRange, showPage, say, when, redraw}
export function hitlPane(app) {
  const { S } = app;
  const revising = new Set();        // items whose Revise box is open (survives a redraw)

  // The places of an item: `where` (JSON), else its file references and page (text).
  function places(item) {
    if (item.where) return item.where;
    const page = item.pages ? item.pages[0] : null;
    const refs = item.refs.map((r) => ({ file: r.file, lines: r.lines.length ? r.lines[0] : null, page }));
    return refs.length ? refs : (page ? [{ file: null, lines: null, page }] : []);
  }

  // "sections/intro.tex:6-7 (p 1)"; a lost anchor (hitl.py resolve): "sections/intro.tex (anchor lost)"
  function placeLabel(p) {
    if (p.how === 'lost') return `${p.file} (anchor lost)`;   // hitl places: lost anchor
    const lines = p.lines ? ':' + (p.lines[0] === p.lines[1] ? p.lines[0] : p.lines.join('-')) : '';
    return [p.file ? p.file + lines : null, p.page ? `(p ${p.page})` : null].filter(Boolean).join(' ');
  }

  // Same rule as store.item_verdict: the last verdict message on the item's threads,
  // or null (none, or withdrawn); `answered` once Claude has replied after it.
  function verdictOf(item) {
    const messages = app.threadsOn({ type: 'hitl', item: item.id }).flatMap((t) => t.messages)
      .sort((a, b) => a.time.localeCompare(b.time));
    let last = null;
    for (const m of messages) {
      if (m.verdict) last = { ...m, answered: false };
      else if (last && m.author === 'Claude') last.answered = true;
    }
    return last && last.verdict !== 'withdraw' ? last : null;
  }

  // settled: approved, or revise requested and not yet answered by Claude
  function settled(item) {
    const v = verdictOf(item);
    return !!v && !(v.verdict === 'revise' && v.answered);
  }

  function badge(v) {
    if (!v) return null;
    if (v.verdict === 'revise' && v.answered) return h('span', { class: 'chip note', title: 'Claude answered the revise request' }, 'Revised');
    const [text, cls] = BADGE[v.verdict];
    return h('span', { class: `chip verdict ${cls}`, title: `${text} by ${v.author}, ${app.when(v.time)}` }, text);
  }

  function drawList(list, filter) {
    const all = !!document.getElementById('show-settled').checked;
    const matching = S.hitl.items.filter((i) => !filter || (i.text + ' ' + i.notes.join(' ')).toLowerCase().includes(filter));
    const open = matching.filter((i) => !settled(i));
    const shown = new Set(open.slice(0, HITL_SHOWN));
    if (all) for (const i of matching) if (settled(i)) shown.add(i);
    for (const section of S.hitl.sections) {
      const items = S.hitl.items.filter((i) => i.section === section.number && shown.has(i));
      if (!items.length && (filter || !section.notes.length)) continue;
      list.append(h('div', { class: 'section-head' }, section.plain ? section.title : `${section.number}. ${section.title}`));
      if (!filter) for (const note of section.notes) list.append(h('div', { class: 'section-note' }, note));
      for (const item of items) {
        const first = places(item)[0];
        list.append(h('div', {
          class: 'row hitl-row' + (app.isSelected({ kind: 'hitl', id: item.id }) ? ' selected' : '') + (settled(item) ? ' settled' : ''),
          dataset: { id: item.id }, onclick: () => app.select({ kind: 'hitl', id: item.id }),
        },
          item.plain ? null : h('span', { class: 'num' }, item.id),
          h('span', { class: 'row-main' },
            h('span', { class: 'row-title clamp' }, item.text),
            h('span', { class: 'row-note' }, [item.kind && item.where ? item.kind : null, first ? placeLabel(first) : null].filter(Boolean).join(' · '))),
          badge(verdictOf(item)),
          app.commentChip(app.threadsOn({ type: 'hitl', item: item.id }))));
      }
    }
    if (open.length > HITL_SHOWN) list.append(h('p', { class: 'muted pad' }, `The first ${HITL_SHOWN} of ${open.length} open items; the rest follow as these are settled.`));
    const done = matching.length - open.length;
    if (done && !all) list.append(h('p', { class: 'muted pad' }, `${done} settled item${done > 1 ? 's' : ''} hidden (show settled).`));
    if (!list.children.length) list.append(h('p', { class: 'muted pad' }, filter ? 'No item matches.' : 'This project has no human-in-the-loop file.'));
  }

  function openCount() { return S.hitl.items.filter((i) => !settled(i)).length; }

  // Go to place `index` of an item: its lines selected in the editor (a hidden editor
  // stays hidden) and their SyncTeX rects highlighted in the PDF; else its page.
  // to.stay (selecting a comment on the item): a hidden PDF stays hidden too.
  async function go(item, index = 0, to = {}) {
    const p = item && places(item)[index];
    if (!p) return;
    if (p.how === 'lost') { app.say(`The anchor of this place is lost (${p.anchor_status}); it has no place to go to.`); return; }   // hitl places: lost anchor
    if (p.file && S.files.has(p.file)) {
      if (p.lines) await app.goRange(p.file, p.lines[0], p.lines[1], p.page, to);
      else {
        await app.openFile(p.file, { keep: true });
        if (p.page) app.showPage(p.page, to);
      }
    } else if (p.page) {
      app.showPage(p.page, to);
    }
  }

  // The revision the diff gutter compares `file` with: the selected item's base
  // when the file is one of its places.
  function baseFor(file) {
    const sel = S.selected;
    if (!sel || sel.kind !== 'hitl' || !file) return null;
    const item = S.hitl.items.find((i) => i.id === sel.id);
    return item && item.base && places(item).some((p) => p.file === file) ? item.base : null;
  }

  // The lines of `file` the selected item's base applies to: [[from, to]], or null when
  // a place is the whole file. The rest of the file is compared with HEAD.
  function baseLines(file) {
    const sel = S.selected;
    const item = sel && sel.kind === 'hitl' ? S.hitl.items.find((i) => i.id === sel.id) : null;
    if (!item) return null;
    const mine = places(item).filter((p) => p.file === file);
    return mine.length && mine.every((p) => p.lines) ? mine.map((p) => [p.lines[0], p.lines[1]]) : null;
  }

  // hitl places: lost anchor. Why it is lost; the stated lines and page are information only.
  function lostNote(p) {
    const why = { 'no file': 'the file is not among the sources', 'not found': 'its anchor text is not in the file',
      ambiguous: 'its anchor text occurs more than once' }[p.anchor_status] || p.anchor_status;
    const stated = [p.stated_lines ? `lines ${p.stated_lines.join('-')}` : null, p.page ? `p ${p.page}` : null].filter(Boolean).join(', ');
    return `No place: ${why}` + (stated ? ` (it stated ${stated}; not used)` : '') + '.';
  }

  function verdictBox(item) {
    const v = verdictOf(item);
    const box = h('div', { class: 'verdict-box', role: 'group', 'aria-label': 'Verdict' });
    const send = (verdict, text) => app.act('verdict', { item: item.id, verdict, text }, () => revising.delete(item.id));
    if (v) {
      box.append(h('p', { class: 'meta' }, badge(v), ` by ${v.author} · ${app.when(v.time)}`,
        v.verdict === 'revise' && v.answered ? ' · Claude answered' : ''));
      if (v.verdict === 'revise') box.append(h('blockquote', { class: 'feedback' }, v.text));
      box.append(h('div', { class: 'buttons' },
        h('button', { type: 'button', class: 'quiet', 'aria-label': 'Withdraw the verdict on this item',
          onclick: async () => { if (await send('withdraw', '')) app.say('Verdict withdrawn'); } }, 'Withdraw')));
      return box;
    }
    const buttons = h('div', { class: 'buttons' },
      h('button', { type: 'button', class: 'approve', 'aria-label': 'Approve this item',
        onclick: async () => { if (await send('approve', '')) app.say('Approved; queued for Claude'); } }, 'Approve'),
      h('button', { type: 'button', class: 'revise', 'aria-label': 'Ask Claude to revise this item', 'aria-expanded': String(revising.has(item.id)),
        onclick: () => { revising.add(item.id); app.redraw(); } }, 'Revise'));
    box.append(buttons);
    if (revising.has(item.id)) {
      const cancel = () => { revising.delete(item.id); app.redraw(); };
      const area = h('textarea', { rows: 3, placeholder: 'What should change? (Esc cancels)', 'aria-label': 'Revise feedback',
        onkeydown: (ev) => { if (ev.key === 'Escape') { ev.preventDefault(); area.value = ''; cancel(); } else sendOnCtrlEnter(ev); } });
      box.append(h('form', { class: 'composer revise-form', onsubmit: async (ev) => {
        ev.preventDefault();
        if (!area.value.trim()) { area.focus(); return; }
        const text = area.value;
        area.value = '';
        if (await send('revise', text)) app.say('Revise request queued for Claude');
        else area.value = text;
      } }, area, h('div', { class: 'buttons' },
        h('button', { type: 'submit', 'aria-label': 'Send the revise feedback' }, 'Send'),
        h('button', { type: 'button', class: 'quiet', onclick: () => { area.value = ''; cancel(); } }, 'Cancel'))));
      setTimeout(() => { if (area.isConnected && !area.value) area.focus(); }, 0);
    }
    return box;
  }

  function detail(box, item) {
    if (!item) { box.append(h('p', { class: 'muted' }, 'This item is not in the published file.')); return; }
    box.append(h('h2', {}, item.plain ? item.section_title : `${item.id} · ${item.section_title}`));
    if (item.where) box.append(h('p', { class: 'meta' }, h('span', { class: 'chip kind' }, item.kind), ' ', h('span', { class: 'muted' }, item.id)));
    box.append(h('p', { class: 'item-text' }, item.text));
    if (item.notes.length) box.append(h('ul', {}, item.notes.map((note) => h('li', {}, note))));
    if (item.options && item.options.length) {
      box.append(h('p', { class: 'meta' }, 'Options'));
      box.append(h('ul', { class: 'options' }, item.options.map((o) => h('li', { class: o === item.recommended ? 'recommended' : null },
        o, o === item.recommended ? h('span', { class: 'chip ok', title: 'The recommended option' }, 'recommended') : null))));
    }
    const ps = places(item);
    if (ps.length) {
      box.append(h('ul', { class: 'meta links places', 'aria-label': 'Places' }, ps.map((p, i) => h('li', {},
        h('a', { href: '#', onclick: (ev) => { ev.preventDefault(); go(item, i); } }, placeLabel(p) || 'its page'),
        p.how === 'lost' ? h('span', { class: 'muted small anchor-lost' }, ` ${lostNote(p)}`) : null))));   // hitl places: lost anchor
    }
    if (item.base) box.append(h('p', { class: 'meta muted small' }, 'The diff gutter shows its change against ', h('code', {}, item.base), '.'));
    box.append(verdictBox(item));
    box.append(h('h3', {}, 'Comments'));
    for (const t of app.threadsOn({ type: 'hitl', item: item.id })) box.append(app.threadView(t));
    box.append(app.composer('Comment on this item', { type: 'hitl', item: item.id, text: item.text.slice(0, 200) }));
  }

  return { drawList, detail, go, baseFor, baseLines, verdictOf, openCount, places };
}
