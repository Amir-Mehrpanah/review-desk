// Editing near and inside a citation keeps the editor's grounding icons exact (used by run.mjs):
// typing away from a \cite leaves its icon drawn the whole time (sampled every 10 ms: during
// the 300 ms debounce, after the save and before the reload brings the new blob's places,
// and after); a character typed into a \cite's key turns its icon "not checked" at once, and
// the server's item of the new key is at that \cite once the saved text is placed. Each edit is undone in the editor and saved again.

// file: a file with a grounded record (`key`) placed in the editor; check(name, ok, detail)
export async function checkEditKeepsIcons(page, file, key, check) {
  const sel = `.CodeMirror .gr-mark[data-key="${key}"]`;
  await page.evaluate((f) => window.reviewDesk.openFile(f), file);
  await page.waitForFunction(([f, sel]) => window.reviewDesk.S.current === f && !!document.querySelector(sel), [file, sel], { timeout: 15000 });
  // the record's \cite (its bookmark) and a line with words and no \cite to type in
  const where = await page.evaluate((key) => {
    const { cm } = window.reviewDesk;
    const m = cm.getAllMarks().find((x) => x.replacedWith && x.replacedWith.dataset.key === key && x.replacedWith.dataset.state === 'checked');
    const at = m && m.find();
    let away = -1;
    cm.eachLine((h) => { const n = cm.getLineNumber(h); if (away < 0 && n !== (at && at.line) && /^[A-Za-z]+ /.test(h.text) && !/cite/.test(h.text)) away = n; });
    const line = at && cm.getLine(at.line);
    const brace = line ? line.lastIndexOf('{', at.ch) : -1;
    return at && { line: at.line, ch: at.ch, brace, away, awayCh: away < 0 ? 0 : cm.getLine(away).indexOf(' ') };
  }, key);
  if (!where || where.away < 0 || where.brace < 0) { check('grounding edit: a grounded \\cite and a line without one to type in', false, JSON.stringify(where)); return; }
  const state = () => page.evaluate(([f, sel]) => {
    const { S, grounding } = window.reviewDesk, e = S.docs.get(f), el = document.querySelector(sel);
    return { shown: !!(el && el.offsetParent), dirty: e.dirty, placed: !e.dirty && grounding.placedFor(f, e.sha),
             state: el && el.dataset.state };
  }, [file, sel]);
  const sampler = (on) => page.evaluate(([on, sel]) => {
    if (on) { window.__grSamples = []; window.__grTimer = setInterval(() => { const el = document.querySelector(sel); window.__grSamples.push(!!(el && el.offsetParent)); }, 10); return null; }
    clearInterval(window.__grTimer);
    const s = window.__grSamples;
    return { n: s.length, shown: s.filter(Boolean).length };
  }, [on, sel]);
  const save = async () => {
    await page.evaluate(() => { document.getElementById('message').textContent = ''; window.reviewDesk.cm.focus(); });
    await page.keyboard.press('Control+s');
    await page.waitForFunction(() => /Saved .* to the working tree/.test(document.getElementById('message').textContent), null, { timeout: 10000 });
  };
  const placed = (want) => page.waitForFunction(([f, sel, want]) => {
    const { S, grounding } = window.reviewDesk, e = S.docs.get(f), el = document.querySelector(sel);
    return !e.dirty && grounding.placedFor(f, e.sha) && !!el && el.dataset.state === want;
  }, [file, sel, want], { timeout: 15000 }).then(() => true, () => false);
  const typeAt = async (line, ch, text) => {
    await page.evaluate(([line, ch]) => { const { cm } = window.reviewDesk; cm.setCursor({ line, ch }); cm.focus(); }, [line, ch]);
    await page.keyboard.type(text);
  };
  const removeAt = async (line, ch, n) => {
    await page.evaluate(([line, ch, n]) => window.reviewDesk.cm.replaceRange('', { line, ch }, { line, ch: ch + n }), [line, ch, n]);
  };

  // 1. a character typed away from the \cite: the icon never goes
  await sampler(true);
  await typeAt(where.away, where.awayCh, 'x');
  await page.waitForTimeout(100);
  const inDebounce = await state();
  await page.waitForTimeout(400);
  const afterDebounce = await state();
  await save();
  const beforePoll = await state();
  const placedAway = await placed('checked');
  await page.waitForTimeout(200);
  const s1 = await sampler(false);
  check('grounding edit: a character typed away from a \\cite keeps its editor icon throughout (in the debounce, right after the save before its places arrive, after)',
    inDebounce.shown && inDebounce.dirty && afterDebounce.shown && beforePoll.shown && placedAway &&
    s1.n > 20 && s1.shown === s1.n, JSON.stringify({ inDebounce, afterDebounce, beforePoll, placedAway, s1 }));
  await removeAt(where.away, where.awayCh, 1);
  await save();
  await placed('checked');

  // 2. a character typed into the \cite's key (another key): its icon is "not checked" at once,
  // and after the save the server's "not checked" item of the new key is right after that \cite
  const xsel = `.CodeMirror .gr-mark[data-key="x${key}"]`;
  const xstate = () => page.evaluate((sel) => { const el = document.querySelector(sel); return el && { shown: !!el.offsetParent, state: el.dataset.state }; }, xsel);
  await typeAt(where.line, where.brace + 1, 'x');
  await page.waitForSelector(xsel, { timeout: 2000 }).catch(() => {});   // the server's answer (grounding/unsaved)
  const grey = await xstate();
  const greyOld = await state();
  await page.waitForTimeout(400);
  const greyDebounce = await xstate();
  await save();
  const back = await page.waitForFunction(([f, sel]) => {
    const { S, grounding } = window.reviewDesk, e = S.docs.get(f), el = document.querySelector(sel);
    return !e.dirty && grounding.placedFor(f, e.sha) && !!el && el.dataset.state === 'unchecked' && el.dataset.unsaved === 'false';
  }, [file, xsel], { timeout: 15000 }).then(() => true, () => false);
  const at = await page.evaluate((key) => { const { cm } = window.reviewDesk;
    const m = cm.getAllMarks().find((x) => x.replacedWith && x.replacedWith.dataset.key === 'x' + key); const p = m && m.find();
    return p && cm.getRange({ line: p.line, ch: 0 }, p); }, key);
  check('grounding edit: a key changed inside a \\cite turns its icon "not checked" at once, and after the save the new key\'s "not checked" icon is right after that \\cite',
    !!grey && grey.shown && grey.state === 'unchecked' && !greyOld.shown && !!greyDebounce && greyDebounce.state === 'unchecked' &&
    back && !!at && at.endsWith(`\\cite{x${key}}`), JSON.stringify({ grey, greyOld, greyDebounce, back, at }));
  await removeAt(where.line, where.brace + 1, 1);
  await save();
  check('grounding edit: both edits undone and saved: the verdict icon is back', await placed('checked'), '');
}

