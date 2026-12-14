// The human-in-the-loop items: going to an item's place (exact source lines selected, their
// SyncTeX rects highlighted in the PDF) and the diff base of the selected item. The "To decide"
// list and an item's detail panel with its verdict buttons are the server's (panes.py
// hitl_list, hitl_detail). Items come from the bundle's hitl.json (reviewdesk/hitl.py): the
// JSON format gives `where` places; the text format gives `refs` and `pages`.

// app: {S, api, openFile, goRange, showPage, say}
export function hitlPane(app) {
  const { S } = app;

  // The items fetched so far (S.hitl.items): the page carries none; one comes with its places
  // when it is selected or followed (hitl/item?id=). -> the item, or null when it is gone.
  const asked = new Map();
  function load(id) {
    if (!id) return Promise.resolve(null);
    const have = S.hitl.items.find((i) => i.id === id);
    if (have) return Promise.resolve(have);
    if (!asked.has(id)) {
      asked.set(id, app.api(`/api/p/${S.project}/hitl/item?id=${encodeURIComponent(id)}`)
        .then((item) => { S.hitl.items.push(item); return item; }, () => null)
        .finally(() => asked.delete(id)));
    }
    return asked.get(id);
  }

  // The places of an item: `where` (JSON), else its file references and page (text) (as panes.py places).
  function places(item) {
    if (item.where) return item.where;
    const page = item.pages ? item.pages[0] : null;
    const refs = item.refs.map((r) => ({ file: r.file, lines: r.lines.length ? r.lines[0] : null, page }));
    return refs.length ? refs : (page ? [{ file: null, lines: null, page }] : []);
  }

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

  return { load, go, baseFor, baseLines, places };
}