// While the text has unsaved edits each icon shows its citation's state as the text reads now
// (used by run.mjs); each state held past the 300 ms redraw and a grounding reload (the live
// poll's): (a) a sentence replaced in another paragraph than the record's \cite: every icon as
// before; (c) only a line break and spaces added in the record's claim: its verdict kept; (b) a
// word of its claim replaced: "not checked", and the word back: the verdict again; (d) its key
// changed to a placeholder key: the placeholder icon; (e) to another key: "not checked"; the
// other icons never change; (f) another file shown and this one again: the icons as they were;
// (g) the saved text back: every icon at the server's places, as at the start.
// file: a file with a grounded record (`key`, its claim starting at the start of its \cite's
// line) and an earlier paragraph with a line that starts with a sentence without a \cite;
// other: another source file
export async function checkUnsavedKeepsOthers(page, file, key, other, check) {
  const list = () => page.evaluate(() => window.reviewDesk.cm.getAllMarks()
    .filter((m) => m.type === 'bookmark' && m.replacedWith && m.replacedWith.classList.contains('gr-mark'))
    .map((m) => { const p = m.find(), d = m.replacedWith.dataset;
      return { key: d.key, state: d.state, verdict: d.verdict, line: p.line, ch: p.ch, shown: !!m.replacedWith.offsetParent }; }));
  const kinds = (marks, but) => marks.filter((m) => m.key !== but).map((m) => `${m.key}|${m.state}|${m.verdict}|${m.shown}`).sort().join();
  const settle = async () => {    // past the 300 ms redraw, then the reload the live poll makes
    await page.waitForTimeout(400);
    await page.evaluate(() => window.reviewDesk.grounding.load(window.reviewDesk.S.project));
    await page.waitForTimeout(300);
    const dirty = await page.evaluate(() => { const { S } = window.reviewDesk; return !!S.docs.get(S.current).dirty; });
    return { dirty, marks: await list() };
  };
  const edit = (from, to, text) => page.evaluate(([from, to, text]) => {
    const { cm } = window.reviewDesk; cm.focus(); cm.setSelection(from, to); cm.replaceSelection(text, 'end', '+input');
  }, [from, to, text]);
  const citeOf = (k) => page.evaluate((k) => {   // the \cite of the icon of key k: its line, the key's columns
    const { cm } = window.reviewDesk;
    const m = cm.getAllMarks().find((x) => x.type === 'bookmark' && x.replacedWith && x.replacedWith.dataset.key === k);
    const p = m.find(), brace = cm.getLine(p.line).lastIndexOf('{', p.ch);
    return { line: p.line, from: brace + 1, to: p.ch - 1 };
  }, k);
  await page.evaluate((f) => window.reviewDesk.openFile(f), file);
  await page.waitForFunction(([f, key]) => window.reviewDesk.S.current === f &&
    !!document.querySelector(`.CodeMirror .gr-mark[data-key="${key}"][data-state="checked"]`), [file, key], { timeout: 15000 });
  const before = await list();
  const own = before.find((m) => m.key === key && m.state === 'checked');
  const where = await page.evaluate((line) => {
    const { cm } = window.reviewDesk;
    let away = -1;   // a line of an earlier paragraph (a blank line between) that starts with a sentence without a \cite
    for (let l = line - 1, gap = false; l >= 0 && away < 0; l--) {
      const t = cm.getLine(l);
      if (!t.trim()) gap = true;
      else if (gap && /^[A-Z][^\\.]*\.\s/.test(t)) away = l;
    }
    const text = cm.getLine(line);
    const word = text.indexOf(' '), end = text.indexOf(' ', word + 1);   // the first space, the claim's second word
    return { away, sentence: away < 0 ? 0 : cm.getLine(away).indexOf('.') + 1, word, second: text.slice(word + 1, end) };
  }, own.line);
  if (where.away < 0 || where.word < 0 || !where.second) { check('grounding unsaved: a paragraph before the record\'s with a sentence to edit', false, JSON.stringify(where)); return; }
  const mine = (r) => r.marks.filter((m) => m.line === own.line);
  const others = kinds(before, key);
  const log = (r) => JSON.stringify({ dirty: r.dirty, mine: mine(r), n: r.marks.length });

  // (a) a sentence replaced in another paragraph
  await edit({ line: where.away, ch: 0 }, { line: where.away, ch: where.sentence }, 'A sentence rewritten in the editor, not saved.');
  const a = await settle();
  check('grounding unsaved (a): a sentence replaced in another paragraph leaves every icon as it was',
    a.dirty && kinds(a.marks) === kinds(before), log(a));
  // (c) only a line break and spaces added in the record's claim (after its first word)
  await edit({ line: own.line, ch: where.word }, { line: own.line, ch: where.word + 1 }, '\n   ');
  const c = await settle();
  const ownC = c.marks.find((m) => m.key === key);
  check('grounding unsaved (c): only a line break and spaces added in the record\'s claim keep its verdict',
    c.dirty && !!ownC && ownC.state === 'checked' && ownC.shown && kinds(c.marks, key) === others, log(c));
  // undo (c): the claim's line as it was (the record's line again)
  await edit({ line: own.line, ch: where.word }, { line: own.line + 1, ch: 3 }, ' ');
  // (b) a word of the record's claim (its second) replaced, then back
  const w = where.word + 1;
  await edit({ line: own.line, ch: w }, { line: own.line, ch: w + where.second.length }, 'reworded');
  const b = await settle();
  const ownB = b.marks.find((m) => m.key === key);
  await edit({ line: own.line, ch: w }, { line: own.line, ch: w + 'reworded'.length }, where.second);
  const b2 = await settle();
  const ownB2 = b2.marks.find((m) => m.key === key);
  check('grounding unsaved (b): a word of the record\'s claim replaced turns its icon "not checked"; the word back, its verdict again',
    b.dirty && !!ownB && ownB.state === 'unchecked' && ownB.shown && kinds(b.marks, key) === others &&
    !!ownB2 && ownB2.state === 'checked' && kinds(b2.marks, key) === others, JSON.stringify({ b: log(b), b2: log(b2) }));
  // (d) the key changed to a placeholder key
  let cite = await citeOf(key);
  await edit({ line: cite.line, ch: cite.from }, { line: cite.line, ch: cite.to }, 'todo-e2e');
  const d = await settle();
  const ownD = d.marks.find((m) => m.key === 'todo-e2e');
  check('grounding unsaved (d): the key changed to a placeholder key shows the placeholder icon',
    d.dirty && !!ownD && ownD.state === 'placeholder' && ownD.shown && !d.marks.some((m) => m.key === key) && kinds(d.marks, 'todo-e2e') === others, log(d));
  // (e) the key changed to another key
  cite = await citeOf('todo-e2e');
  await edit({ line: cite.line, ch: cite.from }, { line: cite.line, ch: cite.to }, 'other99');
  const e = await settle();
  const ownE = e.marks.find((m) => m.key === 'other99');
  check('grounding unsaved (e): the key changed to another key shows "not checked"',
    e.dirty && !!ownE && ownE.state === 'unchecked' && ownE.shown && kinds(e.marks, 'other99') === others, log(e));
  // (f) another file shown, then this one again
  const kept = await list();
  await page.evaluate((f) => window.reviewDesk.openFile(f), other);
  await page.waitForTimeout(400);
  await page.evaluate((f) => window.reviewDesk.openFile(f), file);
  const f = await settle();
  check('grounding unsaved (f): another file shown and this one again keeps its icons as they were',
    f.dirty && JSON.stringify(f.marks) === JSON.stringify(kept), log(f));
  // (g) the saved text back: not dirty, every icon at the server's places
  await page.evaluate((f) => { const { cm, S } = window.reviewDesk; cm.setValue(S.docs.get(f).saved); }, file);
  const g = await settle();
  check('grounding unsaved (g): the saved text back: every icon at the server\'s places, as at the start',
    !g.dirty && JSON.stringify(g.marks) === JSON.stringify(before), log(g));
}

// A \cite typed in the editor gets an icon at once, before any save (used by run.mjs), exactly
// where the server will put its own: (a) \cite{todo} the placeholder icon, its popover asking to
// save first; (b) deleted: no icon; (c) a key added to the record's \cite: an icon for it, the
// record's icon kept (its state by restate: "not checked" where its claim holds the \cite), and
// gone again when the key is deleted; (d) \cite{<real key>} "not
// checked"; saved: the icon stays at the same place the whole time (sampled every 10 ms) and the
// server's replaces it well before the 4 s live poll. The file is saved back as it was.
// file: a file with a grounded record (`key`) placed in the editor; real: a key not cited in it
export async function checkLocalCites(page, file, key, real, check) {
  const icons = (k) => page.evaluate((k) => window.reviewDesk.cm.getAllMarks()
    .filter((m) => m.type === 'bookmark' && m.replacedWith && m.replacedWith.dataset.key === k)
    .map((m) => { const p = m.find(), d = m.replacedWith.dataset;
      return { state: d.state, verdict: d.verdict, unsaved: d.unsaved, line: p.line, ch: p.ch, shown: !!m.replacedWith.offsetParent }; }), k);
  // the server's answer for the unsaved text (grounding/unsaved, ASK ms after the last key)
  const answered = (k, n = 1) => page.waitForFunction(([k, n]) => window.reviewDesk.cm.getAllMarks()
    .filter((m) => m.type === 'bookmark' && m.replacedWith && m.replacedWith.dataset.key === k).length === n, [k, n], { timeout: 2000 }).catch(() => {});
  // the time from the last keystroke to the icon of key k in the editor (ms, in the page)
  const watchIcon = (k) => page.evaluate((k) => {
    const t = window.__grT = { key: 0, icon: 0 };
    const onKey = () => { t.key = performance.now(); };
    document.addEventListener('keydown', onKey, true);
    const obs = new MutationObserver(() => {
      if (document.querySelector(`.CodeMirror .gr-mark[data-key="${k}"]`)) { t.icon = performance.now(); obs.disconnect(); document.removeEventListener('keydown', onKey, true); }
    });
    obs.observe(document.querySelector('.CodeMirror'), { childList: true, subtree: true });
  }, k);
  const typeAt = async (line, ch, text) => {
    await page.evaluate(([line, ch]) => { const { cm } = window.reviewDesk; cm.setCursor({ line, ch }); cm.focus(); }, [line, ch]);
    await page.keyboard.type(text);
  };
  const removeAt = (line, ch, n) => page.evaluate(([line, ch, n]) => window.reviewDesk.cm.replaceRange('', { line, ch }, { line, ch: ch + n }, '+delete'), [line, ch, n]);
  const save = async () => {
    await page.evaluate(() => { document.getElementById('message').textContent = ''; window.reviewDesk.cm.focus(); });
    await page.keyboard.press('Control+s');
    await page.waitForFunction(() => /Saved .* to the working tree/.test(document.getElementById('message').textContent), null, { timeout: 10000 });
  };
  const placedChecked = () => page.waitForFunction(([f, key]) => {
    const { S, grounding } = window.reviewDesk, e = S.docs.get(f);
    return !e.dirty && grounding.placedFor(f, e.sha) && !!document.querySelector(`.CodeMirror .gr-mark[data-key="${key}"][data-state="checked"]`);
  }, [file, key], { timeout: 15000 }).then(() => true, () => false);
  await page.evaluate((f) => window.reviewDesk.openFile(f), file);
  if (!await placedChecked()) { check('grounding local: the record\'s verdict icon in the editor', false, ''); return; }
  const where = await page.evaluate((key) => {
    const { cm } = window.reviewDesk;
    const m = cm.getAllMarks().find((x) => x.replacedWith && x.replacedWith.dataset.key === key && x.replacedWith.dataset.state === 'checked');
    const at = m.find();
    let away = -1;
    cm.eachLine((h) => { const n = cm.getLineNumber(h); if (away < 0 && n !== at.line && /^[A-Za-z]+ /.test(h.text) && !/cite/.test(h.text)) away = n; });
    return { line: at.line, ch: at.ch, away, end: away < 0 ? 0 : cm.getLine(away).length };
  }, key);
  if (where.away < 0) { check('grounding local: a line without a \\cite to type in', false, JSON.stringify(where)); return; }

  // (a) \cite{todo} typed: the placeholder icon right after it, no save; its popover asks to save first
  const todo = ' \\cite{todo}';
  await watchIcon('todo');
  await typeAt(where.away, where.end, todo);
  await answered('todo');
  const delay = await page.evaluate(() => (window.__grT.icon ? Math.round(window.__grT.icon - window.__grT.key) : null));
  console.log(`grounding local: keystroke to icon ${delay} ms`);
  check('grounding local: the icon of a typed \\cite appears well under 300 ms after the last keystroke (the server\'s answer)',
    delay !== null && delay < 300, `${delay} ms`);
  const a = await icons('todo');
  const pop = await page.evaluate(() => {
    const el = document.querySelector('.CodeMirror .gr-mark[data-key="todo"]');
    if (!el) return null;
    el.focus();
    const t = document.getElementById('gr-pop').textContent;
    el.blur();
    return t;
  });
  check('grounding local (a): \\cite{todo} typed shows the placeholder icon right after it at once, unsaved, its popover asking to save first',
    a.length === 1 && a[0].state === 'placeholder' && a[0].unsaved === 'true' && a[0].shown && a[0].line === where.away &&
    a[0].ch === where.end + todo.length && !!pop && pop.includes('unsaved edits: save it') && !/Suggest citations/.test(pop), JSON.stringify({ a, pop }));
  // (b) deleted: no icon
  await removeAt(where.away, where.end, todo.length);
  const b = await icons('todo');
  check('grounding local (b): the typed \\cite deleted: its icon goes', b.length === 0, JSON.stringify(b));

  // (c) a key added to the record's \cite: an icon for it after that \cite, the record's verdict kept; the key deleted: gone
  const added = ',' + real;
  await typeAt(where.line, where.ch - 1, added);
  await answered(real);
  const c = await icons(real), cOwn = await icons(key);
  await removeAt(where.line, where.ch - 1, added.length);
  await answered(real, 0);
  await page.waitForFunction((k) => !!document.querySelector(`.CodeMirror .gr-mark[data-key="${k}"][data-state="checked"]`), key, { timeout: 2000 }).catch(() => {});
  const c2 = await icons(real), c2Own = await icons(key);
  check('grounding local (c): a key added to an existing \\cite gets its own icon after it and the other key keeps its own; the key deleted, its icon goes and the verdict is back',
    c.length === 1 && c[0].state === 'unchecked' && c[0].unsaved === 'true' && c[0].line === where.line && c[0].ch === where.ch + added.length &&
    cOwn.length === 1 && cOwn[0].ch === where.ch + added.length &&
    c2.length === 0 && c2Own.length === 1 && c2Own[0].state === 'checked', JSON.stringify({ c, cOwn, c2, c2Own }));

  // (c') a key added first in the record's \cite: its icon drawn before the record's (the icons
  // of a \cite in its key order, whatever order they were drawn in); deleted again
  const keysAt = (line, ch) => page.evaluate(([line, ch]) => window.reviewDesk.cm.getAllMarks()
    .filter((m) => m.type === 'bookmark' && m.replacedWith && m.find() && m.find().line === line && m.find().ch === ch)
    .map((m) => m.replacedWith).filter((el) => el.isConnected)
    .sort((a, b) => (a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1))
    .map((el) => el.dataset.key), [line, ch]);
  const open = await page.evaluate(([line, ch]) => window.reviewDesk.cm.getLine(line).lastIndexOf('{', ch) + 1, [where.line, where.ch]);
  const first = real + ',';
  await typeAt(where.line, open, first);
  await answered(real);
  const order = await keysAt(where.line, where.ch + first.length);
  await removeAt(where.line, open, first.length);
  await answered(real, 0);
  check('grounding local (c\'): a key added first in a \\cite has its icon before the other key\'s',
    order.indexOf(real) === 0 && order.indexOf(key) > 0, JSON.stringify(order));

  // (d) \cite{<real key>} typed: "not checked" at once; saved: the server's icon at the same place, well before the poll
  const cite = ` \\cite{${real}}`;
  await typeAt(where.away, where.end, cite);
  await answered(real);
  const d = await icons(real);
  await page.evaluate((k) => {
    window.__grLocal = [];
    window.__grLocalTimer = setInterval(() => {
      const m = window.reviewDesk.cm.getAllMarks().filter((x) => x.type === 'bookmark' && x.replacedWith && x.replacedWith.dataset.key === k);
      window.__grLocal.push(m.map((x) => { const p = x.find(); return `${p.line}:${p.ch}:${!!x.replacedWith.offsetParent}`; }).join());
    }, 10);
  }, real);
  const t0 = Date.now();
  await save();
  const swapped = await page.waitForFunction(([f, k]) => {
    const { S, grounding } = window.reviewDesk, e = S.docs.get(f);
    const el = document.querySelector(`.CodeMirror .gr-mark[data-key="${k}"]`);
    return !e.dirty && grounding.placedFor(f, e.sha) && !!el && el.dataset.unsaved === 'false';
  }, [file, real], { timeout: 4000, polling: 10 }).then(() => Date.now() - t0, () => null);
  await page.waitForTimeout(100);
  const samples = await page.evaluate(() => { clearInterval(window.__grLocalTimer); return window.__grLocal; });
  const dServer = await icons(real);
  const want = `${where.away}:${where.end + cite.length}:true`;
  check('grounding local (d): \\cite{<real key>} typed shows "not checked" at once; after the save it stays at the same place throughout and the server\'s icon replaces it well under the 4 s poll',
    d.length === 1 && d[0].state === 'unchecked' && d[0].unsaved === 'true' && d[0].ch === where.end + cite.length &&
    swapped !== null && swapped < 2000 && samples.length > 5 && samples.every((s) => s === want) &&
    dServer.length === 1 && dServer[0].unsaved === 'false' && dServer[0].line === where.away && dServer[0].ch === where.end + cite.length,
    JSON.stringify({ d, swapped, n: samples.length, odd: [...new Set(samples)].filter((s) => s !== want), dServer }));
  await removeAt(where.away, where.end, cite.length);
  await save();
  check('grounding local: the file saved back as it was: the record\'s verdict icon is back', await placedChecked(), '');
}
