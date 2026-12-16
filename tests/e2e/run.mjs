// End-to-end check in a real headless browser (Playwright), in sections. See tests/e2e/run.sh.
//   node run.mjs --data DIR --source CLONE --prefix DIR --config FILE --pristine DIR --project paper \
//        --browser chromium --exe /path/to/browser --shots DIR --user NAME --plan JSON \
//        --playwright /path/to/node_modules/playwright-core [--only SECTION,...] [--shard I/N]
// (run.sh prepares those and runs this; --shard I/N: every Nth chosen section from the Ith)
//   node run.mjs --list          the sections, one per line: name, then what it checks
// Each section starts from the published state (fresh.mjs: run.sh's snapshot put back, a server of
// its own, a new browser context, logged in) and makes what it needs itself (comments, edits, plan
// files, through the page, the CLI or the files on disk), so it runs alone and in any company.
// The page runs with short timings (TIMING, the page's URL parameters: live poll, build poll, hover
// delay); the section "defaults" checks the page without them, at its real timings.
import { execFileSync, spawn } from 'node:child_process';
import fs from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { checkPlacement } from './grounding_place.mjs';
import { checkEditKeepsIcons, checkLocalCites, checkUnsavedKeepsOthers } from './grounding_edit.mjs';
import { checkDiffUnderline } from './diff_underline.mjs';
import { FreshDesk } from './fresh.mjs';

const args = {};
for (let i = 2; i < process.argv.length; i++) {
  const key = process.argv[i].replace(/^--/, '');
  if (key === 'list') args.list = true; else args[key] = process.argv[++i];
}
const here = path.dirname(fileURLToPath(import.meta.url));
const cli = path.resolve(here, '..', '..', 'review-desk');
// a change to a source file through the desk's journal: exact ops [offset, deleted_len, inserted], ascending, in the file as it is
const deskEdit = (file, ops) => execFileSync(cli, ['--config', args.config, '--data', args.data, 'edit', args.project, file, '--ops', JSON.stringify(ops)]);
// the viewer's state on the server (GET ui/state), read from the page; `set` posts a change first. Polled from Node:
// waitForFunction does not await an async predicate
const uiState = (pg, set) => pg.evaluate(async ([proj, body]) => {
  const url = `/api/p/${encodeURIComponent(proj)}/ui/state`;
  if (body) await fetch(url, { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  return (await fetch(url, { credentials: 'same-origin' })).json();
}, [args.project, set || null]);
const uiStateUntil = async (pg, key, want) => {
  let st = {};
  for (let i = 0; i < 50; i++) { st = await uiState(pg); if (want(st[key])) break; await pg.waitForTimeout(100); }
  return st[key];
};
const plan = JSON.parse(args.plan || '{}');   // per-project expectations, see run.sh
// the page's timings in the browser tests (ms; main.js TIMING): the live poll, the build poll, the hover delay
const TIMING = 'poll=300&buildPoll=300&hover=300';

const results = [];
let failed = 0;
function check(name, ok, detail) {
  results.push(`${ok ? 'ok  ' : 'FAIL'} ${name}${detail ? '  [' + detail + ']' : ''}`);
  if (!ok) failed++;
}

// ---- sections ------------------------------------------------------------------
// section(name, what it checks, run); each in a fresh desk (see the top)
const SECTIONS = [];
const section = (name, what, run) => SECTIONS.push({ name, what, run });

let browser = null, context = null, page = null;
const errors = [];
let expect401 = false;
let expect409 = false;
const inflight = new Set();   // the page's requests not answered yet (idle())
// a new browser context and page (no cookies, no localStorage), its console errors collected
async function newPage() {
  context = await browser.newContext({ viewport: { width: 1680, height: 1000 } });
  page = await context.newPage();
  inflight.clear();
  page.on('request', (r) => { inflight.add(r); });
  page.on('response', (r) => { inflight.delete(r.request()); });   // answered (a body nobody reads may never finish)
  page.on('requestfinished', (r) => { inflight.delete(r); });
  page.on('requestfailed', (r) => { inflight.delete(r); });
  page.on('console', (m) => {
    if (m.type() !== 'error') return;
    const url = (m.location() || {}).url || '';
    if (url.endsWith('/api/session') && /403/.test(m.text())) return;   // the deliberate reserved name
    if (expect401 && /401/.test(m.text())) return;                       // the deliberately ended session
    if (expect409 && /409/.test(m.text())) return;                       // the deliberately conflicting save
    errors.push(m.text() + (url ? ' ' + url : ''));
  });
  page.on('pageerror', (e) => errors.push(String(e)));
}
// the desk's address for this project, with the test timings unless timing is false
const deskUrl = (timing = true) => `${args.base}/?project=${args.project}${timing ? '&' + TIMING : ''}`;
// log in as the reviewer; the plan tree and the PDF's first page shown
async function login({ timing = true } = {}) {
  await page.goto(deskUrl(timing));
  await page.waitForSelector('#login:not([hidden])');
  await page.fill('#login-name', args.user);
  await page.click('#login-form button[type=submit]');
  await page.waitForSelector('.plan-row');
  await page.waitForSelector('.page[data-loaded]', { timeout: 60000 });
}

// ---- helpers --------------------------------------------------------------------
const shot = (name) => page.screenshot({ path: path.join(args.shots, `${args.tag || args.browser}-${name}.png`) });
const state = () => page.evaluate(() => {
  const { S, cm, pdf } = window.reviewDesk;
  return { file: S.current, line: cm.getCursor('from').line + 1, pdfPage: pdf.currentPage(),
           hl: (pdf.rects || []).map((r) => r.page),      // the boxes fade; the rects stay
           stale: !document.getElementById('stale').hidden, lineText: cm.getLine(cm.getCursor('from').line) };
});
// the first highlighted rect, in window coordinates (from pdf.rects: the .hl boxes fade out)
const hlBox = () => page.evaluate(() => {
  const { pdf } = window.reviewDesk; const r = (pdf.rects || [])[0]; if (!r) return null;
  const p = pdf.pages[r.page - 1].el.getBoundingClientRect();
  return { left: p.left + r.x * pdf.scale, top: p.top + r.y * pdf.scale, width: Math.max(r.w, 4) * pdf.scale, height: Math.max(r.h, 4) * pdf.scale };
});
// selection comment: select the cursor's line (editor focused) and click the comment icon above it
const commentOnLine = async () => {
  await page.evaluate(() => { const { cm } = window.reviewDesk; let l = cm.getCursor('from').line;
    while (!cm.getLine(l).trim() && l < cm.lineCount() - 1) l++;    // a blank line: the next line with text
    cm.focus(); cm.setSelection({ line: l, ch: 0 }, { line: l, ch: cm.getLine(l).length }); });
  await page.waitForSelector('.sel-comment:not([hidden])', { timeout: 3000 }).catch(async () => {
    throw new Error('no selection icon: ' + JSON.stringify(await page.evaluate(() => ({ focus: window.reviewDesk.cm.hasFocus(),
      sel: window.reviewDesk.cm.somethingSelected(), file: window.reviewDesk.S.current, active: document.activeElement.className }))));
  });
  await page.click('.sel-comment');
  await composed();
};
// the settings panel (gear): open it, act on a control in it, close it with Esc
const inSettings = async (fn) => {
  await page.click('#settings-btn');
  await page.waitForSelector('#settings:popover-open');
  await fn();
  await page.keyboard.press('Escape');
  await page.waitForSelector('#settings:not(:popover-open)', { state: 'attached' });
};
const settingClick = (sel) => inSettings(() => page.click(sel));
const hlVisible = async () => {
  const a = await hlBox(); if (!a) return false;
  const b = await page.evaluate(() => { const r = document.getElementById('pdf').getBoundingClientRect(); return { top: r.top, bottom: r.bottom }; });
  return a.top >= b.top && a.top + a.height <= b.bottom;
};
// the colour a CSS token resolves to
const tokenColor = (name) => page.evaluate((n) => { const p = document.createElement('span'); p.style.color = `var(${n})`;
  document.body.append(p); const c = getComputedStyle(p).color; p.remove(); return c; }, name);
const cmtPopShown = () => page.evaluate(() => !document.getElementById('cmt-pop').hidden);
// a new comment's composer (the server's, render.py new_comment) in the detail panel, its box focused
const composed = () => page.waitForSelector('#detail form.new-comment textarea:focus', { timeout: 5000 }).catch(() => {});
// what is shown of a confirmation (a <details>: render.py confirm), by its selector: none when it is closed
const shownCount = (sel) => page.locator(`${sel}:visible`).count();
// WCAG contrast of two CSS colours
const contrast = (a, b) => {
  const lum = (c) => { const v = c.match(/\d+(\.\d+)?/g).slice(0, 3).map((x) => { x /= 255; return x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4; });
    return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]; };
  const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05);
};
// show exactly the panes `want` with the toolbar toggles
const setPanes = async (pg, want) => {
  for (const k of ['files', 'plan', 'editor', 'pdf', 'side']) {
    const on = (await pg.getAttribute(`.pane-toggle[data-pane="${k}"]`, 'aria-pressed')) === 'true';
    if (on !== want.includes(k)) await pg.click(`.pane-toggle[data-pane="${k}"]`);
  }
};
// the input given has been handled: two frames drawn and no request of the page in flight
// (for the checks that nothing happens: what would happen starts from the input's handler)
async function idle() {
  for (let i = 0; i < 500; i++) {
    await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))));
    if (!inflight.size) return;
    await new Promise((r) => setTimeout(r, 10));
  }
  throw new Error(`the page did not go idle: in flight ${[...inflight].map((r) => r.method() + ' ' + r.url()).join(', ')}`);
}
// the PDF held still: its scale and scroll the same for 3 frames (a resize fitted, a zoom done)
function steady() {
  return page.evaluate(() => new Promise((resolve) => {
    const v = window.reviewDesk.pdf.viewer, box = document.querySelector('.pdf-scroll');
    let last = '', same = 0;
    const tick = () => {
      const now = [v.currentScale, box.scrollLeft, box.scrollTop].join();
      same = now === last ? same + 1 : 0; last = now;
      if (same >= 3) resolve(); else requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }));
}
// the PDF's zoom moved from `scale` and then held still
async function zoomed(scale) {
  await page.waitForFunction((x) => window.reviewDesk.pdf.viewer.currentScale !== x, scale, { timeout: 5000 }).catch(() => {});
  await steady();
}
// `n` more live polls done (main.js: window.reviewDesk.polls): one started after now has ended
async function livePolls(n = 2) {
  const at = await page.evaluate(() => window.reviewDesk.polls);
  await page.waitForFunction((x) => window.reviewDesk.polls >= x, at + n, { timeout: 15000 });
}
// the session's latest step of a thread's request, as an agent records it (store.step)
const stepOf = (id, text) => execFileSync('python3', ['-c', `import sys; sys.path.insert(0, sys.argv[1])
from reviewdesk import store
st = store.Store(sys.argv[2], sys.argv[3])
st.step(sys.argv[4], [e["message"] for e in st.queue() if e["thread"] == sys.argv[4]], sys.argv[5])`,
  path.resolve(here, '..', '..'), args.data, args.project, id, text]);
const threadsListed = () => JSON.parse(execFileSync(cli, ['--data', args.data, 'comments', 'list', args.project, '--json']).toString());

// ---- setups: what a section needs before its checks ---------------------------------
const MINE = 'Is this sentence needed here? @claude what does the plan say?';
const ANSWER = 'Test answer posted by the CLI as Claude.';
const QUEUED = '@claude is this the right place for it?';
async function openFile(file) {
  await page.evaluate((f) => window.reviewDesk.openFile(f), file);
  await page.waitForFunction((f) => window.reviewDesk.S.current === f, file);
}
// the hitl item selected (its file open at its lines), as in the section "navigate"
async function openHitl() {
  await page.click('.tabs button[data-tab=hitl]');
  await page.click(`.hitl-row[data-id="${plan.hitl}"]`);
  await page.waitForFunction((f) => window.reviewDesk.S.current === f, plan.hitlFile);
  await page.waitForFunction((p) => window.reviewDesk.pdf.currentPage() === p, plan.hitlPage);
}
// a source comment on the whole of line `line` of the open file, posted from its composer
// (the selection comment icon), shown in the detail panel; the stored thread
async function addComment(line, text) {
  await page.evaluate((l) => { const { cm } = window.reviewDesk; cm.focus();
    cm.setSelection({ line: l - 1, ch: 0 }, { line: l - 1, ch: cm.getLine(l - 1).length }); }, line);
  await page.waitForSelector('.sel-comment:not([hidden])', { timeout: 3000 });
  await page.click('.sel-comment');
  await composed();
  await page.fill('#detail form.new-comment textarea', text);
  await page.click('#detail form.new-comment button[type=submit]');
  const t = await page.waitForFunction((x) => (window.reviewDesk.S.threads || []).find((t) => t.brief === x), text, { timeout: 10000 })
    .then((h) => h.jsonValue());
  await page.waitForSelector(`#detail .thread[data-thread="${t.id}"]`);
  return threadsListed().find((x) => x.id === t.id);
}
// Claude's answer to a thread's request from the CLI, shown in the page
async function answer(id, text) {
  execFileSync(cli, ['--data', args.data, 'queue', 'answer', args.project, id, text]);
  await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));   // the page refreshes the comments
  await page.waitForFunction(([i, x]) => { const t = window.reviewDesk.S.threads.find((y) => y.id === i);
    return t && !t.request && [...document.querySelectorAll('#detail .msg-text')].some((m) => m.textContent === x); }, [id, text], { timeout: 15000 });
  await page.waitForSelector(`#detail .msg.claude`, { timeout: 15000 });
}
// a saved edit of the hitl item's file: a comment line put first (every line moves down by one)
async function saveEdit() {
  await page.evaluate(() => { const { cm } = window.reviewDesk; document.getElementById('message').textContent = '';
    cm.replaceRange('% review desk e2e edit\n', { line: 0, ch: 0 }); cm.focus(); });
  await page.keyboard.press('Control+s');
  await page.waitForFunction(() => /Saved .* to the working tree/.test(document.getElementById('message').textContent));
}

section('navigate', 'login, plan nodes and hitl items to their source and PDF places', async () => {
  // -- login --------------------------------------------------------------
  await page.goto(deskUrl());
  await page.waitForSelector('#login:not([hidden])');
  await page.fill('#login-name', 'Claude');
  await page.click('#login-form button[type=submit]');
  await page.waitForFunction(() => document.getElementById('login-error').textContent.length > 0);
  check('the reserved name Claude is refused', await page.isVisible('#login'));
  await page.fill('#login-name', args.user);
  await page.click('#login-form button[type=submit]');
  await page.waitForSelector('.plan-row');
  await page.waitForSelector('.page[data-loaded]', { timeout: 60000 });
  check('logged in; plan tree, PDF first page rendered', true,
    `${await page.locator('.plan-row').count()} plan rows shown, ${await page.textContent('#page-count')} pages`);
  check('user name shown comes from the session', (await page.textContent('#user-name')) === args.user);
  await shot('1-overview');

  // -- select a plan node ----------------------------------------------------
  await page.fill('#filter', plan.nodeFilter);
  await page.click(`.plan-row[data-id="${plan.node}"]`);
  await page.waitForFunction((f) => window.reviewDesk.S.current === f, plan.nodeFile);
  await page.waitForSelector('.hl');
  let s = await state();
  check('plan node opens its source file', s.file === plan.nodeFile, `${s.file}:${s.line}`);
  check('plan node scrolls the PDF to the synced page', s.hl[0] === plan.nodePage && s.pdfPage === plan.nodePage && await hlVisible(),
    `highlight on p${s.hl[0]}, viewer at p${s.pdfPage}`);
  await page.waitForSelector(`.page[data-page-number="${plan.nodePage}"][data-loaded]`, { timeout: 60000 });
  await page.fill('#filter', '');
  await shot('2-plan-node');
  await page.waitForFunction(() => !document.querySelector('.hl'), null, { timeout: 3000 }).catch(() => {});
  check('the SyncTeX highlight flashes and is gone after ~1.5 s', (await page.locator('.hl').count()) === 0 && (await state()).hl.length > 0);
  await page.fill('#filter', plan.nodeFilter);
  await page.click(`.plan-row[data-id="${plan.node}"]`);
  await page.waitForSelector('.hl', { timeout: 3000 });
  check('a repeated jump flashes the highlight again', (await page.locator('.hl').count()) > 0);
  await page.fill('#filter', '');

  // -- plan nodes with no Source line: placed by their heading, or by their parent --
  for (const p of plan.placed || []) {
    await page.evaluate((f) => window.reviewDesk.openFile(f), plan.otherFile);
    await page.waitForFunction((f) => window.reviewDesk.S.current === f, plan.otherFile);
    await page.evaluate(() => { window.reviewDesk.pdf.highlight([]); document.getElementById('message').textContent = ''; });
    await page.click(`.plan-row[data-id="${p.node}"]`);
    await page.waitForFunction(([f, l]) => window.reviewDesk.S.current === f &&
      window.reviewDesk.cm.getCursor('from').line + 1 === l, [p.file, p.line], { timeout: 5000 }).catch(() => {});
    if (p.page) await page.waitForFunction(() => (window.reviewDesk.pdf.rects || []).length > 0, null, { timeout: 5000 }).catch(() => {});
    else await page.waitForFunction(() => /typesets nothing/.test(document.getElementById('message').textContent), null, { timeout: 5000 }).catch(() => {});
    s = await state();
    if (p.notice) await page.waitForSelector('#detail .place-notice', { timeout: 3000 }).catch(() => {});
    const notice = await page.locator('#detail .place-notice').count() ? await page.textContent('#detail .place-notice') : '';
    const how = await page.evaluate((id) => window.reviewDesk.S.plan.nodes[id].source.how, p.node);
    const said = await page.textContent('#message');
    // a line that typesets nothing has no box: a \label alone on it goes to the label's exact place (p.label), else nothing
    const hlLabel = await page.evaluate(() => ((window.reviewDesk.pdf.rects || [])[0] || {}).label || null);
    check(`a plan node with no Source line (${p.how}) opens ${p.file}:${p.line} and ` +
      (p.label ? `goes to the exact place of its line's \\label{${p.label}}` : p.page ? 'forward-searches the PDF' : 'says that line typesets nothing (no jump to a nearby line)'),
      how === p.how && s.file === p.file && s.line === p.line && (p.label || null) === hlLabel &&
      (p.page ? s.hl[0] === p.page : !s.hl.length && /typesets nothing/.test(said)), `${how} ${s.file}:${s.line}, highlight p${s.hl[0]} ${hlLabel} | ${said}`);
    check(p.notice ? 'its detail panel says it shows the parent section' : 'its detail panel shows no approximate notice',
      p.notice ? notice.includes(p.notice) : notice === '', notice);
  }

  // -- a plan node placed by its paragraph's marker: the whole paragraph, exact boxes only --
  if (plan.paragraph) {
    const P = plan.paragraph;
    await page.evaluate(() => { window.reviewDesk.pdf.highlight([]); });
    await page.click(`.plan-row[data-id="${P.node}"]`);
    await page.waitForFunction(([f, l]) => window.reviewDesk.S.current === f && window.reviewDesk.cm.getCursor('from').line + 1 === l &&
      (window.reviewDesk.pdf.rects || []).length > 0, [P.file, P.line], { timeout: 5000 }).catch(() => {});
    const got = await page.evaluate((P) => {
      const { S, cm, pdf, statusMarks } = window.reviewDesk;
      const key = (r) => [r.page, r.x, r.y, r.w].join();
      const want = new Set();
      for (let l = P.line; l <= P.end; l++) for (const r of S.sync.forward(P.file, l)) want.add(key(r));
      const from = cm.getCursor('from'), to = cm.getCursor('to'), mark = statusMarks.marks.find((m) => m.sel.id === P.node);
      const first = S.sync.forward(P.file, P.line)[0];
      return { how: S.plan.nodes[P.node].source.how, from: from.line + 1, fromCh: from.ch, to: to.line + 1, toEnd: to.ch === cm.getLine(to.line).length,
               rects: (pdf.rects || []).map(key).sort().join('|'), want: [...want].sort().join('|'), pages: [...new Set((pdf.rects || []).map((r) => r.page))],
               mark: mark && { line: mark.line, rect: mark.rect && key(mark.rect) }, first: first && key(first) };
    }, P);
    check('a plan node placed by its paragraph\'s marker selects the whole paragraph in the editor and highlights exactly its lines\' boxes in the PDF',
      got.how === 'marker' && got.from === P.line && got.fromCh === 0 && got.to === P.end && got.toEnd && got.want.length > 0 &&
      got.rects === got.want && got.pages.join() === String(P.page), JSON.stringify(got));
    check('its status mark sits at the paragraph\'s first line: gutter line and the first exact box in the PDF',
      !!got.mark && got.mark.line === P.line && got.mark.rect === got.first, JSON.stringify(got.mark));
    await page.click(`.plan-row[data-id="${P.unplaced}"]`);
    await page.waitForSelector('#detail .place-notice', { timeout: 3000 }).catch(() => {});
    const why = await page.locator('#detail .place-notice').count() ? await page.textContent('#detail .place-notice') : '';
    check('a plan node with no place still says why', why === 'No place: marker removed.', why);
  }

  // -- clicking a plan item never changes the layout: a hidden PDF stays hidden; shown, PDF and editor go to its place --
  {
    const panes0 = await page.evaluate(() => [...window.reviewDesk.layout.visible]);
    const shown = () => page.evaluate(() => [...window.reviewDesk.layout.visible].join());
    const noPdf = panes0.filter((p) => p !== 'pdf');
    await page.evaluate((v) => window.reviewDesk.layout.set(v), noPdf);
    const before = await shown();
    await page.fill('#filter', plan.nodeFilter);
    await page.click(`.plan-row[data-id="${plan.node}"]`);
    await page.waitForFunction((f) => window.reviewDesk.S.current === f, plan.nodeFile);
    await page.waitForTimeout(300);
    const after = await shown();
    check('layout: clicking a plan node with the PDF pane closed leaves the shown panes unchanged (the PDF stays closed)',
      after === before && !after.split(',').includes('pdf'), `${before} -> ${after}`);
    // both open: the editor and the PDF go to the node's place, the panes unchanged
    await page.evaluate(() => { const { layout, pdf, cm } = window.reviewDesk; layout.show('editor'); layout.show('pdf');
      pdf.highlight([]); pdf.scrollTo(1, 0); cm.setCursor({ line: 0, ch: 0 }); });
    const both = await shown();
    if (plan.paragraph) await page.fill('#filter', '');
    const P = plan.paragraph || { node: plan.node, file: plan.nodeFile, page: plan.nodePage };
    await page.evaluate((f) => window.reviewDesk.openFile(f), plan.otherFile);   // the editor elsewhere first
    await page.click(`.plan-row[data-id="${P.node}"]`);
    await page.waitForFunction(([f, pg]) => window.reviewDesk.S.current === f && window.reviewDesk.pdf.currentPage() === pg &&
      (window.reviewDesk.pdf.rects || []).length > 0, [P.file, P.page], { timeout: 5000 }).catch(() => {});
    const got = await state();
    check('layout: clicking a plan node with the PDF and editor open scrolls both to its place, the panes unchanged',
      (await shown()) === both && got.file === P.file && (!P.line || got.line === P.line) && got.pdfPage === P.page && got.hl[0] === P.page,
      `${both} -> ${await shown()}; ${got.file}:${got.line} p${got.pdfPage} highlight p${got.hl[0]}`);
    await page.fill('#filter', '');
    await page.evaluate((v) => window.reviewDesk.layout.set(v), panes0);
  }

  // -- select a hitl item ------------------------------------------------------
  await page.click('.tabs button[data-tab=hitl]');
  await page.click(`.hitl-row[data-id="${plan.hitl}"]`);
  await page.waitForFunction((f) => window.reviewDesk.S.current === f, plan.hitlFile);
  await page.waitForFunction((p) => window.reviewDesk.pdf.currentPage() === p, plan.hitlPage);
  s = await state();
  check('hitl item opens its file at its line', s.file === plan.hitlFile && s.line === plan.hitlLine, `${s.file}:${s.line}`);
  check('hitl item scrolls the PDF to its page', s.pdfPage === plan.hitlPage && s.hl.includes(plan.hitlPage), `p${s.pdfPage}, highlight p${s.hl[0]}`);
  await page.waitForSelector(`.page[data-page-number="${plan.hitlPage}"][data-loaded]`, { timeout: 60000 });
  if (plan.hitlEnd) {
    // the JSON item's anchor moved its stated lines 5-6 to 6-7: exactly those lines are selected,
    // and the PDF highlights the rects of the whole range, scrolled to the first
    const range = await page.evaluate(() => {
      const { cm, pdf } = window.reviewDesk;
      const from = cm.getCursor('from'), to = cm.getCursor('to');
      return { from: from.line + 1, fromCh: from.ch, to: to.line + 1, whole: to.ch === cm.getLine(to.line).length,
               lines: [...new Set((pdf.rects || []).map((r) => r.line))] };
    });
    check('a hitl item selects exactly its lines (anchor resolved at publish) and the PDF highlights the whole range',
      range.from === plan.hitlLine && range.fromCh === 0 && range.to === plan.hitlEnd && range.whole &&
      range.lines.includes(plan.hitlLine) && range.lines.includes(plan.hitlEnd) && await hlVisible(), JSON.stringify(range));
    const panel = await page.evaluate(() => ({
      kind: (document.querySelector('#detail .chip.kind') || {}).textContent,
      recommended: [...document.querySelectorAll('#detail ul.options li.recommended')].map((li) => li.firstChild.textContent),
      options: document.querySelectorAll('#detail ul.options li').length,
      places: [...document.querySelectorAll('#detail ul.places a')].map((a) => a.textContent),
      buttons: [...document.querySelectorAll('#detail .verdict-box button')].map((b) => b.getAttribute('aria-label')),
    }));
    check('the detail panel shows kind, options with the recommended one marked, each place as file:lines (p N), and the verdict buttons',
      panel.kind === 'decide' && panel.options === 2 && panel.recommended.join() === 'keep it' &&
      panel.places.join() === `${plan.hitlFile}:${plan.hitlLine}-${plan.hitlEnd} (p ${plan.hitlPage})` &&
      panel.buttons.join() === 'Approve this item,Ask Claude to revise this item', JSON.stringify(panel));
  }
  await shot('3-hitl-item');
});

section('redraws', 'one paint per pane after a reload: the editor, the PDF and the header drawn once, the lists and detail not at all, no layout shift', async () => {
  await login();
  await openFile('sections/intro.tex');   // the place a reload restores
  await idle();
  // recorded in every load of the page from the start (an init script): DOM mutation batches by pane,
  // the editor's document swaps, the PDF's page renders, layout shifts
  await page.addInitScript(() => {
    const R = window.__redraws = { batches: [], swaps: 0, renders: {}, shift: 0, t0: performance.now() };
    const paneOf = (n) => {
      const el = n.nodeType === 1 ? n : n.parentElement;
      if (!el || !el.closest) return null;
      if (el.closest('#list')) return 'plan list';
      if (el.closest('#side-list, #comments-pane')) return 'comments list';
      if (el.closest('#detail')) return 'detail';
      if (el.closest('#editor')) return 'editor';
      if (el.closest('#pdf')) return 'pdf';
      if (el.closest('#top, #settings, [role=tablist], .count')) return 'header';
      return null;
    };
    const idOf = (n) => { const el = n.nodeType === 1 ? n : n.parentElement; const h = el && el.closest('[id]'); return h ? h.id : ''; };
    new MutationObserver((recs) => {
      const seen = new Map();
      if (document.readyState === 'loading') return;   // the server's page being parsed is not a redraw
      // the value an attribute record wrote: the next record's old value for it, else the current one
      const wrote = (r, i) => { const nx = recs.slice(i + 1).find((q) => q.type === 'attributes' && q.target === r.target && q.attributeName === r.attributeName);
        return nx ? nx.oldValue : r.target.getAttribute(r.attributeName); };
      for (const [ri, r] of recs.entries()) { const pane = paneOf(r.target); if (!pane) continue;
        // the lists and the detail: their text and nodes (htmx's request classes on the poll are not a redraw)
        if (r.type === 'attributes' && /list$|detail/.test(pane)) continue;
        if (pane === 'header') {   // a write that leaves the text or the attribute as it was
          const tx = (l) => [...l].map((n) => n.textContent).join('');
          const same = r.type === 'childList' ? (r.removedNodes.length && tx(r.removedNodes) === tx(r.addedNodes) && r.target.children.length === 0)
            : r.type === 'attributes' ? r.oldValue === wrote(r, ri) : r.oldValue === r.target.data;
          if (same) (R.same = R.same || []).push(idOf(r.target) + (r.attributeName ? '@' + r.attributeName : ''));
        } if (!R.sample) R.sample = {};
        (R.sample[pane] = R.sample[pane] || []).length < 6 && R.sample[pane].push(r.type + ' ' + (r.attributeName || '') + ' ' + (r.target.id || r.target.className || r.target.nodeName) + ' ' + (r.target.textContent || '').slice(0, 30)); const k = pane + '|' + (pane === 'header' ? idOf(r.target) : '');
        seen.set(k, (seen.get(k) || 0) + 1); }
      for (const [k, n] of seen) { const [pane, id] = k.split('|'); R.batches.push({ pane, id, n, t: Math.round(performance.now() - R.t0) }); }
    }).observe(document, { subtree: true, childList: true, characterData: true, attributes: true, attributeOldValue: true, characterDataOldValue: true });
    new PerformanceObserver((l) => { for (const e of l.getEntries()) if (!e.hadRecentInput) { R.shift += e.value; (R.shifts = R.shifts || []).push(e.sources.map((x) => (x.node && (x.node.id || x.node.className || x.node.nodeName)) + ' ' + JSON.stringify(x.previousRect) + '>' + JSON.stringify(x.currentRect))); } }).observe({ type: 'layout-shift', buffered: true });
    let cmLib;   // CodeMirror, as the vendor script sets it: count each document swap
    Object.defineProperty(window, 'CodeMirror', { configurable: true, get: () => cmLib, set: (v) => {
      cmLib = v; const swap = v.prototype.swapDoc; v.prototype.swapDoc = function (d) { R.swaps++; (R.swapped = R.swapped || []).push(d.getValue().length); return swap.call(this, d); };
    } });
    let rd;   // the page's test handle, once it is set: hook the editor and the PDF
    Object.defineProperty(window, 'reviewDesk', { configurable: true, get: () => rd, set: (v) => {
      rd = v;
      v.pdf.bus.on('pagerendered', (e) => { R.renders[e.pageNumber] = (R.renders[e.pageNumber] || 0) + 1; (R.order = R.order || []).push(e.pageNumber); });
    } });
  });
  await page.reload();
  await page.waitForSelector('.plan-row');
  await page.waitForSelector('.page[data-loaded]', { timeout: 60000 });
  await page.waitForTimeout(10000);
  const R = await page.evaluate(() => window.__redraws);
  const count = (pane) => R.batches.filter((b) => b.pane === pane).length;
  const headerIds = {};
  for (const b of R.batches.filter((x) => x.pane === 'header')) headerIds[b.id] = (headerIds[b.id] || 0) + 1;
  const same = R.same || [];
  const renders = Object.values(R.renders), maxRender = Math.max(0, ...renders);
  const when = (pane) => R.batches.filter((b) => b.pane === pane).map((b) => b.t + 'ms').join(' ');
  console.error('redraws after reload: ' + JSON.stringify({ planList: count('plan list'), commentsList: count('comments list'), detail: count('detail'),
    editorSwaps: R.swaps, editorBatches: count('editor'), pdfPages: renders.length, pdfMaxRendersPerPage: maxRender, pdfRenders: R.renders,
    headerBatchesById: headerIds, identicalHeaderWrites: same, layoutShift: R.shift, sample: R.sample }));
  check('redraws: the plan list is not redrawn after a reload', count('plan list') === 0, `${count('plan list')} batches ${when('plan list')}`);
  check('redraws: the comments list is not redrawn after a reload', count('comments list') === 0, `${count('comments list')} batches ${when('comments list')}`);
  check('redraws: the detail is not redrawn after a reload', count('detail') === 0, `${count('detail')} batches ${when('detail')}`);
  check('redraws: the editor swaps its document once after a reload', R.swaps === 1, `${R.swaps} swaps`);
  check('redraws: each PDF page is rendered once after a reload', renders.length > 0 && maxRender === 1, `renders per page ${JSON.stringify(R.renders)}`);
  check('redraws: no header, tab count, status bar or build status text or attribute is rewritten with what it already had', same.length === 0,
        JSON.stringify(same));
  check('redraws: no layout shift after a reload', R.shift === 0, `shift ${R.shift}`);

  // ---- a reload with a saved state that is not the default ----
  const api = (method, body) => page.evaluate(async ([m, b, proj]) => {
    const r = await fetch(`/api/p/${encodeURIComponent(proj)}/ui/state`, { method: m, credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' }, body: b ? JSON.stringify(b) : undefined });
    return m === 'GET' ? r.json() : null;
  }, [method, body, args.project]);
  const want = await page.evaluate(() => {
    const { pdf } = window.reviewDesk;
    return { last: pdf.viewer.pagesCount };
  });
  // a short window, so that the open file scrolls
  const size0 = page.viewportSize();
  await page.setViewportSize({ width: size0.width, height: 300 });
  // panes resized, then the plan pane hidden
  await page.focus('.vsplit');
  for (let i = 0; i < 3; i++) await page.keyboard.press('Shift+ArrowRight');
  await page.click('.pane-toggle[data-pane="plan"]');
  // the file scrolled to its middle with the cursor there
  const mid = await page.evaluate(() => {
    const { cm } = window.reviewDesk; cm.focus();
    const line = Math.floor(cm.lineCount() / 2);
    cm.setCursor({ line, ch: 0 });
    const sc = cm.getScrollInfo(); cm.scrollTo(null, Math.min(cm.heightAtLine(line, 'local'), sc.height - sc.clientHeight) / 1);
    return { line, top: Math.round(cm.getScrollInfo().top) };
  });
  await page.evaluate((n) => window.reviewDesk.pdf.scrollTo(n), want.last);
  await page.click('.tabs button[data-tab=comments]');
  await page.evaluate(() => { for (const id of ['grounding-toggle', 'diff-bars']) document.getElementById(id).click();
    const t = document.getElementById('theme'); t.value = 'dark'; t.dispatchEvent(new Event('change', { bubbles: true }));
    const ed = window.reviewDesk.cm.getScrollerElement();
    for (let i = 0; i < 3; i++) ed.dispatchEvent(new WheelEvent('wheel', { ctrlKey: true, deltaY: -100, bubbles: true, cancelable: true })); });
  // reloaded at once, as a reviewer would: the discrete changes are already posted, the scroll places travel with the page
  await page.reload();
  await page.waitForSelector('.plan-row', { state: 'attached' });
  await page.waitForSelector('.page[data-loaded]', { timeout: 60000 });
  const saved = await api('GET');   // what the server holds after the reload
  console.error('saved state: ' + JSON.stringify(saved));
  await page.waitForTimeout(10000);
  const R2 = await page.evaluate(() => window.__redraws);
  const after = await page.evaluate(() => { const { cm, S, layout } = window.reviewDesk;
    return { file: S.current, line: cm.getCursor('from').line, top: Math.round(cm.getScrollInfo().top), weights: layout.weights,
      plan: layout.isShown('plan'), tab: document.querySelector('.tabs button[data-tab=comments]').getAttribute('aria-selected') === 'true' && document.querySelector('.tabs button[data-tab=hitl]').getAttribute('aria-selected') === 'false' ? 'comments' : 'other', len: cm.getValue().length,
      theme: document.documentElement.dataset.theme || document.documentElement.className, ground: document.getElementById('grounding-toggle').getAttribute('aria-pressed'),
      bars: document.getElementById('diff-bars').getAttribute('aria-pressed') }; });
  const cnt = (pane) => R2.batches.filter((b) => b.pane === pane).length;
  const rend2 = Object.values(R2.renders);
  console.error('redraws after reload with saved state: ' + JSON.stringify({ planList: cnt('plan list'), commentsList: cnt('comments list'), detail: cnt('detail'),
    editorSwaps: R2.swaps, editorBatches: cnt('editor'), pdfOrder: R2.order, pdfRenders: R2.renders, identicalHeaderWrites: R2.same || [], layoutShift: R2.shift, headerBatches: R2.batches.filter((b) => b.pane === 'header'), shifts: R2.shifts, mid, after, sample: R2.sample }));
  check('redraws (saved state): the plan list, comments list and detail are not redrawn', cnt('plan list') === 0 && cnt('comments list') === 0 && cnt('detail') === 0,
        `${cnt('plan list')} ${cnt('comments list')} ${cnt('detail')}`);
  check('redraws (saved state): the editor swaps once, to the text of the saved file (no second swap), and shows the file at the saved scroll and cursor',
    R2.swaps === 1 && R2.swapped[0] === after.len && after.file === saved.place.file && after.line === mid.line && Math.abs(after.top - saved.place.scroll.top) <= 1, `${R2.swaps} swaps ${JSON.stringify(after)} saved ${JSON.stringify(mid)}`);
  check('redraws (saved state): the first PDF page rendered is the saved page and each page is rendered once',
    R2.order && R2.order[0] === want.last && rend2.length > 0 && Math.max(...rend2) === 1, `order ${JSON.stringify(R2.order)} saved page ${want.last}`);
  check('redraws (saved state): no header text or attribute is rewritten with what it already had', (R2.same || []).length === 0, JSON.stringify(R2.same));
  check('redraws (saved state): no layout shift', R2.shift === 0, `shift ${R2.shift}`);
  check('redraws (saved state): the page shows the saved layout, side tab, toggles and theme',
    !after.plan && after.tab === 'comments' && after.ground === 'false' && after.bars === 'false' && /dark/.test(after.theme) &&
    JSON.stringify(after.weights) === JSON.stringify(saved.layout.weights), JSON.stringify(after));
  // the later sections start from the default state
  await api('POST', { layout: null, place: null, sideTab: null, toggles: null, theme: null, editorFont: null });
  await page.evaluate(() => sessionStorage.removeItem('rd-view-pending'));
  await page.setViewportSize(size0);
  await page.reload();
  await page.waitForSelector('.plan-row');
});

section('defaults', 'the page without the test timings: its real live poll and hover delays', async () => {
  await login({ timing: false });
  const t = await page.evaluate(() => { const r = window.reviewDesk;
    return { timing: r.timing, comment: r.commentMarks.delay, cite: r.citeHover.delay, grounding: r.grounding.delay }; });
  check('defaults: without URL parameters the live poll is 4 s, the build poll 1.5 s, the hover delay 2 s on comments and citations and 1 s on grounding icons',
    t.timing.poll === 4000 && t.timing.buildPoll === 1500 && t.timing.hover === null && t.comment === 2000 && t.cite === 2000 && t.grounding === 1000,
    JSON.stringify(t));
  // the real live poll: a change made on disk to the open file shows at the next poll, 4 s after the one before
  await openHitl();
  const srcPath = path.join(args.source, args.prefix || '', plan.hitlFile), text = fs.readFileSync(srcPath, 'utf8');
  const was = await page.evaluate(() => window.reviewDesk.polls);
  await page.waitForFunction((n) => window.reviewDesk.polls > n, was, { timeout: 10000 });
  const t0 = Date.now(), n0 = await page.evaluate(() => window.reviewDesk.polls);
  fs.writeFileSync(srcPath, text + '% written on disk between two polls\n');
  const shown = await page.waitForFunction(() => /% written on disk between two polls\n?$/.test(window.reviewDesk.cm.getValue()),
    null, { timeout: 10000 }).then(() => Date.now() - t0, () => null);
  const n1 = await page.evaluate(() => window.reviewDesk.polls);
  check('defaults: the 4 s live poll shows a change made on disk in the open editor at the next poll, without a reload',
    shown !== null && shown >= 3000 && shown <= 5000 && n1 - n0 <= 1, JSON.stringify({ shown, polls: n1 - n0 }));
  fs.writeFileSync(srcPath, text);
  await page.waitForFunction((x) => window.reviewDesk.cm.getValue() === x, text, { timeout: 10000 });
  // the real hover delay (the other sections run with the test's): the comment's popover after 2 s, not at 1 s
  const mine = await addComment(plan.clickLine, MINE);
  await answer(mine.id, ANSWER);
  const cmtSel = `.CodeMirror .rd-cmt[data-thread="${mine.id}"]`;
  await page.hover(cmtSel);
  const cmtEarly = await page.waitForTimeout(1000).then(cmtPopShown);
  await page.waitForTimeout(1300);
  const cmtLate = await cmtPopShown();
  const cpop = await page.textContent('#cmt-pop').catch(() => '');
  check('comment marks: holding the pointer on the highlight shows the thread\'s first message and how many follow after 2 s, not at 1 s',
    !cmtEarly && cmtLate && cpop.includes('Is this sentence needed here?') && cpop.includes('+1 more'),
    JSON.stringify({ cmtEarly, cmtLate, text: cpop.slice(0, 160) }));
});

section('diff', 'the diff gutter, change bars and their popovers, the Diff bars and Diff underline toggles', async () => {
  await login();
  await openHitl();
  // diff gutter: the hitl item's base (an older commit of the example) -> a modified line
  // marked in the editor gutter and in the PDF margin; each opens the old text
  if (plan.hitlBase) {
    const markAt = (line) => page.evaluate((l) => {
      const m = (window.reviewDesk.cm.lineInfo(l - 1).gutterMarkers || {})['rd-diff'];
      return m ? m.className : null;
    }, line);
    await page.waitForFunction(() => document.querySelector('.rd-diff-mark'), null, { timeout: 5000 }).catch(() => {});
    const marked = await markAt(plan.hitlLine);
    check('the diff gutter marks the line changed since the hitl item\'s base (blue: modified)', /modified/.test(marked || ''), marked);
    await page.click('.rd-diff-mark.modified');
    const widget = await page.evaluate(() => {
      const v = document.querySelector('.CodeMirror .rd-diff-view');
      return v && { old: v.querySelector('.rd-diff-old').textContent, now: v.querySelector('.rd-diff-new').textContent,
                    base: v.querySelector('.rd-diff-head code').textContent };
    });
    check('clicking the mark opens the old and new lines under the hunk, naming the base',
      !!widget && widget.old.includes('The second paragraph gives the contribution') && !widget.old.includes('paragraph{') &&
      widget.now.includes('\\paragraph{Our contribution.}') && widget.base.startsWith(plan.hitlBase), JSON.stringify(widget));
    const words = await page.evaluate(() => {
      const v = document.querySelector('.CodeMirror .rd-diff-view');
      return { now: [...v.querySelectorAll('.rd-diff-new .rd-diff-word')].map((w) => w.textContent),
               old: v.querySelectorAll('.rd-diff-old .rd-diff-word').length };
    });
    check('the change view marks only the changed words of the modified line with the word class (like VS Code)',
      words.now.length === 1 && words.now[0].trim() === '\\paragraph{Our contribution.}' && words.old === 0, JSON.stringify(words));
    await page.click('.rd-diff-mark.modified');
    const toggled = await page.locator('.CodeMirror .rd-diff-view').count();
    await page.click('.rd-diff-mark.modified');
    await page.keyboard.press('Escape');
    check('a second click on the mark closes it, and so does Esc', toggled === 0 && await page.locator('.CodeMirror .rd-diff-view').count() === 0);
    const bar = `.change-bar.modified[data-file="${plan.hitlFile}"][data-line="${plan.hitlLine}"]`;
    await page.waitForSelector(bar, { timeout: 5000 }).catch(() => {});
    const barPage = await page.evaluate((sel) => { const b = document.querySelector(sel); return b && Number(b.closest('.page').dataset.pageNumber); }, bar);
    check('the PDF shows a change bar in the margin of the changed line', barPage === plan.hitlPage, `p${barPage}`);
    if (barPage && args.project === 'paper') {
      // the bar is where the build's line marks put it (linemarks.py), and that covers exactly the changed
      // line's typeset text: the paragraph before and the one after are outside it
      await page.waitForFunction((n) => document.querySelectorAll(`.page[data-page-number="${n}"] .textLayer span`).length > 0, barPage, { timeout: 30000 }).catch(() => {});
      const exact = await page.evaluate(([sel, words]) => {
        const { diff, pdf } = window.reviewDesk, el = document.querySelector(sel), bar = diff.bars.bars[Number(el.dataset.bar)];
        const p = pdf.pageEl(bar.page).getBoundingClientRect(), box = pdf.pageBox(bar.page), r = el.getBoundingClientRect();
        const mid = (w) => { const s = [...pdf.pageEl(bar.page).querySelectorAll('.textLayer span')].find((x) => x.textContent.includes(w));
          if (!s) return null; const b = s.getBoundingClientRect(); return (b.top + b.bottom) / 2; };
        const inside = words.map((w) => { const m = mid(w); return m === null ? null : m > r.top && m < r.bottom; });
        return { tick: bar.tick, dTop: Math.abs(r.top - (p.top + (box[3] - bar.top) * pdf.scale)),
                 dBottom: Math.abs(r.bottom - (p.top + (box[3] - bar.bottom) * pdf.scale)), inside };
      }, [bar, ['in two sentences', 'second paragraph', 'short on purpose', 'third paragraph']]);
      check('the change bar sits exactly at its lines: from the build\'s line marks, covering the changed line and nothing around it',
        !exact.tick && exact.dTop <= 1 && exact.dBottom <= 1 && JSON.stringify(exact.inside) === '[false,true,true,false]', JSON.stringify(exact));
    }
    if (barPage) {
      await page.click('.rd-diff-mark.modified');
      await page.click(bar);
      const pop = await page.evaluate(() => {
        const p = document.getElementById('change-pop');
        return p.matches(':popover-open') && p.querySelector('.rd-diff-old').textContent;
      });
      await shot('11-diff');
      await page.keyboard.press('Escape');
      const escClosed = !(await page.evaluate(() => document.getElementById('change-pop').matches(':popover-open')));
      await page.click(bar);
      await page.click('#file');         // outside: the editor's file name
      const outClosed = !(await page.evaluate(() => document.getElementById('change-pop').matches(':popover-open')));
      check('clicking the bar opens a popover with the old text; Esc and a click outside close it',
        typeof pop === 'string' && pop.includes('The second paragraph gives the contribution') && escClosed && outClosed, JSON.stringify(pop));
    }
    // the item's base covers only its own lines: with the item moved off the changed line,
    // that line is compared with HEAD (unchanged), so it has no mark and no bar
    const moved = await page.evaluate(async (id) => {
      const { S, diff } = window.reviewDesk;
      const item = S.hitl.items.find((i) => i.id === id);
      const where = item.where;
      item.where = where.map((p) => ({ ...p, lines: [2, 3] }));
      diff.reset();
      await diff.refresh();   // what the reset scheduled, done now: the marks and bars of the new comparison drawn
      const mark = !!(window.reviewDesk.cm.lineInfo(5).gutterMarkers || {})['rd-diff'];
      const bars = document.querySelectorAll('.change-bar').length;
      item.where = where;
      diff.reset();
      return { mark, bars };
    }, plan.hitl);
    check('a hitl item\'s base applies only to its own lines; the rest of the file is compared with HEAD',
      !moved.mark && moved.bars === 0, JSON.stringify(moved));
    // the Show toggles Diff bars and Diff underline (tests/e2e/diff_underline.mjs)
    if (args.project === 'paper') await checkDiffUnderline({ page, context, args, plan, check, settingClick, errors });
  }
});

section('search', 'forward and inverse search, PDF links and the citation card, the PDF text layer', async () => {
  await login();
  await openHitl();
  let s;
  // -- forward search: click a source line -----------------------------------
  const at = await page.evaluate(async (line) => {
    const { cm } = window.reviewDesk;
    cm.scrollIntoView({ line: line - 1, ch: 0 }, 200);
    await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
    const c = cm.charCoords({ line: line - 1, ch: 3 }, 'window');
    return { x: c.left + 2, y: (c.top + c.bottom) / 2 };
  }, plan.clickLine);
  await page.mouse.click(at.x, at.y);
  await page.waitForFunction((l) => (window.reviewDesk.pdf.rects || []).some((r) => r.line === l), plan.clickLine);
  s = await state();
  check('clicking a source line highlights its place in the PDF', s.line === plan.clickLine && s.hl[0] === plan.clickPage && await hlVisible(),
    `line ${s.line} -> p${s.hl[0]}`);

  // a line typed since the build has no line in it: a click on it says so and jumps nowhere (no nearest line)
  const fresh = await page.evaluate(async (line) => {
    const { cm } = window.reviewDesk, end = cm.getLine(line - 1).length;
    window.reviewDesk.keptRects = window.reviewDesk.pdf.rects;   // put back below: the inverse search uses it
    window.reviewDesk.pdf.highlight([]);
    document.getElementById('message').textContent = '';
    cm.replaceRange('\nA line typed after the build.', { line: line - 1, ch: end });
    cm.scrollIntoView({ line, ch: 0 }, 200);
    await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
    const c = cm.charCoords({ line, ch: 3 }, 'window');
    return { x: c.left + 2, y: (c.top + c.bottom) / 2 };
  }, plan.clickLine);
  await page.mouse.click(fresh.x, fresh.y);
  await page.waitForFunction(() => /is not in the last build/.test(document.getElementById('message').textContent), null, { timeout: 5000 }).catch(() => {});
  await idle();
  const freshState = await page.evaluate((line) => {
    const { cm, pdf } = window.reviewDesk, out = { message: document.getElementById('message').textContent, rects: (pdf.rects || []).length };
    cm.replaceRange('', { line: line - 1, ch: cm.getLine(line - 1).length }, { line, ch: cm.getLine(line).length });
    out.restored = !window.reviewDesk.S.docs.get(window.reviewDesk.S.current).dirty;
    pdf.highlight(window.reviewDesk.keptRects);
    return out;
  }, plan.clickLine);
  check('a line not in the last build: a click on it says so and highlights nothing in the PDF',
    /is not in the last build/.test(freshState.message) && freshState.rects === 0 && freshState.restored, JSON.stringify(freshState));

  // -- inverse search: double-click the PDF -------------------------------------
  const box = await hlBox();
  const target = { x: box.left + box.width / 2, y: box.top + box.height / 2 };
  await page.evaluate((f) => window.reviewDesk.openFile(f), plan.otherFile);
  await page.waitForFunction((f) => window.reviewDesk.S.current === f, plan.otherFile);
  await page.mouse.dblclick(target.x, target.y);
  await page.waitForFunction((f) => window.reviewDesk.S.current === f, plan.hitlFile);
  s = await state();
  check('double-click in the PDF opens the source line', s.file === plan.hitlFile && s.line === plan.clickLine, `${s.file}:${s.line}`);
  await page.evaluate((f) => window.reviewDesk.openFile(f), plan.otherFile);
  await page.waitForFunction((f) => window.reviewDesk.S.current === f, plan.otherFile);
  await page.keyboard.down('Control');
  await page.mouse.click(target.x, target.y);
  await page.keyboard.up('Control');
  await page.waitForFunction((f) => window.reviewDesk.S.current === f, plan.hitlFile);
  check('ctrl-click in the PDF opens the source line', (await state()).line === plan.clickLine);

  // -- links in the PDF (hyperref): \ref and \cite jump to their target ----------
  if (plan.links) {
    for (const [kind, dest] of [['\\ref', plan.links.ref], ['\\cite', plan.links.cite]]) {
      await page.evaluate(() => window.reviewDesk.pdf.scrollTo(1));
      await page.waitForSelector(`.page[data-page-number="1"] .linkAnnotation > a[href="#${dest}"]`, { timeout: 30000 });
      if (kind === '\\ref') {
        await page.hover(`.page[data-page-number="1"] .linkAnnotation > a[href="#${dest}"]`);
        const look = await page.$eval(`.page[data-page-number="1"] .linkAnnotation > a[href="#${dest}"]`, (e) => ({ cursor: getComputedStyle(e).cursor, outline: getComputedStyle(e).outlineStyle }));
        check('a hidelinks link shows a pointer and an outline on hover', look.cursor === 'pointer' && look.outline === 'solid', JSON.stringify(look));
      }
      await page.click(`.page[data-page-number="1"] .linkAnnotation > a[href="#${dest}"]`);
      await page.waitForFunction((p) => window.reviewDesk.pdf.currentPage() === p, plan.links.page, { timeout: 5000 }).catch(() => {});
      const now = await page.evaluate(() => window.reviewDesk.pdf.currentPage());
      check(`clicking a ${kind} link in the PDF scrolls to its target page`, now === plan.links.page, `${dest} -> p${now}`);
    }
    // the citation hover card: the pointer held on a \cite link for the hover delay (2 s; here the
    // test's, the section "defaults" has the real one) shows the cited work from the bibliography
    await page.evaluate(() => window.reviewDesk.pdf.scrollTo(1));
    const cite = `.page[data-page-number="1"] .linkAnnotation > a[href="#${plan.links.cite}"]`;
    await page.waitForSelector(cite, { timeout: 30000 });
    await page.hover(cite);
    const early = await page.evaluate(() => !document.getElementById('cite-card').hidden);
    const card = await page.waitForFunction(() => { const c = document.getElementById('cite-card'); return !c.hidden && c.textContent; },
      null, { timeout: 4000 }).then((x) => x.jsonValue(), () => null);
    const title = await page.$eval(cite, (a) => a.getAttribute('title'));
    check('holding the pointer on a citation for the hover delay shows the cited work (not at once), without the PDF pane\'s hint',
      !early && typeof card === 'string' && card.includes('Literate programming') && title === '', JSON.stringify({ early, card, title }));
    await page.mouse.move(5, 5);
  }

  // -- text layer: drag selects and copies text; a single click is not inverse search --
  if (plan.select) {
    // the window box of the first text-layer span on page n that contains `text`
    const spanBox = (n, text) => page.evaluate(([n, text]) => {
      const span = [...document.querySelectorAll(`.page[data-page-number="${n}"] .textLayer span`)].find((e) => e.textContent.includes(text));
      if (!span) return null;
      span.scrollIntoView({ block: 'center' });
      const r = span.getBoundingClientRect();
      return { left: r.left, right: r.right, y: (r.top + r.bottom) / 2 };
    }, [n, text]);
    const drag = async (a, b) => {
      await page.evaluate(() => window.getSelection().removeAllRanges());
      await page.mouse.move(a.x, a.y);
      await page.mouse.down();
      await page.mouse.move((a.x + b.x) / 2, (a.y + b.y) / 2, { steps: 4 });
      await page.mouse.move(b.x, b.y, { steps: 4 });
      await page.mouse.up();
      return page.evaluate(() => window.getSelection().toString());
    };
    const dragLine = async (label) => {
      await page.waitForSelector(`.page[data-page-number="${plan.select.page}"] .textLayer span`, { timeout: 30000 });
      const sp = await spanBox(plan.select.page, plan.select.word);
      const got = sp ? await drag({ x: sp.left + 1, y: sp.y }, { x: sp.right - 1, y: sp.y }) : '';
      check(`a drag over a line in the PDF selects its text${label}`, got.includes(plan.select.word), JSON.stringify(got.slice(0, 60)));
    };
    await page.evaluate((n) => window.reviewDesk.pdf.scrollTo(n), plan.select.page);
    await dragLine('');
    // Ctrl+C. A synthetic key press in headless Chromium runs no editing command, so there the key
    // goes in over CDP with the "copy" command it maps to; the clipboard is then read back.
    await page.evaluate(() => { window.keySwallowed = null;
      window.addEventListener('keydown', (e) => { if (e.key === 'c') window.keySwallowed = e.defaultPrevented; }); });
    if (args.browser === 'chromium' || !args.browser) {
      await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: args.base });
      const cdp = await context.newCDPSession(page);
      for (const type of ['keyDown', 'keyUp']) {
        await cdp.send('Input.dispatchKeyEvent', { type, modifiers: 2, key: 'c', code: 'KeyC', windowsVirtualKeyCode: 67,
                                                   commands: type === 'keyDown' ? ['copy'] : [] });
      }
    } else {
      await page.keyboard.press('Control+c');
    }
    const swallowed = await page.evaluate(() => window.keySwallowed);
    const copied = await page.evaluate(() => navigator.clipboard.readText().catch((e) => 'unreadable: ' + e));
    check('Ctrl+C copies the PDF selection', swallowed === false && copied.includes(plan.select.word), `${swallowed} ${JSON.stringify(copied)}`);
    const [l1, l2] = plan.select.lines;
    const a1 = await spanBox(plan.select.page, l1), a2 = await spanBox(plan.select.page, l2);
    const across = a1 && a2 ? await drag({ x: a1.left + 1, y: a1.y }, { x: a2.right - 1, y: a2.y }) : '';
    check('a drag across lines selects text on both lines', across.includes(l1) && across.includes(l2), JSON.stringify(across.slice(0, 80)));
    // a single click on the text selects nothing and leaves the source where it is
    await page.evaluate((f) => window.reviewDesk.openFile(f), plan.otherFile);
    await page.waitForFunction((f) => window.reviewDesk.S.current === f, plan.otherFile);
    const sp = await spanBox(plan.select.page, plan.select.word);
    await page.mouse.click(sp.left + 2, sp.y);
    await idle();
    check('a single click on PDF text does not jump to the source', (await state()).file === plan.otherFile);
    await page.mouse.dblclick(sp.left + 2, sp.y);
    await page.waitForFunction((f) => window.reviewDesk.S.current !== f, plan.otherFile, { timeout: 5000 }).catch(() => {});
    s = await state();
    check('a double-click on PDF text jumps to its source line', s.file === plan.hitlFile && s.line === plan.select.line, `${s.file}:${s.line}`);
    // still selectable when zoomed in, with Dim on; links still on top of the text
    await page.click('#pdf-dim');
    await page.evaluate(() => window.reviewDesk.pdf.zoom(1.6));
    await page.waitForFunction((n) => { const v = window.reviewDesk.pdf.viewer.getPageView(n - 1);
      return v.renderingState === 3 && v.textLayer && v.textLayer.renderingDone; }, plan.select.page, { timeout: 30000 });
    await dragLine(' (zoomed in, Dim on)');
    if (plan.links) {
      const top = await page.evaluate((dest) => {
        const a = document.querySelector(`.page[data-page-number="1"] .linkAnnotation > a[href="#${dest}"]`);
        a.scrollIntoView({ block: 'center' });
        const r = a.getBoundingClientRect();
        const hit = document.elementFromPoint((r.left + r.right) / 2, (r.top + r.bottom) / 2);
        return hit === a;
      }, plan.links.ref);
      check('a link stays on top of the text layer', top);
    }
    await page.evaluate(() => window.reviewDesk.pdf.fit());
    await page.click('#pdf-dim');
    await page.evaluate(() => window.getSelection().removeAllRanges());
  }
});

section('requests', 'a source comment with @claude: its request chip queued, claimed, its steps and Details, answered; the reply box', async () => {
  await login();
  await openHitl();
  // -- comment on a source range, with @claude ---------------------------------
  await page.evaluate((line) => {
    const { cm } = window.reviewDesk;
    cm.focus();   // selection comment: the icon shows for a selection the reader makes (editor focused)
    cm.setSelection({ line: line - 1, ch: 0 }, { line: line - 1, ch: cm.getLine(line - 1).length });
  }, plan.clickLine);
  const quoted = (await state()).lineText;
  // selection comment: a small icon just above the selection's end opens the composer
  await page.waitForSelector('.sel-comment:not([hidden])', { timeout: 3000 }).catch(() => {});
  const selIcon = await page.evaluate(() => {
    const { cm } = window.reviewDesk, b = document.querySelector('.sel-comment');
    const end = cm.cursorCoords(cm.getCursor('to'), 'window'), r = b.getBoundingClientRect();
    return { shown: !b.hidden, label: b.getAttribute('aria-label'), above: r.bottom <= end.top + 1 && end.top - r.bottom < 12,
             near: Math.abs((r.left + r.right) / 2 - end.left) < 20, focusable: b.tabIndex >= 0,
             buttons: document.querySelectorAll('#comment-source, #comment-pdf').length };
  });
  check('selection comment: selecting source text shows a focusable comment icon just above the selection\'s end (no Comment buttons)',
    selIcon.shown && selIcon.above && selIcon.near && selIcon.focusable && /Ctrl\+Alt\+M/.test(selIcon.label) && selIcon.buttons === 0, JSON.stringify(selIcon));
  await page.keyboard.press('Escape');
  const escHidden = await page.evaluate(() => document.querySelector('.sel-comment').hidden);
  await page.evaluate((line) => { const { cm } = window.reviewDesk; cm.setCursor({ line: line - 1, ch: 0 });
    cm.setSelection({ line: line - 1, ch: 0 }, { line: line - 1, ch: cm.getLine(line - 1).length }); }, plan.clickLine);
  await page.waitForSelector('.sel-comment:not([hidden])', { timeout: 3000 }).catch(() => {});
  await page.click('.sel-comment');
  await composed();
  check('selection comment: Esc hides the icon; a click on it opens the composer on the selected lines and hides it',
    escHidden && await page.evaluate(() => document.activeElement === document.querySelector('#detail form.new-comment textarea') &&
      document.querySelector('.sel-comment').hidden));
  // hiding the pane that holds the selection takes the selection icons with it
  const iconsShown = () => page.evaluate(() => [...document.querySelectorAll('.sel-comment')].filter((b) => !b.hidden).length);
  const panesBefore = await page.evaluate(() => [...window.reviewDesk.layout.visible]);
  await page.evaluate((line) => { const { cm, layout } = window.reviewDesk; layout.show('editor'); layout.show('pdf'); cm.focus();
    cm.setSelection({ line: line - 1, ch: 0 }, { line: line - 1, ch: cm.getLine(line - 1).length }); }, plan.clickLine);
  await page.waitForSelector('.sel-comment:not([hidden])', { timeout: 3000 }).catch(() => {});
  const edBefore = await iconsShown();
  await page.click('.pane-close[data-pane="editor"]');
  const edAfter = await iconsShown();
  await page.evaluate((v) => window.reviewDesk.layout.set(v), panesBefore);
  check('selection comment: with the editor and PDF open, hiding the editor hides the icons of an editor selection',
    edBefore === 2 && edAfter === 0, JSON.stringify([edBefore, edAfter]));
  await page.evaluate((line) => { const { cm } = window.reviewDesk; cm.focus();
    cm.setSelection({ line: line - 1, ch: 0 }, { line: line - 1, ch: cm.getLine(line - 1).length }); }, plan.clickLine);
  await page.waitForSelector('.sel-comment:not([hidden])', { timeout: 3000 }).catch(() => {});
  await page.click('.sel-comment');
  await composed();
  await page.fill('#detail form.new-comment textarea', 'Is this sentence needed here? @claude what does the plan say?');
  await page.click('#detail form.composer button[type=submit]');
  await page.waitForSelector('#detail .thread');
  await page.waitForSelector('.CodeMirror .rd-cmt', { timeout: 5000 }).catch(() => {});   // (its mark comes by ajax)
  check('source comment shows as a thread with the session author',
    (await page.textContent('#detail .thread .msg-head b')) === args.user && (await page.locator('.CodeMirror .rd-cmt').count()) >= 1);
  const threads = JSON.parse(execFileSync(cli, ['--data', args.data, 'comments', 'list', args.project, '--json']).toString());
  const mine = threads.find((t) => t.anchor.type === 'source' && t.messages[0].text.startsWith('Is this sentence'));
  check('stored anchor has file, line and the quoted text',
    mine && mine.anchor.file === plan.hitlFile && mine.anchor.line === plan.clickLine && mine.anchor.quote === quoted.trim(),
    mine && `${mine.anchor.file}:${mine.anchor.line} "${mine.anchor.quote.slice(0, 40)}..."`);

  // -- request state: queued, then claimed from the CLI (the page polls), then answered --
  // a comment's one colour rule: yellow, blue only while Claude works on it (app.css --cmt, --cmt-working)
  const cmtColours = (id) => page.evaluate((id) => {
    const rgb = (css) => { const e = document.createElement('i'); e.style.color = css; document.body.append(e); const c = getComputedStyle(e).color; e.remove(); return c; };
    const mark = document.querySelector(`.CodeMirror .rd-cmt[data-thread="${id}"]`), chip = document.querySelector(`.thread-row[data-id="${id}"] .chip.note`);
    const line = mark && getComputedStyle(mark).boxShadow.match(/rgba?\([^)]*\)/);
    return { line: line && line[0], chip: chip && getComputedStyle(chip).color, active: !!mark && mark.classList.contains('active'),
             yellow: [rgb('var(--cmt)'), rgb('var(--cmt-fg)')], blue: [rgb('var(--cmt-working)'), rgb('var(--cmt-working-fg)')] };
  }, id);
  const queuedCol = await cmtColours(mine.id);
  check('comment colour: a new comment (request only queued) is yellow in the editor underline, also when selected, and has no count chip (nothing unread)',
    queuedCol.line === queuedCol.yellow[0] && queuedCol.chip === null, JSON.stringify(queuedCol));
  await page.waitForSelector('#detail .request-chip.queued', { timeout: 5000 }).catch(() => {});
  check('request chip: a new @claude comment shows "queued — waiting for Claude" in the thread',
    (await page.textContent('#detail .request-chip.queued').catch(() => '')).includes('queued — waiting for Claude'));
  execFileSync(cli, ['--data', args.data, 'queue', 'claim', args.project, mine.id, 'reading the plan']);
  await page.waitForSelector('#detail .request-chip.working', { timeout: 15000 }).catch(() => {});
  check('request chip: after `queue claim` the page shows the note and a labelled spinner, no "Claude is working" text, without reload',
    (await page.textContent('#detail .request-chip.working').catch(() => '')).includes('reading the plan') &&
    (await page.locator('#detail .request-chip.working .spinner[aria-label="Claude is working"]').count()) === 1 &&
    !(await page.textContent('#detail .request-chip.working')).includes('Claude is working') &&
    (await page.textContent('#detail .request-chip.working')).includes('reading the plan') &&
    (await page.locator('#detail .request-chip.working .spinner').count()) === 1);
  await page.waitForFunction((id) => document.querySelector(`.CodeMirror .rd-cmt.working[data-thread="${id}"]`) && document.querySelector(`.thread-row[data-id="${id}"] .chip.note.working`), mine.id, { timeout: 15000 }).catch(() => {});
  const workingCol = await cmtColours(mine.id);
  check('comment colour: while Claude works on the thread, the editor underline (selected or not) and the list chip are blue',
    workingCol.line === workingCol.blue[0] && workingCol.chip === workingCol.blue[1], JSON.stringify(workingCol));
  // the session's latest step (what the agent records as it streams, store.step) shows under the line,
  // with its age ticking, and a later step replaces it without reload
  const step = (text) => stepOf(mine.id, text);
  const stepText = () => page.textContent('#detail .request-chip.working .request-step-text').catch(() => '');
  step('List the chapter files');
  await page.waitForFunction(() => (document.querySelector('#detail .request-step-text') || {}).textContent === 'List the chapter files',
    null, { timeout: 15000 }).catch(() => {});
  const firstAgo = await page.textContent('#detail .request-step-ago').catch(() => '');
  await page.waitForFunction((a) => { const el = document.querySelector('#detail .request-step-ago'); return el && el.textContent !== a; },
    firstAgo, { timeout: 5000 }).catch(() => {});
  const laterAgo = await page.textContent('#detail .request-step-ago').catch(() => '');
  check('request chip: the session\'s latest step shows under "Claude is working…" with how long ago it started, ticking',
    await stepText() === 'List the chapter files' && /^\d+ s ago$/.test(firstAgo) && /^\d+ s ago$/.test(laterAgo) &&
    parseInt(laterAgo, 10) > parseInt(firstAgo, 10), `${firstAgo} -> ${laterAgo}`);
  step('Reading chapters/x.tex');
  await page.waitForFunction(() => (document.querySelector('#detail .request-step-text') || {}).textContent === 'Reading chapters/x.tex',
    null, { timeout: 15000 }).catch(() => {});
  check('request chip: a later step replaces the shown one without reload', await stepText() === 'Reading chapters/x.tex');
  // the polls while Claude works (new steps; plan files written on disk, which reread the plan) keep the
  // detail panel's scroll position, with the pointer resting on the chip
  {
    await page.evaluate(() => { const d = document.getElementById('detail'); d.style.flex = '0 0 140px';
      const c = d.querySelector('.request-chip'); d.scrollTop += c.getBoundingClientRect().top - d.getBoundingClientRect().top - 40; });
    const chipBox = await page.locator('#detail .request-chip').boundingBox();
    await page.mouse.move(chipBox.x + 10, chipBox.y + chipBox.height / 2);
    const scrollOf = () => page.evaluate(() => document.getElementById('detail').scrollTop);
    const top = await scrollOf();
    const planFile = path.join(path.dirname(args.data), path.basename(args.data) + '-plans', args.project, plan.node + '.md');
    const planText = fs.existsSync(planFile) ? fs.readFileSync(planFile, 'utf8') : null;
    const moved = [];
    for (const [i, text] of ['Search the related work', 'Edit sections/related.tex'].entries()) {
      step(text);
      const rewritten = !!planText && /^note: .*$/m.test(planText);
      if (rewritten) fs.writeFileSync(planFile, planText.replace(/^note: .*$/m, `note: e2e scroll check ${i}`));
      await page.waitForFunction((x) => (document.querySelector('#detail .request-step-text') || {}).textContent === x, text, { timeout: 15000 }).catch(() => {});
      if (rewritten) await page.waitForFunction(([id, n]) => ((window.reviewDesk.S.plan.nodes[id] || {}).note || '').includes(n),   // the plan read again
        [plan.node, `e2e scroll check ${i}`], { timeout: 15000 }).catch(() => {});
      await livePolls();   // a further poll
      moved.push(await scrollOf());
    }
    const planReread = await page.evaluate((id) => /e2e scroll check 1/.test((window.reviewDesk.S.plan.nodes[id] || {}).note || ''), plan.node);
    if (planText !== null) fs.writeFileSync(planFile, planText);
    check('request chip: polls with a changing step and plan files changed on disk keep the detail panel\'s scroll position (pointer on the chip)',
      top > 0 && moved.every((y) => y === top) && await stepText() === 'Edit sections/related.tex' && (planText === null || planReread),
      JSON.stringify({ top, moved, planReread }));
    await page.evaluate(() => { document.getElementById('detail').style.flex = ''; });
  }
  // Details: the session's recent steps, newest first with their times, fetched while open; a new step
  // joins the list in place (the thread not redrawn, the scroll kept); Hide details closes it
  {
    const chipSel = `#detail .thread[data-thread="${mine.id}"] .request-chip`;
    // the plan file put back above is read again first (a plan change redraws the panel, as it should)
    await page.waitForFunction((id) => !/e2e scroll check/.test((window.reviewDesk.S.plan.nodes[id] || {}).note || ''),
      plan.node, { timeout: 15000 }).catch(() => {});
    await page.click(`${chipSel} .request-details`);
    await page.waitForSelector(`${chipSel} .request-activity li`, { timeout: 10000 }).catch(() => {});
    const items = () => page.evaluate((sel) => [...document.querySelectorAll(`${sel} .request-activity li`)].map((li) =>
      [li.textContent.includes('Invalid Date') ? 'Invalid Date' : li.querySelector('span').textContent,
        !!(li.querySelector('time') && li.querySelector('time').getAttribute('datetime')) && !isNaN(new Date(li.querySelector('time').textContent.length ? li.querySelector('time').getAttribute('datetime') : ''))]), chipSel);
    const opened = await items();
    const expanded = await page.getAttribute(`${chipSel} .request-details`, 'aria-expanded').catch(() => null);
    await page.evaluate(() => { const d = document.getElementById('detail'); d.style.flex = '0 0 140px';
      const c = d.querySelector('.request-chip'); d.scrollTop += c.getBoundingClientRect().top - d.getBoundingClientRect().top - 40;
      d.querySelector('.thread').dataset.e2eKept = '1'; });
    const scrollOf = () => page.evaluate(() => document.getElementById('detail').scrollTop);
    const top = await scrollOf();
    step('Check the citation');
    await page.waitForFunction((sel) => { const li = document.querySelector(`${sel} .request-activity li span`);
      return li && li.textContent === 'Check the citation'; }, chipSel, { timeout: 15000 }).catch(() => {});
    const after = { list: await items(), top: await scrollOf(), stepLines: await shownCount(`${chipSel} .request-step`),
      kept: await page.evaluate(() => (document.querySelector('#detail .thread') || { dataset: {} }).dataset.e2eKept === '1') };
    // a scrolled Details list keeps the steps in view when a newer step comes on top (the redraw it causes)
    for (let i = 1; i <= 12; i++) step(`Filler step ${i}`);
    const firstIs = (text) => page.waitForFunction(([sel, t]) => { const li = document.querySelector(`${sel} .request-activity li span`);
      return li && li.textContent === t; }, [chipSel, text], { timeout: 15000 }).catch(() => {});
    await firstIs('Filler step 12');
    const inView = () => page.evaluate((sel) => { const list = document.querySelector(`${sel} .request-activity`);
      const top = list.getBoundingClientRect().top;
      const li = [...list.querySelectorAll('li')].find((x) => x.getBoundingClientRect().top >= top - 1);
      return { scroll: list.scrollTop, text: li ? li.querySelector('span').textContent : null, at: li ? Math.round(li.getBoundingClientRect().top - top) : null }; }, chipSel);
    await page.evaluate((sel) => { const list = document.querySelector(`${sel} .request-activity`); list.scrollTop = Math.min(60, list.scrollHeight - list.clientHeight); }, chipSel);
    const scrolled = await inView();
    step('Newest step');
    await firstIs('Newest step');
    const later = await inView();
    check('a scrolled Details list stays on the steps in view when a newer step arrives and the list is redrawn',
      scrolled.scroll > 0 && later.scroll > scrolled.scroll && later.text === scrolled.text && Math.abs(later.at - scrolled.at) <= 1,
      JSON.stringify({ scrolled, later }));
    await page.click(`${chipSel} .request-details`);
    const closed = { lists: await shownCount(`${chipSel} .request-activity`),
      expanded: await page.getAttribute(`${chipSel} .request-details`, 'aria-expanded').catch(() => null),
      label: await page.textContent(`${chipSel} .request-details`).catch(() => ''), step: await stepText() };
    await page.evaluate(() => { document.getElementById('detail').style.flex = ''; });
    // (a step it cannot read, such as a time it cannot parse: the server draws no time for it, test_render.py)
    const want = ['Edit sections/related.tex', 'Search the related work', 'Reading chapters/x.tex', 'List the chapter files'];
    check('request chip: Details lists the session\'s steps newest first with their times; a new step joins the list without redrawing the thread (scroll kept); while open, the one-line step gives way to the list (its newest step in full); Hide details closes it and brings the line back',
      expanded === 'true' && JSON.stringify(opened.map((x) => x[0])) === JSON.stringify(want) && opened.every((x) => x[1]) &&
      JSON.stringify(after.list.map((x) => x[0])) === JSON.stringify(['Check the citation', ...want]) &&
      top > 0 && after.top === top && after.kept && after.stepLines === 0 &&
      closed.lists === 0 && closed.expanded === 'false' && closed.label === 'Details' && closed.step === 'Newest step' &&
      !after.list.some((x) => /Invalid Date/.test(x[0])),
      JSON.stringify({ expanded, opened, top, after, closed }));
  }
  // -- answer from the CLI as Claude while a reply is being typed: the page shows it with the box still
  // in use (no click, no focus change), its text, focus and caret kept --
  const replyBox = `#detail .thread[data-thread="${mine.id}"] textarea`;
  await page.click(replyBox);
  await page.keyboard.type('half a reply');
  for (let i = 0; i < 3; i++) await page.keyboard.press('ArrowLeft');   // the caret inside the text
  execFileSync(cli, ['--data', args.data, 'queue', 'answer', args.project, mine.id, 'Test answer posted by the CLI as Claude.']);
  const shown = await page.waitForSelector('#detail .msg.claude', { timeout: 15000 }).then(() => true, () => false);
  const typing = await page.evaluate((sel) => ({ focus: document.activeElement === document.querySelector(sel),
    caret: document.activeElement.selectionStart, chips: document.querySelectorAll('#detail .request-chip').length }), replyBox);
  await page.keyboard.type('X');
  typing.author = await page.textContent('#detail .msg.claude .msg-head b').catch(() => '');
  typing.text = await page.inputValue(replyBox).catch(() => '');
  check('the CLI answer appears in the thread as Claude, and the request chip is gone, while the reply box is being typed in (its text, focus and caret kept)',
    shown && typing.author === 'Claude' && typing.chips === 0 && typing.focus && typing.caret === 9 && typing.text === 'half a reXply',
    JSON.stringify(typing));
  await page.fill(replyBox, '');
  // -- Ctrl+Enter in the reply box sends, as Reply does; plain Enter is a newline, an empty box sends nothing --
  const msgCount = () => page.locator(`#detail .thread[data-thread="${mine.id}"] .msg`).count();
  const before = await msgCount();
  await page.click(replyBox);
  await page.keyboard.press('Control+Enter');   // empty: nothing sent
  await page.keyboard.type('Sent by Ctrl+Enter.');
  await page.keyboard.press('Enter');
  await page.keyboard.type('Second line.');
  const typed = [await page.inputValue(replyBox), await msgCount()];
  await page.keyboard.press('Control+Enter');
  await page.waitForFunction(([id, x]) => [...document.querySelectorAll(`#detail .thread[data-thread="${id}"] .msg-text`)].some((e) => e.textContent === x),
    [mine.id, 'Sent by Ctrl+Enter.\nSecond line.'], { timeout: 5000 }).catch(() => {});
  const sent = [await msgCount(), await page.inputValue(replyBox)];
  check('reply box: Ctrl+Enter posts the reply to the thread and clears the box; plain Enter inserts a newline; empty sends nothing',
    typed[0] === 'Sent by Ctrl+Enter.\nSecond line.' && typed[1] === before && sent[0] === before + 1 && sent[1] === '',
    JSON.stringify([before, typed, sent]));
  // -- a reply with @claude sent by Ctrl+Enter leaves the caret in the empty reply box; the page then sits idle
  // (no click, no focus change) while Claude works and answers: the answer replaces "Claude is working…" --
  {
    await page.keyboard.type('@claude and the next paragraph?');
    await page.keyboard.press('Control+Enter');
    await page.waitForSelector('#detail .request-chip.queued', { timeout: 10000 }).catch(() => {});
    execFileSync(cli, ['--data', args.data, 'queue', 'claim', args.project, mine.id, 'reading the plan']);
    const working = await page.waitForSelector('#detail .request-chip.working', { timeout: 15000 }).then(() => true, () => false);
    const idleText = 'Second answer, written while the page sat idle.';
    execFileSync(cli, ['--data', args.data, 'queue', 'answer', args.project, mine.id, idleText]);
    const replaced = await page.waitForFunction((x) => !document.querySelector('#detail .request-chip') &&
      [...document.querySelectorAll('#detail .msg.claude .msg-text')].some((e) => e.textContent === x), idleText, { timeout: 15000 })
      .then(() => true, () => false);
    const still = await page.evaluate((sel) => document.activeElement === document.querySelector(sel), replyBox);
    check('an @claude reply sent by Ctrl+Enter (the caret left in the reply box): Claude\'s answer, written while the page sits idle, replaces "Claude is working…" without a click or focus change',
      working && replaced && still, JSON.stringify({ working, replaced, still }));
  }
  await page.evaluate(() => document.activeElement.blur());
  await shot('4-source-comment-claude');
});

section('marks', 'comment highlights, resolved glyphs and PDF pins, their popovers and the Comments toggle', async () => {
  await login();
  await openHitl();
  const mine = await addComment(plan.clickLine, MINE);
  await answer(mine.id, ANSWER);
  // -- comment marks in the editor: light blue highlight, hover popover, click opens; resolved: grey comment glyph --
  const cmtSel = `.CodeMirror .rd-cmt[data-thread="${mine.id}"]`;
  await page.click('.CodeMirror-line >> nth=0', { position: { x: 2, y: 2 } });   // the new comment is selected: idle it
  const hl = await page.evaluate(([sel, quote]) => {
    const els = [...document.querySelectorAll(sel)];
    const probe = document.createElement('span'); probe.style.backgroundColor = 'var(--cmt-bg)'; document.body.append(probe);
    const want = getComputedStyle(probe).backgroundColor; probe.remove();
    return { n: els.length, text: els.map((e) => e.textContent).join(''), blue: !!els.length && getComputedStyle(els[0]).backgroundColor === want,
             want, dots: document.querySelectorAll('.rd-dot, .CodeMirror-gutter.rd-comments').length, quote };
  }, [cmtSel, mine.anchor.quote]);
  check('comment marks: the commented text has a light blue highlight (no gutter circle)',
    hl.n >= 1 && hl.blue && hl.text.trim() === hl.quote && hl.dots === 0, JSON.stringify(hl));
  // the hover delay is the test's here; the section "defaults" checks the real 2 s
  await page.hover(cmtSel);
  const cmtEarly = await cmtPopShown();
  const cmtLate = await page.waitForSelector('#cmt-pop:not([hidden])', { timeout: 4000 }).then(() => true, () => false);
  const cpop = await page.textContent('#cmt-pop').catch(() => '');
  check('comment marks: holding the pointer on the highlight shows the thread\'s first message and how many follow after the hover delay, not at once',
    !cmtEarly && cmtLate && cpop.includes('Is this sentence needed here?') && cpop.includes('+1 more'),
    JSON.stringify({ cmtEarly, cmtLate, text: cpop.slice(0, 160) }));
  await page.evaluate(() => { window.reviewDesk.S.selected = null; window.reviewDesk.cm.setCursor({ line: 0, ch: 0 }); });
  await page.click(cmtSel);
  await page.waitForFunction((id) => (window.reviewDesk.S.selected || {}).id === id, mine.id, { timeout: 3000 }).catch(() => {});
  check('comment marks: a click on the highlight opens the thread in the sidebar',
    await page.evaluate((id) => (window.reviewDesk.S.selected || {}).id === id && !!document.querySelector(`#detail .thread[data-thread="${id}"]`), mine.id));
  // the selected comment's highlight keeps its state's hue (yellow, blue while Claude works), stronger, as its PDF pin; a click elsewhere in the editor idles it
  const cmtOn = await page.$eval(cmtSel, (el) => el.classList.contains('active')).catch(() => null);
  await page.click('.CodeMirror-line >> nth=0', { position: { x: 2, y: 2 } });
  const cmtOff = await page.$eval(cmtSel, (el) => el.classList.contains('active')).catch(() => null);
  check('comment marks: a click selects the highlight (accent, as the PDF pin); a click elsewhere in the editor idles it',
    cmtOn === true && cmtOff === false, JSON.stringify({ cmtOn, cmtOff }));
  await page.click(`#detail .thread[data-thread="${mine.id}"] button:has-text("Resolve")`);
  const iconSel = `.CodeMirror .rd-cmt-icon[data-thread="${mine.id}"]`;
  await page.waitForSelector(iconSel, { timeout: 5000 }).catch(() => {});
  const greyWant = await tokenColor('--dot-resolved');
  const res = await page.evaluate(([sel, hlSel]) => {
    const el = document.querySelector(sel), glyph = (x) => x && [...x.querySelectorAll('svg path')].map((p) => p.getAttribute('d')).join('|');
    return el && { hl: document.querySelectorAll(hlSel).length, color: getComputedStyle(el).color, shown: !!el.offsetParent,
      sameGlyph: !!glyph(el) && glyph(el) === glyph(document.querySelector('.sel-comment')),
      statusIcon: !!el.closest('.status-mark') || el.classList.contains('status-mark') };
  }, [iconSel, cmtSel]);
  check('comment marks: a resolved comment loses its highlight and shows the selection-comment glyph, greyed (no status icon)',
    res && res.hl === 0 && res.color === greyWant && res.shown && res.sameGlyph && !res.statusIcon, JSON.stringify([res, greyWant]));
  await page.evaluate(() => { window.reviewDesk.S.selected = null; window.reviewDesk.cm.setCursor({ line: 0, ch: 0 }); });
  await page.hover(iconSel);
  await page.waitForSelector('#cmt-pop:not([hidden])', { timeout: 4000 }).catch(() => {});   // after the hover delay
  const rpop = await page.textContent('#cmt-pop').catch(() => '');
  await page.click(iconSel);
  await page.waitForFunction((id) => (window.reviewDesk.S.selected || {}).id === id, mine.id, { timeout: 3000 }).catch(() => {});
  check('comment marks: the resolved glyph shows the thread on hover and opens it on click',
    rpop.includes('Is this sentence needed here?') && /Resolved/.test(rpop) &&
    await page.evaluate((id) => (window.reviewDesk.S.selected || {}).id === id, mine.id), rpop.slice(0, 120));
  // selected, the resolved glyph turns the accent blue as its pin does, and its row in the comments list (open only
  // off) is highlighted and scrolled into view
  await page.click('button[data-tab="comments"]').catch(() => {});
  await page.evaluate(() => { const b = document.getElementById('open-only'); if (b.checked) b.click(); });
  const rsel = mine.id;
  await page.evaluate(() => {   // a short list with room above the row: the row must be scrolled to
    const list = document.getElementById('comments-pane');
    list.style.cssText = 'flex: none; height: 24px; padding-top: 400px; overflow: auto'; list.scrollTop = 0;
  });
  await page.evaluate(() => { window.reviewDesk.S.selected = null; });
  await page.click(iconSel);
  await page.waitForTimeout(300);
  const rlook = await page.evaluate(([sel, id]) => {
    const row = document.querySelector(`#comments-list .thread-row[data-id="${id}"]`), list = document.getElementById('comments-pane');
    const r = row && row.getBoundingClientRect(), l = list.getBoundingClientRect();
    const ic = document.querySelector(sel);
    return { color: getComputedStyle(ic).color, glow: ic.classList.contains('active') && getComputedStyle(ic).filter !== 'none', row: !!row, selected: !!row && row.classList.contains('selected'),
             visible: !!r && r.top >= l.top - 1 && r.bottom <= l.bottom + 1 };
  }, [iconSel, rsel]);
  const whiteNow = await tokenColor('--cmt-resolved-active');
  const greyNow = await tokenColor('--dot-resolved');
  const unselColor = await page.evaluate((sel) => { const ic = document.querySelector(sel), had = ic.classList.contains('active'); ic.classList.remove('active'); const c = getComputedStyle(ic).color; if (had) ic.classList.add('active'); return c; }, iconSel);
  check('a selected resolved comment: its glyph is white (grey when not selected) and glows (.active), its comments-list row is highlighted and in view',
    rlook.color === whiteNow && whiteNow !== greyNow && unselColor === greyNow && rlook.glow && rlook.row && rlook.selected && rlook.visible, JSON.stringify([rlook, whiteNow, greyNow, unselColor]));
  // the PDF shows a source comment too: a pin after its first typeset line, grey once resolved
  const pdfPin = await page.evaluate((id) => {
    const { S } = window.reviewDesk, t = S.threads.find((x) => x.id === id), el = document.querySelector(`.pin[data-thread="${id}"]`);
    const r = t && S.sync.forward(t.anchor.file, t.at.line).find((q) => q.w > 0);
    const page = el && Number(el.closest('.page').dataset.pageNumber);
    const act = el && el.classList.contains('active'), selColor = act && getComputedStyle(el).color;
    if (el) el.classList.remove('active');   // the selected thread's pin is drawn white once resolved
    return el && r && { page, want: r.page, resolved: el.classList.contains('resolved'), color: getComputedStyle(el).color, act, selColor };
  }, mine.id);
  check('a resolved source comment has a grey pin in the PDF, on the page of its line',
    !!pdfPin && pdfPin.page === pdfPin.want && pdfPin.resolved && pdfPin.color === greyWant && (!pdfPin.act || pdfPin.selColor === whiteNow), JSON.stringify([pdfPin, greyWant]));
  // ... and on that line: the pin's middle within the line's first SyncTeX box (top to bottom), just after its end
  const pinOnLine = (id) => page.evaluate((id) => {
    const { S, pdf } = window.reviewDesk, t = S.threads.find((x) => x.id === id), el = document.querySelector(`.pin[data-thread="${id}"]`);
    const r = t && S.sync.forward(t.anchor.file, t.at.line).find((q) => q.w > 0);
    if (!el || !r) return null;
    const p = pdf.pageEl(r.page).getBoundingClientRect(), b = el.getBoundingClientRect();
    const top = p.top + r.y * pdf.scale, bottom = p.top + (r.y + r.h) * pdf.scale, end = p.left + (r.x + r.w) * pdf.scale;
    const mid = (b.top + b.bottom) / 2;
    return { ok: mid >= top && mid <= bottom && b.left >= end && b.left - end < 12 * pdf.scale,
             mid: Math.round(mid), top: Math.round(top), bottom: Math.round(bottom), left: Math.round(b.left), end: Math.round(end) };
  }, id);
  const onLine = await pinOnLine(mine.id);
  check('a source comment pin sits on its line: centred on the line\'s SyncTeX box, after its end', !!onLine && onLine.ok, JSON.stringify(onLine));
  const unmarked = await page.evaluate((id) => { const t = window.reviewDesk.S.threads.find((x) => x.id === id), el = document.querySelector(`.pin[data-thread="${id}"]`);
    return { mark: !!(t && t.mark), line: !!el && el.classList.contains('on-line') }; }, mine.id);
  check('a source comment made after the last build has no build mark: its pin is on its line until the next compile',
    !unmarked.mark && unmarked.line, JSON.stringify(unmarked));
  // the Comments toggle hides the comment marks and pins, and shows them again
  const counts = () => page.evaluate(([id, sel]) => ({ pin: !!document.querySelector(`.pin[data-thread="${id}"]`), mark: !!document.querySelector(sel) }), [mine.id, iconSel]);
  await settingClick('#comments-toggle');
  const hidden = await counts();
  await settingClick('#comments-toggle');
  const back = await counts();
  check('the Comments toggle hides the comment marks in the source and the pins in the PDF, and shows them again',
    !hidden.pin && !hidden.mark && back.pin && back.mark, JSON.stringify({ hidden, back }));
  // a click on the pin selects the comment (accent); a click elsewhere on the page greys it again
  const pinSel = `.pin[data-thread="${mine.id}"]`;
  await page.click(pinSel);
  const on = await page.$eval(pinSel, (el) => el.classList.contains('active')).catch(() => null);
  await page.click(`.page[data-page-number="${pdfPin ? pdfPin.page : 1}"]`, { position: { x: 12, y: 12 } });
  const off = await page.$eval(pinSel, (el) => !el.classList.contains('active') && getComputedStyle(el).color).catch(() => null);
  check('a click on a comment pin selects it (accent); a click elsewhere on the PDF turns it back to grey',
    on === true && off === greyWant, JSON.stringify({ on, off, greyWant }));
  // a comment pin shows its comment in the popover after the hover delay (no native title), at once on keyboard focus
  await page.mouse.move(2, 2);
  await page.waitForFunction(() => document.getElementById('cmt-pop').hidden, null, { timeout: 2000 }).catch(() => {});
  await page.hover(pinSel);
  const pinEarly = await cmtPopShown();
  const pinLate = await page.waitForSelector('#cmt-pop:not([hidden])', { timeout: 4000 }).then(() => true, () => false);
  const onLineAfter = await pinOnLine(mine.id);   // with the hover popover open
  const pinPop = await page.textContent('#cmt-pop').catch(() => '');
  const pinTitle = await page.$eval(pinSel, (el) => el.title).catch(() => null);
  await page.mouse.move(2, 2);
  await page.waitForFunction(() => document.getElementById('cmt-pop').hidden, null, { timeout: 2000 }).catch(() => {});
  check('a comment pin shows its comment after the hover delay, not at once, without a native title',
    !pinEarly && pinLate && pinPop.includes('Is this sentence needed here?') && pinTitle === '', JSON.stringify({ pinEarly, pinLate, pinTitle, text: pinPop.slice(0, 120) }));
  check('the source comment pin is still on its line after the hover popover', !!onLineAfter && onLineAfter.ok, JSON.stringify(onLineAfter));
  await page.$eval(pinSel, (el) => el.blur());
  await page.keyboard.press('Shift');   // after a key press a programmatic focus is keyboard focus (:focus-visible)
  await page.focus(pinSel);
  const focusShown = await cmtPopShown();
  await page.$eval(pinSel, (el) => el.blur());
  check('keyboard focus on a comment pin shows its comment at once', focusShown, JSON.stringify({ focusShown }));
  await page.click(`#detail .thread[data-thread="${mine.id}"] button:has-text("Reopen")`);
  await page.waitForSelector(cmtSel, { timeout: 5000 }).catch(() => {});
  await page.mouse.move(2, 2);
});

section('stop', 'Stop on a working request chip', async () => {
  await login();
  await openHitl();
  const mine = await addComment(plan.clickLine, MINE);
  await answer(mine.id, ANSWER);
  const step = (text) => stepOf(mine.id, text);
  // -- Stop on the chip: a new request on the thread, claimed with a step; Stop asks first, in the chip
  // (Cancel keeps the request; a new step keeps the question open); Stop takes the request out of the
  // queue, the chip goes and the thread says so; stopping it again is a 409 --
  {
    execFileSync('python3', ['-c', `import sys; sys.path.insert(0, sys.argv[1])
from reviewdesk import store
store.Store(sys.argv[2], sys.argv[3]).reply(sys.argv[4], sys.argv[5], "@claude one more look")`,
      path.resolve(here, '..', '..'), args.data, args.project, mine.id, args.user]);
    execFileSync(cli, ['--data', args.data, 'queue', 'claim', args.project, mine.id, 'looking again']);
    step('Read the plan again');
    const chipSel = `#detail .thread[data-thread="${mine.id}"] .request-chip`;
    await page.waitForSelector(`${chipSel}.working .request-step`, { timeout: 15000 }).catch(() => {});
    // Stop: at the end of the spinner line (the step below it), red (--err)
    const look = await page.evaluate((sel) => {
      const chip = document.querySelector(sel), stop = chip.querySelector('.request-stop'), label = chip.querySelector('.request-line > .spinner');
      const probe = document.createElement('span'); probe.style.color = 'var(--err)'; document.body.append(probe);
      const err = getComputedStyle(probe).color; probe.remove();
      const s = stop.getBoundingClientRect(), l = label.getBoundingClientRect(), c = chip.getBoundingClientRect(), st = chip.querySelector('.request-step').getBoundingClientRect();
      const d = chip.querySelector('.request-details').getBoundingClientRect();
      return { label: 'spinner', sameLine: Math.abs((s.top + s.bottom) / 2 - (l.top + l.bottom) / 2) < 4, atEnd: c.right - s.right < 16,
        detailsBefore: Math.abs((d.top + d.bottom) / 2 - (s.top + s.bottom) / 2) < 4 && d.right <= s.left,
        stepBelow: st.top >= s.bottom - 2, red: getComputedStyle(stop).color === err && getComputedStyle(stop).borderTopColor === err };
    }, chipSel);
    check('request chip: Stop sits at the end of the spinner line, Details just before it, the step below, and Stop is red',
      look.label === 'spinner' && look.sameLine && look.atEnd && look.detailsBefore && look.stepBelow && look.red, JSON.stringify(look));
    await page.click(`${chipSel} .request-stop`);
    const question = await page.textContent(`${chipSel} .request-confirm`).catch(() => '');
    await page.click(`${chipSel} .request-confirm button.cancel`);
    const kept = { working: await page.locator(`${chipSel}.working`).count(), asking: await shownCount(`${chipSel} .request-confirm`),
      stop: await page.isVisible(`${chipSel} .request-stop`) };
    await page.click(`${chipSel} .request-stop`);
    step('Write the answer');
    await page.waitForFunction((x) => (document.querySelector('#detail .request-step-text') || {}).textContent === x, 'Write the answer', { timeout: 15000 }).catch(() => {});
    const askingAfterStep = await shownCount(`${chipSel} .request-confirm`);
    await page.click(`${chipSel} .request-confirm button.danger`);
    const lastText = (id) => { const t = [...document.querySelectorAll(`#detail .thread[data-thread="${id}"] .msg-text`)].pop(); return t ? t.textContent : ''; };
    await page.waitForFunction((id) => { const t = [...document.querySelectorAll(`#detail .thread[data-thread="${id}"] .msg-text`)].pop();
      return !!t && t.textContent.startsWith('Stopped by'); }, mine.id, { timeout: 15000 }).catch(() => {});
    const note = await page.evaluate(lastText, mine.id);
    const chips = await page.locator(chipSel).count();
    expect409 = true;   // the second stop
    const again = await page.evaluate(async (id) => (await fetch(`/api/p/${window.reviewDesk.S.project}/comments/${id}/stop`,
      { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })).status, mine.id);
    expect409 = false;
    const pending = JSON.parse(execFileSync(cli, ['--data', args.data, 'queue', 'list', args.project, '--json']).toString()).filter((e) => e.thread === mine.id);
    check('request chip: Stop asks in the chip (Cancel keeps it working, a new step keeps the question); Stop removes the chip, the thread says "Stopped by NAME." and a second stop is a 409',
      question.startsWith('Stop Claude?') && kept.working === 1 && kept.asking === 0 && kept.stop && askingAfterStep === 1 &&
      chips === 0 && note.startsWith(`Stopped by ${args.user}.`) && again === 409 && pending.length === 0,
      JSON.stringify({ question, kept, askingAfterStep, chips, note, again, pending: pending.length }));
  }
});

section('pdfcomments', 'comments from the PDF (Alt+click, a selection), Ctrl+wheel zoom, ask Claude, deleting messages', async () => {
  await login();
  await openHitl();
  // -- Alt+click on a word in the PDF: a comment on that source word; none away from the text --
  if (plan.select) {
    await page.evaluate((n) => window.reviewDesk.pdf.scrollTo(n), plan.select.page);
    await page.waitForSelector(`.page[data-page-number="${plan.select.page}"] .textLayer span`, { timeout: 30000 });
    const wordAt = await page.evaluate(([n, text]) => {
      const span = [...document.querySelectorAll(`.page[data-page-number="${n}"] .textLayer span`)].find((e) => e.textContent.includes(text));
      span.scrollIntoView({ block: 'center' });
      const node = span.firstChild, i = node.data.indexOf(text), r = document.createRange();
      r.setStart(node, i); r.setEnd(node, i + text.length);
      const b = r.getBoundingClientRect(), p = span.closest('.page').getBoundingClientRect();
      return { x: (b.left + b.right) / 2, y: (b.top + b.bottom) / 2, margin: { x: p.left + 4, y: (b.top + b.bottom) / 2 } };
    }, [plan.select.page, plan.select.word]);
    await page.evaluate(() => { window.reviewDesk.S.selected = null; document.getElementById('message').textContent = '';
      document.getElementById('detail').textContent = ''; });
    await page.keyboard.down('Alt');
    await page.mouse.click(wordAt.margin.x, wordAt.margin.y);
    await page.keyboard.up('Alt');
    await page.waitForFunction(() => /No word there/.test(document.getElementById('message').textContent), null, { timeout: 5000 }).catch(() => {});
    await idle();
    const offText = await page.evaluate(() => ({ message: document.getElementById('message').textContent,
      composer: !!document.querySelector('#detail form.composer textarea[aria-label="Comment on these lines"]') }));
    check('Alt+click in the PDF away from the text (a margin) makes no comment',
      /No word there/.test(offText.message) && !offText.composer, JSON.stringify(offText));
    await page.keyboard.down('Alt');
    await page.mouse.click(wordAt.x, wordAt.y);
    await page.keyboard.up('Alt');
    await page.waitForFunction((f) => ((document.querySelector('#detail h2') || {}).textContent || '').startsWith(f + ':'),
      plan.hitlFile, { timeout: 5000 }).catch(() => {});
    const wordBox = await page.evaluate(() => ({ head: document.querySelector('#detail h2').textContent,
      quote: (document.querySelector('#detail blockquote') || {}).textContent || '' }));
    check('Alt+click on a word in the PDF opens the composer on that word in the source',
      wordBox.head === `${plan.hitlFile}:${plan.select.line}` && wordBox.quote.trim() === plan.select.word + '.', JSON.stringify(wordBox));
    await page.fill('#detail form.new-comment textarea', 'Is this the right word?');
    await page.click('#detail form.composer button[type=submit]');
    await page.waitForSelector('#detail .thread');
    const wt = JSON.parse(execFileSync(cli, ['--data', args.data, 'comments', 'list', args.project, '--json']).toString())
      .find((t) => t.messages[0].text === 'Is this the right word?');
    check('the comment made on a PDF word is a source comment on that word',
      wt && wt.anchor.type === 'source' && wt.anchor.file === plan.hitlFile && wt.anchor.line === plan.select.line &&
      wt.anchor.quote === plan.select.word + '.', wt && JSON.stringify(wt.anchor));
    const wordPin = `.pin[data-thread="${wt && wt.id}"]`;
    await page.waitForSelector(wordPin, { timeout: 5000 }).catch(() => {});
    const pinLook = await page.evaluate((sel) => { const el = document.querySelector(sel), g = (x) => x && [...x.querySelectorAll('svg path')].map((p) => p.getAttribute('d')).join('|');
      const r = el && el.getBoundingClientRect(), icon = document.createElement('span');
      icon.className = 'rd-cmt-icon'; document.body.append(icon); const want = icon.getBoundingClientRect().width; icon.remove();
      return el && { glyph: !!g(el) && g(el) === g(document.querySelector('.sel-comment')), color: getComputedStyle(el).color,
                     active: el.classList.contains('active'), glow: getComputedStyle(el).filter, size: [r.width, r.height], want }; }, wordPin);
    check('its PDF pin is the comment glyph in the colour of its state (yellow; selected: the same, with a glow), at the editor icon\'s size (13 px)',
      !!pinLook && pinLook.glyph && pinLook.color === await tokenColor('--cmt') && (!pinLook.active || /drop-shadow/.test(pinLook.glow)) &&
      pinLook.size[0] === 13 && pinLook.size[1] === 13 && pinLook.want === 13, JSON.stringify(pinLook));
    const pinAt = () => page.evaluate((sel) => {
      const { pdf } = window.reviewDesk, el = document.querySelector(sel), p = pdf.pins.find((x) => x.id === el.dataset.thread);
      return { left: parseFloat(el.style.left), want: p.x * pdf.scale, width: el.getBoundingClientRect().width };
    }, wordPin);
    await page.evaluate(() => window.reviewDesk.pdf.zoom(1.25));
    const zoomedPin = await pinAt();
    await page.evaluate(() => window.reviewDesk.pdf.fit());
    const fittedPin = await pinAt();
    check('the pins follow a zoom and a fit, their size fixed on screen', Math.abs(zoomedPin.left - zoomedPin.want) < 0.5 &&
      Math.abs(fittedPin.left - fittedPin.want) < 0.5 && Math.abs(zoomedPin.left - fittedPin.left) > 1 &&
      zoomedPin.width === 13 && fittedPin.width === 13, JSON.stringify([zoomedPin, fittedPin]));
  }

  // -- Ctrl+wheel over the PDF zooms the PDF, not the page, keeping the point under the pointer --
  {
    const bb = await page.$eval('.pdf-scroll', (el) => { const r = el.getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 }; });
    const look = () => page.evaluate(([x, y]) => {
      const el = document.elementFromPoint(x, y), pg = el && el.closest('.page'), r = pg && pg.getBoundingClientRect();
      return { scale: window.reviewDesk.pdf.viewer.currentScale, dpr: window.devicePixelRatio, vv: window.visualViewport.scale,
               at: r && [pg.dataset.pageNumber, (x - r.left) / r.width, (y - r.top) / r.height] };
    }, [bb.x, bb.y]);
    await page.mouse.move(bb.x, bb.y);
    const before = await look();
    await page.keyboard.down('Control');
    await page.mouse.wheel(0, -100);
    await page.mouse.wheel(0, -100);
    await zoomed(before.scale);
    const zin = await look();
    await page.mouse.wheel(0, 100);   // one notch back: zoomed in, so no scroll edge clamps the anchor
    await zoomed(zin.scale);
    const zout = await look();
    await page.keyboard.up('Control');
    const kept = (a, b) => !!a.at && !!b.at && a.at[0] === b.at[0] && Math.abs(a.at[1] - b.at[1]) < 0.01 && Math.abs(a.at[2] - b.at[2]) < 0.01;
    check('Ctrl+wheel over the PDF zooms the PDF in and out, the page zoom unchanged, the point under the pointer kept',
      zin.scale > before.scale && zout.scale < zin.scale && zout.scale > before.scale &&
      zin.dpr === before.dpr && zout.dpr === before.dpr && zin.vv === before.vv && zout.vv === before.vv &&
      kept(before, zin) && kept(zin, zout), JSON.stringify([before, zin, zout]));
    await page.evaluate(() => window.reviewDesk.pdf.fit());
  }

  // -- selection comment: a PDF text selection shows the icon; its composer queues @claude --
  if (plan.select) {
    await page.evaluate((n) => window.reviewDesk.pdf.scrollTo(n), plan.select.page);
    await page.waitForSelector(`.page[data-page-number="${plan.select.page}"] .textLayer span`, { timeout: 30000 });
    const sp = await page.evaluate(([n, text]) => {
      const span = [...document.querySelectorAll(`.page[data-page-number="${n}"] .textLayer span`)].find((e) => e.textContent.includes(text));
      span.scrollIntoView({ block: 'center' });
      const r = span.getBoundingClientRect();
      return { left: r.left, right: r.right, y: (r.top + r.bottom) / 2 };
    }, [plan.select.page, plan.select.word]);
    await page.evaluate(() => window.getSelection().removeAllRanges());
    await page.mouse.move(sp.left + 1, sp.y);
    await page.mouse.down();
    await page.mouse.move(sp.right - 1, sp.y, { steps: 6 });
    await page.mouse.up();
    await page.waitForSelector('.sel-comment:not([hidden])', { timeout: 3000 }).catch(() => {});
    const pdfIcon = await page.evaluate(() => {
      const b = document.querySelector('.sel-comment'), sel = window.getSelection();
      const rs = [...sel.getRangeAt(0).getClientRects()].filter((x) => x.width > 0), end = rs[rs.length - 1], r = b.getBoundingClientRect();
      return { shown: !b.hidden, text: sel.toString(), above: r.bottom <= end.top + 1 && end.top - r.bottom < 12, near: Math.abs((r.left + r.right) / 2 - end.right) < 20 };
    });
    check('selection comment: selecting text in the PDF shows the icon just above the selection\'s end',
      pdfIcon.shown && pdfIcon.above && pdfIcon.near && pdfIcon.text.includes(plan.select.word), JSON.stringify(pdfIcon));
    // hiding the PDF pane takes the icons of a PDF selection with it
    await page.click('.pane-close[data-pane="pdf"]');
    const pdfHid = await page.evaluate(() => [...document.querySelectorAll('.sel-comment')].filter((b) => !b.hidden).length);
    await page.evaluate(() => window.reviewDesk.layout.show('pdf'));
    check('selection comment: with the editor and PDF open, hiding the PDF hides the icons of a PDF selection',
      pdfIcon.shown && pdfHid === 0, JSON.stringify([pdfIcon.shown, pdfHid]));
    await page.evaluate((n) => window.reviewDesk.pdf.scrollTo(n), plan.select.page);
    const sp1 = await page.evaluate(([n, text]) => {
      const span = [...document.querySelectorAll(`.page[data-page-number="${n}"] .textLayer span`)].find((e) => e.textContent.includes(text));
      span.scrollIntoView({ block: 'center' });
      const r = span.getBoundingClientRect();
      return { left: r.left, right: r.right, y: (r.top + r.bottom) / 2 };
    }, [plan.select.page, plan.select.word]);
    await page.evaluate(() => window.getSelection().removeAllRanges());
    await page.mouse.move(sp1.left + 1, sp1.y);
    await page.mouse.down();
    await page.mouse.move(sp1.right - 1, sp1.y, { steps: 6 });
    await page.mouse.up();
    await page.waitForSelector('.sel-comment:not([hidden])', { timeout: 3000 }).catch(() => {});
    await page.evaluate(() => { window.reviewDesk.S.selected = null; document.getElementById('detail').textContent = ''; });
    await page.click('.sel-comment');
    await composed();
    await page.waitForFunction((f) => ((document.querySelector('#detail h2') || {}).textContent || '').startsWith(f + ':'),
      plan.hitlFile, { timeout: 5000 }).catch(() => {});
    const pdfComposer = await page.evaluate(() => ({ head: document.querySelector('#detail h2').textContent,
      quote: (document.querySelector('#detail blockquote') || {}).textContent || '', focused: document.activeElement === document.querySelector('#detail textarea') }));
    check('selection comment: the icon opens the composer on the source words the PDF selection holds',
      pdfComposer.head === `${plan.hitlFile}:${plan.select.line}` && pdfComposer.quote.includes(plan.select.word) && pdfComposer.focused,
      JSON.stringify(pdfComposer));
    await page.fill('#detail form.new-comment textarea', '@claude is this wording right?');
    await page.click('#detail form.composer button[type=submit]');
    await page.waitForSelector('#detail .thread');
    const pq = JSON.parse(execFileSync(cli, ['--data', args.data, 'queue', 'list', args.project, '--json']).toString());
    const pt = JSON.parse(execFileSync(cli, ['--data', args.data, 'comments', 'list', args.project, '--json']).toString())
      .find((t) => t.messages[0].text === '@claude is this wording right?');
    check('selection comment: the @claude comment from a PDF selection is stored on its source words and lands in the queue',
      pt && pt.anchor.type === 'source' && pt.anchor.file === plan.hitlFile && pt.anchor.quote.includes(plan.select.word) &&
      pq.some((q) => q.thread === pt.id), pt && JSON.stringify(pt.anchor));
    // the Ctrl+Alt+M shortcut opens the composer for an editor selection
    await page.evaluate((line) => { const { cm } = window.reviewDesk; cm.focus();
      cm.setSelection({ line: line - 1, ch: 0 }, { line: line - 1, ch: 5 }); }, plan.clickLine);
    const before = await page.evaluate(() => ({ focus: window.reviewDesk.cm.hasFocus(), sel: window.reviewDesk.cm.somethingSelected(),
      owner: window.reviewDesk.selComment.owner }));
    await page.keyboard.press('Control+Alt+KeyM');
    await page.waitForFunction(() => document.activeElement === document.querySelector('#detail textarea') &&
      /^\S+:\d+/.test(document.querySelector('#detail h2').textContent), null, { timeout: 3000 }).catch(() => {});
    const viaKey = await page.evaluate(() => ({ focused: document.activeElement === document.querySelector('#detail textarea'),
      head: document.querySelector('#detail h2').textContent }));
    check('selection comment: Ctrl+Alt+M opens the composer for the selection', viaKey.focused && /^\S+:\d+/.test(viaKey.head),
      JSON.stringify([before, viaKey]));
    // -- ask Claude: a sparkles icon beside the comment icon opens a chat with Claude (no @claude needed) --
    // for the default model chosen in the settings panel (kept on the server for this reviewer)
    await inSettings(() => page.selectOption('#default-model', 'opus'));
    await page.waitForFunction(() => window.reviewDesk.S.defaultModel === 'opus', null, { timeout: 5000 }).catch(() => {});
    const savedModel = JSON.parse(fs.readFileSync(path.join(args.data, 'review', args.project, 'settings',
      args.user.replace(/[^A-Za-z0-9._-]/g, '_') + '.json'), 'utf8'));
    check('settings: the default model chosen in the panel is saved on the server for the reviewer', savedModel.default_model === 'opus',
      JSON.stringify(savedModel));
    await page.evaluate((n) => window.reviewDesk.pdf.scrollTo(n), plan.select.page);
    const sp2 = await page.evaluate(([n, text]) => {
      const span = [...document.querySelectorAll(`.page[data-page-number="${n}"] .textLayer span`)].find((e) => e.textContent.includes(text));
      span.scrollIntoView({ block: 'center' });
      const r = span.getBoundingClientRect();
      return { left: r.left, right: r.right, y: (r.top + r.bottom) / 2 };
    }, [plan.select.page, plan.select.word]);
    await page.evaluate(() => window.getSelection().removeAllRanges());
    await page.mouse.move(sp2.left + 1, sp2.y);
    await page.mouse.down();
    await page.mouse.move(sp2.right - 1, sp2.y, { steps: 6 });
    await page.mouse.up();
    await page.waitForSelector('.sel-ask:not([hidden])', { timeout: 3000 }).catch(() => {});
    const pair = await page.evaluate(() => {
      const c = document.querySelector('.sel-comment:not(.sel-ask)'), a = document.querySelector('.sel-ask');
      const rc = c.getBoundingClientRect(), ra = a.getBoundingClientRect(), st = getComputedStyle(a), sc = getComputedStyle(c);
      const clear = (s) => s.backgroundColor === 'rgba(0, 0, 0, 0)' && s.borderTopWidth === '0px' && s.boxShadow === 'none';
      return { both: !c.hidden && !a.hidden, side: Math.abs(rc.top - ra.top) < 1 && ra.left > rc.right - 1 && ra.left - rc.right < 12,
               label: a.getAttribute('aria-label'), title: a.title, svg: a.querySelectorAll('svg path').length === 1,
               clear: clear(st) && clear(sc), hit: ra.width >= 24 && ra.height >= 24 && rc.width >= 24 };
    });
    check('ask Claude: a text selection shows the comment icon and a sparkles "Ask Claude" icon side by side, no circle, same hit area',
      pair.both && pair.side && /Ask Claude/.test(pair.label) && /Ask Claude/.test(pair.title) && pair.svg && pair.clear && pair.hit, JSON.stringify(pair));
    await page.click('.sel-ask');
    await composed();
    await page.waitForSelector('#detail form.composer.ask-claude textarea', { timeout: 5000 }).catch(() => {});
    const askBox = await page.evaluate(() => { const t = document.querySelector('#detail form.composer.ask-claude textarea');
      return { ok: !!t, focused: !!t && document.activeElement === t, placeholder: t && t.placeholder,
               badge: !!document.querySelector('#detail form.ask-claude .claude-badge svg'),
               model: (document.querySelector('#detail form.ask-claude .ask-model') || {}).textContent || '',
               title: document.querySelector('.sel-ask').title,
               quote: ((document.querySelector('#detail blockquote') || {}).textContent || ''),
               hidden: document.querySelector('.sel-ask').hidden && document.querySelector('.sel-comment').hidden }; });
    check('ask Claude: the sparkles opens the composer on the selection, marked as a Claude chat and focused; the icons hide',
      askBox.ok && askBox.focused && askBox.badge && /Ask Claude about this/.test(askBox.placeholder) && /Opus/.test(askBox.model) && /Opus/.test(askBox.title) &&
      askBox.quote.includes(plan.select.word) && askBox.hidden, JSON.stringify(askBox));
    const askText = 'What does this wording mean here?';
    await page.fill('#detail form.ask-claude textarea', askText);
    await page.click('#detail form.ask-claude button[type=submit]');
    await page.waitForSelector('#detail .thread', { timeout: 5000 }).catch(() => {});
    const aq = JSON.parse(execFileSync(cli, ['--data', args.data, 'queue', 'list', args.project, '--json']).toString());
    const at = JSON.parse(execFileSync(cli, ['--data', args.data, 'comments', 'list', args.project, '--json']).toString())
      .find((t) => t.messages[0].text === askText);
    check('ask Claude: submitting makes a claude_chat thread on the selected source words whose request is in the queue (no @claude typed)',
      at && at.claude_chat === true && at.anchor.type === 'source' && at.anchor.quote.includes(plan.select.word) &&
      aq.some((q) => q.thread === at.id && q.text === askText), at && JSON.stringify(at.anchor));
    check('ask Claude: the request asks the default model from the settings (opus), no mention typed',
      aq.some((q) => q.thread === (at && at.id) && q.model === 'opus'), JSON.stringify(aq.filter((q) => q.thread === (at && at.id))));
    await inSettings(() => page.selectOption('#default-model', 'default'));
    await page.waitForFunction(() => window.reviewDesk.S.defaultModel === null, null, { timeout: 5000 }).catch(() => {});
    check('ask Claude: the thread view shows the sparkles badge',
      await page.locator('#detail .thread h2 .claude-badge svg').count() === 1);
    // -- delete a message of one's own: trash icon, inline confirmation (Esc or Cancel keeps it) --
    const extra = 'A reply to delete again.';
    await page.fill('#detail .thread textarea[aria-label=Reply]', extra);
    await page.click('#detail .thread form.composer button[type=submit]');
    await page.waitForFunction((x) => [...document.querySelectorAll('#detail .msg-text')].some((e) => e.textContent === x), extra, { timeout: 5000 }).catch(() => {});
    const lastTrash = () => page.locator('#detail .thread .msg .msg-delete').last().click();
    const trash = await page.evaluate(() => { const ms = [...document.querySelectorAll('#detail .thread .msg')];
      return ms.map((m) => !!m.querySelector('.msg-delete[aria-label="Delete message"] svg')); });
    await lastTrash();
    const asked = await page.evaluate(() => { const c = document.querySelector('#detail details[open] > .msg-confirm');
      return { shown: !!c && c.textContent.includes('Delete this message?'), focus: document.activeElement && document.activeElement.textContent }; });
    await page.keyboard.press('Escape');
    const afterEsc = await page.evaluate((x) => ({ confirm: !!document.querySelector('#detail details[open] > .msg-confirm'),
      kept: [...document.querySelectorAll('#detail .msg-text')].some((e) => e.textContent === x) }), extra);
    await lastTrash();
    await page.click('#detail details[open] > .msg-confirm button.cancel');
    const afterCancel = await page.evaluate((x) => !document.querySelector('#detail details[open] > .msg-confirm') &&
      [...document.querySelectorAll('#detail .msg-text')].some((e) => e.textContent === x), extra);
    check('delete message: own messages carry a trash icon; it asks "Delete this message?" in the thread, Esc and Cancel keep it',
      trash.length >= 2 && trash.every(Boolean) && asked.shown && asked.focus === 'Delete' && !afterEsc.confirm && afterEsc.kept && afterCancel,
      JSON.stringify([trash, asked, afterEsc, afterCancel]));
    await lastTrash();
    await page.click('#detail details[open] > .msg-confirm button.danger');
    await page.waitForFunction((x) => ![...document.querySelectorAll('#detail .msg-text')].some((e) => e.textContent === x), extra, { timeout: 5000 }).catch(() => {});
    const gone = await page.evaluate((x) => ![...document.querySelectorAll('#detail .msg-text')].some((e) => e.textContent === x), extra);
    const stored = JSON.parse(execFileSync(cli, ['--data', args.data, 'comments', 'list', args.project, '--json']).toString())
      .find((t) => t.id === at.id);
    const dq = JSON.parse(execFileSync(cli, ['--data', args.data, 'queue', 'list', args.project, '--json']).toString());
    check('delete message: Delete removes the message from the thread and its request from the queue',
      gone && stored && stored.messages.length === 1 && dq.filter((q) => q.thread === at.id).length === 1,
      stored && JSON.stringify(stored.messages.map((m) => m.text)));
    // -- deleting a message Claude answered deletes the answer with it --
    const answerText = 'Test answer to the question, deleted with it.';
    execFileSync(cli, ['--data', args.data, 'queue', 'answer', args.project, at.id, answerText]);
    await page.waitForFunction((x) => [...document.querySelectorAll('#detail .msg.claude .msg-text')].some((e) => e.textContent === x),
      answerText, { timeout: 30000 }).catch(() => {});
    await page.locator('#detail .thread .msg .msg-delete').first().click();
    const askedBoth = await page.evaluate(() => (document.querySelector('#detail details[open] > .msg-confirm') || {}).textContent || '');
    await page.click('#detail details[open] > .msg-confirm button.danger');
    await page.waitForFunction(([q, a]) => ![...document.querySelectorAll('#detail .msg-text')].some((e) => e.textContent === q || e.textContent === a),
      [askText, answerText], { timeout: 5000 }).catch(() => {});
    const bothGone = await page.evaluate(([q, a]) => ![...document.querySelectorAll('#detail .msg-text')].some((e) => e.textContent === q || e.textContent === a),
      [askText, answerText]);
    const removed = JSON.parse(execFileSync(cli, ['--data', args.data, 'comments', 'list', args.project, '--json']).toString())
      .find((t) => t.id === at.id);
    check('delete message: on a message Claude answered it asks "Delete this message and Claude\'s answer?"; both go (the thread with them)',
      askedBoth.includes("Delete this message and Claude's answer?") && bothGone && (!removed || removed.status === 'removed'),
      JSON.stringify([askedBoth, bothGone, removed && removed.status]));
    // Ctrl+Alt+A: the same from the keyboard, for an editor selection
    await page.evaluate((line) => { const { cm } = window.reviewDesk; cm.focus();
      cm.setSelection({ line: line - 1, ch: 0 }, { line: line - 1, ch: 5 }); }, plan.clickLine);
    await page.keyboard.press('Control+Alt+KeyA');
    await page.waitForFunction(() => document.activeElement === document.querySelector('#detail form.ask-claude textarea'), null, { timeout: 3000 }).catch(() => {});
    check('ask Claude: Ctrl+Alt+A opens the Claude-chat composer for an editor selection',
      await page.evaluate(() => document.activeElement === document.querySelector('#detail form.ask-claude textarea') &&
        /^\S+:\d+/.test(document.querySelector('#detail h2').textContent)));
    await page.keyboard.press('Escape');
  }
});

section('grounding', 'citation grounding icons, popovers, live updates and requests', async () => {
  await login();
  // -- grounding: citation icons in the PDF and the editor, popover, stale greyed, toggle --
  if (plan.grounding) {
    const g = plan.grounding;
    const toPageG = async (n) => {
      await page.evaluate((n) => window.reviewDesk.pdf.scrollTo(n, 0), n);
      await page.waitForFunction((n) => { const v = window.reviewDesk.pdf.viewer.getPageView(n - 1);
        return v.renderingState === 3 && v.textLayer && v.textLayer.renderingDone; }, n, { timeout: 30000 });
    };
    // a click that asks Claude (grounding/redo), its answer back and the comments refreshed
    const asked = async (click) => {
      const answered = page.waitForResponse((r) => r.url().endsWith('/grounding/redo'), { timeout: 10000 }).catch(() => null);
      await click();
      await answered;
      await idle();
    };
    const pdfIconSel = (n, extra) => `.page[data-page-number="${n}"] .gr-pdf${extra}`;
    await toPageG(g.page);
    await page.waitForSelector(pdfIconSel(g.page, '[data-verdict="grounded"]'), { timeout: 5000 }).catch(() => {});
    const gi = await page.evaluate(([sel, n, label, dest]) => {
      const el = document.querySelector(sel);
      if (!el) return null;
      el.scrollIntoView({ block: 'center' });
      const span = [...document.querySelectorAll(`.page[data-page-number="${n}"] .textLayer span`)].find((x) => x.textContent.includes(label));
      let lr = null;
      if (span) { const i = span.textContent.indexOf(label), r = document.createRange();
        r.setStart(span.firstChild, i); r.setEnd(span.firstChild, i + label.length); lr = r.getBoundingClientRect(); }
      const r = el.getBoundingClientRect();
      // the hyperref link of the key: the exact box of the rendered number
      const link = document.querySelector(`.page[data-page-number="${n}"] .annotationLayer a[href$="#${dest}"]`);
      const lk = link && link.parentElement.getBoundingClientRect();
      return { stale: el.dataset.stale, svg: !!el.querySelector('svg'), label: el.getAttribute('aria-label'),
               icon: [r.left, r.top, r.right, r.bottom].map(Math.round), text: lr && [lr.left, lr.top, lr.right, lr.bottom].map(Math.round),
               link: lk && [lk.left, lk.top, lk.right, lk.bottom].map(Math.round),
               // superscript-like: at the right of the label, its bottom at or above the label text's vertical middle
               right: !!lk && r.left >= lk.right - 1 && r.left <= lr.right + 4,
               above: !!lr && r.bottom <= (lr.top + lr.bottom) / 2 + 0.5 && r.bottom >= lr.top - 2 };
    }, [pdfIconSel(g.page, '[data-verdict="grounded"]'), g.page, g.label, g.dest]);
    check('grounding: a grounded citation shows a green shield (inline SVG) at the top right of its label in the PDF (at the build\'s citation mark)',
      gi && gi.right && gi.above && gi.svg && gi.stale === 'false' && /grounded/.test(gi.label), JSON.stringify(gi));
    await page.hover(pdfIconSel(g.page, '[data-verdict="grounded"]'));
    await page.waitForSelector('#gr-pop:not([hidden])', { timeout: 3000 }).catch(() => {});
    await page.waitForFunction(() => document.querySelector('#gr-pop .gr-card').children.length, null, { timeout: 3000 }).catch(() => {});
    const pop = await page.textContent('#gr-pop');
    check('grounding: hovering the icon opens a popover with the verdict, the claim, the quote with its page and the date',
      /^Grounded/.test(pop) && pop.includes('Claim:') && pop.includes(g.quote) && pop.includes(`(p. ${g.quotePage})`) && pop.includes('Checked '), pop.slice(0, 160));
    // grounding-title-fix: the head names the paper by its title (the build's .bbl, else the .bib files), never by the key alone
    const head = await page.evaluate(() => { const t = document.querySelector('#gr-pop .gr-head .gr-title'); return { title: t && t.textContent, code: !!document.querySelector('#gr-pop .gr-head code') }; });
    check('grounding: the popover head shows the cited paper\'s title (from the .bib when the build\'s bibliography has none), not the key',
      head.title === 'Literate Programming' && !head.code, JSON.stringify(head));
    await page.mouse.move(2, 2);
    await page.waitForSelector('#gr-pop', { state: 'hidden', timeout: 3000 }).catch(() => {});
    await toPageG(g.stalePage);
    const staleSel = pdfIconSel(g.stalePage, '.gr-unchecked[data-stale="true"]');
    await page.waitForSelector(staleSel, { timeout: 5000 }).catch(() => {});
    const st = await page.evaluate((sel) => {
      const el = document.querySelector(sel);
      if (!el) return null;
      const probe = document.createElement('span'); probe.style.color = 'var(--gr-none)'; document.body.append(probe);
      const want = getComputedStyle(probe).color; probe.remove();
      el.focus();
      return { grey: getComputedStyle(el).color === want, state: el.dataset.state, svg: !!el.querySelector('svg path[fill="none"]'),
        pop: document.getElementById('gr-pop').textContent };
    }, staleSel);
    check('grounding: a record whose text changed shows a hollow grey "not checked" shield; its popover (on focus) gives the earlier verdict and quote',
      st && st.grey && st.svg && st.state === 'unchecked' && /^Not checked/.test(st.pop) && /Not checked since the text changed/.test(st.pop) &&
      /Earlier: Partly grounded/.test(st.pop) && /Earlier quote:/.test(st.pop) && /Ground this citation/.test(st.pop), JSON.stringify(st));
    await page.waitForFunction(() => document.querySelector('#gr-pop .gr-head .gr-title'), null, { timeout: 3000 }).catch(() => {});   // the title comes by ajax
    const stHead = await page.evaluate(() => { const t = document.querySelector('#gr-pop .gr-head .gr-title'); return { title: t && t.textContent, code: !!document.querySelector('#gr-pop .gr-head code') }; });
    check('grounding: a not-checked icon\'s popover head shows the paper\'s title too', !!stHead.title && !stHead.code, JSON.stringify(stHead));   // grounding-title-fix
    await page.evaluate(() => document.activeElement.blur());
    const edMark = async (file) => {
      await page.evaluate((f) => window.reviewDesk.openFile(f), file);
      await page.waitForFunction((f) => window.reviewDesk.S.current === f, file);
      await page.waitForFunction((f) => window.reviewDesk.grounding.gotFiles.has(f) && window.reviewDesk.cm.getAllMarks().some((m) => m.replacedWith && m.replacedWith.classList && m.replacedWith.classList.contains('gr-mark')), file);   // the file's marks come by ajax
      return page.evaluate(() => {
        const { cm } = window.reviewDesk;
        return cm.getAllMarks().filter((m) => m.type === 'bookmark' && m.replacedWith && m.replacedWith.classList.contains('gr-mark'))
          .map((m) => { const at = m.find(); return { verdict: m.replacedWith.dataset.verdict, stale: m.replacedWith.dataset.stale, state: m.replacedWith.dataset.state,
            before: cm.getRange({ line: at.line, ch: 0 }, at), shown: !!m.replacedWith.offsetParent, svg: !!m.replacedWith.querySelector('svg') }; });
      });
    };
    const em = await edMark(g.file), es = await edMark(g.staleFile);
    check('grounding: the editor shows the same icons right after the \\cite (the changed one not checked)',
      em.length === 1 && em[0].verdict === 'grounded' && em[0].before.endsWith('\\cite{knuth84}') && em[0].shown && em[0].svg &&
      es.length === 1 && es[0].state === 'unchecked' && es[0].stale === 'true', JSON.stringify([em, es]));
    // grounding-title-fix: the editor's icon too (its popover on focus)
    await edMark(g.file);
    await page.evaluate(() => { const el = document.querySelector('.CodeMirror .gr-mark'); if (el) el.focus(); });
    await page.waitForFunction(() => document.querySelector('#gr-pop .gr-head .gr-title'), null, { timeout: 3000 }).catch(() => {});   // the title comes by ajax
    const edHead = await page.evaluate(() => { const el = document.querySelector('.CodeMirror .gr-mark'); if (!el) return null; el.focus();
      const t = document.querySelector('#gr-pop .gr-head .gr-title'); const r = { title: t && t.textContent, code: !!document.querySelector('#gr-pop .gr-head code') }; el.blur(); return r; });
    check('grounding: the editor icon\'s popover head shows the paper\'s title', edHead && edHead.title === 'Literate Programming' && !edHead.code, JSON.stringify(edHead));
    await settingClick('#grounding-toggle');
    const off = await page.evaluate(() => ({ n: document.querySelectorAll('.gr-pdf, .CodeMirror .gr-mark').length,
      pressed: document.getElementById('grounding-toggle').getAttribute('aria-pressed'), kept: null }));
    // remembered: the server holds the toggle (posted after a short quiet)
    off.kept = await page.evaluate(async (proj) => { for (let i = 0; i < 20; i++) {
      const t = ((await (await fetch(`/api/p/${encodeURIComponent(proj)}/ui/state`, { credentials: 'same-origin' })).json()).toggles) || {};
      if (t.grounding === false) return 'off'; await new Promise((r) => setTimeout(r, 100)); } return null; }, args.project);
    await settingClick('#grounding-toggle');
    const on = await page.evaluate(() => document.querySelectorAll('.gr-pdf, .CodeMirror .gr-mark').length);
    check('grounding: the settings toggle hides and shows the icons and is remembered', off.n === 0 && off.pressed === 'false' &&
      off.kept === 'off' && on > 0, JSON.stringify([off, on]));
    await shot('13-grounding');
    // live: a grounding run rewrites cited_papers/grounding.json; the icons follow without a reload or republish
    const gfile = path.join(args.source, args.prefix, 'cited_papers', 'grounding.json');
    const gtext = fs.readFileSync(gfile, 'utf8');
    const gdata = JSON.parse(gtext);
    gdata.citations.find((c) => c.file === g.file).verdict = 'ungrounded';
    fs.writeFileSync(gfile, JSON.stringify(gdata, null, 2));
    await toPageG(g.page);
    const liveOk = await page.waitForSelector(pdfIconSel(g.page, '[data-verdict="ungrounded"]'), { timeout: 15000 }).then(() => true, () => false);
    const liveEd = (await edMark(g.file)).map((m) => m.verdict);
    fs.writeFileSync(gfile, gtext);
    const liveBack = await page.waitForSelector(pdfIconSel(g.page, '[data-verdict="grounded"]'), { timeout: 15000 }).then(() => true, () => false);
    check('grounding: a rewritten grounding.json shows in the PDF and the editor within seconds, without a reload or republish',
      liveOk && liveEd.join() === 'ungrounded' && liveBack, JSON.stringify([liveOk, liveEd, liveBack]));
    // exact places only (grounding.py find_cite): the file edited on disk so the record's anchor is
    // gone and its key is cited once elsewhere -> right after that \cite a "not checked" icon with
    // the earlier verdict; the key cited twice -> the record has no place: both \cites "not checked",
    // without an earlier verdict. The PDF keeps its own text's icon.
    const srcFile = path.join(args.source, args.prefix, g.file);
    const srcText = fs.readFileSync(srcFile, 'utf8');
    const anchorG = gdata.citations.find((c) => c.file === g.file).anchor;
    const gone = srcText.replace(anchorG, 'in the literate style');
    const moved = gone.replace(/\n$/, '') + '\nLiterate programming came first~\\cite{knuth84}.\n';
    const twice = moved + 'And again~\\cite{knuth84}.\n';
    const edWait = async (want) => {
      await page.waitForFunction((want) => {
        const { cm, S } = window.reviewDesk;
        const entry = S.docs.get(S.current);
        if (!entry || entry.doc.getValue() !== want.text) return false;
        const marks = cm.getAllMarks().filter((m) => m.type === 'bookmark' && m.replacedWith && m.replacedWith.classList.contains('gr-mark'));
        return want.n === marks.length && (want.n === 0 || marks[0].replacedWith.dataset.stale === want.stale);
      }, want, { timeout: 15000 }).catch(() => {});
      return edMark(g.file);
    };
    await edMark(g.file);
    fs.writeFileSync(srcFile, moved);
    const em1 = await edWait({ text: moved, n: 1, stale: 'true' });
    const want1 = moved.split('\n').length - 2;   // 0-based line of the new \cite
    const at1 = await page.evaluate(() => { const m = window.reviewDesk.cm.getAllMarks().find((x) => x.replacedWith &&
      x.replacedWith.classList.contains('gr-mark')); return m && m.find(); });
    check('grounding: the sentence changed on disk, its key cited once elsewhere: right after that \\cite a "not checked" icon with the earlier verdict',
      em1.length === 1 && em1[0].state === 'unchecked' && em1[0].stale === 'true' && at1 && at1.line === want1 &&
      em1[0].before === 'Literate programming came first~\\cite{knuth84}', JSON.stringify([em1, at1, want1]));
    fs.writeFileSync(srcFile, twice);
    const em2 = await edWait({ text: twice, n: 2, stale: 'false' });
    const pdfStill = await page.evaluate((sel) => !!document.querySelector(sel), pdfIconSel(g.page, '[data-verdict="grounded"]'));
    // the mark is followed through the journal, not searched again: the \\cite it followed stays its place
    // (not checked, the sentence changed), the new one is no place of the record; the PDF keeps its own
    check('grounding: the key cited twice in the file on disk: the followed \\cite stays the record\'s place (not checked, stale), the added one is not checked; the PDF keeps its own',
      em2.length === 2 && em2.every((m) => m.state === 'unchecked') && em2[0].stale === 'true' && em2[1].stale === 'false' && pdfStill, JSON.stringify([em2, pdfStill]));
    fs.writeFileSync(srcFile, srcText);
    const em3 = await edWait({ text: srcText, n: 1, stale: 'false' });
    check('grounding: the file restored on disk: the verdict icon is back after the anchor\'s \\cite',
      em3.length === 1 && em3[0].state === 'checked' && em3[0].verdict === 'grounded' && em3[0].before.endsWith(anchorG), JSON.stringify(em3));
    // a citation added on disk after the build, with its record: the editor places it (the file on
    // disk), the PDF cannot (the build's source); the popover says the PDF was built before it
    {
      const added = 'Added after the build~\\cite{later99}.';
      const withAdded = srcText.replace(/\n$/, '') + '\n\n' + added + '\n';
      const gAdded = JSON.parse(gtext);
      gAdded.citations.push({ ...gAdded.citations.find((c) => c.file === g.file), id: 'e2e-later99', key: 'later99',
        anchor: added, claim: added, line: withAdded.split('\n').length - 1, verdict: 'grounded' });
      fs.writeFileSync(gfile, JSON.stringify(gAdded, null, 2));
      fs.writeFileSync(srcFile, withAdded);
      const laterSel = '.CodeMirror .gr-mark[data-key="later99"][data-verdict="grounded"]';
      await page.waitForFunction((t) => { const { S } = window.reviewDesk; const e = S.docs.get(S.current); return e && e.doc.getValue() === t; },
        withAdded, { timeout: 15000 }).catch(() => {});
      let laterPop = await page.waitForSelector(laterSel, { timeout: 15000 }).then((el) =>
        el.evaluate((x) => { x.focus(); return document.getElementById('gr-pop').textContent; }), () => null);
      await page.waitForFunction(() => document.getElementById('gr-pop').querySelector('.gr-card').children.length, null, { timeout: 5000 }).catch(() => {});
      laterPop = await page.evaluate(() => document.getElementById('gr-pop').textContent);
      check('grounding: a citation added on disk after the build: its editor icon\'s popover says the PDF was built before it, not that it left the file',
        !!laterPop && laterPop.includes('Not in the current PDF: it was built before this citation was added. Rebuild to place it.') &&
        !laterPop.includes('no longer in the file'), JSON.stringify(laterPop && laterPop.slice(0, 200)));
      await page.evaluate(() => document.activeElement && document.activeElement.blur());
      fs.writeFileSync(gfile, gtext);
      fs.writeFileSync(srcFile, srcText);
      await edWait({ text: srcText, n: 1, stale: 'false' });
    }
    // editing near and inside a \cite in the editor: its icon stays, or goes until the save is placed
    await checkEditKeepsIcons(page, g.file, gdata.citations.find((c) => c.file === g.file).key, check);
    // a \cite typed gets an icon at once, where the server puts its own after the save
    await checkLocalCites(page, g.file, gdata.citations.find((c) => c.file === g.file).key, 'hoare69', check);
    // unsaved edits: an icon goes only when its own \cite is edited, also across a switch to another file
    if (g.real) await checkUnsavedKeepsOthers(page, g.real.file, g.real.key, g.file, check);
    // every icon at the top right of its own label: a key cited twice on a page and on a line,
    // a key list, a \cite at the end of a rendered line and at the start of a source line
    const placed = await checkPlacement(page);
    const wrong = placed.filter((r) => !r.ok);
    check(`grounding: every typeset citation with an icon has it at the top right of its label (${placed.length} placed, ${placed.length - wrong.length} correct)`,
      placed.length >= (g.placed || 1) && !wrong.length,
      wrong.map((r) => `p${r.page} ${r.file}:${r.line} ${r.key}: ${r.why} ${JSON.stringify(r.icons)}`).join(' | '));
    // the example's one real record (its paper ships in cited_papers/): a green shield in the PDF and the editor
    if (g.real) {
      const r = g.real;
      await toPageG(r.page);
      const realSel = pdfIconSel(r.page, `[data-verdict="grounded"][data-key="${r.key}"]`);
      const inPdf = await page.waitForSelector(realSel, { timeout: 5000 }).then((el) =>
        el.evaluate((x) => ({ svg: !!x.querySelector('svg'), stale: x.dataset.stale, label: x.getAttribute('aria-label') })), () => null);
      const inEd = (await edMark(r.file)).filter((m) => m.before.endsWith(`\\cite{${r.key}}`));
      check('grounding: the example\'s real record (its paper in cited_papers/) shows a green shield in the PDF and the editor',
        !!inPdf && inPdf.svg && inPdf.stale === 'false' && /grounded/.test(inPdf.label) && inEd.length === 1 &&
        inEd[0].verdict === 'grounded' && inEd[0].stale === 'false' && inEd[0].svg, JSON.stringify([inPdf, inEd]));
    }
    // a deliberate hover: the popover opens only after the pointer stayed on the icon for the hover delay (1 s;
    // here the test's, the section "defaults" has the real ones); focus opens it at once
    const grSel = pdfIconSel(g.page, '[data-verdict="grounded"]');
    await toPageG(g.page);
    await page.waitForSelector(grSel, { timeout: 5000 }).catch(() => {});
    await page.evaluate((sel) => document.querySelector(sel).scrollIntoView({ block: 'center' }), grSel);
    await page.mouse.move(2, 2);
    await page.waitForSelector('#gr-pop', { state: 'hidden', timeout: 3000 }).catch(() => {});
    await page.hover(grSel);
    const atHalf = await page.isVisible('#gr-pop');
    const atLater = await page.waitForSelector('#gr-pop', { state: 'visible', timeout: 4000 }).then(() => true, () => false);
    check('grounding: hovering an icon shows no popover at once, the popover after the hover delay', !atHalf && atLater, JSON.stringify([atHalf, atLater]));
    await page.mouse.move(2, 2);
    await page.waitForSelector('#gr-pop', { state: 'hidden', timeout: 3000 }).catch(() => {});
    const focused = await page.evaluate((sel) => { document.querySelector(sel).focus(); return !document.getElementById('gr-pop').hidden; }, grSel);
    const redoBtn = await page.evaluate(() => { const b = document.querySelector('#gr-pop button.gr-redo');
      return b && { text: b.textContent.trim(), disabled: b.disabled, svg: !!b.querySelector('svg') }; });
    check('grounding: keyboard focus opens the popover at once, with an enabled "Redo check" button (icon and text)',
      focused && redoBtn && redoBtn.text === 'Redo check' && !redoBtn.disabled && redoBtn.svg, JSON.stringify([focused, redoBtn]));
    // Redo: a Claude chat on exactly the record's \cite, its request in the queue, opened in the comments pane
    await asked(() => page.click('#gr-pop button.gr-redo'));
    await page.waitForSelector('#detail .thread', { timeout: 5000 }).catch(() => {});
    const rq = JSON.parse(execFileSync(cli, ['--data', args.data, 'queue', 'list', args.project, '--json']).toString())
      .filter((q) => /^Redo the grounding check of \\cite\{knuth84\} here \(record /.test(q.text || ''));
    const redoThread = rq.length === 1 && rq[0].thread;
    const opened = redoThread && await page.waitForSelector(`#detail .thread[data-thread="${redoThread}"]`, { timeout: 5000 }).then(() => true, () => false);
    const stored = redoThread && await page.evaluate((id) => window.reviewDesk.S.threads.find((t) => t.id === id), redoThread);
    check('grounding: Redo check makes one Claude chat on exactly the \\cite in the file on disk, queues its request and opens it',
      rq.length === 1 && rq[0].anchor.file === g.file && rq[0].anchor.quote === '\\cite{knuth84}' && opened &&
      stored && stored.claude_chat && stored.grounding, JSON.stringify([rq.map((q) => [q.thread, q.anchor.file, q.anchor.quote]), opened]));
    await page.evaluate((sel) => document.querySelector(sel).focus(), grSel);
    const pendingText = await page.textContent('#gr-pop button.gr-redo').catch(() => '');
    await page.click('#gr-pop button.gr-redo');
    const rq2 = JSON.parse(execFileSync(cli, ['--data', args.data, 'queue', 'list', args.project, '--json']).toString())
      .filter((q) => q.thread === redoThread);
    check('grounding: while the redo is pending the button says so and opens that thread instead of asking again',
      /queued: open thread/.test(pendingText) && rq2.length === 1 &&
      await page.isVisible(`#detail .thread[data-thread="${redoThread}"]`), JSON.stringify([pendingText, rq2.length]));
    if (stored) {   // leave the later checks the comments they expect: the thread goes with its only message
      await page.evaluate(async ([project, id, message]) => {
        await fetch(`/api/p/${project}/comments/${id}/delete`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ message }) });
      }, [args.project, redoThread, threadsListed().find((t) => t.id === redoThread).messages[0].id]);
    }
    // a citation with no record: a hollow "not checked" shield in the PDF and the editor; its popover
    // (after 1 s of hover) asks Claude to ground it. A placeholder \cite{todo...}: a dashed shield whose
    // popover asks for suggestions first.
    if (g.unchecked) {
      const u = g.unchecked;
      const queue = () => JSON.parse(execFileSync(cli, ['--data', args.data, 'queue', 'list', args.project, '--json']).toString());
      const items = await page.evaluate(() => window.reviewDesk.grounding.unchecked.pdf);
      const ui = items.find((i) => i.file === u.file && i.key === u.key && i.state === 'unchecked' && !i.previous && i.at.length);
      const ti = items.find((i) => i.file === u.file && i.key === u.todo && i.state === 'placeholder' && i.at.length);
      const uSel = ui && pdfIconSel(ui.at[0].page, `.gr-unchecked[data-id="${ui.ident}"]`);
      const tSel = ti && pdfIconSel(ti.at[0].page, `.gr-placeholder[data-id="${ti.ident}"]`);
      if (ui) await toPageG(ui.at[0].page);
      if (ti) await toPageG(ti.at[0].page);
      const inPdf = !!uSel && !!tSel && await page.waitForSelector(uSel, { timeout: 5000 }).then(() => true, () => false) &&
        await page.waitForSelector(tSel, { timeout: 5000 }).then(() => true, () => false);
      const ed = await edMark(u.file);
      const edU = ed.filter((m) => m.state === 'unchecked' && m.before.endsWith(`\\cite{${u.key}}`) && m.svg);
      const edT = ed.filter((m) => m.state === 'placeholder' && m.before.endsWith(`\\cite{${u.todo}}`) && m.svg);
      check('grounding: a citation without a record shows the "not checked" icon and a \\cite{todo...} the placeholder icon, in the PDF and the editor',
        inPdf && edU.length === 1 && edT.length === 1, JSON.stringify([!!ui, !!ti, inPdf, ed]));
      if (ui) {
        await toPageG(ui.at[0].page);
        await page.evaluate((sel) => document.querySelector(sel).scrollIntoView({ block: 'center' }), uSel);
        await page.mouse.move(2, 2);
        await page.waitForSelector('#gr-pop', { state: 'hidden', timeout: 3000 }).catch(() => {});
        await page.hover(uSel);
        const early = await page.isVisible('#gr-pop');
        const late = await page.waitForSelector('#gr-pop', { state: 'visible', timeout: 4000 }).then(() => true, () => false);
        const upop = await page.textContent('#gr-pop');
        check('grounding: a not-checked icon\'s popover appears only after the hover delay, with "Ground this citation"',
          !early && late && /^Not checked/.test(upop) && /has not been grounded yet/.test(upop) &&
          (await page.textContent('#gr-pop button.gr-ask')).trim() === 'Ground this citation', JSON.stringify([early, late, upop]));
        await asked(() => page.click('#gr-pop button.gr-ask'));
        await page.waitForSelector('#detail .thread', { timeout: 5000 }).catch(() => {});
        const gq = queue().filter((q) => q.text === `Ground \\cite{${u.key}} here: check it against the sentence as it reads now, with the citation-grounding skill.`);
        const gThread = gq.length === 1 && gq[0].thread;
        await page.evaluate((sel) => document.querySelector(sel).focus(), uSel);
        const gPending = await page.textContent('#gr-pop button.gr-ask').catch(() => '');
        await page.click('#gr-pop button.gr-ask');
        const gq2 = queue().filter((q) => q.thread === gThread);
        check('grounding: "Ground this citation" queues one Claude chat on exactly that \\cite; while pending the button opens it instead',
          gq.length === 1 && gq[0].anchor.file === u.file && gq[0].anchor.quote === `\\cite{${u.key}}` && /queued: open thread/.test(gPending) &&
          gq2.length === 1 && await page.isVisible(`#detail .thread[data-thread="${gThread}"]`),
          JSON.stringify([gq.map((q) => [q.anchor.file, q.anchor.quote]), gPending, gq2.length]));
        await page.evaluate(() => document.activeElement && document.activeElement.blur());
        if (ti) {
          await page.evaluate((sel) => document.querySelector(sel).focus(), tSel);
          const tpop = await page.textContent('#gr-pop');
          const tBtn = await page.textContent('#gr-pop button.gr-ask').catch(() => '');
          await asked(() => page.click('#gr-pop button.gr-ask'));
          const sq = queue().filter((q) => /^Suggest citations for this sentence \(citation-grounding skill/.test(q.text || ''));
          check('grounding: a placeholder\'s popover offers "Suggest citations", which queues a Claude chat on its \\cite asking for candidates first',
            /^Placeholder/.test(tpop) && tBtn.trim() === 'Suggest citations' && sq.length === 1 && sq[0].anchor.quote === `\\cite{${u.todo}}`,
            JSON.stringify([tpop, tBtn, sq.map((q) => q.anchor.quote)]));
          await page.evaluate(() => document.activeElement && document.activeElement.blur());
          // the popover held open by the pointer while the request is claimed and answered: its
          // button follows the comments the page polls (no "in progress" once it is answered)
          if (sq.length === 1) {
            const sThread = sq[0].thread;
            await page.mouse.move(2, 2);
            await page.waitForSelector('#gr-pop', { state: 'hidden', timeout: 3000 }).catch(() => {});
            await page.evaluate((sel) => document.querySelector(sel).scrollIntoView({ block: 'center' }), tSel);
            await page.hover(tSel);
            await page.waitForSelector('#gr-pop', { state: 'visible', timeout: 4000 }).catch(() => {});
            await page.hover('#gr-pop .gr-head');
            const btn = () => page.textContent('#gr-pop button.gr-ask').then((x) => x.trim(), () => '');
            execFileSync(cli, ['--data', args.data, 'queue', 'claim', args.project, sThread, 'finding candidates']);
            await page.waitForFunction(() => /in progress/.test((document.querySelector('#gr-pop button.gr-ask') || {}).textContent || ''),
              null, { timeout: 10000 }).catch(() => {});
            const working = await btn();
            execFileSync(cli, ['--data', args.data, 'queue', 'answer', args.project, sThread, 'Candidates: none in the e2e bib.']);
            await page.waitForFunction(() => !/in progress|queued/.test((document.querySelector('#gr-pop button.gr-ask') || {}).textContent || ''),
              null, { timeout: 10000 }).catch(() => {});
            const finished = await btn();
            check('grounding: an open popover\'s button follows its request: "Suggestions in progress" while claimed, "Suggest citations" once answered',
              working === 'Suggestions in progress: open thread' && finished === 'Suggest citations' && await page.isVisible('#gr-pop'),
              JSON.stringify([working, finished]));
            await page.mouse.move(2, 2);
            await page.evaluate(async ([project, id]) => {   // the chat and its answer go (leave the later checks the comments they expect)
              const t = (await (await fetch(`/api/p/${project}/comments`)).json()).find((x) => x.id === id);   // (with its messages)
              if (t) await fetch(`/api/p/${project}/comments/${id}/delete`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ message: t.messages[0].id }) });
            }, [args.project, sThread]);
          }
        }
        // leave the later checks the comments they expect
        await page.evaluate(async (project) => {
          for (const t of (await (await fetch(`/api/p/${project}/comments`)).json()).filter((x) => x.claude_chat && x.grounding && x.messages.length === 1)) {
            await fetch(`/api/p/${project}/comments/${t.id}/delete`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ message: t.messages[0].id }) });
          }
        }, args.project);
      }
    }
  }
});

section('threads', 'the comments tab, drafts, the list row actions, hitl item comments, comment clicks keeping the layout', async () => {
  await login();
  await openHitl();
  const mine = await addComment(plan.clickLine, MINE);
  await answer(mine.id, ANSWER);
  await addComment(plan.hitlLine, QUEUED);
  let s;
  // -- comments tab: selecting a comment goes to its anchor ----------------------
  await page.click('.tabs button[data-tab=plan]');
  await page.fill('#filter', plan.nodeFilter);
  await page.click(`.plan-row[data-id="${plan.node}"]`);
  await page.waitForFunction((f) => window.reviewDesk.S.current === f, plan.nodeFile);
  await page.fill('#filter', '');
  await page.fill('#detail form.composer.node-comment textarea', 'A comment on the plan node.');
  await page.click('#detail form.composer.node-comment button[type=submit]');
  await page.waitForSelector('#detail .thread');
  await page.waitForTimeout(2500);   // (the poll after the node comment settled)
  const tabReqs = [];
  const onTabReq = (r) => { if (r.method() === 'GET' && /\/(api|ui)\//.test(r.url()) && !/\/live(\?|$)/.test(r.url()) && !/[?&]poll=1/.test(r.url())) tabReqs.push(new URL(r.url()).pathname); };
  page.on('request', onTabReq);
  await page.click('.tabs button[data-tab=comments]');
  await page.waitForSelector('#comments-list .thread-row');
  await page.waitForTimeout(150);   // (the marks and lists fetches a swap used to trigger followed at once)
  page.off('request', onTabReq);
  check('the Comments tab click makes exactly one request (the comments list), no plan, hitl, marks or node fetch',
    tabReqs.length === 1 && /comments/.test(tabReqs[0]), tabReqs.join(' '));
  await page.click(`.thread-row[data-id="${mine.id}"]`);
  await page.waitForFunction((f) => window.reviewDesk.S.current === f, plan.hitlFile);
  await page.waitForFunction((p) => window.reviewDesk.pdf.currentPage() === p, plan.clickPage);
  s = await state();
  check('selecting a comment goes to its anchor in source and PDF', s.line === plan.clickLine && s.hl[0] === plan.clickPage, `${s.file}:${s.line}, p${s.pdfPage}`);
  check('comments tab lists the threads', (await page.locator('.thread-row').count()) >= 3, `${await page.locator('.thread-row').count()} rows`);
  check('comments tab: no unread replies and not working: a row has no count chip (a queued request alone shows none)',
    (await page.locator(`.thread-row[data-id="${mine.id}"] .chip.note`).count()) === 0);
  // -- the count chip is the viewer's unread replies, in every list --
  {
    const hitlThread = await page.evaluate(() => window.reviewDesk.S.threads.find((t) => t.status === 'open' && t.anchor.type === 'hitl'));
    const other = hitlThread ? hitlThread.id : await page.evaluate((id) => window.reviewDesk.S.threads.find((t) => t.id !== id && t.status === 'open').id, mine.id);
    const rowChip = (id) => page.locator(`.thread-row[data-id="${id}"] .chip.note`);
    execFileSync(cli, ['--data', args.data, 'queue', 'answer', args.project, other, 'An unread answer from Claude.']);
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
    await page.waitForFunction((id) => (document.querySelector(`.thread-row[data-id="${id}"] .chip.note`) || {}).textContent === '1', other, { timeout: 15000 }).catch(() => {});
    const unreadChip = [await rowChip(other).textContent().catch(() => null), await rowChip(other).getAttribute('title').catch(() => null)];
    let itemChip = null;
    if (hitlThread) {
      const html = await page.evaluate(async (u) => (await fetch(u, { credentials: 'same-origin' })).text(), `/api/p/${args.project}/ui/hitl`);
      const row = html.split('<div class="row').find((r) => r.includes(`data-id="${hitlThread.anchor.item}"`)) || '';
      itemChip = (row.match(/<span class="chip note[^"]*" title="[^"]*">([^<]*)</) || [])[1];
    }
    check('count chip: Claude\'s reply makes the row chip show 1 unread reply, and the To decide item chip the same sum',
      unreadChip[0] === '1' && unreadChip[1] === '1 unread reply' && (!hitlThread || itemChip === '1'), JSON.stringify({ unreadChip, itemChip, hitl: !!hitlThread }));
    await page.click(`.thread-row[data-id="${other}"]`);
    await page.waitForSelector(`#detail .thread[data-thread="${other}"]`, { timeout: 5000 }).catch(() => {});
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
    await page.waitForFunction((id) => !document.querySelector(`.thread-row[data-id="${id}"] .chip.note`), other, { timeout: 15000 }).catch(() => {});
    check('count chip: opening the thread clears its unread count', (await rowChip(other).count()) === 0);
  }

  // -- reply drafts: a reply typed in thread A outlives opening thread B; sending it clears it --
  {
    const other = await page.evaluate((id) => window.reviewDesk.S.threads.find((t) => t.id !== id && t.status === 'open').id, mine.id);
    const replyBox = '#detail .thread textarea[aria-label=Reply]';
    const open = async (id) => {
      await page.click(`.thread-row[data-id="${id}"]`);
      await page.waitForSelector(`#detail .thread[data-thread="${id}"]`, { timeout: 3000 }).catch(() => {});
    };
    await open(mine.id);
    await page.fill(replyBox, 'A reply left half-written');
    await open(other);
    const inB = await page.inputValue(replyBox);
    await open(mine.id);
    const back = await page.inputValue(replyBox);
    const count = await page.evaluate((id) => window.reviewDesk.S.threads.find((t) => t.id === id).n, mine.id);
    await page.click('#detail .thread form.composer button[type=submit]');
    await page.waitForFunction(([id, n]) => window.reviewDesk.S.threads.find((t) => t.id === id).n > n, [mine.id, count], { timeout: 5000 }).catch(() => {});
    await open(other);
    await open(mine.id);
    // resolved: no reply box and no Reply button, Reopen only; reopened: the reply box again
    const thread = `#detail .thread[data-thread="${mine.id}"]`;
    await page.fill(replyBox, 'Dropped by Resolve');   // resolving clears the reply draft
    await page.click(`${thread} button.quiet`);
    await page.waitForSelector(`${thread}.resolved`, { timeout: 5000 }).catch(() => {});
    const whenResolved = await page.evaluate((sel) => { const b = document.querySelector(sel);
      return b && { boxes: b.querySelectorAll('textarea').length, reply: b.querySelectorAll('button[type=submit]').length,
        reopen: [...b.querySelectorAll('button')].some((x) => x.textContent === 'Reopen') }; }, thread);
    await page.click(`${thread} button.quiet`);
    await page.waitForSelector(`${thread}:not(.resolved) textarea[aria-label=Reply]`, { timeout: 5000 }).catch(() => {});
    const whenReopened = await page.locator(`${thread} button[type=submit]`).count();
    const after = [await page.inputValue(replyBox),
      await page.evaluate((p) => localStorage.getItem('rd-replies-' + p), args.project)];
    check('reply drafts: a reply typed in one thread is kept while another is opened and shown again on return; sending it clears it',
      inB === '' && back === 'A reply left half-written' && after[0] === '' && !/half-written|Dropped/.test(after[1] || ''),
      JSON.stringify([inB, back, after]));
    check('reply drafts: a resolved thread shows no reply box or Reply button, only Reopen; reopened, the reply box is back',
      !!whenResolved && whenResolved.boxes === 0 && whenResolved.reply === 0 && whenResolved.reopen && whenReopened === 1,
      JSON.stringify([whenResolved, whenReopened]));
  }

  // -- drafts: a composer left with text becomes an outline draft at its anchor; an empty one makes none --
  {
    const lineWithText = (from) => page.evaluate((from) => { const { cm } = window.reviewDesk; let l = from;
      while (l < cm.lineCount() - 1 && cm.getLine(l).trim().length < 8) l++; return l; }, from);
    const selectLine = (l) => page.evaluate((l) => { const { cm } = window.reviewDesk; cm.focus();
      cm.setSelection({ line: l, ch: 0 }, { line: l, ch: cm.getLine(l).length }); }, l);
    const queued = (id) => JSON.parse(execFileSync(cli, ['--data', args.data, 'queue', 'list', args.project, '--json']).toString()).filter((e) => e.thread === id);
    const draftLine = await lineWithText(plan.clickLine);   // the line after the comment's (0-based: plan.clickLine + 1)
    const elsewhere = await lineWithText(0);
    const counted = await page.textContent('#count-comments');
    await selectLine(draftLine);
    await page.waitForSelector('.sel-comment:not([hidden])', { timeout: 3000 }).catch(() => {});
    await page.click('.sel-comment');
    await composed();
    await page.keyboard.type('@claude a half-written draft');
    await selectLine(elsewhere);   // a selection elsewhere: the box is left
    await page.waitForSelector('.thread-row.draft', { timeout: 8000 }).catch(() => {});
    await page.waitForSelector('.CodeMirror .rd-cmt-icon.draft', { timeout: 8000 }).catch(() => {});
    const made = await page.evaluate(() => {
      const { S } = window.reviewDesk, t = S.threads.find((x) => x.status === 'draft');
      const icon = document.querySelector('.CodeMirror .rd-cmt-icon.draft'), row = document.querySelector('.thread-row.draft');
      const glyph = (x) => x && [...x.querySelectorAll('svg path')].map((p) => p.getAttribute('d')).join('|');
      const pin = t && document.querySelector(`.pin.draft[data-thread="${t.id}"]`);
      return t && { id: t.id, at: t.at && t.at.line, icon: !!icon && icon.dataset.thread === t.id, label: icon && icon.getAttribute('aria-label'),
        outline: !!icon && icon.querySelector('svg path').getAttribute('fill') === 'none',
        sameShape: !!icon && glyph(icon).split('|')[0] === glyph(document.querySelector('.sel-comment')).split('|')[0],
        size: icon && [icon.offsetWidth, icon.offsetHeight], openOnly: document.getElementById('open-only').checked,
        chip: row && row.querySelector('.chip.draft') && row.querySelector('.chip.draft').textContent,
        rowIcon: !!(row && row.querySelector('.draft-icon svg')), rowButtons: row && [...row.querySelectorAll('.row-act')].map((b) => b.title),
        pin: pin ? pin.getAttribute('aria-label') : null };
    });
    check('drafts: a composer left with text (a selection elsewhere) becomes a draft: an outline comment glyph at its text in the editor (same shape and size, "Draft comment") and a Draft row with the outline glyph, Delete only, kept by "open only"',
      !!made && made.at === draftLine + 1 && made.icon && made.label === 'Draft comment' && made.outline && made.sameShape &&
      made.size[0] === 13 && made.openOnly && made.chip === 'Draft' && made.rowIcon && JSON.stringify(made.rowButtons) === '["Delete draft"]',
      JSON.stringify(made));
    check('drafts: a draft is not counted, its PDF pin is the outline "Draft comment", and its @claude is not queued',
      !!made && await page.textContent('#count-comments') === counted && /^Draft comment/.test(made.pin || '') && queued(made.id).length === 0,
      JSON.stringify([counted, made && made.pin, made && queued(made.id)]));
    // reopened from the editor glyph: the composer with its text; then from the list row
    await page.evaluate(() => { window.reviewDesk.S.selected = null; window.reviewDesk.cm.setCursor({ line: 0, ch: 0 }); });
    await page.click('.CodeMirror .rd-cmt-icon.draft');
    await page.waitForSelector('#detail textarea[data-draft]', { timeout: 3000 }).catch(() => {});
    const fromIcon = await page.inputValue('#detail textarea[data-draft]').catch(() => '');
    await page.evaluate(() => { window.reviewDesk.S.selected = null; });
    await page.click('.thread-row.draft');
    await page.waitForSelector('#detail textarea[data-draft]', { timeout: 3000 }).catch(() => {});
    const fromRow = await page.inputValue('#detail textarea[data-draft]').catch(() => '');
    check('drafts: a click on the draft glyph or on its row reopens the composer at its anchor with its text',
      fromIcon === '@claude a half-written draft' && fromRow === fromIcon && (await page.textContent('#detail h2')).includes('Draft'),
      JSON.stringify([fromIcon, fromRow]));
    // finished and posted: an ordinary comment (queued for Claude now), the draft gone
    await page.click('#detail textarea[data-draft]');
    await page.keyboard.press('End');
    await page.keyboard.type(', now finished.');
    await page.click('#detail form.composer button[type=submit]');
    await page.waitForSelector(`#detail .thread[data-thread="${made && made.id}"]`, { timeout: 5000 }).catch(() => {});
    await page.waitForFunction((id) => (window.reviewDesk.S.threads.find((x) => x.id === id) || {}).status === 'open', made && made.id, { timeout: 5000 }).catch(() => {});   // (the marks come by ajax)
    await idle();
    const posted = await page.evaluate((id) => { const { S } = window.reviewDesk, t = S.threads.find((x) => x.id === id);
      return { status: t && t.status, text: t && t.brief, drafts: S.threads.filter((x) => x.status === 'draft').length,
        rows: document.querySelectorAll('.thread-row.draft').length, icons: document.querySelectorAll('.CodeMirror .rd-cmt-icon.draft').length,
        mark: document.querySelectorAll(`.CodeMirror .rd-cmt[data-thread="${id}"]`).length };
    }, made && made.id);
    check('drafts: posting it makes an ordinary comment (its @claude queued now), the draft, its row and glyph gone',
      posted.status === 'open' && posted.text === '@claude a half-written draft, now finished.' && posted.drafts === 0 && posted.rows === 0 &&
      posted.icons === 0 && posted.mark >= 1 && !!made && queued(made.id).length === 1, JSON.stringify(posted));
    // an empty composer left makes no draft
    await selectLine(elsewhere);
    await page.waitForSelector('.sel-comment:not([hidden])', { timeout: 3000 }).catch(() => {});
    await page.click('.sel-comment');
    await composed();
    await page.keyboard.type('x');
    await page.keyboard.press('Backspace');
    await selectLine(draftLine);
    await idle();
    check('drafts: a composer left empty makes no draft',
      await page.evaluate(() => !window.reviewDesk.S.threads.some((x) => x.status === 'draft') && !document.querySelector('.thread-row.draft')));
    // a draft posted with Ctrl+Enter while its box has the focus and a save is pending: the box
    // leaving the focus after the post (its redraw) saves nothing more, so no error is said
    await selectLine(draftLine);
    await page.waitForSelector('.sel-comment:not([hidden])', { timeout: 3000 }).catch(() => {});
    await page.click('.sel-comment');
    await composed();
    await page.keyboard.type('a draft posted with the keys');
    await selectLine(elsewhere);
    await page.waitForSelector('.thread-row.draft', { timeout: 8000 }).catch(() => {});
    await page.click('.thread-row.draft');
    const box = await page.waitForSelector('#detail textarea[data-draft]', { timeout: 3000 }).catch(() => null);
    const keyed = box && await box.getAttribute('data-draft');
    if (box) { await box.click(); await page.keyboard.press('End'); await page.keyboard.type(', at once'); }
    await page.keyboard.press('Control+Enter');
    await page.waitForFunction((id) => { const t = window.reviewDesk.S.threads.find((x) => x.id === id); return t && t.status === 'open'; },
      keyed, { timeout: 5000 }).catch(() => {});
    if (box) await box.evaluate((el) => el.dispatchEvent(new FocusEvent('blur')));   // the old box left (Chrome: on its removal)
    await idle();
    const keyedOut = await page.evaluate((id) => { const t = window.reviewDesk.S.threads.find((x) => x.id === id), m = document.getElementById('message');
      return { status: t && t.status, text: t && t.brief, error: m.classList.contains('error') ? m.textContent : '' }; }, keyed);
    check('drafts: a draft posted with Ctrl+Enter from its box is posted whole, and the box leaving the focus after it says no error',
      keyedOut.status === 'open' && keyedOut.text === 'a draft posted with the keys, at once' && !keyedOut.error, JSON.stringify(keyedOut));
    // -- comments list: Resolve, Reopen and Delete on the row, without opening the thread --
    const id = made && made.id, rowSel = `.thread-row[data-id="${id}"]`;
    await page.evaluate(() => { window.reviewDesk.S.selected = null; const o = document.getElementById('open-only'); o.checked = false; o.dispatchEvent(new Event('change')); });
    const notOpened = () => page.evaluate(() => window.reviewDesk.S.selected === null);
    await page.click(`${rowSel} .row-resolve`);
    await page.waitForSelector(`${rowSel} .row-reopen`, { timeout: 5000 }).catch(() => {});
    await page.waitForFunction(([id, w]) => (window.reviewDesk.S.threads.find((x) => x.id === id) || {}).status === w, [id, 'resolved'], { timeout: 5000 }).catch(() => {});   // (the marks come by ajax after the list)
    const resolved = [await page.evaluate((id) => window.reviewDesk.S.threads.find((x) => x.id === id).status, id), await notOpened()];
    await page.focus(`${rowSel} .row-reopen`);
    await page.keyboard.press('Enter');
    await page.waitForSelector(`${rowSel} .row-resolve`, { timeout: 5000 }).catch(() => {});
    await page.waitForFunction(([id, w]) => (window.reviewDesk.S.threads.find((x) => x.id === id) || {}).status === w, [id, 'open'], { timeout: 5000 }).catch(() => {});   // (the marks come by ajax after the list)
    const reopened = [await page.evaluate((id) => window.reviewDesk.S.threads.find((x) => x.id === id).status, id), await notOpened()];
    check('comments list: Resolve and Reopen on a row (mouse and keyboard) change the thread\'s status without opening it',
      resolved[0] === 'resolved' && resolved[1] && reopened[0] === 'open' && reopened[1], JSON.stringify([resolved, reopened]));
    await page.click(`${rowSel} .row-delete`);
    const asked = await page.evaluate((sel) => { const c = document.querySelector('#row-confirm:not([hidden])');
      return c && { text: c.textContent, focus: document.activeElement === c.querySelector('button.danger') }; }, rowSel);
    await page.keyboard.press('Escape');
    const kept = await page.evaluate((sel) => !!document.querySelector(sel) && !!document.querySelector('#row-confirm[hidden]'), rowSel);
    await page.click(`${rowSel} .row-delete`);
    await page.click('#row-confirm button.danger');
    await page.waitForFunction((id) => !window.reviewDesk.S.threads.some((x) => x.id === id), id, { timeout: 5000 }).catch(() => {});
    const gone = await page.evaluate((id) => !window.reviewDesk.S.threads.some((x) => x.id === id), id);
    check('comments list: Delete on a row asks in the row (Esc keeps it), then deletes the thread and its request without opening it',
      !!asked && /Delete this comment/.test(asked.text) && asked.focus && kept && gone && await notOpened() && queued(id).length === 0,
      JSON.stringify([asked, kept, gone]));
    // a draft's row: Delete only, which deletes the draft
    await selectLine(draftLine);
    await page.waitForSelector('.sel-comment:not([hidden])', { timeout: 3000 }).catch(() => {});
    await page.click('.sel-comment');
    await composed();
    await page.keyboard.type('a draft to delete');
    await selectLine(elsewhere);
    await page.waitForSelector('.thread-row.draft', { timeout: 8000 }).catch(() => {});
    const draftMade = await page.evaluate(() => window.reviewDesk.S.threads.filter((x) => x.status === 'draft').length);
    await page.evaluate(() => { window.reviewDesk.S.selected = null; });
    await page.click('.thread-row.draft .row-delete');
    await page.click('#row-confirm button.danger');
    await page.waitForFunction(() => !window.reviewDesk.S.threads.some((x) => x.status === 'draft'), null, { timeout: 5000 }).catch(() => {});
    const draftGone = await page.evaluate(() => ({ drafts: window.reviewDesk.S.threads.filter((x) => x.status === 'draft').length,
      icons: document.querySelectorAll('.rd-cmt-icon.draft').length, selected: window.reviewDesk.S.selected }));
    check('comments list: a draft\'s row Delete deletes the draft (its glyph too) without opening it',
      draftGone.drafts === 0 && draftGone.icons === 0 && draftGone.selected === null, JSON.stringify([draftMade, draftGone]));
    await page.evaluate(() => { const o = document.getElementById('open-only'); o.checked = true; o.dispatchEvent(new Event('change')); });
  }

  // -- hitl item comment --------------------------------------------------------
  await page.click('.tabs button[data-tab=hitl]');
  await page.click(`.hitl-row[data-id="${plan.hitl}"]`);
  await page.waitForSelector(`#detail-stamp[data-src="hitl/${plan.hitl}"]`, { state: 'attached' });
  await page.fill('#detail form.composer textarea', 'Agreed with the recommendation.');
  await page.click('#detail form.composer button[type=submit]');
  await page.waitForSelector('#detail .thread');
  await page.click('#detail .thread button.quiet');
  await page.waitForSelector('#detail .thread.resolved');
  // a resolved thread has no reply box: reopened for the reply below, resolved again after it
  await page.click('#detail .thread button.quiet');
  await page.waitForSelector('#detail .thread:not(.resolved) textarea[aria-label=Reply]');
  // a reply being typed survives posting another comment (the panel is redrawn)
  const replying = await page.getAttribute('#detail .thread', 'data-thread');
  await page.fill(`#detail .thread[data-thread="${replying}"] textarea`, 'A reply in progress');
  await page.fill('#detail > form.composer textarea', 'A second comment on the item.');
  await page.click('#detail > form.composer button[type=submit]');
  await page.waitForFunction(() => document.querySelectorAll('#detail .thread').length === 2);
  const drafts = await page.$$eval('#detail textarea', (els) => els.map((e) => [e.closest('[data-thread]') ? e.closest('[data-thread]').dataset.thread : '', e.value]));
  check('text typed in another box of the detail panel survives a post and refresh',
    drafts.every(([id, v]) => v === (id === replying ? 'A reply in progress' : '')) && drafts.some(([id]) => id === replying), JSON.stringify(drafts));
  await page.fill(`#detail .thread[data-thread="${replying}"] textarea`, '');
  await page.click(`#detail .thread[data-thread="${replying}"] button.quiet`);
  await page.waitForSelector(`#detail .thread.resolved[data-thread="${replying}"]`);
  {
    // the To decide item's chip is the sum of the viewer's unread replies over its open threads
    const second = await page.$$eval('#detail .thread:not(.resolved)', (els) => els.map((e) => e.dataset.thread).filter(Boolean)[0]);
    execFileSync(cli, ['--data', args.data, 'queue', 'answer', args.project, second, 'An answer on the item.']);
    const html = await page.evaluate(async (u) => (await fetch(u, { credentials: 'same-origin' })).text(), `/api/p/${args.project}/ui/hitl`);
    const row = html.split('<div class="row').find((r) => r.includes(`data-id="${plan.hitl}"`)) || '';
    const chip = (row.match(/<span class="chip note[^"]*" title="([^"]*)">([^<]*)</) || []).slice(1);
    check('count chip: the To decide item shows the sum of unread replies over its open threads (one Claude reply: 1)',
      chip[0] === '1 unread reply' && chip[1] === '1', JSON.stringify(chip));
  }

  // -- clicking a comment never changes the layout: a hidden pane stays hidden, a shown one goes to the comment --
  {
    const shownPanes = () => page.$$eval('#panes > .pane', (els) => els.filter((e) => !e.hidden).map((e) => e.dataset.pane).join());
    // the panes `want` shown, and a PDF shown again back at its place and width (ResizeObserver) before what follows
    const showOnly = async (want) => { await page.evaluate((w) => window.reviewDesk.layout.set(w), want); await steady(); };
    const layout0 = await page.evaluate(() => [...window.reviewDesk.layout.visible]);
    const openOnly0 = await page.isChecked('#open-only');
    // (the page holds marks of source and PDF comments only: a plan node's or an item's thread is found by its row's anchor)
    const ids = await page.evaluate(async () => { const { S } = window.reviewDesk;
      const all = await (await fetch(`/api/p/${S.project}/comments`)).json();
      const T = Array.isArray(all) ? all : all.threads || [], f = (k) => (T.find((t) => t.anchor.type === k) || {}).id;
      return { plan: f('plan'), hitl: f('hitl') }; });
    const want = await page.evaluate((id) => { const { S } = window.reviewDesk, t = S.threads.find((x) => x.id === id);
      return S.sync.forward(t.anchor.file, t.at.line)[0].page; }, mine.id);
    // the PDF scrolled to its far end from the comment's page, so that the place is off screen (a quiet go scrolls only then)
    const away = () => page.evaluate((w) => { const box = document.querySelector('.pdf-scroll'); box.scrollTop = w === 1 ? box.scrollHeight : 0; }, want);
    const atWant = () => page.waitForFunction((w) => window.reviewDesk.pdf.currentPage() === w, want, { timeout: 3000 }).then(() => true, () => false);
    // click with nothing selected, then wait for the selection and any going there
    const pick = async (id, sel) => {
      await page.evaluate(() => { window.reviewDesk.S.selected = null; window.reviewDesk.cm.setCursor({ line: 0, ch: 0 }); });
      await page.click(sel);
      await page.waitForFunction((i) => (window.reviewDesk.S.selected || {}).id === i, id, { timeout: 3000 }).catch(() => {});
      await idle();
    };
    const cursorLine = () => page.evaluate(() => window.reviewDesk.cm.getCursor().line + 1);
    await page.click('.tabs button[data-tab=comments]');
    if (openOnly0) await page.click('#open-only');   // the resolved ones too
    // the comment list, PDF and editor hidden: comments on source text, a plan node, an item to decide
    await showOnly(['side']);
    const rows = [];
    for (const [k, id] of [['source', mine.id], ['plan', ids.plan], ['hitl', ids.hitl]]) {
      await pick(id, `.thread-row[data-id="${id}"]`);
      rows.push(`${k}:${await shownPanes()}`);
    }
    check('layout: clicking a comment in the list (on source text, a plan node, an item to decide) with the PDF and editor hidden leaves the shown panes unchanged',
      !!ids.plan && !!ids.hitl && rows.every((r) => r.endsWith(':side')), rows.join(' | '));
    // the comment list with the PDF shown: it scrolls to the comment's place
    await showOnly(['editor', 'pdf', 'side']);
    await away();
    await pick(mine.id, `.thread-row[data-id="${mine.id}"]`);
    const rowPdf = [await shownPanes(), await atWant()];
    check('layout: clicking a comment in the list with the PDF shown scrolls it to the comment\'s place, the panes unchanged',
      rowPdf[0] === 'editor,pdf,side' && rowPdf[1], JSON.stringify(rowPdf));
    // a PDF pin with the comment list and detail hidden (and the editor hidden, then shown: it goes to the line)
    const pinSel2 = `.pin[data-thread="${mine.id}"]`;
    await showOnly(['pdf']);
    await page.evaluate((w) => window.reviewDesk.pdf.scrollTo(w, 0), want);
    await page.waitForSelector(pinSel2, { timeout: 10000 }).catch(() => {});
    await pick(mine.id, pinSel2);
    const pinAlone = await shownPanes();
    await showOnly(['editor', 'pdf']);
    await page.waitForSelector(pinSel2, { timeout: 10000 }).catch(() => {});
    await pick(mine.id, pinSel2);
    const pinEd = [await shownPanes(), await cursorLine()];
    check('layout: clicking a comment pin with the comment list and detail hidden leaves the shown panes unchanged; a shown editor goes to its line',
      pinAlone === 'pdf' && pinEd[0] === 'editor,pdf' && pinEd[1] === mine.anchor.line, JSON.stringify([pinAlone, pinEd, mine.anchor.line]));
    // an editor comment mark with the comment list and detail hidden (PDF hidden, then shown: it scrolls there)
    const markSel = `.CodeMirror :is(.rd-cmt, .rd-cmt-icon)[data-thread="${mine.id}"]`;   // open: highlight; resolved: glyph
    await showOnly(['editor']);
    await pick(mine.id, markSel);
    const markAlone = await shownPanes();
    await showOnly(['editor', 'pdf']);
    await away();
    await page.waitForTimeout(450);   // a click of its own, not a double click with the one before on the same mark (CodeMirror: 400 ms)
    await pick(mine.id, markSel);
    const markPdf = [await shownPanes(), await atWant(), await page.evaluate(() => { const { pdf, cm } = window.reviewDesk;
      return { page: pdf.currentPage(), top: document.querySelector('.pdf-scroll').scrollTop, rects: (pdf.rects || []).map((r) => [r.page, Math.round(r.y)]),
        line: cm.getCursor().line + 1, sel: cm.somethingSelected(), msg: document.getElementById('message').textContent }; })];
    check('layout: clicking an editor comment mark with the comment list and detail hidden leaves them hidden; a shown PDF scrolls to its place',
      markAlone === 'editor' && markPdf[0] === 'editor,pdf' && markPdf[1], JSON.stringify([markAlone, markPdf]));
    await showOnly(layout0);
    if (openOnly0) await page.click('#open-only');
    await page.click('.tabs button[data-tab=hitl]');
  }
});

section('verdicts', 'hitl verdicts: approve, revise, withdraw', async () => {
  await login();
  await page.click('.tabs button[data-tab=hitl]');
  // -- hitl verdicts: approve, revise with feedback, withdraw ------------------------
  if (plan.approve) {
    const rows = () => page.$$eval('.hitl-row', (els) => els.map((e) => e.dataset.id));
    const before = await rows();
    await page.click(`.hitl-row[data-id="${plan.approve}"]`);
    await page.click('#detail .verdict-box button.approve');
    await page.waitForFunction((id) => !document.querySelector(`.hitl-row[data-id="${id}"]`), plan.approve);
    await page.click(`.hitl-row[data-id="${plan.revise}"]`);
    await page.click('#detail .verdict-box button.revise');
    await page.waitForSelector('#detail .revise-form textarea:focus');
    await page.keyboard.press('Escape');
    const cancelled = await page.locator('#detail .revise-form').count() === 0;
    await page.click('#detail .verdict-box button.revise');
    await page.fill('#detail .revise-form textarea', 'Shorten the second paragraph.');
    await page.click('#detail .revise-form button[type=submit]');
    await page.waitForFunction((id) => !document.querySelector(`.hitl-row[data-id="${id}"]`), plan.revise);
    const after = await rows();
    const vq = JSON.parse(execFileSync(cli, ['--data', args.data, 'queue', 'list', args.project, '--json']).toString())
      .filter((q) => q.verdict);
    check('Approve and Revise (Esc cancels the box; feedback sent) land in the queue as verdicts',
      cancelled && vq.some((q) => q.verdict === 'approve' && q.anchor.item === plan.approve) &&
      vq.some((q) => q.verdict === 'revise' && q.anchor.item === plan.revise && q.text === 'Shorten the second paragraph.'), JSON.stringify(vq.map((q) => [q.verdict, q.anchor.item, q.text])));
    check('a settled item drops out of the list and the next one moves up',
      before.includes(plan.approve) && before.includes(plan.revise) && !after.includes(plan.approve) && !after.includes(plan.revise) &&
      after.length === before.length - 2, `${before.join()} -> ${after.join()}`);
    await page.check('#show-settled');   // (the list from the server again: its rows once in)
    await page.waitForSelector(`.hitl-row[data-id="${plan.approve}"]`, { timeout: 5000 }).catch(() => {});
    const badges = await page.evaluate(([a, r]) => [a, r].map((id) => {
      const row = document.querySelector(`.hitl-row[data-id="${id}"]`);
      return row ? (row.querySelector('.chip.verdict') || {}).textContent : null;
    }), [plan.approve, plan.revise]);
    check('"show settled" lists them with their badge', badges.join() === 'Approved,Revise requested', badges.join());
    await page.click(`.hitl-row[data-id="${plan.approve}"]`);
    await page.click('#detail .verdict-box button[aria-label="Withdraw the verdict on this item"]');
    await page.waitForSelector('#detail .verdict-box button.approve');
    await page.uncheck('#show-settled');
    await page.waitForFunction((id) => !document.querySelector(`.hitl-row[data-id="${id}"]`), plan.revise, { timeout: 5000 }).catch(() => {});
    const back = await rows();
    const left = JSON.parse(execFileSync(cli, ['--data', args.data, 'queue', 'list', args.project, '--json']).toString()).filter((q) => q.verdict);
    check('a withdrawn verdict puts the item back in the list and takes it out of the queue',
      back.includes(plan.approve) && !back.includes(plan.revise) && left.length === 1 && left[0].verdict === 'revise', back.join());
  }
});

section('goals', 'angles and a plan node\'s goal data', async () => {
  await login();
  // -- angles -------------------------------------------------------------------
  execFileSync(cli, ['--data', args.data, 'angles', 'add', args.project, plan.node,
    'Group the methods by mechanism, not by date', '--outline', '1. gradient\n2. perturbation\n3. surrogates']);
  await page.click('.tabs button[data-tab=plan]');
  await page.fill('#filter', plan.nodeFilter);
  await page.click(`.plan-row[data-id="${plan.node}"]`);
  await page.fill('#filter', '');
  await page.waitForSelector('#detail .angle');
  await page.fill('#detail form.node-comment textarea', 'Tell it as a history, oldest method first');
  await page.click('#detail form.node-comment button.add-as-angle');
  await page.waitForFunction(() => document.querySelectorAll('#detail .angle').length === 2);
  await page.click('#detail .angle:nth-of-type(2) .link');
  await page.fill('#detail .angle input[type=text]', 'Tell it as a short history, oldest method first');
  await page.click('#detail .angle form button[type=submit]');
  await page.waitForFunction(() => /short history/.test(document.querySelector('#detail').textContent));
  await page.check('#detail .angle:nth-of-type(1) input[type=radio]');
  await page.waitForSelector('#detail .angle.chosen');
  const choices = JSON.parse(execFileSync(cli, ['--data', args.data, 'angles', 'choices', args.project, '--json']).toString());
  const choice = choices.find((c) => c.unit === 'plan:' + plan.node);
  check('angles: CLI proposal shown, own angle added and edited, choice recorded with author and time',
    choice && choice.chosen_by === args.user && choice.proposed_by === 'Claude' && !!choice.time, choice && `${choice.chosen_by} chose "${choice.statement}"`);
  await shot('5-angles');

  // -- goal data: a plan node's <id>.goal.json (goaldata.py), shown in its detail panel ----
  if (plan.goal) {
    const G = plan.goal, gunit = `plan:${G.node}`;
    // what the writing loop runs when a unit's angles are ready
    const post = (statement, round, rank, ref) => execFileSync(cli, ['--data', args.data, 'angles', 'add', args.project, gunit, statement,
      '--outline', 'Axis: tone\nForegrounds: the reason\nGives up: generality', '--round', String(round), '--rank', String(rank), '--ref', ref]).toString();
    post('Question first: ask the question, then cite the evidence', 1, 1, 'r1a');
    post('Evidence first: cite the evidence, then draw the question', 1, 2, 'r1b');
    post('Question as a contrast: set trained models against older programs', 2, 2, 'r2b');
    post('One-line question: one short sentence asks it', 2, 1, 'r2a');
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
    await page.fill('#filter', '');
    await page.dispatchEvent('#filter', 'input');
    const row = `.plan-row[data-id="${G.node}"]`;
    await page.waitForSelector(row);
    check('the plan tree is the only tree: no Goals tab; a node with goal data shows its writing-loop status',
      !(await page.$('.tabs button[data-tab=goals]')) && (await page.textContent(`${row} .goal-chip`)) === G.status,
      await page.textContent(row));
    await page.click(row);
    await page.waitForSelector('#detail .angles > .angle');
    const order = await page.$$eval('#detail .angles > .angle', (els) => els.map((e) => e.dataset.ref));
    const earlier = await page.locator('#detail details.earlier .angle').count();
    const shown = await page.evaluate(() => ({ takeaway: document.querySelector('#detail .takeaway').textContent,
      sentences: document.querySelectorAll('#detail .sentences li').length, requests: [...document.querySelectorAll('#detail h3, #detail label')].filter((e) => /Requests/.test(e.textContent)).length,
      boxes: document.querySelectorAll('#detail .goal-tab textarea, #detail .goal-tab input[type=text]').length,
      addAngle: [...document.querySelectorAll('#detail button')].filter((b) => b.textContent === 'Add angle').length,
      status: document.querySelector('#detail button.status-edit[data-status-kind="goal"]').textContent }));
    check('a plan node shows its goal data: takeaway, loop status and sentences, no requests; one text box in its Goal tab (the goal), no Add angle button; the current round first, ranked; earlier rounds folded',
      shown.takeaway === G.takeaway && shown.sentences === 2 && shown.requests === 0 && shown.boxes === 1 && shown.addAngle === 0 && shown.status.includes(G.status) &&
      order.join() === 'r2a,r2b' && earlier === 2 && /Round 2 · variants of r1a/.test(await page.textContent('#detail .round-head')),
      JSON.stringify([shown, order, earlier]));
    await page.check('#detail .angles > .angle[data-ref="r2b"] input[type=radio]');
    await page.waitForSelector('#detail .angle.chosen[data-ref="r2b"]');
    await page.fill('#detail form.node-comment textarea', 'Skip the question and start with the evidence');
    await page.click('#detail form.node-comment button.add-as-angle');
    await page.waitForFunction(() => document.querySelectorAll('#detail .angles > .angle').length === 3);
    await page.click('#detail .angle[data-ref="r2b"] button.link');
    await page.fill('#detail .angle form input[type=text]', 'Question as a contrast: set trained models against a short program');
    await page.click('#detail .angle form button[type=submit]');
    await page.waitForFunction(() => /short program/.test(document.querySelector('#detail .angles').textContent));
    await page.fill('#detail > form.composer textarea', 'like r2a but name the paper');
    await page.click('#detail > form.composer button[type=submit]');
    await page.waitForSelector('#detail .thread');
    const back = JSON.parse(execFileSync(cli, ['--data', args.data, 'angles', 'status', args.project, gunit, '--json']).toString()).units[0];
    check('goal data: choice, edit and a request for variants read back by `angles status` as the writing loop reads them',
      back.chosen && back.ref === 'r2b' && back.round === 2 && back.chosen_by === args.user && back.proposed_by === 'Claude' &&
      back.edited === true && /short program/.test(back.statement) && back.comments.length === 1 &&
      back.comments[0].text === 'like r2a but name the paper', JSON.stringify(back).slice(0, 160));
    await shot('7-goal-tree');
    // the loop status: its own menu, written to the node's goal data only (the throwaway plan dir)
    await page.click('#detail button.status-edit[data-status-kind="goal"]');
    await page.waitForSelector('.status-menu');
    const items = await page.$$eval('.status-menu-item', (els) => els.map((b) => b.dataset.status));
    await page.click('.status-menu-item[data-status="angle-chosen"]');
    await page.waitForSelector('#detail button.status-edit[data-status-kind="goal"][data-status="angle-chosen"]');   // the goal data is not in the page's plan; the detail shows it
    const plansCopy = path.join(path.dirname(args.data), path.basename(args.data) + '-plans', 'paper');
    const goalOn = (dir) => JSON.parse(fs.readFileSync(path.join(dir, G.node + '.goal.json'), 'utf8')).goal.status;
    const planOn = (dir) => (fs.readFileSync(path.join(dir, G.node + '.md'), 'utf8').match(/^status: (\w+)/m) || [])[1];
    const example = path.resolve(here, '..', '..', 'examples', 'paper-plans');
    check('goal data: the loop status menu lists the writing-loop statuses; a pick changes the goal data only, not the plan status, in the throwaway plan dir only',
      items[0] === 'goal-set' && items.includes('angle-chosen') && !items.includes('trial') && goalOn(plansCopy) === 'angle-chosen' &&
      planOn(plansCopy) === G.planStatus && goalOn(example) === G.status && (await page.textContent(`${row} .goal-chip`)) === 'angle-chosen',
      JSON.stringify([items.length, goalOn(plansCopy), planOn(plansCopy)]));
    await page.click('.tabs button[data-tab=comments]');
    check('the comment on the node is listed with its plan node', new RegExp(`Plan: ${G.title}`).test(await page.textContent(`.thread-row[data-id="${back.comments[0].id}"]`)));
  }
});

section('status', 'status marks, exact label places, the status menu', async () => {
  await login();
  // status marks: the plan pane's status icons in the editor gutter and the PDF margin (statusmarks.js)
  if (plan.goal) {
    await page.evaluate((f) => window.reviewDesk.openFile(f), plan.nodeFile);
    // the editor lines (1-based) of the gutter marks, with their class and text
    const gutterMarks = () => page.evaluate(() => {
      const { cm } = window.reviewDesk, out = [];
      for (let i = 0; i < cm.lineCount(); i++) {
        const m = (cm.lineInfo(i).gutterMarkers || {})['rd-status'];
        if (m) for (const x of m.marks) out.push({ line: i + 1, kind: x.sel.kind, id: x.sel.id, cls: m.className, text: m.textContent });
      }
      return out;
    });
    // a PDF mark and the text-layer line it should sit beside, in window coordinates
    const pdfMark = (kind, id, pageNo, words) => page.evaluate(([kind, id, pageNo, words]) => {
      const el = document.querySelector(`.page[data-page-number="${pageNo}"] .status-mark[data-kind="${kind}"][data-id="${id}"]`);
      if (!el) return null;
      const span = [...document.querySelectorAll(`.page[data-page-number="${pageNo}"] .textLayer span`)].find((s) => s.textContent.includes(words));
      const r = el.getBoundingClientRect(), t = span ? span.getBoundingClientRect() : null;
      const bars = [...el.closest('.page').querySelectorAll('.change-bar')].map((b) => b.getBoundingClientRect().left);
      return { text: el.textContent, cls: el.className, label: el.getAttribute('aria-label'), left: r.left, right: r.right, top: r.top, bottom: r.bottom,
               textLeft: t && t.left, textMid: t && (t.top + t.bottom) / 2, clearOfBars: bars.every((x) => r.right <= x) };
    }, [kind, id, pageNo, words]);
    const toPage = async (n) => {
      await page.evaluate((n) => window.reviewDesk.pdf.scrollTo(n, 0), n);
      await page.waitForSelector(`.page[data-page-number="${n}"][data-loaded]`, { timeout: 60000 });
    };
    await toPage(plan.nodePage);
    await page.waitForSelector(`.status-mark[data-kind="plan"][data-id="${plan.node}"]`);
    const nodeLine = await page.evaluate((id) => window.reviewDesk.S.plan.nodes[id].source.line, plan.node);
    let gm = await gutterMarks();
    const pg = gm.find((m) => m.kind === 'plan' && m.id === plan.node);
    check('status marks: the plan node shows its status icon (done: green tick) in the editor gutter at its line',
      pg && pg.line === nodeLine && pg.text === '✓' && /st-done/.test(pg.cls), JSON.stringify(pg));
    const pm = await pdfMark('plan', plan.node, plan.nodePage, plan.nodeFilter);
    check('status marks: the same icon in the PDF margin, just left of the node\'s heading and level with it, clear of the change bars',
      pm && pm.text === '✓' && /st-done/.test(pm.cls) && pm.right < pm.textLeft && pm.textLeft - pm.right < 60 &&
      pm.top <= pm.textMid && pm.bottom >= pm.textMid && pm.clearOfBars && /^Plan node 2\.1 Details · done/.test(pm.label), JSON.stringify(pm));
    // a click selects the node and keeps the layout: hidden panes stay hidden
    const panes = () => page.$$eval('#panes > .pane', (els) => els.filter((e) => !e.hidden).map((e) => e.dataset.pane).join());
    await page.click('.pane-toggle[data-pane="side"]');
    const before = await panes();
    await toPage(plan.nodePage);
    await page.click(`.page[data-page-number="${plan.nodePage}"] .status-mark[data-kind="plan"][data-id="${plan.node}"]`);
    await page.waitForFunction((id) => { const s = window.reviewDesk.S.selected; return s && s.kind === 'plan' && s.id === id; }, plan.node);
    const afterPdf = await panes();
    await page.click('.pane-toggle[data-pane="pdf"]');
    const noPdf = await panes();
    await page.click(`.CodeMirror .rd-status-mark[data-kind="plan"][data-id="${plan.goal.gutterNode}"]`);
    await page.waitForFunction((id) => { const s = window.reviewDesk.S.selected; return s && s.kind === 'plan' && s.id === id; }, plan.goal.gutterNode);
    await idle();
    const afterGutter = await panes();
    const focusable = await page.evaluate(() => { const b = document.querySelector('#pdf .status-mark'); return !!b && b.tagName === 'BUTTON' && b.tabIndex === 0; });
    await page.click('.pane-toggle[data-pane="pdf"]');
    await page.click('.pane-toggle[data-pane="side"]');
    check('status marks: clicking a mark (PDF or gutter) selects its node and keeps the layout; the PDF marks are focusable buttons',
      before === 'plan,editor,pdf' && afterPdf === before && noPdf === 'plan,editor' && afterGutter === noPdf && focusable,
      `${before} | ${afterPdf} | ${noPdf} | ${afterGutter}`);
    // the settings toggle hides them (remembered) and shows them again
    await settingClick('#status-marks');
    gm = await gutterMarks();
    const off = { pressed: await page.getAttribute('#status-marks', 'aria-pressed'), pdf: await page.locator('.status-mark').count(), gutter: gm.length,
                  stored: await page.evaluate(async (proj) => { for (let i = 0; i < 20; i++) {
                    const t = ((await (await fetch(`/api/p/${encodeURIComponent(proj)}/ui/state`, { credentials: 'same-origin' })).json()).toggles) || {};
                    if (t.statusMarks === false) return 'off'; await new Promise((r) => setTimeout(r, 100)); } return null; }, args.project) };
    await settingClick('#status-marks');
    await page.waitForSelector(`.status-mark[data-kind="plan"][data-id="${plan.node}"]`);
    const on = { pressed: await page.getAttribute('#status-marks', 'aria-pressed'), gutter: (await gutterMarks()).length };
    check('status marks: the settings toggle hides them in the gutter and the PDF (remembered) and shows them again',
      off.pressed === 'false' && off.pdf === 0 && off.gutter === 0 && off.stored === 'off' && on.pressed === 'true' && on.gutter > 0,
      JSON.stringify([off, on]));
    await shot('12-status-marks');
  }

  // exact places: a lone \label line has its label's place from the build (labels.json); no
  // other line stands in for a line that typesets nothing, and no nearest box for a PDF point
  if (plan.label) {
    const L = plan.label;
    await page.evaluate((n) => window.reviewDesk.pdf.scrollTo(n, 0), L.page);
    await page.waitForSelector(`.page[data-page-number="${L.page}"][data-loaded]`, { timeout: 60000 });
    await page.waitForSelector(`.page[data-page-number="${L.page}"] .status-mark[data-kind="plan"][data-id="${L.node}"]`);
    const placed = await page.evaluate((L) => {
      const { S, pdf, statusMarks } = window.reviewDesk;
      const e = S.labels.at(L.file, L.line, L.key);
      const el = document.querySelector(`.page[data-page-number="${L.page}"] .status-mark[data-kind="plan"][data-id="${L.node}"]`);
      const r = el.getBoundingClientRect(), p = pdf.pageEl(L.page).getBoundingClientRect();
      const out = { label: e, boxes: S.sync.forward(L.file, L.line).length, markMid: ((r.top + r.bottom) / 2 - p.top) / pdf.scale };
      // without the label's place the node has no mark: no heading above, no next text line
      const kept = S.labels;
      S.labels = new kept.constructor(null);
      statusMarks.update();
      out.without = { rect: (statusMarks.marks.find((m) => m.sel.id === L.node) || {}).rect || null,
                      shown: !!document.querySelector(`#pdf .status-mark[data-kind="plan"][data-id="${L.node}"]`) };
      S.labels = kept;
      statusMarks.update();
      return out;
    }, L);
    check('a lone \\label line: the build gives the label its exact PDF place, and the plan node\'s PDF mark is level with it',
      placed.label && placed.label.page === L.page && placed.boxes === 0 && Math.abs(placed.markMid - placed.label.y) < 0.5,
      JSON.stringify(placed));
    check('a plan node whose label has no exact place gets no PDF mark (no heading above or next text stands in)',
      placed.without.rect === null && !placed.without.shown, JSON.stringify(placed.without));
    // forward search on a comment line: nothing, and it says so (no gap search to a later line)
    await page.evaluate((f) => window.reviewDesk.openFile(f), L.commentFile);
    await page.waitForFunction((f) => window.reviewDesk.S.current === f, L.commentFile);
    const comment = await page.evaluate(async (line) => {
      const { cm, pdf } = window.reviewDesk;
      pdf.highlight([]);
      cm.scrollIntoView({ line: line - 1, ch: 0 }, 200);
      await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
      const c = cm.charCoords({ line: line - 1, ch: 3 }, 'window');
      return { x: c.left + 2, y: (c.top + c.bottom) / 2 };
    }, L.commentLine);
    await page.mouse.click(comment.x, comment.y);
    await idle();
    const commentState = await page.evaluate(() => ({ line: window.reviewDesk.cm.getCursor().line + 1,
                                                      rects: (window.reviewDesk.pdf.rects || []).length }));
    check('a click on a line that typesets nothing highlights nothing in the PDF (no later or earlier line stands in)',
      commentState.line === L.commentLine && commentState.rects === 0, JSON.stringify(commentState));
    // inverse search on a page margin: no box holds the point, so no source place
    const before = await page.evaluate(() => window.reviewDesk.S.current);
    await page.evaluate((n) => window.reviewDesk.pdf.scrollTo(n, 0), L.page);
    const margin = await page.evaluate((n) => { const p = window.reviewDesk.pdf.pageEl(n).getBoundingClientRect();
      return { x: p.left + 6, y: p.top + 40 }; }, L.page);
    await page.mouse.dblclick(margin.x, margin.y);
    await page.waitForFunction(() => /No source place here/.test(document.getElementById('message').textContent), null, { timeout: 5000 }).catch(() => {});
    await idle();
    const inv = await page.evaluate(() => ({ file: window.reviewDesk.S.current, message: document.getElementById('message').textContent }));
    check('a double-click in the PDF outside every typeset box says there is no source place (no nearest box)',
      inv.file === before && /No source place here/.test(inv.message), JSON.stringify(inv));
  }

  // status edit: a right-click on a mark opens the status menu; a pick goes through the plans
  // tool (run.sh gives the server a throwaway copy of the plan dir) and the roll-up shows at once
  if (plan.goal) {
    const node = '01-intro-contribution', parent = '01-intro', file = 'sections/intro.tex';
    await page.click('.tabs button[data-tab=plan]');
    await page.evaluate((f) => window.reviewDesk.openFile(f), file);
    await page.evaluate(() => window.reviewDesk.pdf.scrollTo(1, 0));
    const markSel = `.page[data-page-number="1"] .status-mark[data-kind="plan"][data-id="${node}"]`;
    await page.waitForSelector(markSel, { timeout: 60000 });
    await page.click(markSel, { button: 'right' });
    await page.waitForSelector('.status-menu');
    const menu = await page.evaluate(() => ({ items: [...document.querySelectorAll('.status-menu-item')].map((b) => b.dataset.status),
      checked: (document.querySelector('.status-menu-item[aria-checked="true"]') || {}).dataset?.status,
      focused: document.activeElement && document.activeElement.dataset.status }));
    await page.keyboard.press('Escape');
    const closed = await page.evaluate((s) => !document.querySelector('.status-menu') && document.activeElement === document.querySelector(s), markSel);
    check('status edit: a right-click on a PDF mark opens the menu of the plan statuses (current one checked and focused); Esc closes it and gives the focus back',
      menu.items.join() === 'live,trial,done,stale,draft,backlog,redo' && menu.checked === 'trial' && menu.focused === 'trial' && closed,
      JSON.stringify([menu, closed]));
    // the keyboard path: Shift+F10 on the focused mark, arrows, Enter
    await page.focus(markSel);
    await page.keyboard.press('Shift+F10');
    await page.waitForSelector('.status-menu');
    await page.keyboard.press('ArrowUp');     // trial -> live
    await page.keyboard.press('Enter');
    await page.waitForFunction(([n, p]) => { const s = window.reviewDesk.S.plan.nodes; return s[n].status === 'live' && s[p].status === 'live'; }, [node, parent]);
    await page.waitForSelector(`${markSel}.st-live`);
    await page.waitForSelector(`.plan-row[data-id="${node}"] .status.st-live`);   // the plan pane's swap may come after the event
    const after = await page.evaluate(([n, p, s]) => {
      const { cm } = window.reviewDesk;
      let gutter = null;
      for (let i = 0; i < cm.lineCount(); i++) {
        const m = (cm.lineInfo(i).gutterMarkers || {})['rd-status'];
        if (m && m.marks.some((x) => x.sel.id === n)) gutter = { text: m.textContent, cls: m.className };
      }
      const row = (id) => { const el = document.querySelector(`.plan-row[data-id="${id}"] .status`); return el && el.textContent + ' ' + el.className; };
      return { pdf: document.querySelector(s).textContent, gutter, node: row(n), parent: row(p) };
    }, [node, parent, markSel]);
    const plansDir = path.join(path.dirname(args.data), path.basename(args.data) + '-plans', 'paper');
    const onDisk = (id, dir) => (fs.readFileSync(path.join(dir, id + '.md'), 'utf8').match(/^status: (\w+)/m) || [])[1];
    const example = path.resolve(here, '..', '..', 'examples', 'paper-plans');
    check('status edit: picking "live" from the keyboard updates the PDF mark, the gutter mark and the plan pane, with the parent rolled up from trial to live, in the throwaway plan dir only',
      after.pdf === '●' && after.gutter && after.gutter.text === '●' && /st-live/.test(after.gutter.cls) &&
      /^● .*st-live/.test(after.node) && /^● .*st-live/.test(after.parent) &&
      onDisk(node, plansDir) === 'live' && onDisk(parent, plansDir) === 'live' && onDisk(node, example) === 'trial',
      JSON.stringify(after));
    // the plan pane's icon and the detail panel's chip open the same menu
    await page.click(`.plan-row[data-id="${node}"] button.status-edit`);
    const fromPane = await page.isVisible('.status-menu');
    await page.keyboard.press('Escape');
    const selected = await page.evaluate(() => window.reviewDesk.S.selected);
    check('status edit: the plan pane\'s status icon opens the menu without selecting the row',
      fromPane && !(selected && selected.id === node && selected.kind === 'plan'), JSON.stringify(selected));
  }
  // -- a done node whose paragraph text changes outside a reviewer's editor save goes back to trial --
  if (plan.paragraph) {
    const P = plan.paragraph;
    const srcPath = path.join(args.source, args.prefix, P.file);
    const original = fs.readFileSync(srcPath, 'utf8');
    const planFile = path.join(`${args.data}-plans`, args.project, P.node + '.md');
    const onDisk = () => (fs.readFileSync(planFile, 'utf8').match(/^status: (\w+)/m) || [])[1];
    const shown = (st) => page.waitForFunction(([id, x]) => window.reviewDesk.S.plan.nodes[id].status === x, [P.node, st], { timeout: 20000 }).then(() => true, () => false);
    const polled = async () => { const n = await page.evaluate(() => window.reviewDesk.polls);
      await page.waitForFunction((m) => window.reviewDesk.polls >= m + 2, n, { timeout: 20000 }); };
    await page.click('.tabs button[data-tab=plan]');
    await page.evaluate((f) => window.reviewDesk.openFile(f), P.file);
    await page.waitForFunction((f) => window.reviewDesk.S.current === f, P.file);
    await page.fill('#filter', '');
    await page.click(`.plan-row[data-id="${P.node}"] button.status-edit`);
    await page.click('.status-menu-item[data-status="done"]');
    check('done paragraphs: the reviewer sets the node done in the desk', await shown('done') && onDisk() === 'done', onDisk());
    // the reviewer's own save in the editor of its paragraph: it stays done
    await page.evaluate(([l]) => { const { cm } = window.reviewDesk; document.getElementById('message').textContent = '';
      cm.replaceRange(' (reviewer)', { line: l - 1, ch: cm.getLine(l - 1).length }); cm.focus(); }, [P.line]);
    await page.keyboard.press('Control+s');
    await page.waitForFunction(() => /Saved .* to the working tree/.test(document.getElementById('message').textContent));
    await polled();
    check('done paragraphs: a reviewer\'s editor save of the done node\'s paragraph keeps it done', await shown('done') && onDisk() === 'done', onDisk());
    // an agent's change written straight to the file: trial at the next poll
    const lines = fs.readFileSync(srcPath, 'utf8').split('\n');
    lines[P.line - 1] += ' (by an agent)';
    fs.writeFileSync(srcPath, lines.join('\n'));
    await polled();
    check('done paragraphs: a change to the done node\'s paragraph written on disk by anyone else sends it to trial at the next poll',
      await shown('trial') && onDisk() === 'trial', onDisk());
    fs.writeFileSync(srcPath, original);
    await page.waitForFunction((t) => window.reviewDesk.cm.getValue() === t, original, { timeout: 15000 }).catch(() => {});

section('edit', 'edit and save, changes on disk, 409 refusals; the top bar and settings panel', async () => {
  await login();
  await openFile(plan.hitlFile);
  let s;
  // -- edit and save ------------------------------------------------------------
  await page.evaluate(() => { const { cm } = window.reviewDesk; cm.setCursor({ line: 0, ch: 0 }); cm.focus(); });
  await page.keyboard.type('% review desk e2e edit');
  await page.keyboard.press('Enter');
  check('typing marks the file as unsaved; there is no Save button (Ctrl+S saves)',
    (await page.textContent('#file-state')) === 'unsaved changes (Ctrl+S saves)' && !(await page.$('#save')));
  // a save writes the file into the source working tree (run.sh's throwaway clone): no commit, no branch
  const gitSrc = (...a) => execFileSync('git', ['-C', args.source, ...a]).toString().trim();
  const srcFile = path.join(args.source, args.prefix || '', plan.hitlFile);
  const refsBefore = gitSrc('for-each-ref', '--format=%(refname) %(objectname)');
  await page.keyboard.press('Control+s');            // the editor has focus
  await page.waitForFunction(() => /Saved .* to the working tree/.test(document.getElementById('message').textContent));
  s = await state();
  const staleAt = await page.evaluate(() => { const el = document.getElementById('stale');
    return { prev: el.previousElementSibling && el.previousElementSibling.id, inPdfBar: !!el.closest('#right .bar'), inTop: !!el.closest('#top'),
      title: el.title, visible: !!el.offsetParent, source: document.getElementById('mid').innerText }; });
  check('after saving, the PDF bar shows the stale-PDF icon next to Dim with its hover text; nothing about it in the source pane',
    s.stale && staleAt.prev === 'pdf-dim' && staleAt.inPdfBar && !staleAt.inTop && staleAt.visible &&
    /^PDF is older than the source: \d+ files? edited since the build/.test(staleAt.title) && !/edited since/.test(staleAt.source),
    JSON.stringify(Object.assign({}, staleAt, { source: undefined })));
  await page.click('.pane-toggle[data-pane="pdf"]');
  const staleHidden = await page.evaluate(() => !document.getElementById('stale').offsetParent);
  await page.click('.pane-toggle[data-pane="pdf"]');
  check('with the PDF pane hidden the stale-PDF icon is not shown', staleHidden);
  const onDisk = fs.readFileSync(srcFile, 'utf8');
  const st = gitSrc('status', '--porcelain', '--', path.join(args.prefix || '', plan.hitlFile));
  check('the save is in the source working tree, uncommitted, with no new commit or branch',
    onDisk.startsWith('% review desk e2e edit\n') && st.startsWith('M') &&
    gitSrc('for-each-ref', '--format=%(refname) %(objectname)') === refsBefore, st);
  // the editor shows the file as it is on disk: a change made there (an agent, another editor) shows without a reload,
  // with the cursor kept
  await page.evaluate(() => window.reviewDesk.cm.setCursor({ line: 1, ch: 2 }));
  fs.writeFileSync(srcFile, onDisk + '% written on disk by an agent\n');
  const shown = await page.waitForFunction(() => /% written on disk by an agent\n?$/.test(window.reviewDesk.cm.getValue()),
    null, { timeout: 15000 }).then(() => true, () => false);
  const afterDisk = await page.evaluate(() => ({ cur: window.reviewDesk.cm.getCursor(), state: document.getElementById('file-state').textContent }));
  fs.writeFileSync(srcFile, onDisk);
  const diskBack = await page.waitForFunction((t) => window.reviewDesk.cm.getValue() === t, onDisk, { timeout: 15000 }).then(() => true, () => false);
  check('a change made on disk shows in the open editor without a reload, not as unsaved edits, and back again',
    shown && diskBack && afterDisk.cur.line === 1 && afterDisk.cur.ch === 2 && !/unsaved/.test(afterDisk.state), JSON.stringify([shown, diskBack, afterDisk]));
  // a change made on disk over unsaved edits (VS Code, Claude) apart from them is merged into the editor at once,
  // the edits kept unsaved; a save writes both
  const line0 = onDisk.split('\n')[0];
  await page.evaluate(() => { const { cm } = window.reviewDesk; cm.replaceRange(' x', { line: 0, ch: cm.getLine(0).length }); });
  deskEdit(plan.hitlFile, [[onDisk.length, 0, '% appended on disk by an agent\n']]);
  const merged = await page.waitForFunction(() => { const v = window.reviewDesk.cm.getValue();
    return / x$/.test(v.split('\n')[0]) && /% appended on disk by an agent\n?$/.test(v); }, null, { timeout: 15000 }).then(() => true, () => false);
  const mergedState = await page.textContent('#file-state');
  await page.evaluate(() => { document.getElementById('message').textContent = ''; window.reviewDesk.cm.focus(); });
  await page.keyboard.press('Control+s');
  await page.waitForFunction(() => /Saved .* to the working tree/.test(document.getElementById('message').textContent), null, { timeout: 5000 }).catch(() => {});
  const both = onDisk.replace(line0, line0 + ' x') + '% appended on disk by an agent\n';
  check('a change made on disk apart from unsaved edits is merged into the editor at once, the edits still unsaved; the save writes both',
    merged && /unsaved/.test(mergedState) && fs.readFileSync(srcFile, 'utf8') === both, JSON.stringify([merged, mergedState]));
  // a paragraph changed on disk where there are unsaved edits too: the editor keeps its own text there, marked
  // amber and named by its lines, the disk's change elsewhere merged in; the next save writes the editor's text
  await page.evaluate(() => { const { cm } = window.reviewDesk; cm.replaceRange(' y', { line: 0, ch: cm.getLine(0).length }); });
  const theirs = both.replace(line0 + ' x', '% line one changed by another editor')
    .replace('% appended on disk by an agent', '% appended, then changed on disk');
  const posX = both.indexOf(line0 + ' x'), posAgent = both.indexOf('% appended on disk by an agent');
  deskEdit(plan.hitlFile, [[posX, (line0 + ' x').length, '% line one changed by another editor'],
    [posAgent, '% appended on disk by an agent'.length, '% appended, then changed on disk']]);
  const notice = await page.waitForFunction(() => /lines? 1(-\d+)? also changed on disk/.test(document.getElementById('message').textContent),
    null, { timeout: 15000 }).then(() => true, () => false);
  const kept = await page.evaluate(() => { const { cm } = window.reviewDesk, v = cm.getValue();
    return { mine: / x y$/.test(cm.getLine(0)), theirsHere: /line one changed by another editor/.test(v), elsewhere: /% appended, then changed on disk/.test(v),
             marked: !!cm.getWrapperElement().querySelector('.rd-conflict'), firstMarked: /rd-conflict/.test(cm.lineInfo(0).bgClass || ''),
             state: document.getElementById('file-state').textContent }; });
  check('a paragraph changed on disk where there are unsaved edits too keeps the editor\'s text there, marked and named by its lines; the disk\'s change elsewhere is merged in',
    notice && kept.mine && !kept.theirsHere && kept.elsewhere && kept.marked && kept.firstMarked && /unsaved/.test(kept.state) &&
    fs.readFileSync(srcFile, 'utf8') === theirs, JSON.stringify([notice, kept, await page.textContent('#message')]));
  await page.evaluate(() => { document.getElementById('message').textContent = ''; window.reviewDesk.cm.focus(); });
  await page.keyboard.press('Control+s');
  await page.waitForFunction(() => /Saved .* to the working tree/.test(document.getElementById('message').textContent), null, { timeout: 5000 }).catch(() => {});
  const afterSave = await page.evaluate(() => !window.reviewDesk.cm.getWrapperElement().querySelector('.rd-conflict'));
  check('the next save writes the editor\'s text for that paragraph with the disk\'s change elsewhere, and the marks go',
    fs.readFileSync(srcFile, 'utf8') === theirs.replace('% line one changed by another editor', line0 + ' x y') && afterSave,
    JSON.stringify([await page.textContent('#message'), afterSave]));
  // put the disk back and drop the edits: in step again
  await page.evaluate(() => { const { cm, S } = window.reviewDesk; cm.setValue(S.docs.get(S.current).saved); });
  fs.writeFileSync(srcFile, onDisk);
  await page.waitForFunction((t) => window.reviewDesk.cm.getValue() === t, onDisk, { timeout: 15000 }).catch(() => {});
  // -- Ctrl+/ toggles a % line comment, Alt+Up/Down move lines; plain edits: unsaved, undoable, marks move along --
  {
    const ed = (fn, a) => page.evaluate(fn, a);
    // three neighbouring non-blank, uncommented lines away from the file's ends
    const L = await ed(() => { const { cm } = window.reviewDesk, ok = (i) => /\S/.test(cm.getLine(i)) && !/^\s*%/.test(cm.getLine(i));
      for (let i = 1; i + 3 < cm.lineCount(); i++) if (ok(i) && ok(i + 1) && ok(i + 2)) return i;
      return -1; });
    const lines = (a, b) => ed(([a, b]) => { const { cm } = window.reviewDesk; return Array.from({ length: b - a + 1 }, (_, k) => cm.getLine(a + k)); }, [a, b]);
    const orig = await lines(L - 1, L + 3);
    const sel = (anchor, head) => ed(([a, h]) => { const { cm } = window.reviewDesk; cm.focus(); cm.setSelection(a, h); }, [anchor, head]);
    const getSel = () => ed(() => { const r = window.reviewDesk.cm.listSelections()[0]; return [r.anchor.line, r.anchor.ch, r.head.line, r.head.ch].join(); });
    const startValue = await ed(() => window.reviewDesk.cm.getValue());
    // read-only: the keys do nothing
    await ed(() => window.reviewDesk.cm.setOption('readOnly', true));
    await sel({ line: L, ch: 1 }, { line: L, ch: 1 });
    for (const k of ['Control+/', 'Alt+ArrowUp', 'Alt+ArrowDown']) await page.keyboard.press(k);
    const roSame = await ed((v) => window.reviewDesk.cm.getValue() === v, startValue);
    await ed(() => window.reviewDesk.cm.setOption('readOnly', false));
    check('on a read-only editor Ctrl+/ and Alt+Up/Down change nothing', L > 0 && roSame, `line ${L}`);
    // a bookmark inside line L (as the grounding icons and comment marks are, at a citation's or comment's end) moves with the line
    await ed((l) => { window.__e2eMark = window.reviewDesk.cm.setBookmark({ line: l, ch: 3 }); }, L);
    // Ctrl+/ on one line, then on a selection of three, and back
    await sel({ line: L, ch: 1 }, { line: L, ch: 1 });
    await page.keyboard.press('Control+/');
    const one = await lines(L, L + 1);
    const oneState = await page.textContent('#file-state');
    await page.keyboard.press('Control+/');
    const oneBack = await lines(L, L);
    await sel({ line: L, ch: 1 }, { line: L + 2, ch: 2 });
    await page.keyboard.press('Control+/');
    const three = await lines(L - 1, L + 3);
    await page.keyboard.press('Control+/');
    const threeBack = await lines(L - 1, L + 3);
    check('Ctrl+/ comments the line with "% " and marks the file unsaved; a second press uncomments it',
      one[0] === '% ' + orig[1] && one[1] === orig[2] && /unsaved/.test(oneState) && oneBack[0] === orig[1], JSON.stringify([one, oneState, oneBack]));
    check('Ctrl+/ on a selection comments every line it touches and no other; a second press uncomments them',
      three[0] === orig[0] && three[4] === orig[4] && [1, 2, 3].every((k) => three[k] === '% ' + orig[k]) &&
      JSON.stringify(threeBack) === JSON.stringify(orig), JSON.stringify([three, threeBack]));
    // Alt+Up/Down on one line: the line, the cursor and the bookmark move
    await sel({ line: L, ch: 1 }, { line: L, ch: 1 });
    await page.keyboard.press('Alt+ArrowUp');
    const up = await lines(L - 1, L);
    const upSel = await getSel();
    const upMark = await ed(() => window.__e2eMark.find().line);
    await page.keyboard.press('Alt+ArrowDown');
    const down = await lines(L - 1, L + 1);
    const downSel = await getSel();
    check('Alt+Up moves the line up with the cursor and its bookmark; Alt+Down moves it back',
      up[0] === orig[1] && up[1] === orig[0] && upSel === `${L - 1},1,${L - 1},1` && upMark === L - 1 &&
      JSON.stringify(down) === JSON.stringify(orig.slice(0, 3)) && downSel === `${L},1,${L},1`, JSON.stringify([up, upSel, upMark, down, downSel]));
    // Alt+Down / Alt+Up on a selection of two lines: the lines and the selection move together
    await sel({ line: L, ch: 1 }, { line: L + 1, ch: 2 });
    await page.keyboard.press('Alt+ArrowDown');
    const sDown = await lines(L, L + 2);
    const sDownSel = await getSel();
    const sMark = await ed(() => window.__e2eMark.find().line);
    await page.keyboard.press('Alt+ArrowUp');
    await page.keyboard.press('Alt+ArrowUp');
    const sUp = await lines(L - 1, L + 1);
    const sUpSel = await getSel();
    check('Alt+Down / Alt+Up on a selection move every line it touches, the selection and bookmarks with them',
      sDown[0] === orig[3] && sDown[1] === orig[1] && sDown[2] === orig[2] && sDownSel === `${L + 1},1,${L + 2},2` && sMark === L + 1 &&
      sUp[0] === orig[1] && sUp[1] === orig[2] && sUp[2] === orig[0] && sUpSel === `${L - 1},1,${L},2`, JSON.stringify([sDown, sDownSel, sMark, sUp, sUpSel]));
    // undo walks every one of these edits back to the file as it was, not unsaved any more
    for (let i = 0; i < 20 && !(await ed((v) => window.reviewDesk.cm.getValue() === v, startValue)); i++) await page.keyboard.press('Control+z');
    const undone = await ed((v) => window.reviewDesk.cm.getValue() === v, startValue);
    const undoState = await page.textContent('#file-state');
    const markBack = await ed(() => { const l = window.__e2eMark.find().line; window.__e2eMark.clear(); delete window.__e2eMark; return l; });
    check('Ctrl+Z undoes the comment toggles and line moves back to the saved file, the bookmark back on its line',
      undone && !/unsaved/.test(undoState) && markBack === L, JSON.stringify([undone, undoState, markBack]));
  }
  // forward search still lands on the same PDF place although every line moved down by one
  const at2 = await page.evaluate(async (line) => {
    const { cm } = window.reviewDesk;
    cm.scrollIntoView({ line, ch: 0 }, 200);
    await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
    const c = cm.charCoords({ line, ch: 3 }, 'window');
    return { x: c.left + 2, y: (c.top + c.bottom) / 2 };
  }, plan.clickLine);
  await page.evaluate(() => window.reviewDesk.pdf.highlight([]));
  await page.mouse.click(at2.x, at2.y);
  await page.waitForFunction((l) => (window.reviewDesk.pdf.rects || []).some((r) => r.line === l), plan.clickLine);
  s = await state();
  check('forward search follows the edit (line moved by one, same PDF place)', s.line === plan.clickLine + 1 && s.hl[0] === plan.clickPage, `line ${s.line} -> p${s.hl[0]}`);
  await shot('6-edit-saved');

  // -- top bar: one thin row; the gear opens the settings panel (build facts, theme, model, marks, account) --
  {
    const bar = await page.evaluate(() => { const top = document.getElementById('top'), r = top.getBoundingClientRect();
      return { h: r.height, toggles: top.querySelectorAll('.pane-toggle').length, rows: document.querySelectorAll('body > #layoutbar').length,
               info: !!document.getElementById('bundle-tip') || !!document.querySelector('.info-btn') }; });
    check('top bar: one thin row holding the pane toggles and the gear; no separate layout row, no (i) icon',
      bar.h <= 36 && bar.toggles === 5 && bar.rows === 0 && !bar.info, JSON.stringify(bar));
    const panel = () => page.evaluate(() => { const p = document.getElementById('settings');
      return { open: p.matches(':popover-open'), expanded: document.getElementById('settings-btn').getAttribute('aria-expanded'),
               inside: p.contains(document.activeElement), gear: document.activeElement === document.getElementById('settings-btn'),
               facts: document.getElementById('bundle-facts').textContent, role: p.getAttribute('role'),
               models: [...document.querySelectorAll('#default-model option')].map((o) => o.value).join(),
               user: document.getElementById('user-name').textContent,
               has: ['theme', 'status-marks', 'grounding-toggle', 'comments-toggle', 'logout'].every((id) => p.contains(document.getElementById(id))) }; });
    const closed = await panel();
    await page.focus('#settings-btn');
    await page.keyboard.press('Enter');
    await page.waitForSelector('#settings:popover-open');
    const opened = await panel();
    await page.keyboard.press('Escape');
    await page.waitForFunction(() => !document.getElementById('settings').matches(':popover-open'));
    const shut = await panel();
    const info = await page.textContent('#bundle-info');
    check('settings: the gear opens a dialog from the keyboard with the build facts, theme, default model (default + config models), mark toggles and account; focus moves in',
      !closed.open && opened.open && opened.expanded === 'true' && opened.inside && opened.role === 'dialog' && opened.has &&
      /PDF built .* from [0-9a-f]{8}/.test(opened.facts) && opened.models === 'default,fable,opus' && opened.user === args.user &&
      !/PDF built/.test(info), JSON.stringify(opened));
    check('settings: Esc closes the panel and focus returns to the gear', !shut.open && shut.gear && shut.expanded === 'false', JSON.stringify(shut));
  }
});

section('compile', 'Compile and the compile levels, the LaTeX engine', async () => {
  if (!plan.compile) return;
  await login();
  await openHitl();
  const mine = await addComment(plan.clickLine, MINE);
  await saveEdit();
  let s;
  // -- compile: rebuild from the saved edits, in the background, keeping the place --
  if (plan.compile) {
    const before = await page.evaluate(() => ({ bundle: window.reviewDesk.S.manifest.bundle_id, page: window.reviewDesk.pdf.currentPage() }));
    const lineBefore = (await state()).line;
    await page.click('#compile');
    await page.waitForFunction(() => /Compiling|Compiled/.test(document.getElementById('build-status').getAttribute('aria-label')));
    const shown = await page.getAttribute('#build-status', 'aria-label');
    check('compiling shows the running build and who started it', shown.includes(args.user), shown);
    await page.waitForFunction((b) => window.reviewDesk.S.manifest.bundle_id !== b, before.bundle, { timeout: 180000 });
    await page.waitForFunction(() => /up to date/.test(document.getElementById('message').textContent), null, { timeout: 60000 });
    await page.waitForSelector('.page[data-loaded]', { timeout: 60000 });
    s = await state();
    const after = await page.evaluate(() => ({ page: window.reviewDesk.pdf.currentPage(), changed: window.reviewDesk.S.repo.changed }));
    check('after Compile: new PDF loaded, the stale-PDF notice cleared, same file, line and PDF page',
      !s.stale && after.changed.length === 0 && s.file === plan.hitlFile && s.line === lineBefore && after.page === before.page,
      `${s.file}:${s.line}, p${after.page}, ${await page.textContent('#build-status')} | ${await page.textContent('#message')}`);
    await page.click('#build-status');
    check('the build log opens from the status', await page.isVisible('#build-dialog') && /Started by/.test(await page.textContent('#build-summary')));
    await page.click('#build-close');
    // a part compile that runs as a full one (compile.py reads the reason from the publish log):
    // the last build shown as such a running build; the next poll brings the real state back
    await page.route('**/api/p/*/compile', async (route) => {
      const res = await route.fetch(), body = await res.json();
      const b = body.build;
      body.build = Object.assign({}, b, { state: 'running', level: 'part', elapsed: 3, started_at: Date.now() / 1000,
        full_build: 'sections/intro.tex is in no top-level part' });
      await route.fulfill({ response: res, json: body });
    });
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
    await page.waitForFunction(() => /Full compile/.test(document.getElementById('build-status').textContent), null, { timeout: 5000 }).catch(() => {});
    const full = await page.evaluate(() => { const st = document.getElementById('build-status');
      return { text: st.textContent, title: st.title, icon: !!st.querySelector('.full-icon svg') }; });
    await page.unrouteAll({ behavior: 'wait' });   // a stub still running finishes before its page moves on
    await page.waitForFunction(() => !/Full compile/.test(document.getElementById('build-status').textContent), null, { timeout: 8000 }).catch(() => {});
    check('a part compile running as a full one shows an hourglass, "Full compile instead" and the reason on hover',
      full.icon && full.text.startsWith('Full compile instead') && full.text.includes(args.user) &&
      full.title.includes('Full compile instead of the edited part only: sections/intro.tex is in no top-level part') &&
      /^Compiled/.test(await page.getAttribute('#build-status', 'aria-label')), `${JSON.stringify(full)} | then ${await page.getAttribute('#build-status', 'aria-label')}`);
    await page.click('#build-status');
    await page.click('#build-close');
    // the stale-PDF icon (PDF bar) and the clean-build icon (top bar), a status poll that reports an edited file: one icon style
    await page.route('**/api/p/*/status', async (route) => {
      const res = await route.fetch(), body = await res.json();
      body.repo = Object.assign({}, body.repo, { changed: [plan.hitlFile] });
      await route.fulfill({ response: res, json: body });
    });
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
    await page.waitForFunction(() => !document.getElementById('stale').hidden, null, { timeout: 5000 }).catch(() => {});
    const icons = await page.evaluate(() => [['stale', document.querySelector('#right .bar')], ['build-status', document.getElementById('top')]]
      .map(([id, bar]) => {
        const el = document.getElementById(id), bcs = getComputedStyle(bar), height = () => bar.getBoundingClientRect().height;
        const withIcon = height();
        el.hidden = true; const without = height(); el.hidden = false;   // the bar without the icon
        const r = el.getBoundingClientRect(), cs = getComputedStyle(el);
        // the content height of the icon's flex line: the bar's content box (one line; the PDF bar may wrap)
        const content = bar.clientHeight - parseFloat(bcs.paddingTop) - parseFloat(bcs.paddingBottom);
        return { id, w: r.width, h: r.height, deco: cs.textDecorationLine, bg: cs.backgroundColor, svg: !!el.querySelector('svg'), text: el.textContent,
          label: el.getAttribute('aria-label'), color: cs.color, withIcon, without, content };
      }));
    const warnColor = await page.evaluate(() => { const p = document.createElement('span'); p.style.color = 'var(--warn)';
      document.body.append(p); const c = getComputedStyle(p).color; p.remove(); return c; });
    await page.unrouteAll({ behavior: 'wait' });   // a stub still running finishes before its page moves on
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
    await page.waitForFunction(() => document.getElementById('stale').hidden, null, { timeout: 5000 }).catch(() => {});
    check('the stale-PDF and clean-build icons: square SVGs as tall as their bar\'s content, no text, underline or box; the bars no taller; stale in --warn',
      icons.every((i) => i.svg && !i.text && i.deco === 'none' && i.bg === 'rgba(0, 0, 0, 0)' && i.label &&
        Math.abs(i.h - i.content) <= 1 && i.w === i.h && i.withIcon === i.without) && icons[0].color === warnColor, JSON.stringify({ icons, warnColor }));
    // the edit is in the new bundle: the line map is the identity again and forward search still lands
    await page.evaluate(() => window.reviewDesk.pdf.highlight([]));
    await page.evaluate(async (line) => {
      const { cm } = window.reviewDesk;
      cm.scrollIntoView({ line, ch: 0 }, 200);
      await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
    }, plan.clickLine);
    const at3 = await page.evaluate((line) => { const c = window.reviewDesk.cm.charCoords({ line, ch: 3 }, 'window');
      return { x: c.left + 2, y: (c.top + c.bottom) / 2 }; }, plan.clickLine);
    await page.mouse.click(at3.x, at3.y);
    await page.waitForFunction((l) => (window.reviewDesk.pdf.rects || []).some((r) => r.line === l), plan.clickLine + 1);
    check('forward search works on the compiled edit (new line numbers in the index)', (await state()).hl[0] === plan.clickPage);
    // the compile marked the end of the comment's text (commentmarks.py): its icon sits just after it, at the editor
    // icon's size, centred on that typeset line, where the text layer has the text's last word
    await page.waitForFunction((id) => { const t = window.reviewDesk.S.threads.find((x) => x.id === id); return t && t.mark; },
      mine.id, { timeout: 10000 }).catch(() => {});
    const atMark = await page.evaluate(([id, words]) => {
      const { S, pdf } = window.reviewDesk, t = S.threads.find((x) => x.id === id), el = document.querySelector(`.pin[data-thread="${id}"]`);
      if (!t || !t.mark || !el) return { mark: !!(t && t.mark), el: !!el };
      const m = t.mark, box = pdf.pageBox(m.page), p = pdf.pageEl(m.page).getBoundingClientRect(), b = el.getBoundingClientRect();
      const end = { x: p.left + (m.x - box[0]) * pdf.scale, y: p.top + (box[3] - (m.y + (m.up - m.down) / 2)) * pdf.scale };
      const mid = (b.top + b.bottom) / 2;
      // the text layer's span of that line (holding the pin's middle) with the text's last word
      const span = [...pdf.pageEl(m.page).querySelectorAll('.textLayer span')].find((x) => {
        const r = x.getBoundingClientRect();
        return x.textContent.includes(words) && mid >= r.top && mid <= r.bottom;
      });
      let s = null;
      if (span) {
        const node = span.firstChild, i = node.data.lastIndexOf(words), r = document.createRange();
        r.setStart(node, i); r.setEnd(node, i + words.length);
        s = r.getBoundingClientRect();
      }
      return { size: [b.width, b.height], dx: Math.round((b.left - end.x) * 10) / 10, dy: Math.round(Math.abs(mid - end.y) * 10) / 10,
               line: el.classList.contains('on-line'),
               text: s ? { inside: mid >= s.top && mid <= s.bottom } : null };
    }, [mine.id, 'page.']);
    // the build checked the mark against the PDF's own word boxes (pdftotext): at the end of a word, on its line
    const bundleDir = path.join(args.data, 'bundles', args.project, fs.readFileSync(path.join(args.data, 'bundles', args.project, 'current'), 'utf8').trim());
    const built = JSON.parse(fs.readFileSync(path.join(bundleDir, 'commentmarks.json'), 'utf8'));
    atMark.built = built.check && { off: built.check.off, ends: !!built.marks[mine.id] };
    check('after a compile, a source comment\'s icon sits just after its text in the PDF (the build\'s end mark), 13 px, centred on that line',
      atMark.size && atMark.size[0] === 13 && atMark.size[1] === 13 && atMark.dx >= 0 && atMark.dx <= 3 && atMark.dy <= 2 &&
      atMark.line && atMark.text && atMark.text.inside && atMark.built && atMark.built.off === 0 && atMark.built.ends, JSON.stringify(atMark));
    await shot('9-compiled');

    // compile level (settings): Full, Edited part only or Edited part alone (onlypart.py: LuaLaTeX
    // only, so the example paper, a pdflatex project, compiles in full, with the reason), each
    // option only its name; then the example as a LuaLaTeX project, its last part starting on a
    // page of its own, for a real part build and a build of the part alone; then back
    const normal = await page.evaluate(() => ({ bundle: window.reviewDesk.S.manifest.bundle_id, pages: window.reviewDesk.S.manifest.pdf.pages }));
    const compileAt = async (level) => {
      await inSettings(() => page.selectOption('#compile-level', level));
      const stored = await uiStateUntil(page, 'compileLevel', (v) => v === level);
      const was = await page.evaluate(() => window.reviewDesk.S.manifest.bundle_id);
      await page.click('#compile');
      await page.waitForFunction(() => /Compiling|Full compile/.test(document.getElementById('build-status').getAttribute('aria-label') || ''), null, { timeout: 10000 }).catch(() => {});
      const running = await page.getAttribute('#build-status', 'aria-label');
      await page.waitForFunction((b) => window.reviewDesk.S.manifest.bundle_id !== b, was, { timeout: 180000 });
      await page.waitForFunction(() => /^Compiled/.test(document.getElementById('build-status').getAttribute('aria-label') || ''), null, { timeout: 10000 });
      const shown = await page.evaluate(async () => { const st = document.getElementById('build-status'), { S } = window.reviewDesk;
        await Promise.all(['sections/related.tex', 'sections/intro.tex'].map((f) => S.sync.ensureFile(f)));   // (the places come by ajax per file)
        const at = (file, line) => (S.sync.forward(file, line)[0] || {}).page || null;
        return { label: st.getAttribute('aria-label'), title: st.title, build: S.manifest.build, pages: S.manifest.pdf.pages,
                 header: document.getElementById('bundle-info').textContent, related: at('sections/related.tex', 3), intro: at('sections/intro.tex', 3),
                 options: [...document.querySelectorAll('#compile-level option')].map((o) => o.textContent) }; });
      const build = (await (await page.request.get(`${args.base}/api/p/${args.project}/compile`)).json()).build;
      await page.click('#build-status');
      const dialog = await page.textContent('#build-title') + ' | ' + await page.textContent('#build-summary');
      await page.click('#build-close');
      const pdfFile = path.join(args.data, 'bundles', args.project, build.bundle, 'document.pdf');
      const pageTexts = [];
      for (let n = 1; n <= shown.pages; n++) pageTexts.push(execFileSync('pdftotext', ['-f', String(n), '-l', String(n), pdfFile, '-']).toString());
      const bib = Object.keys(JSON.parse(fs.readFileSync(path.join(path.dirname(pdfFile), 'bib.json'), 'utf8'))).length;
      return { stored, running, shown, build, dialog, pdfFile, text: pageTexts.join('\f'), pageTexts, bib };
    };
    // the printed number of the page that holds `words` (the plain page style: the page's last line)
    const printed = (r, words) => { const t = r.pageTexts.find((x) => x.includes(words)); return t ? t.trim().split('\n').pop().trim() : null; };
    const opts = await page.evaluate(() => [...document.querySelectorAll('#compile-level option')].map((o) => ({ value: o.value, hidden: o.hidden, disabled: o.disabled, title: o.title, text: o.textContent })));
    check('compile level: a dropdown in the settings, Full, Edited part only and Edited part alone (preview), each only its name, the Edited part levels hidden on a pdflatex project; no Compile chapter button',
      !(await page.$eval('#compile-level-label', (el) => el.hidden)) && opts.map((o) => o.value).join() === 'normal,part,alone' &&
      opts.map((o) => o.hidden).join() === 'false,true,true' && opts.every((o) => !o.disabled) && opts[0].text === 'Full' && opts[1].text === 'Edited part only' &&
      opts[2].text === 'Edited part alone (preview)' &&
      opts[1].title.includes('changed since the last full compile') && opts[2].title.startsWith('A preview') && !(await page.$('#compile-chapter')) && !(await page.$('#fast-compile')), JSON.stringify(opts));
    // the LaTeX engine (settings): the project's, written into the desk's config file by the
    // server (config.set_engine) and read by each build; the Edited part levels with LuaLaTeX only
    const relatedFile = path.join(args.source, args.prefix, 'sections', 'related.tex'), introFile = path.join(args.source, args.prefix, 'sections', 'intro.tex');
    const relatedText = fs.readFileSync(relatedFile, 'utf8'), introText = fs.readFileSync(introFile, 'utf8');
    const fileEngine = () => JSON.parse(fs.readFileSync(args.config, 'utf8')).projects[args.project].build.engine;
    const engineShown = () => page.evaluate(() => ({ engine: document.getElementById('engine').value, label: !document.getElementById('engine-label').hidden,
      names: [...document.querySelectorAll('#engine option')].map((o) => o.textContent).join(),
      hidden: [...document.querySelectorAll('#compile-level option')].filter((o) => o.hidden).map((o) => o.value).join() }));
    const setEngine = (engine) => inSettings(async () => {
      await page.selectOption('#engine', engine);
      await page.waitForFunction((e) => window.reviewDesk.S.engine === e, engine, { timeout: 10000 });
    });
    const pdfEngine = await engineShown();
    await setEngine('lualatex');
    const luaEngine = await engineShown();
    await page.reload();
    await page.waitForFunction(() => window.reviewDesk && window.reviewDesk.S.manifest && window.reviewDesk.S.engine, null, { timeout: 30000 });
    const reloadedEngine = await engineShown();
    check('LaTeX engine: the settings show the project\'s engine; choosing LuaLaTeX writes it into the config, shows the Edited part levels and survives a reload',
      pdfEngine.label && pdfEngine.engine === 'pdflatex' && pdfEngine.names === 'pdfLaTeX,XeLaTeX,LuaLaTeX' && pdfEngine.hidden === 'part,alone' &&
      luaEngine.engine === 'lualatex' && luaEngine.hidden === '' && fileEngine() === 'lualatex' &&
      reloadedEngine.engine === 'lualatex' && reloadedEngine.hidden === '', JSON.stringify({ pdfEngine, luaEngine, reloadedEngine, file: fileEngine() }));
    // the example whose last part starts on a page of its own (same line count, so the plan's lines stay)
    fs.writeFileSync(relatedFile, relatedText.replace('\\section{Older works}', '\\clearpage\\section{Older works}'));
    const first = await compileAt('part');
    check('edited part only after a pdflatex build: the full compile instead (no part records yet), now with LuaLaTeX',
      first.build.level === 'part' && /no probe records/.test(first.build.full_build) && first.text.includes('Two older works') &&
      first.text.includes('Introduction'), JSON.stringify({ build: first.build, shown: first.shown }));
    fs.writeFileSync(relatedFile, relatedText.replace('\\section{Older works}', '\\clearpage\\section{Older works}')
      .replace('set the scene', 'set the whole scene'));
    const part = await compileAt('part');
    // sections/related is the last part, its last page shared with the bibliography: nothing is
    // left out, and the .aux lines written after it are the full compile's (onlypart.check)
    check('edited part only: one pass up to the end of the edited part (sections/related) with the full compile\'s section and page numbers; the parts before it as in the full compile, SyncTeX on the partial PDF; the level shown, the options only their names',
      part.build.level === 'part' && !part.build.full_build && part.shown.build.level === 'part' && part.shown.build.part === 'sections/related' &&
      part.shown.build.passes === 1 && part.text.includes('set the whole scene') && part.text.includes('Introduction') &&
      /3\s+Older works/.test(part.text) && printed(part, 'set the whole scene') === printed(first, 'set the scene') &&
      part.shown.pages === first.shown.pages && part.shown.related === first.shown.related && part.shown.related !== null && part.shown.intro === first.shown.intro && part.bib > 0 && part.bib === first.bib &&
      part.shown.label.includes('only sections/related') && /edited part only/.test(part.shown.header) && part.dialog.includes('not the final PDF') &&
      part.shown.options.join() === 'Full,Edited part only,Edited part alone (preview)',
      JSON.stringify({ build: part.build, shown: part.shown, first: first.shown, dialog: part.dialog, bib: [part.bib, first.bib], page: printed(part, 'set the whole scene'), full: printed(first, 'set the scene') }));
    const alone = await compileAt('alone');
    // the part alone: its pages only (no introduction before it, no bibliography after it), with the
    // full compile's section and page numbers; a preview
    check('edited part alone: a preview of the edited part (sections/related) without the parts around it, the full compile\'s section and page numbers, said in the status, the header and the dialog',
      alone.build.level === 'alone' && !alone.build.full_build && !alone.build.part_build && alone.shown.build.level === 'alone' &&
      alone.shown.build.part === 'sections/related' && alone.shown.build.passes === 1 && alone.text.includes('set the whole scene') &&
      !alone.text.includes('Introduction') && /3\s+Older works/.test(alone.text) && alone.shown.pages < first.shown.pages &&
      printed(alone, 'set the whole scene') === printed(first, 'set the scene') &&
      alone.shown.label.includes('preview of sections/related alone') && alone.shown.header === 'edited part alone, a preview' &&
      alone.dialog.includes('not the final PDF') && alone.shown.options[2] === 'Edited part alone (preview)',
      JSON.stringify({ build: alone.build, shown: alone.shown, dialog: alone.dialog, page: printed(alone, 'set the whole scene') }));
    fs.writeFileSync(introFile, introText.replace('This is the first', 'This is the very first'));
    const two = await compileAt('part');
    check('edited part only, edits in two parts: the full compile instead, the reason shown',
      two.build.level === 'part' && two.build.full_build === 'the edited files are in 2 top-level parts' &&
      two.text.includes('very first') && two.text.includes('set the whole scene') && two.shown.header === '' &&
      two.shown.title.includes('the edited files are in 2 top-level parts'), JSON.stringify({ build: two.build, shown: two.shown }));
    fs.writeFileSync(relatedFile, relatedText);
    fs.writeFileSync(introFile, introText);
    await setEngine('pdflatex');
    const back = await compileAt('normal');
    check('compile level back to full: the whole document again, nothing about the level in the header',
      back.stored === 'normal' && back.shown.build.level === 'normal' && back.text.includes('Two older works') &&
      back.shown.pages === normal.pages && back.shown.header === '' && fileEngine() === 'pdflatex' &&
      (await engineShown()).hidden === 'part,alone' && /compiled with pdfLaTeX in/.test(await page.textContent('#bundle-facts')),
      JSON.stringify({ stored: back.stored, shown: back.shown, file: fileEngine() }));
  }
});

section('commit', 'commit and discard from the change view, per-paragraph hunks, a saved edit against HEAD, commits refused or made outside the desk', async () => {
  await login();
  // commit: a hunk committed from the editor's change view into the source repository
  // (a throwaway clone made by run.sh, with one uncommitted line) -> its mark goes, no publish
  if (args.source && args.project === 'paper') {
    const srcGit = (...a) => execFileSync('git', ['-C', args.source, ...a]).toString().trim();
    const headBefore = srcGit('rev-parse', 'HEAD');
    await page.evaluate((f) => window.reviewDesk.openFile(f), plan.otherFile);
    await page.waitForFunction((f) => window.reviewDesk.S.current === f, plan.otherFile);
    const at = await page.evaluate(() => {
      const { cm } = window.reviewDesk; let n = -1;
      cm.eachLine((l) => { if (l.text.includes('e2e: a line to commit')) n = cm.getLineNumber(l); });
      return n;
    });
    const markAt = (line) => page.evaluate((l) => ((window.reviewDesk.cm.lineInfo(l).gutterMarkers || {})['rd-diff'] || {}).className || '', line);
    await page.waitForFunction((l) => ((window.reviewDesk.cm.lineInfo(l).gutterMarkers || {})['rd-diff'] || {}).className, at, { timeout: 5000 }).catch(() => {});
    const before = await markAt(at);
    await page.evaluate((l) => window.reviewDesk.diff.gutter.toggleAt(l), at);
    await page.click('.CodeMirror .rd-diff-view .rd-commit-hunk');
    const prefill = await page.inputValue('.CodeMirror .rd-commit-message');
    await page.keyboard.press('Escape');
    const escaped = await page.evaluate(() => !document.querySelector('.CodeMirror .rd-commit-message') && !!document.querySelector('.CodeMirror .rd-diff-view'));
    check('Commit opens a message field prefilled with file and line; Esc cancels it and keeps the change open',
      /added/.test(before) && prefill === `Review desk: ${plan.otherFile}:${at + 1}` && escaped, `${before} | ${prefill} | ${escaped}`);
    await page.click('.CodeMirror .rd-diff-view .rd-commit-hunk');
    await page.fill('.CodeMirror .rd-commit-message', 'E2E: commit the appended line');
    await page.evaluate(() => { document.getElementById('message').textContent = ''; });
    await page.keyboard.press('Enter');
    // Enter closes the change view at once; the commit runs after (its outcome on the message line)
    const closedAtOnce = await page.waitForFunction(() => !document.querySelector('.CodeMirror .rd-diff-view'),
      null, { timeout: 150 }).then(() => true, () => false);
    check('Enter in the commit message closes the change view at once', closedAtOnce);
    await page.waitForFunction(() => /Committed [0-9a-f]{7}/.test(document.getElementById('message').textContent),
      null, { timeout: 10000 }).catch(() => {});
    const said = await page.evaluate(() => document.getElementById('message').textContent);
    await page.waitForFunction((l) => !((window.reviewDesk.cm.lineInfo(l).gutterMarkers || {})['rd-diff']), at, { timeout: 8000 }).catch(() => {});
    const after = await markAt(at);
    const head = srcGit('rev-parse', 'HEAD');
    check('the hunk is committed in the source repository with the edited message, and its mark goes without a publish',
      head !== headBefore && said === `Committed ${head.slice(0, 7)}` && !after &&
      srcGit('log', '-1', '--format=%s') === 'E2E: commit the appended line' &&
      srcGit('show', '--name-only', '--format=', 'HEAD') === `examples/paper/${plan.otherFile}` &&
      !srcGit('status', '--porcelain', '--', `examples/paper/${plan.otherFile}`), `${said} | mark ${after || 'gone'} | ${head.slice(0, 7)}`);

    // discard: a saved line thrown away from the change view, after a confirmation naming it;
    // the file on disk is HEAD's again and the editor and the marks show it without a reload
    const onDisk = () => fs.readFileSync(`${args.source}/examples/paper/${plan.otherFile}`, 'utf8');
    const headText = onDisk();
    await page.evaluate(() => { document.getElementById('message').textContent = ''; const { cm } = window.reviewDesk; cm.replaceRange('% e2e: a line to discard\n', { line: 0, ch: 0 }); cm.focus(); });
    await page.keyboard.press('Control+s');
    await page.waitForFunction(() => /Saved .* to the working tree/.test(document.getElementById('message').textContent));
    await page.waitForFunction(() => ((window.reviewDesk.cm.lineInfo(0).gutterMarkers || {})['rd-diff'] || {}).className,
      null, { timeout: 5000 }).catch(() => {});
    await page.evaluate(() => window.reviewDesk.diff.gutter.toggleAt(0));
    await page.click('.CodeMirror .rd-diff-view .rd-discard-hunk');
    const question = await page.evaluate(() => (document.querySelector('.CodeMirror .rd-discard-question') || {}).textContent || '');
    await page.keyboard.press('Escape');
    const kept = await page.evaluate(() => !document.querySelector('.CodeMirror .rd-discard-form') && !!document.querySelector('.CodeMirror .rd-diff-view'));
    check('Discard asks first, naming the line and the file; Esc cancels it and nothing is discarded',
      question === `Discard the change at line 1 of ${plan.otherFile}? This cannot be undone.` && kept &&
      onDisk() === '% e2e: a line to discard\n' + headText, `${question} | ${kept}`);
    await page.click('.CodeMirror .rd-diff-view .rd-discard-hunk');
    await page.click('.CodeMirror .rd-discard-go');
    await page.waitForFunction(() => /^Discarded/.test(document.getElementById('message').textContent), null, { timeout: 10000 }).catch(() => {});
    await page.waitForFunction(() => !window.reviewDesk.cm.getValue().includes('e2e: a line to discard') &&
      !((window.reviewDesk.cm.lineInfo(0).gutterMarkers || {})['rd-diff']), null, { timeout: 8000 }).catch(() => {});
    const restored = await page.evaluate((f) => {
      const { cm, S } = window.reviewDesk;
      return { said: document.getElementById('message').textContent, text: cm.getValue(), dirty: S.docs.get(f).dirty,
               mark: !!(cm.lineInfo(0).gutterMarkers || {})['rd-diff'] };
    }, plan.otherFile);
    check('a confirmed Discard restores HEAD\'s text on disk and in the editor, and its mark goes, without a reload',
      restored.said === `Discarded the change at line 1 of ${plan.otherFile}` && onDisk() === headText &&
      restored.text === headText && !restored.dirty && !restored.mark &&
      !srcGit('status', '--porcelain', '--', `examples/paper/${plan.otherFile}`), JSON.stringify({ ...restored, text: restored.text.slice(0, 60) }));

    // one change per paragraph: a new paragraph written before an edited one is one hunk of
    // git's diff; the gutter shows two marks and a click opens only that paragraph's change.
    // In a page of its own (a fresh login, on the host name localhost), edited while that page may
    // still be loading: what it says meanwhile (Saved) stays on the message line
    const ctxq = await browser.newContext({ viewport: { width: 1680, height: 1000 } });
    const q = await ctxq.newPage();
    q.on('pageerror', (e) => errors.push(String(e)));
    await q.goto(deskUrl().replace('//127.0.0.1:', '//localhost:'));
    await q.waitForSelector('#login:not([hidden])');
    await q.fill('#login-name', args.user);
    await q.click('#login-form button[type=submit]');
    await q.waitForSelector('.plan-row');
    await q.evaluate((f) => window.reviewDesk.openFile(f), plan.otherFile);
    await q.waitForFunction((f) => window.reviewDesk.S.current === f, plan.otherFile);
    const lineOf = (text) => q.evaluate((t) => {
      const { cm } = window.reviewDesk; let n = -1;
      cm.eachLine((l) => { if (n < 0 && l.text.includes(t)) n = cm.getLineNumber(l); });
      return n;
    }, text);
    await q.evaluate(() => { document.getElementById('message').textContent = ''; const { cm } = window.reviewDesk;
      cm.replaceRange('\nFirst e2e paragraph.\n\nSecond e2e paragraph, its first line,\nand its second line.\n', { line: cm.lastLine(), ch: cm.getLine(cm.lastLine()).length }); cm.focus(); });
    await q.keyboard.press('Control+s');
    await q.waitForFunction(() => /Saved .* to the working tree/.test(document.getElementById('message').textContent));
    srcGit('commit', '-q', '-m', 'E2E: two paragraphs', '--', `examples/paper/${plan.otherFile}`);
    // the page has seen the new HEAD (its live poll: the change marks against it, none now); none of that comes later
    await q.waitForFunction((h) => window.reviewDesk.S.head === h && !document.querySelector('.CodeMirror .rd-diff-mark'),
      srcGit('rev-parse', 'HEAD'), { timeout: 10000 }).catch(() => {});
    await q.evaluate(() => { document.getElementById('message').textContent = ''; const { cm } = window.reviewDesk;
      const at = cm.getValue().indexOf('\nSecond e2e paragraph, its first line,') + 1;
      const from = cm.posFromIndex(at), to = cm.posFromIndex(at + 'Second e2e paragraph, its first line,'.length);
      cm.replaceRange('A new e2e paragraph.\n\nSecond e2e paragraph, its first line, edited', from, to); cm.focus(); });
    await q.keyboard.press('Control+s');
    await q.waitForFunction(() => /Saved .* to the working tree/.test(document.getElementById('message').textContent));
    const added = await lineOf('A new e2e paragraph.'), edited = await lineOf('its first line, edited');
    await q.waitForFunction((l) => document.querySelector(`.CodeMirror .rd-diff-mark.modified[data-line="${l + 1}"]`), edited, { timeout: 10000 }).catch(() => {});
    const marks = await q.evaluate(([a, e]) => {
      const { cm, diff } = window.reviewDesk;
      const at = (l) => [...(((cm.lineInfo(l).gutterMarkers || {})['rd-diff'] || {}).children || [])].map((m) => m.className);
      return { added: at(a), blank: at(a + 1), edited: at(e), hunks: diff.gutter.hunks.map((x) => `${x.kind} ${x.start}+${x.count}`) };
    }, [added, edited]);
    check('two paragraphs changed in one git hunk show as two change marks in the gutter, one per paragraph',
      marks.hunks.join() === `added ${added + 1}+2,modified ${edited + 1}+1` && marks.added.join() === 'rd-diff-mark added' &&
      marks.blank.join() === 'rd-diff-mark added' && marks.edited.join() === 'rd-diff-mark modified after', JSON.stringify(marks));
    await q.click(`.CodeMirror .rd-diff-mark.modified[data-line="${edited + 1}"]`);
    const view = await q.evaluate(() => {
      const v = document.querySelector('.CodeMirror .rd-diff-view');
      return v && { old: v.querySelector('.rd-diff-old').textContent, now: v.querySelector('.rd-diff-new').textContent,
                    head: v.querySelector('.rd-diff-head').textContent };
    });
    check('clicking the edited paragraph\'s mark opens only that paragraph\'s change, not the new paragraph',
      !!view && view.old.includes('Second e2e paragraph, its first line,') && view.now.includes('its first line, edited') &&
      !view.old.includes('A new e2e') && !view.now.includes('A new e2e') && view.head.includes(`line ${edited + 1}`), JSON.stringify(view));
    // a Discard of the new paragraph's mark throws away that paragraph only: the edited one keeps its
    // mark and its text, in the editor and on disk
    await q.keyboard.press('Escape');
    await q.click(`.CodeMirror .rd-diff-mark.added[data-line="${added + 1}"]`);
    await q.click('.CodeMirror .rd-diff-view .rd-discard-hunk');
    await q.click('.CodeMirror .rd-discard-go');
    await q.waitForFunction(() => window.reviewDesk.diff.gutter.hunks.length === 1 && !window.reviewDesk.cm.getValue().includes('A new e2e paragraph.'),
      null, { timeout: 10000 }).catch(() => {});
    const other = await q.evaluate(() => {
      const { cm, diff } = window.reviewDesk;
      return { hunks: diff.gutter.hunks.map((x) => `${x.kind}:${cm.getLine(x.start - 1)}`), text: cm.getValue().includes('its first line, edited'),
               gone: !cm.getValue().includes('A new e2e paragraph.') };
    });
    const disk = onDisk();
    check('discarding one paragraph\'s change leaves the other paragraph\'s change as it was',
      other.hunks.join() === 'modified:Second e2e paragraph, its first line, edited' && other.text && other.gone &&
      disk.includes('Second e2e paragraph, its first line, edited') && !disk.includes('A new e2e paragraph.'), JSON.stringify(other));
    // (each piece commits and discards alone: tests/test_commit.py, test_diff.py); the file back as at HEAD
    await ctxq.close();
    srcGit('checkout', '--', `examples/paper/${plan.otherFile}`);
    await page.waitForFunction((t) => window.reviewDesk.cm.getValue() === t && !window.reviewDesk.S.docs.get(window.reviewDesk.S.current).dirty,
      onDisk(), { timeout: 15000 }).catch(() => {});     // this page has the file as on disk again
  }

  // -- a saved edit of another file shows against HEAD in the diff gutter ------------
  const saveNow = async () => {
    await page.evaluate(() => { document.getElementById('message').textContent = ''; window.reviewDesk.cm.focus(); });
    await page.keyboard.press('Control+s');
    await page.waitForFunction(() => /Saved .* to the working tree/.test(document.getElementById('message').textContent));
  };
  await page.evaluate((f) => window.reviewDesk.openFile(f), plan.otherFile);
  await page.waitForFunction((f) => window.reviewDesk.S.current === f, plan.otherFile);
  await page.evaluate(() => { const { cm } = window.reviewDesk; cm.replaceRange('% qq zz 4711 orphan me\n', { line: 0, ch: 0 }); cm.setSelection({ line: 0, ch: 0 }, { line: 0, ch: 5 }); });
  await saveNow();
  // diff gutter: a saved edit of a file that is no place of the selected item shows against HEAD
  await page.waitForFunction(() => ((window.reviewDesk.cm.lineInfo(0).gutterMarkers || {})['rd-diff'] || {}).className,
    null, { timeout: 5000 }).catch(() => {});
  const headMark = await page.evaluate(() => {
    const { cm, diff } = window.reviewDesk;
    const m = (cm.lineInfo(0).gutterMarkers || {})['rd-diff'];
    return m && { cls: m.className, base: diff.gutter.base };
  });
  await page.evaluate(() => window.reviewDesk.diff.gutter.toggleAt(0));
  const headView = await page.evaluate(() => (document.querySelector('.CodeMirror .rd-diff-view') || {}).textContent || '');
  await page.keyboard.press('Escape');
  check('a saved edit shows as an added line against HEAD (green mark; the change names HEAD)',
    !!headMark && /added/.test(headMark.cls) && headMark.base.startsWith('HEAD') && headView.includes('% qq zz 4711 orphan me'),
    JSON.stringify(headMark));
  if (args.source && args.project === 'paper') {
    // a commit made outside the desk moves HEAD: the live poll refetches the change bars
    const g = (...a) => execFileSync('git', ['-C', args.source, ...a]).toString().trim();
    g('add', '--', `examples/paper/${plan.otherFile}`);
    // a commit the server refuses (the source repository has staged changes): the change view
    // closes at once and the error shows on the message line; HEAD stays
    const headStaged = g('rev-parse', 'HEAD');
    expect409 = true;
    await page.evaluate(() => { document.getElementById('message').textContent = ''; window.reviewDesk.diff.gutter.toggleAt(0); });
    await page.click('.CodeMirror .rd-diff-view .rd-commit-hunk');
    await page.keyboard.press('Enter');
    const failClosed = await page.waitForFunction(() => !document.querySelector('.CodeMirror .rd-diff-view'),
      null, { timeout: 150 }).then(() => true, () => false);
    const failSaid = await page.waitForFunction(() => {
      const el = document.getElementById('message');
      return el.classList.contains('error') && /staged changes/.test(el.textContent) && el.textContent;
    }, null, { timeout: 10000 }).then((x) => x.jsonValue(), () => page.evaluate(() => document.getElementById('message').textContent));
    expect409 = false;
    check('a refused commit closes the change view at once and shows its error on the message line',
      failClosed && /staged changes/.test(failSaid) && g('rev-parse', 'HEAD') === headStaged, `${failClosed} | ${failSaid}`);
    g('-c', 'user.name=E2E', '-c', 'user.email=e2e@example.invalid', 'commit', '-q', '-m', 'E2E: commit outside the desk');
    const gone = await page.waitForFunction(() => !((window.reviewDesk.cm.lineInfo(0).gutterMarkers || {})['rd-diff']),
      null, { timeout: 12000 }).then(() => true, () => false);
    check('a commit made outside the desk clears its change marks within seconds, without a reload', gone);
  }
});

section('theme', 'a reload restoring the place, the dark theme', async () => {
  await login();
  let s;
  // -- a reload comes back where the reader was: PDF page, open file and line --------
  await page.click('.tabs button[data-tab=plan]');    // the tabs come back too; the checks below use the plan tab
  const placeBefore = await page.evaluate(async (f) => {
    const { pdf, openFile } = window.reviewDesk;
    pdf.scrollTo(pdf.pages.length);
    await openFile(f.file, { line: f.line });
    return { page: pdf.currentPage() };
  }, { file: plan.hitlFile, line: plan.hitlLine });
  await page.reload();
  await page.waitForSelector('.page[data-loaded]', { timeout: 60000 });
  await page.waitForFunction((f) => window.reviewDesk.S.current === f, plan.hitlFile, { timeout: 10000 }).catch(() => {});
  await page.waitForFunction((n) => window.reviewDesk.pdf.currentPage() === n, placeBefore.page, { timeout: 10000 }).catch(() => {});
  s = await state();
  check('a reload restores the PDF page and the open file and line', placeBefore.page > 1 && s.pdfPage === placeBefore.page &&
    s.file === plan.hitlFile && s.line === plan.hitlLine, `p${s.pdfPage} (was p${placeBefore.page}), ${s.file}:${s.line}`);

  // -- dark theme: toggle, contrast, survives a reload, follows the system ---------
  const look = () => page.evaluate(() => {
    const css = (el, p) => getComputedStyle(el)[p];
    const muted = document.querySelector('#bundle-info') || document.body;
    return { theme: document.documentElement.dataset.theme || 'system', label: document.getElementById('theme').value,
             bg: css(document.body, 'backgroundColor'), text: css(document.body, 'color'), panel: css(document.getElementById('left'), 'backgroundColor'),
             muted: css(muted, 'color'), editor: css(document.querySelector('.CodeMirror'), 'backgroundColor'),
             canvas: css(document.getElementById('pdf'), 'backgroundColor'),
             page: css(document.querySelector('.page') || document.body, 'backgroundColor') };
  });
  await page.waitForSelector('.page[data-loaded]', { timeout: 60000 });
  const light = await look();
  check('light theme by default is the original look', light.theme === 'system' && light.bg === 'rgb(246, 246, 244)' && light.editor === 'rgb(255, 255, 255)', light.bg);
  await inSettings(() => page.selectOption('#theme', 'dark'));
  const dark = await look();
  const ratios = [contrast(dark.text, dark.panel), contrast(dark.muted, dark.panel)];
  check('the theme choice switches to dark: background, editor and PDF canvas change, the page stays white',
    dark.theme === 'dark' && dark.label === 'dark' && dark.bg !== light.bg && dark.editor !== light.editor &&
    dark.canvas !== light.canvas && dark.page === 'rgb(255, 255, 255)', `${light.bg} -> ${dark.bg} ${JSON.stringify([light, dark])}`);
  check('dark theme: body and muted text meet WCAG AA (4.5:1)', ratios.every((r) => r >= 4.5), ratios.map((r) => r.toFixed(2)).join(', '));
  await page.reload();
  await page.waitForSelector('.plan-row');
  await page.waitForSelector('.page[data-loaded]', { timeout: 60000 });
  const again = await look();
  check('the dark choice survives a reload', again.theme === 'dark' && again.bg === dark.bg && again.label === 'dark', again.bg);
  await page.fill('#filter', plan.nodeFilter);
  await page.click(`.plan-row[data-id="${plan.node}"]`);
  await page.waitForFunction((f) => window.reviewDesk.S.current === f, plan.nodeFile);
  await page.waitForSelector('.hl');
  await page.waitForSelector(`.page[data-page-number="${plan.nodePage}"][data-loaded]`, { timeout: 60000 });
  await page.fill('#filter', '');
  check('dark theme: the SyncTeX highlight is shown on the page', await hlVisible());
  await shot('8-dark');
  await inSettings(() => page.selectOption('#theme', 'system'));
  await page.emulateMedia({ colorScheme: 'dark' });
  const sysDark = await look();
  await page.emulateMedia({ colorScheme: 'light' });
  const sysLight = await look();
  check('"system" follows prefers-color-scheme', sysDark.theme === 'system' && sysDark.bg === dark.bg && sysLight.bg === light.bg,
    `${sysDark.bg} / ${sysLight.bg}`);
  // dark theme: the toolbar takes the dark tokens and stays readable
  await page.emulateMedia({ colorScheme: 'dark' });
  const tb = await page.evaluate(() => {
    const c = (el) => ({ fg: getComputedStyle(el).color, bg: getComputedStyle(el).backgroundColor });
    return { on: c(document.querySelector('.pane-toggle[aria-pressed="true"]')), off: c(document.querySelector('.pane-toggle[aria-pressed="false"]')),
             bar: getComputedStyle(document.getElementById('layoutbar')).backgroundColor,
             panel: getComputedStyle(document.getElementById('mid')).backgroundColor };
  });
  await page.emulateMedia({ colorScheme: 'light' });
  check('dark theme: the layout toolbar uses the dark colours; pressed and unpressed toggles meet 4.5:1',
    tb.bar === tb.panel && tb.bar === dark.panel && contrast(tb.on.fg, tb.on.bg) >= 4.5 && contrast(tb.off.fg, tb.off.bg) >= 4.5,
    `${contrast(tb.on.fg, tb.on.bg).toFixed(2)}, ${contrast(tb.off.fg, tb.off.bg).toFixed(2)}`);
});

section('layout', 'pane toggles, the file explorer, close buttons, dividers, layout memory, linked panes, narrow screens, blocked localStorage', async () => {
  await login();
  await openFile(plan.nodeFile);
  let s;
  // -- layout: pane toggles, close buttons, dividers, memory, linked panes --
  const lay = () => page.evaluate(() => {
    const ids = { files: 'files-pane', plan: 'left', editor: 'mid', pdf: 'right', side: 'side' };
    const out = { shown: [], w: {}, pressed: {}, row: document.getElementById('panes').getBoundingClientRect().width };
    for (const [k, id] of Object.entries(ids)) {
      const el = document.getElementById(id), r = el.getBoundingClientRect();
      if (!el.hidden && r.width > 0) out.shown.push(k);
      out.w[k] = Math.round(r.width);
      out.pressed[k] = document.querySelector(`.pane-toggle[data-pane="${k}"]`).getAttribute('aria-pressed') === 'true';
    }
    out.dividers = document.querySelectorAll('#panes > .vsplit').length;
    out.sum = out.shown.reduce((sum, k) => sum + out.w[k], 0) + out.dividers * 5;
    return out;
  });
  let L = await lay();
  check('pane toggles in the top bar: a toggle per pane, pressed for the shown panes; the file explorer starts hidden',
    L.shown.join() === 'plan,editor,pdf,side' && Object.entries(L.pressed).every(([k, v]) => v === L.shown.includes(k)) && L.dividers === 3,
    L.shown.join());
  const toggleNotes = [];
  for (const k of ['plan', 'editor', 'pdf', 'side']) {
    const before = await lay();
    await page.click(`.pane-toggle[data-pane="${k}"]`);
    const hid = await lay();
    const ok1 = !hid.shown.includes(k) && !hid.pressed[k] && hid.shown.every((o) => hid.w[o] > before.w[o]) && Math.abs(hid.sum - hid.row) <= 2;
    await page.click(`.pane-toggle[data-pane="${k}"]`);
    const back = await lay();
    const ok2 = back.shown.includes(k) && back.pressed[k] && Math.abs(back.w[k] - before.w[k]) <= 2;
    if (!(ok1 && ok2)) toggleNotes.push(`${k}: ${JSON.stringify(hid.w)} / ${JSON.stringify(back.w)}`);
  }
  check('each pane hides and shows from the toolbar; the others take the freed space and give it back', !toggleNotes.length, toggleNotes.join(' | '));
  await steady();     // the PDF fits its width again after the last toggle
  const pdfAt = await page.evaluate(() => { const { pdf } = window.reviewDesk; pdf.scrollTo(pdf.count, 20); return pdf.place(); });
  await page.click('.pane-toggle[data-pane="pdf"]');
  const pdfHidden = await page.evaluate(() => window.reviewDesk.pdf.place());
  await page.click('.pane-toggle[data-pane="pdf"]');
  await steady();
  const pdfBack = await page.evaluate(() => window.reviewDesk.pdf.place());
  check('the PDF keeps its place while its pane is hidden', pdfAt.page > 1 && pdfHidden.page === pdfAt.page &&
    pdfBack.page === pdfAt.page && Math.abs(pdfBack.offset - pdfAt.offset) < 2 && pdfBack.zoom === pdfAt.zoom, `${JSON.stringify(pdfAt)} -> ${JSON.stringify(pdfBack)}`);

  // file explorer
  await page.click('.pane-toggle[data-pane="files"]');
  await page.waitForSelector('#file-tree .tree-file');
  const tree = await page.evaluate(() => ({ files: [...document.querySelectorAll('#file-tree .tree-file')].map((b) => b.dataset.path),
    marked: [...document.querySelectorAll('#file-tree [aria-current="true"]')].map((b) => b.dataset.path), total: window.reviewDesk.S.files.size }));
  s = await state();
  check('the file explorer lists the bundle\'s sources and marks the open file', tree.files.length === tree.total && tree.marked.join() === s.file,
    `${tree.files.join(', ')}; marked ${tree.marked.join()}`);
  await page.click(`#file-tree .tree-file[data-path="${plan.otherFile}"]`);
  await page.waitForFunction((f) => window.reviewDesk.S.current === f, plan.otherFile);
  const marked = await page.$$eval('#file-tree [aria-current="true"]', (els) => els.map((e) => e.dataset.path));
  check('clicking a file in the explorer opens it in the editor and moves the mark', marked.join() === plan.otherFile, marked.join());
  await page.focus('#file-tree .tree-dir');
  await page.keyboard.press('Enter');
  const folded = await page.evaluate(() => ({ open: document.querySelector('#file-tree .tree-dir').parentElement.open,
    focus: document.activeElement.dataset.dir || null }));
  await page.keyboard.press('Enter');
  const unfolded = await page.evaluate(() => document.querySelector('#file-tree .tree-dir').parentElement.open);
  check('a folder folds and unfolds from the keyboard and keeps the focus', folded.open === false && unfolded && !!folded.focus, JSON.stringify(folded));
  await page.focus('.pane-toggle[data-pane="files"]');
  await page.keyboard.press('Space');
  L = await lay();
  const ring = await page.evaluate(() => { const el = document.activeElement, cs = getComputedStyle(el);
    return { pane: el.dataset.pane, outline: cs.outlineStyle, width: parseFloat(cs.outlineWidth) }; });
  check('pane toggles work from the keyboard (aria-pressed follows) and show a focus ring',
    !L.shown.includes('files') && !L.pressed.files && ring.pane === 'files' && ring.outline === 'solid' && ring.width >= 2, JSON.stringify(ring));

  // close buttons
  check('every pane header has a close button', (await page.locator('.pane .pane-close').count()) === 5);
  await page.click('.pane-close[data-pane="side"]');
  L = await lay();
  const afterClose = await page.evaluate(() => ({ focus: document.activeElement.matches('.pane-toggle[data-pane="side"]'),
    detail: document.getElementById('detail').parentElement.id }));
  check('a close button hides its pane; focus goes to the pane\'s toggle; the detail panel moves under the plan tree',
    !L.shown.includes('side') && !L.pressed.side && afterClose.focus && afterClose.detail === 'left' && Math.abs(L.sum - L.row) <= 2,
    JSON.stringify(afterClose));
  await page.click('.pane-close[data-pane="editor"]');
  L = await lay();
  check('the editor\'s close button hides it like the others', !L.shown.includes('editor') && L.shown.join() === 'plan,pdf');

  // a toggle brings a pane back, and the shown panes fill the row
  await page.click('.pane-toggle[data-pane="editor"]');
  L = await lay();
  check('a pane toggle shows the pane again and the shown panes fill the row',
    L.shown.join() === 'plan,editor,pdf' && Math.abs(L.sum - L.row) <= 2, `${L.shown.join()} ${L.sum} vs ${L.row}`);

  // dividers
  L = await lay();
  const bar = page.locator('#panes > .vsplit[data-left="editor"][data-right="pdf"]');
  const bb = await bar.boundingBox();
  await page.mouse.move(bb.x + bb.width / 2, bb.y + 300);
  await page.mouse.down();
  await page.mouse.move(bb.x + bb.width / 2 + 60, bb.y + 300, { steps: 4 });
  await page.mouse.move(bb.x + bb.width / 2 + 120, bb.y + 300, { steps: 4 });
  await page.mouse.up();
  const dragged = await lay();
  check('dragging a divider resizes the two panes beside it, and only them',
    Math.abs(dragged.w.editor - L.w.editor - 120) <= 3 && Math.abs(L.w.pdf - dragged.w.pdf - 120) <= 3 && Math.abs(dragged.w.plan - L.w.plan) <= 1,
    `editor ${L.w.editor} -> ${dragged.w.editor}, pdf ${L.w.pdf} -> ${dragged.w.pdf}`);
  await bar.focus();
  await page.keyboard.press('ArrowLeft');
  const keyed = await lay();
  check('a focused divider moves with the arrow keys', Math.abs(dragged.w.editor - keyed.w.editor - 24) <= 3 &&
    (await bar.getAttribute('role')) === 'separator', `editor ${dragged.w.editor} -> ${keyed.w.editor}`);

  // memory
  const saved = await lay();
  await page.reload();
  await page.waitForSelector('.plan-row');
  await page.waitForSelector('.page[data-loaded]', { timeout: 60000 });
  const reloaded = await lay();
  check('the layout survives a reload: panes and sizes',
    reloaded.shown.join() === saved.shown.join() && saved.shown.join() === 'plan,editor,pdf' &&
    ['plan', 'editor', 'pdf'].every((k) => Math.abs(reloaded.w[k] - saved.w[k]) <= 2),
    `${reloaded.shown.join()} ${JSON.stringify(reloaded.w)} vs ${JSON.stringify(saved.w)}`);

  // a plan node keeps the layout: hidden PDF and editor stay hidden
  await page.click('.pane-close[data-pane="pdf"]');
  await page.click('.pane-close[data-pane="editor"]');
  await page.evaluate(() => window.reviewDesk.pdf.highlight([]));
  await page.fill('#filter', plan.nodeFilter);
  await page.click(`.plan-row[data-id="${plan.node}"]`);
  await page.waitForFunction((f) => window.reviewDesk.S.current === f, plan.nodeFile);
  await page.waitForFunction(() => (window.reviewDesk.pdf.rects || []).length > 0, null, { timeout: 5000 }).catch(() => {});
  s = await state();
  L = await lay();
  check('a plan node leaves a hidden PDF pane hidden (its place is highlighted for when it is shown)', !L.shown.includes('pdf') && !L.pressed.pdf &&
    s.hl[0] === plan.nodePage, `${L.shown.join()}; highlight p${s.hl[0]}`);
  check('going to a plan node leaves a hidden editor hidden (the layout is the reviewer\'s)', !L.shown.includes('editor'), L.shown.join());
  await page.fill('#filter', '');
  await setPanes(page, ['pdf']);
  await steady();     // the wider PDF pane fits its width first (ResizeObserver)
  const spot = await page.evaluate(({ file, line }) => {
    const { S, pdf } = window.reviewDesk;
    const r = S.sync.forward(file, line)[0];
    pdf.scrollTo(r.page, r.y);
    const p = pdf.pages[r.page - 1].el.getBoundingClientRect();
    return { x: p.left + (r.x + Math.min(r.w, 40) / 2) * pdf.scale, y: p.top + (r.y + r.h / 2) * pdf.scale };
  }, { file: plan.hitlFile, line: plan.clickLine });
  await page.mouse.dblclick(spot.x, spot.y);
  await page.waitForFunction((f) => window.reviewDesk.S.current === f, plan.hitlFile);
  s = await state();
  L = await lay();
  check('a double-click in the PDF reopens the hidden editor at the source line', L.shown.join() === 'editor,pdf' &&
    Math.abs(s.line - plan.clickLine - 1) <= 1, `${L.shown.join()}; ${s.file}:${s.line}`);
  await commentOnLine();   // selection comment
  L = await lay();
  check('commenting on lines reopens the comments panel for the composer', L.shown.includes('side') &&
    await page.evaluate(() => document.activeElement === document.querySelector('#detail textarea')));

  // narrow screens
  await setPanes(page, ['plan', 'editor', 'pdf']);
  await page.setViewportSize({ width: 600, height: 900 });
  const narrow = await page.evaluate(() => {
    const r = (id) => document.getElementById(id).getBoundingClientRect();
    const a = r('left'), b = r('mid'), c = r('right');
    return { stacked: a.bottom <= b.top + 1 && b.bottom <= c.top + 1, full: Math.abs(b.width - document.getElementById('panes').clientWidth) <= 2,
             dividers: [...document.querySelectorAll('#panes > .vsplit')].filter((d) => d.getBoundingClientRect().width > 0).length,
             sideways: document.getElementById('layoutbar').scrollWidth > document.getElementById('layoutbar').clientWidth ||
               document.getElementById('top').scrollWidth > document.getElementById('top').clientWidth };
  });
  check('narrow screens: the panes stack at full width, no dividers, toolbars wrap', narrow.stacked && narrow.full && narrow.dividers === 0 && !narrow.sideways,
    JSON.stringify(narrow));
  await page.setViewportSize({ width: 1680, height: 1000 });

  // without localStorage (blocked site data): default layout, everything still works
  await uiState(page, { layout: null, place: null, sideTab: null, toggles: null });   // a viewer with nothing saved on the server
  const ctx2 = await browser.newContext({ viewport: { width: 1400, height: 900 } });
  await ctx2.addCookies(await context.cookies());
  await ctx2.addInitScript(() => {
    Object.defineProperty(window, 'localStorage', { configurable: true, get() { throw new DOMException('blocked', 'SecurityError'); } });
  });
  const p2 = await ctx2.newPage();
  const errors2 = [];
  p2.on('pageerror', (e) => errors2.push(String(e)));
  await p2.goto(deskUrl());
  await p2.waitForSelector('.plan-row');
  await p2.waitForSelector('.page[data-loaded]', { timeout: 60000 });
  const shown2 = await p2.$$eval('#panes > .pane', (els) => els.filter((e) => !e.hidden).map((e) => e.dataset.pane).join());
  const start2 = await p2.evaluate(() => ({ page: window.reviewDesk.pdf.currentPage(), file: window.reviewDesk.S.current }));
  await setPanes(p2, ['pdf']);
  const only2 = await p2.evaluate(() => document.getElementById('mid').hidden && !document.getElementById('right').hidden);
  check('with localStorage blocked the page loads the default layout at the start of the PDF, and the pane toggles still work',
    shown2 === 'plan,editor,pdf,side' && start2.page === 1 && !start2.file && only2 && !errors2.length,
    `${shown2}; p${start2.page} ${start2.file}; ${errors2.join(' | ')}`);
  await ctx2.close();
  // screenshot: the file explorer beside the review layout
  await setPanes(page, ['plan', 'editor', 'pdf']);
  await page.click('.pane-toggle[data-pane="files"]');
  await page.click('.pane-toggle[data-pane="side"]');
  await page.fill('#filter', plan.nodeFilter);
  await page.click(`.plan-row[data-id="${plan.node}"]`);
  await page.waitForFunction((f) => window.reviewDesk.S.current === f, plan.nodeFile);
  await page.waitForSelector(`.page[data-page-number="${plan.nodePage}"][data-loaded]`, { timeout: 60000 });
  await page.fill('#filter', '');
  await shot('10-layout');
});

section('mergeexact', 'a save after a merge with a change on disk journals exact edits: no whole-file op, a comment stays on its line', async () => {
  await login();
  const file = plan.hitlFile, srcPath = path.join(args.source, args.prefix || '', file);
  const original = fs.readFileSync(srcPath, 'utf8');
  const base = original.replace(/\n*$/, '\n') + '\nMERGE PARAGRAPH A, edited only in the editor.\n\nMERGE PARAGRAPH B, edited only on disk.\n';
  await page.evaluate(async (f) => { const { S, openFile } = window.reviewDesk; await openFile(f, {});
    const e = S.docs.get(f); if (e && e.dirty) e.doc.setValue(e.saved); }, file);
  fs.writeFileSync(srcPath, base);
  await page.waitForFunction((t) => window.reviewDesk.cm.getValue() === t, base, { timeout: 15000 });
  const first = base.split('\n')[0];
  await page.evaluate((n) => { const { cm } = window.reviewDesk; cm.focus();
    cm.setSelection({ line: 0, ch: 0 }, { line: 0, ch: n }); }, first.length);
  await page.waitForSelector('.sel-comment:not([hidden])', { timeout: 3000 });
  await page.click('.sel-comment');
  await composed();
  await page.fill('#detail form.new-comment textarea', 'Merge check: keep this on the first line.');
  await page.click('#detail form.composer button[type=submit]');
  await page.waitForSelector('#detail .thread');
  const listed = () => JSON.parse(execFileSync(cli, ['--data', args.data, 'comments', 'list', args.project, '--json']).toString())
    .find((t) => t.messages[0].text.startsWith('Merge check'));
  const made = listed();
  // unsaved text in paragraph A, then paragraph B changed on disk through the journal
  await page.evaluate(() => { const { cm } = window.reviewDesk; const l = cm.lineCount() - 4;
    cm.replaceRange(' UNSAVED', { line: l, ch: cm.getLine(l).length }); });
  const at = base.indexOf('edited only on disk');
  execFileSync(cli, ['--config', args.config, '--data', args.data, 'edit', args.project, file, '--ops', JSON.stringify([[at, 'edited only on disk'.length, 'changed through the journal']])]);
  const merged = await page.waitForFunction(() => { const v = window.reviewDesk.cm.getValue();
    return /A, edited only in the editor\. UNSAVED/.test(v) && /changed through the journal/.test(v); }, null, { timeout: 15000 }).then(() => true, () => false);
  await page.evaluate(() => { document.getElementById('message').textContent = ''; window.reviewDesk.cm.focus(); });
  await page.keyboard.press('Control+s');
  await page.waitForFunction(() => /Saved .* to the working tree/.test(document.getElementById('message').textContent), null, { timeout: 5000 }).catch(() => {});
  const journal = fs.readFileSync(path.join(args.data, 'review', args.project, 'journal.jsonl'), 'utf8').split('\n').filter(Boolean)
    .map((l) => JSON.parse(l)).filter((e) => e.file === file && e.by && e.by.kind !== 'session');
  const last = journal[journal.length - 1];
  const afterSave = fs.readFileSync(srcPath, 'utf8');
  const whole = !last || (last.ops || []).some(([o, d]) => o === 0 && d >= base.length - 1 - 'changed through the journal'.length);
  check('the save after a merge journals exact edits, none covering the whole file',
    merged && !whole && /UNSAVED/.test(afterSave) && /changed through the journal/.test(afterSave), JSON.stringify({ merged, whole, ops: last && last.ops }));
  const kept = listed();
  check('the comment on the first line stays exactly on it',
    !!made && kept.status === 'open' && kept.anchor.line === made.anchor.line && kept.anchor.quote === made.anchor.quote &&
    kept.anchor.quote === first, JSON.stringify({ made: made && made.anchor, kept: kept && [kept.status, kept.anchor] }));
  fs.writeFileSync(srcPath, original);
  await page.waitForFunction((t) => window.reviewDesk.cm.getValue() === t, original, { timeout: 15000 });
});

section('anchors', 'a comment through edits on disk; a comment on unsaved edits refused', async () => {
  await login();
  // -- a comment stays on its text through an edit on disk (the same words elsewhere never attract it) and goes when it is deleted --
  {
    const file = plan.hitlFile, srcPath = path.join(args.source, args.prefix || '', file);
    const original = fs.readFileSync(srcPath, 'utf8');
    const twin = 'twin words for the anchor check';
    const withTwins = original + `% first ${twin}\n% second ${twin}\n`;
    const line = withTwins.split('\n').length - 2;           // 1-based line of "% first ..."
    await page.evaluate(async (f) => { const { S, openFile } = window.reviewDesk; await openFile(f, {});
      const e = S.docs.get(f); if (e && e.dirty) e.doc.setValue(e.saved); }, file);
    fs.writeFileSync(srcPath, withTwins);
    await page.waitForFunction((t) => window.reviewDesk.cm.getValue() === t, withTwins, { timeout: 15000 });
    await page.evaluate(([l, n]) => { const { cm } = window.reviewDesk; cm.focus();
      cm.setSelection({ line: l - 1, ch: 8 }, { line: l - 1, ch: 8 + n }); }, [line, twin.length]);
    await page.waitForSelector('.sel-comment:not([hidden])', { timeout: 3000 });
    await page.click('.sel-comment');
    await composed();
    await page.fill('#detail form.new-comment textarea', 'Twin check: keep this on the first line.');
    await page.click('#detail form.composer button[type=submit]');
    await page.waitForSelector('#detail .thread');
    const listed = () => JSON.parse(execFileSync(cli, ['--data', args.data, 'comments', 'list', args.project, '--json']).toString())
      .find((t) => t.messages[0].text.startsWith('Twin check'));
    const made = listed();
    // an edit on disk inside the commented words: the comment stays on them, never on the same words on the next line
    const reworded = `twin words, edited, for the anchor check`;
    const edited = withTwins.replace(`% first ${twin}`, `% first ${reworded}`);
    deskEdit(file, [[withTwins.indexOf(`% first ${twin}`) + 8, twin.length, reworded]]);
    await page.waitForFunction((t) => window.reviewDesk.cm.getValue() === t, edited, { timeout: 15000 });
    const id = made && made.id;
    const marksOf = (i) => page.evaluate((i) => {
      const els = [...document.querySelectorAll(`.CodeMirror .rd-cmt[data-thread="${i}"]`)];
      const t = window.reviewDesk.S.threads.find((x) => x.id === i);
      return { text: els.map((e) => e.textContent).join(''), at: t && t.at }; }, i);
    await page.waitForFunction(([i, w]) => [...document.querySelectorAll(`.CodeMirror .rd-cmt[data-thread="${i}"]`)]
      .map((e) => e.textContent).join('') === w, [id, reworded], { timeout: 15000 }).catch(() => {});
    const kept = await marksOf(id);
    const keptStored = listed();
    check('a comment stays on its text when an edit on disk changes words inside it, and never jumps to the same text on the next line',
      !!made && made.anchor.line === line && made.anchor.quote === twin && /^[0-9a-f]{40}$/.test(made.anchor.base || '') &&
      kept.text === reworded && kept.at && kept.at.line === line && keptStored.status === 'open' && keptStored.anchor.quote === reworded,
      JSON.stringify({ made: made && made.anchor.line, kept, stored: keptStored && [keptStored.status, keptStored.anchor.quote] }));
    // all of its text deleted: the comment goes with it
    const deleted = edited.replace(`% first ${reworded}`, '% first');
    deskEdit(file, [[edited.indexOf(`% first ${reworded}`) + 7, reworded.length + 1, '']]);
    await page.waitForFunction((t) => window.reviewDesk.cm.getValue() === t, deleted, { timeout: 15000 });
    await page.waitForFunction((i) => !window.reviewDesk.S.threads.some((t) => t.id === i), id, { timeout: 15000 }).catch(() => {});
    const got = await page.evaluate((i) => ({ listed: window.reviewDesk.S.threads.some((t) => t.id === i),
      marks: document.querySelectorAll(`.CodeMirror [data-thread="${i}"]`).length,
      pins: document.querySelectorAll(`.pin[data-thread="${i}"]`).length,
      rows: document.querySelectorAll(`.thread-row[data-id="${i}"]`).length }), id);
    const after = listed();
    check('a comment goes with its text when an edit on disk deletes all of it',
      !got.listed && got.marks === 0 && got.pins === 0 && got.rows === 0 &&
      after.status === 'removed' && after.removed_reason === 'its text was deleted' && !!after.removed_at,
      JSON.stringify({ got, after: after && [after.status, after.removed_reason] }));
    // a comment from an editor copy that is not the saved file is refused (409), not guessed
    await page.evaluate(([l]) => { const { cm } = window.reviewDesk; cm.replaceRange('x', { line: 0, ch: 0 }); cm.focus();
      cm.setSelection({ line: l - 1, ch: 2 }, { line: l - 1, ch: 8 }); }, [line + 1]);
    await page.waitForSelector('.sel-comment:not([hidden])', { timeout: 3000 });
    await page.click('.sel-comment');
    await composed();
    await page.fill('#detail form.new-comment textarea', 'Stale copy check.');
    expect409 = true;
    await page.click('#detail form.composer button[type=submit]');
    await page.waitForFunction(() => /not the saved file/.test(document.getElementById('message').textContent), null, { timeout: 5000 }).catch(() => {});
    expect409 = false;
    check('a comment made on unsaved edits is refused with a message to save or reload',
      /not the saved file/.test(await page.textContent('#message')) &&
      !JSON.parse(execFileSync(cli, ['--data', args.data, 'comments', 'list', args.project, '--json']).toString())
        .some((t) => t.messages[0].text.startsWith('Stale copy')), await page.textContent('#message'));
    await page.evaluate((f) => { const e = window.reviewDesk.S.docs.get(f); e.doc.setValue(e.saved); }, file);
    fs.writeFileSync(srcPath, original);
    await page.waitForFunction((t) => window.reviewDesk.cm.getValue() === t, original, { timeout: 15000 });
  }
});

section('markers', 'plan markers: unplanned paragraphs, Add, Remove and Create node, the Goal tab', async () => {
  await login();
  // -- plan markers: the paragraph changes on disk, one click each; two nodes on one paragraph is only shown --
  if (plan.markers) {
    const M = plan.markers;
    const srcPath = path.join(args.source, args.prefix, M.file);
    const planFile = (id) => path.join(`${args.data}-plans`, args.project, id + '.md');
    await setPanes(page, ['plan', 'editor', 'pdf', 'side']);
    await page.click('.tabs button[data-tab=plan]');
    await page.fill('#filter', '');
    await page.evaluate(() => window.reviewDesk.refreshPlanCheck());
    // each unplanned paragraph row and the plan node it is listed under (the closest row above it, one level up)
    const paraRows = () => page.evaluate((f) => [...document.querySelectorAll(`#list .para-row[data-file="${f}"]`)].map((r) => {
      const pad = parseFloat(r.style.paddingLeft);
      let up = r.previousElementSibling;
      while (up && !(up.classList.contains('plan-row') && parseFloat(up.style.paddingLeft) < pad)) up = up.previousElementSibling;
      return { line: +r.dataset.line, under: up && up.dataset.id, add: !!r.querySelector('button.add-node') };
    }), M.file);
    let rows = await paraRows();
    check('plan markers: each paragraph with no marker is listed as unplanned under the node whose section holds it, with Add node',
      JSON.stringify(rows) === JSON.stringify(M.lines.map((l) => ({ line: l, under: M.parent, add: true }))), JSON.stringify(rows));
    // a click on the row selects the paragraph's lines in the editor
    await page.click(`#list .para-row[data-line="${M.lines[0]}"] .row-main`);
    await page.waitForFunction(([f, l]) => window.reviewDesk.S.current === f && window.reviewDesk.cm.getCursor('from').line + 1 === l,
      [M.file, M.lines[0]], { timeout: 5000 }).catch(() => {});
    let sel = await page.evaluate(() => { const { cm } = window.reviewDesk; return [cm.getCursor('from').line + 1, cm.getCursor('to').line + 1]; });
    check('a click on an unplanned paragraph selects its lines in the editor', sel.join() === `${M.lines[0]},${M.lines[0] + 3}`, sel.join());
    // b. a node whose marker is gone: "No place: marker removed", with Remove node
    await page.click(`.plan-row[data-id="${M.removed}"]`);
    await page.waitForSelector('#detail .place-notice', { timeout: 3000 }).catch(() => {});
    const removedView = await page.evaluate((id) => ({
      notice: (document.querySelector('#detail .place-notice') || {}).textContent,
      button: !!document.querySelector('#detail button.remove-node'),
      chip: (document.querySelector(`.plan-row[data-id="${id}"] .chip.warn`) || {}).textContent }), M.removed);
    check('a node whose marker was removed says "No place: marker removed", with a Remove node button and a chip in its row',
      removedView.notice === 'No place: marker removed.' && removedView.button && removedView.chip === 'marker removed', JSON.stringify(removedView));
    // Remove node asks first: dismissed, nothing is deleted; accepted, the plan file goes
    let asked = '';
    const dismissed = new Promise((resolve) => page.once('dialog', (d) => { asked = d.message(); d.dismiss().then(resolve); }));
    await page.click('#detail button.remove-node');
    await dismissed;
    await idle();
    const kept = fs.existsSync(planFile(M.removed));
    page.once('dialog', (d) => d.accept());
    await page.click('#detail button.remove-node');
    await page.waitForFunction(() => /^Removed plan node/.test(document.getElementById('message').textContent), null, { timeout: 10000 }).catch(() => {});
    check('Remove node asks for confirmation; dismissed nothing is deleted, accepted its plan file is deleted and the node leaves the plan pane',
      /Remove plan node/.test(asked) && kept && !fs.existsSync(planFile(M.removed)) &&
      (await page.locator(`.plan-row[data-id="${M.removed}"]`).count()) === 0, JSON.stringify({ asked, kept, msg: await page.textContent('#message') }));
    // a. Add node: the marker line above the paragraph (saved to the working tree) and a new plan file
    const before = fs.readFileSync(srcPath, 'utf8');
    await page.click(`#list .para-row[data-line="${M.lines[0]}"] button.add-node`);
    await page.waitForFunction(() => /^Added plan node/.test(document.getElementById('message').textContent), null, { timeout: 10000 }).catch(() => {});
    const after = fs.readFileSync(srcPath, 'utf8');
    const node = fs.existsSync(planFile(M.newNode)) ? fs.readFileSync(planFile(M.newNode), 'utf8') : '';
    const want = before.split('\n'); want.splice(M.lines[0] - 1, 0, `% plan: ${M.newNode}`);
    check('Add node inserts the marker line above the paragraph in the source and writes the new plan node file (parent, status of the parent, title, Source)',
      after === want.join('\n') && node.includes(`parent: ${M.parent}\n`) && node.includes(`status: ${M.status}\n`) &&
      node.includes(`title: ${M.title}`) && node.includes('place: marker\n') && node.includes(`**Source:** \`${M.file}\``),
      node.split('\n').slice(0, 9).join(' | '));
    await page.waitForFunction((t) => window.reviewDesk.cm.getValue() === t, after, { timeout: 15000 }).catch(() => {});
    rows = await paraRows();
    check('the editor shows the file with its new marker; the paragraph is no longer unplanned',
      (await page.evaluate(() => window.reviewDesk.cm.getValue())) === after &&
      JSON.stringify(rows.map((r) => r.line)) === JSON.stringify(M.lines.slice(1).map((l) => l + 1)), JSON.stringify(rows));
    await page.click(`.plan-row[data-id="${M.newNode}"]`);
    await page.waitForFunction((l) => window.reviewDesk.cm.getCursor('from').line + 1 === l, M.lines[0] + 1, { timeout: 5000 }).catch(() => {});
    sel = await page.evaluate(() => { const { cm } = window.reviewDesk; return [cm.getCursor('from').line + 1, cm.getCursor('to').line + 1]; });
    check('the new node goes to its paragraph, below its marker', sel.join() === `${M.lines[0] + 1},${M.lines[0] + 4}`, sel.join());
    // text order and prose only: the new node's marker is above the older node's, so its row comes first (whatever
    // their order: says); a display inside a paragraph splits nothing and a float on its own is no paragraph
    const rowAt = await page.evaluate((ids) => { const all = [...document.querySelectorAll('#list .plan-row')].map((r) => r.dataset.id);
      return ids.map((i) => all.indexOf(i)); }, [M.newNode, M.node]);
    const parts = after.split('\n');
    const first = parts.indexOf(`% plan: ${M.node}`) + 2;          // the marked paragraph's second line
    parts.splice(first, 0, '\\begin{equation}', 'x = y', '\\end{equation}');
    const withMath = parts.join('\n') + '\n\\begin{figure}\n\\centering\n\\fbox{A figure}\n\\end{figure}\n';
    fs.writeFileSync(srcPath, withMath);
    await page.waitForFunction((t) => window.reviewDesk.cm.getValue() === t, withMath, { timeout: 15000 }).catch(() => {});
    await page.evaluate(() => window.reviewDesk.refreshPlanCheck());
    const ends = first;                                             // the paragraph's first line, 1-based
    await page.waitForFunction(([id, l]) => { const c = window.reviewDesk.S.planCheck; return c && c.nodes[id] && c.nodes[id].end_line === l + 4; },
      [M.node, ends], { timeout: 15000 }).catch(() => {});
    const placed = await page.evaluate((id) => window.reviewDesk.S.planCheck.nodes[id], M.node);
    rows = await paraRows();
    check('paragraph nodes come in their markers\' order in the file; a display inside a paragraph and a float are no paragraph of their own',
      rowAt[0] >= 0 && rowAt[0] < rowAt[1] && placed.how === 'marker' && placed.line === ends && placed.end_line === ends + 4 &&
      JSON.stringify(rows.map((r) => r.line)) === JSON.stringify(M.lines.slice(1).map((l) => l + 4)), JSON.stringify({ rowAt, placed, rows }));
    fs.writeFileSync(srcPath, after);
    await page.waitForFunction((t) => window.reviewDesk.cm.getValue() === t, after, { timeout: 15000 }).catch(() => {});
    // c. a marker moved onto a paragraph that has one: both nodes say so, nothing is fixed
    const moved = after.replace(`% plan: ${M.newNode}\n`, '').replace(`% plan: ${M.node}\n`, `% plan: ${M.newNode}\n% plan: ${M.node}\n`);
    fs.writeFileSync(srcPath, moved);
    await page.waitForFunction((t) => window.reviewDesk.cm.getValue() === t, moved, { timeout: 15000 }).catch(() => {});
    await page.waitForFunction((id) => { const c = window.reviewDesk.S.planCheck; return c && c.nodes[id] && c.nodes[id].conflict; },
      M.node, { timeout: 15000 }).catch(() => {});
    const both = [];
    for (const id of [M.newNode, M.node]) {
      await page.click(`.plan-row[data-id="${id}"]`);
      await page.waitForSelector('#detail .place-notice', { timeout: 3000 }).catch(() => {});
      both.push(await page.evaluate((i) => ({ notice: (document.querySelector('#detail .place-notice') || {}).textContent,
        chip: (document.querySelector(`.plan-row[data-id="${i}"] .chip.warn`) || {}).textContent,
        buttons: document.querySelectorAll('#detail button.remove-node, #detail button.add-node').length, dbg: window.reviewDesk.detailState }), id));
    }
    rows = await paraRows();
    check('two nodes on one paragraph shows on both nodes, with no button; the paragraph left without a marker is unplanned again',
      both.every((b) => b.notice === `No place: two nodes on one paragraph: ${M.newNode}, ${M.node} above ${M.file}:${M.conflictLine}.` &&
        b.chip === 'two nodes, one paragraph' && b.buttons === 0) && rows.some((r) => r.line === M.lines[0]) &&
      fs.readFileSync(srcPath, 'utf8') === moved, JSON.stringify({ both, rows }));
    fs.writeFileSync(srcPath, after);
    await page.waitForFunction((t) => window.reviewDesk.cm.getValue() === t, after, { timeout: 15000 }).catch(() => {});
    // d. a marker naming no plan node, saved on disk (no build, no manual check): "Create node" in the plan pane and on
    // its gutter mark; a click writes the plan file (backlog), the node shows its backlog icon at its marker line
    const fresh = `${M.parent}-fresh`, at = M.lines[1] + 1;          // the second unplanned paragraph's first line in `after`
    const pdfSha = await page.evaluate(() => window.reviewDesk.S.manifest.pdf.sha256);
    const withNew = after.split('\n'); withNew.splice(at - 1, 0, `% plan: ${fresh}`);
    fs.writeFileSync(srcPath, withNew.join('\n'));
    await page.waitForSelector(`#list .conflict-row[data-marker="${fresh}"] button.create-node`, { timeout: 20000 }).catch(() => {});
    const gutterAt = (l) => page.evaluate((l) => { const m = (window.reviewDesk.cm.lineInfo(l - 1).gutterMarkers || {})['rd-status'];
      return m ? { id: m.dataset.id || null, create: m.dataset.create || null, text: m.textContent, cls: m.className } : null; }, l);
    const offer = { button: await page.textContent(`#list .conflict-row[data-marker="${fresh}"] button.create-node`).catch(() => null),
                    gutter: await gutterAt(at) };
    check('a saved marker naming no plan node offers "Create node <id>" in the plan pane and on its gutter mark, with no build',
      offer.button === `Create node ${fresh}` && !!offer.gutter && offer.gutter.create === fresh && !fs.existsSync(planFile(fresh)),
      JSON.stringify(offer));
    await page.click(`#list .conflict-row[data-marker="${fresh}"] button.create-node`);
    await page.waitForSelector(`.plan-row[data-id="${fresh}"]`, { timeout: 15000 }).catch(() => {});
    await page.waitForFunction(([id, l]) => { const m = (window.reviewDesk.cm.lineInfo(l - 1).gutterMarkers || {})['rd-status'];
      return m && m.dataset.id === id; }, [fresh, at], { timeout: 15000 }).catch(() => {});
    const made = { file: fs.existsSync(planFile(fresh)) ? fs.readFileSync(planFile(fresh), 'utf8') : '',
      icon: await page.evaluate((id) => { const s = document.querySelector(`.plan-row[data-id="${id}"] .status`);
        return s && [s.textContent, s.className]; }, fresh),
      under: await page.evaluate(([id, p]) => window.reviewDesk.S.plan.nodes[id] && window.reviewDesk.S.plan.nodes[id].parent === p, [fresh, M.parent]),
      gutter: await gutterAt(at), pdf: await page.evaluate(() => window.reviewDesk.S.manifest.pdf.sha256),
      stray: await page.locator(`#list .conflict-row[data-marker="${fresh}"]`).count() };
    check('Create node writes the plan file with that id (backlog, place: marker) under the section\'s node; the node shows the backlog icon in the tree and in the gutter at its marker line; the PDF is not rebuilt',
      made.file.includes(`plan: ${fresh}\n`) && made.file.includes(`parent: ${M.parent}\n`) && made.file.includes('status: backlog\n') &&
      made.file.includes('place: marker\n') && !!made.icon && made.icon[0] === '◇' && /st-backlog/.test(made.icon[1]) && made.under &&
      !!made.gutter && made.gutter.id === fresh && made.gutter.text === '◇' && /st-backlog/.test(made.gutter.cls) &&
      made.pdf === pdfSha && made.stray === 0, JSON.stringify(made));
    // the marker moves on disk (a line above it): its mark follows, from the file on disk, with no build
    fs.writeFileSync(srcPath, '% a line above\n' + withNew.join('\n'));
    await page.waitForFunction(([id, l]) => { const m = (window.reviewDesk.cm.lineInfo(l - 1).gutterMarkers || {})['rd-status'];
      return m && m.dataset.id === id; }, [fresh, at + 1], { timeout: 20000 }).catch(() => {});
    const movedMark = await gutterAt(at + 1);
    check('a marker moved by an edit on disk: its gutter mark moves to the new marker line (no build)',
      !!movedMark && movedMark.id === fresh, JSON.stringify(movedMark));
    fs.writeFileSync(srcPath, after);
    await page.waitForFunction((t) => window.reviewDesk.cm.getValue() === t, after, { timeout: 15000 }).catch(() => {});
    // d2. a node made on disk by an agent (its plan file and its marker; no desk click, no build, no reload): the next
    // live poll reads the plan again and its status mark shows at its marker line; also in a file with no marker before
    const writeNode = (id, file) => fs.writeFileSync(planFile(id), `---\nplan: ${id}\nparent: ${M.parent}\nstatus: done\n` +
      `title: 3 ${id} -- A node written on disk.\nplace: marker\n---\n\n**Source:** \`${file}\`\n`);
    const liveMark = async (id, file, text, line) => {
      writeNode(id, file);
      const lines = text.split('\n'); lines.splice(line - 1, 0, `% plan: ${id}`);
      fs.writeFileSync(path.join(args.source, args.prefix, file), lines.join('\n'));
      await page.waitForFunction(([i, l]) => { const m = (window.reviewDesk.cm.lineInfo(l - 1).gutterMarkers || {})['rd-status'];
        return m && m.dataset.id === i; }, [id, line], { timeout: 20000 }).catch(() => {});
      return { mark: await gutterAt(line), inPlan: await page.evaluate((i) => !!window.reviewDesk.S.plan.nodes[i], id) };
    };
    const agentNode = `${M.parent}-agent`, agentAt = M.lines[1] + 1;
    const agentMark = await liveMark(agentNode, M.file, after, agentAt);
    check('a plan file and its marker written on disk after the page loaded: its status mark shows at the marker line after one live poll (no build, no reload)',
      agentMark.inPlan && !!agentMark.mark && agentMark.mark.id === agentNode && agentMark.mark.text === '✓' && /st-done/.test(agentMark.mark.cls),
      JSON.stringify(agentMark));
    fs.writeFileSync(srcPath, after);
    fs.unlinkSync(planFile(agentNode));
    await page.waitForFunction((t) => window.reviewDesk.cm.getValue() === t, after, { timeout: 15000 }).catch(() => {});
    if (M.emptyFile) {   // a file whose marker set was empty
      const emptyPath = path.join(args.source, args.prefix, M.emptyFile), emptyText = fs.readFileSync(emptyPath, 'utf8');
      await page.evaluate((f) => window.reviewDesk.openFile(f), M.emptyFile);
      await page.waitForFunction((f) => window.reviewDesk.S.current === f, M.emptyFile, { timeout: 10000 }).catch(() => {});
      const emptyNode = `${M.parent}-agent-empty`;
      const emptyMark = await liveMark(emptyNode, M.emptyFile, emptyText, M.emptyLine);
      check('a plan file and its marker in a file with no marker before: its status mark shows after one live poll (no build, no reload)',
        !emptyText.includes('% plan: ') && emptyMark.inPlan && !!emptyMark.mark && emptyMark.mark.id === emptyNode && emptyMark.mark.text === '✓',
        JSON.stringify(emptyMark));
      fs.writeFileSync(emptyPath, emptyText);
      fs.unlinkSync(planFile(emptyNode));
      await page.waitForFunction((t) => window.reviewDesk.cm.getValue() === t, emptyText, { timeout: 15000 }).catch(() => {});
      await page.evaluate((f) => window.reviewDesk.openFile(f), M.file);
      await page.waitForFunction((f) => window.reviewDesk.S.current === f, M.file, { timeout: 10000 }).catch(() => {});
    }
    await page.waitForFunction((ids) => ids.every((i) => !window.reviewDesk.S.plan.nodes[i]),
      [agentNode, `${M.parent}-agent-empty`], { timeout: 15000 }).catch(() => {});

    // e. a paragraph not written yet: a marker over a blank line. Create node writes only its plan file; the node's
    // Goal tab (under its comments) takes the goal into its goal data, asks Claude for angles, takes an
    // angle of one's own (chosen into the goal data), and Write paragraph posts the write-paragraph loop with the args
    // of the desk's config; a stub of the loop's end (the desk command the loop runs) puts the node on trial
    const conf = args.config ? JSON.parse(fs.readFileSync(args.config, 'utf8')).projects[args.project] : null;
    if (conf && conf.writing) {
      const gid = `${M.parent}-new`, gat = M.lines[1] + 1;
      const goalFile = path.join(`${args.data}-plans`, args.project, gid + '.goal.json');
      const bare = after.split('\n'); bare.splice(gat - 1, 0, `% plan: ${gid}`, '');
      fs.writeFileSync(srcPath, bare.join('\n'));
      await page.waitForFunction((t) => window.reviewDesk.cm.getValue() === t, bare.join('\n'), { timeout: 15000 }).catch(() => {});
      await page.waitForSelector(`#list .conflict-row[data-marker="${gid}"] button.create-node`, { timeout: 20000 });
      await page.click(`#list .conflict-row[data-marker="${gid}"] button.create-node`);
      await page.waitForFunction((id) => { const c = window.reviewDesk.S.planCheck; return c && c.nodes[id] && c.nodes[id].how === 'marker'; },
        gid, { timeout: 15000 }).catch(() => {});
      await page.waitForSelector(`.plan-row[data-id="${gid}"]`, { timeout: 15000 }).catch(() => {});
      const createdBare = { text: fs.readFileSync(srcPath, 'utf8') === bare.join('\n'), editor: (await page.evaluate(() => window.reviewDesk.cm.getValue())) === bare.join('\n'),
        plan: fs.existsSync(planFile(gid)) && /\nstatus: backlog\n/.test(fs.readFileSync(planFile(gid), 'utf8')),
        place: await page.evaluate((id) => window.reviewDesk.S.planCheck.nodes[id], gid),
        conflicts: await page.evaluate((id) => window.reviewDesk.S.planCheck.conflicts.filter((c) => c.nodes.includes(id)).length, gid),
        chip: await page.evaluate((id) => [...document.querySelectorAll(`.plan-row[data-id="${id}"] .chip`)].map((c) => c.textContent), gid) };
      check('Create node on a marker over a blank line writes only the plan file (backlog), the source unchanged; the node is placed by its marker, not written yet, no conflict',
        createdBare.text && createdBare.editor && createdBare.plan && createdBare.place.how === 'marker' && createdBare.place.unwritten &&
          createdBare.place.line === gat && createdBare.conflicts === 0 && createdBare.chip.includes('not written yet'),
        JSON.stringify(createdBare));
      await page.click(`.plan-row[data-id="${gid}"]`);
      await page.waitForSelector('#detail .goal-tab');
      const tab = await page.evaluate(() => {
        const t = document.querySelector('#detail .goal-tab'), heads = [...document.querySelectorAll('#detail h3')];
        const comments = heads.find((x) => x.textContent === 'Comments');
        return { under: !!comments && !!(comments.compareDocumentPosition(t) & Node.DOCUMENT_POSITION_FOLLOWING),
                 write: t.querySelector('button.write-paragraph').disabled, ask: t.querySelector('button.ask-angles').disabled,
                 angles: !!t.querySelector('.angles'), boxes: t.querySelectorAll('textarea, input[type=text]').length,
                 addAsAngle: !!document.querySelector('#detail form.node-comment button.add-as-angle') };
      });
      check('the Goal tab is under the node\'s comments, with the angles; Write paragraph and Ask Claude for angles wait for a goal',
        tab.under && tab.write && tab.ask && tab.angles && tab.boxes === 1 && tab.addAsAngle, JSON.stringify(tab));
      const takeaway = 'Two older works set the scene for attribution.';
      await page.fill('#detail .goal-tab textarea[aria-label="Goal"]', takeaway);
      await page.click('#detail .goal-tab button.save-goal');
      await page.waitForFunction((t) => { const a = document.querySelector('#detail .goal-tab textarea[aria-label="Goal"]'); return a && a.value === t && !document.querySelector('#detail .goal-tab button.write-paragraph[disabled]'); },
        takeaway, { timeout: 15000 }).catch(() => {});
      const saved = fs.existsSync(goalFile) ? JSON.parse(fs.readFileSync(goalFile, 'utf8')) : null;
      await page.waitForSelector('#detail .goal-tab button.write-paragraph:not([disabled])', { timeout: 5000 }).catch(() => {});
      const enabled = await page.evaluate(() => { const b = document.querySelector('#detail .goal-tab button.write-paragraph'); return !b.disabled || b.title; });
      check('the goal goes into the node\'s goal data, made in format v1 (status goal-set); Write paragraph is enabled',
        !!saved && saved.version === 1 && saved.node === gid && JSON.stringify(saved.goal) ===
          JSON.stringify({ goal: takeaway, goal_source: 'user', status: 'goal-set' }) && enabled === true,
        JSON.stringify({ saved, enabled }));
      // (the page's threads carry no messages: the stored thread, with them)
      const loopThread = (kind) => page.waitForFunction(([id, k]) => window.reviewDesk.S.threads.find((t) => t.loop === k && t.anchor.node === id),
        [gid, kind], { timeout: 15000 }).then((h) => h.jsonValue()).then((t) => threadsListed().find((x) => x.id === t.id));
      await page.click('#detail .goal-tab button.ask-angles');
      const askT = await loopThread('angles');
      await page.waitForSelector(`#detail .thread[data-thread="${askT.id}"] .request-chip`, { timeout: 10000 }).catch(() => {});
      check('Ask Claude for angles: a Claude chat on the node, queued, whose fixed request names the node and the angles unit, not the paragraph',
        askT.claude_chat && askT.messages[0].text.startsWith(`Propose angles for plan node ${gid}; do not write the paragraph`) &&
        askT.messages[0].text.includes(`angles add ${args.project} plan:${gid} `) &&
        (await page.locator(`#detail .thread[data-thread="${askT.id}"] .request-chip`).count()) === 1, JSON.stringify(askT.messages[0]));
      const own = 'Open on the two older works, then name the gap';
      const before = await page.evaluate((id) => window.reviewDesk.S.threads.filter((t) => t.anchor.node === id).length, gid);
      await page.fill('#detail form.node-comment textarea', own);
      await page.click('#detail form.node-comment button.add-as-angle');
      await page.waitForSelector('#detail .goal-tab .angles > .angle', { timeout: 10000 });
      await page.check('#detail .goal-tab .angles > .angle input[type=radio]');
      for (let i = 0; i < 50 && !(fs.existsSync(goalFile) && JSON.parse(fs.readFileSync(goalFile, 'utf8')).goal.angle); i++) await page.waitForTimeout(100);
      const chosen = JSON.parse(fs.readFileSync(goalFile, 'utf8')).goal;
      const after2 = await page.evaluate((id) => window.reviewDesk.S.threads.filter((t) => t.anchor.node === id).length, gid);
      const boxEmpty = (await page.inputValue('#detail form.node-comment textarea')) === '' ||
        await page.evaluate(() => ({ st: window.reviewDesk.detailState, draft: document.querySelector('#detail form.node-comment textarea').dataset.draft,
          drafts: window.reviewDesk.S.threads.filter((t) => t.status === 'draft').map((t) => t.id), box: document.querySelector('#detail form.node-comment textarea').value }));
      check('an angle of one\'s own, written in the node\'s comment box and posted with Add as angle (no comment made), chosen, goes into the goal data (angle-chosen)',
        chosen.status === 'angle-chosen' && JSON.stringify(chosen.angle) === JSON.stringify({ chosen: 'user', text: own, chosen_by: args.user }) &&
        after2 === before && boxEmpty === true, JSON.stringify({ chosen, before, after2, boxEmpty }));
      await page.click('#detail .goal-tab button.write-paragraph');
      const writeT = await loopThread('write');
      await page.waitForSelector(`#detail .thread[data-thread="${writeT.id}"] .request-chip`, { timeout: 10000 }).catch(() => {});
      const home = (p) => p.replace(/^~(?=\/)/, process.env.HOME);
      const want = { root: fs.realpathSync(conf.writing_root), plansDir: fs.realpathSync(conf.plan_dir), texRoot: fs.realpathSync(conf.latex_root),
        unit: gid, goal: takeaway, desk: { project: args.project, config: path.resolve(args.config) }, genre: conf.writing.genre };
      const m = writeT.messages[0].text.match(/\n {4}scriptPath: (.+)\n {4}args: (.+)\n/);
      const got = m ? JSON.parse(m[2]) : {};
      const nonce = got.nonce; delete got.nonce;
      check('Write paragraph: a Claude chat on the node, queued, that names the write-paragraph script and its exact args from the config',
        !!m && m[1] === path.join(path.resolve(path.dirname(args.config), home(conf.writing.scripts)), 'write-paragraph.js') &&
        JSON.stringify(got) === JSON.stringify(want) && /^n-\d{8}T\d{6}-[0-9a-f]{6}$/.test(nonce || '') &&
        (await page.locator(`#detail .thread[data-thread="${writeT.id}"] .request-chip`).count()) === 1 &&
        (await page.evaluate((id) => window.reviewDesk.S.plan.nodes[id].status, gid)) === 'backlog',
        JSON.stringify({ text: writeT.messages[0].text.slice(0, 400), got, want }));
      // the loop's end, stubbed: the paragraph written directly below its bare marker, then the desk command the loop runs (deskTrial)
      const written = bare.slice(); written.splice(gat, 0, 'Two older works set the scene; neither checks the features a model uses.');
      fs.writeFileSync(srcPath, written.join('\n'));
      execFileSync(cli, ['--config', args.config, 'plan', 'status', args.project, gid, 'trial'], { stdio: 'pipe' });
      await page.waitForFunction((id) => { const s = document.querySelector(`.plan-row[data-id="${id}"] .status`); return s && s.textContent === '◐'; }, gid, { timeout: 30000 }).catch(() => {});
      const onTrial = { file: /\nstatus: trial\n/.test(fs.readFileSync(planFile(gid), 'utf8')),
        icon: await page.evaluate((id) => { const s = document.querySelector(`.plan-row[data-id="${id}"] .status`); return s && [s.textContent, s.className]; }, gid),
        plan: await page.evaluate((id) => window.reviewDesk.S.plan.nodes[id].status, gid) };
      check('the loop\'s end (stub): once written, the node\'s plan status is trial, in its plan file and the tree',
        onTrial.file && onTrial.plan === 'trial' && !!onTrial.icon && onTrial.icon[0] === '◐' && /st-trial/.test(onTrial.icon[1]), JSON.stringify(onTrial));
      fs.writeFileSync(srcPath, after);
      await page.waitForFunction((t) => window.reviewDesk.cm.getValue() === t, after, { timeout: 15000 }).catch(() => {});
    }
  }
});
  }
});

section('plansync', 'the plan sync icon beside the build info: turning while a sync runs, a green tick when in sync, what it changed on hover', async () => {
  args.base = await desk.start((cfg) => { cfg.projects[args.project].plan_sync = {}; });   // plan sync on (plansync.py)
  await login();
  const icon = '#plan-sync';
  await page.waitForSelector(`${icon}[data-state=never]`, { timeout: 10000 });
  const beside = await page.evaluate(() => document.getElementById('build-status').nextElementSibling.id);
  // drawn, not only present: a square as tall as the header's content (as the build info icon is), and,
  // when a build shows that icon, of its size just right of it
  const boxes = await page.evaluate(() => ['build-status', 'plan-sync', 'top'].map((id) => {
    const e = document.getElementById(id), svg = e.querySelector(':scope > svg'), r = (svg || e).getBoundingClientRect(), cs = getComputedStyle(e);
    return { id, svg: !!svg, hidden: e.hidden, x: r.x, y: r.y, w: r.width, h: r.height,
             content: r.height - parseFloat(cs.paddingTop) - parseFloat(cs.paddingBottom) };
  }));
  const [info, sync, top] = boxes;
  check('plan sync: the icon is visible, a square as tall as the header\'s content, and the build info icon\'s size just right of it when that shows',
    await page.isVisible(icon) && sync.svg && sync.h > 8 && Math.abs(sync.w - sync.h) < 1 && Math.abs(sync.h - top.content) < 2 &&
      (info.hidden || !info.svg || (Math.abs(sync.w - info.w) < 1 && Math.abs(sync.y - info.y) < 1 && sync.x > info.x + info.w - 1 && sync.x < info.x + info.w + 20)),
    JSON.stringify(boxes));
  // a sync running: its lock held here, so the save's sync waits behind it
  const lock = path.join(args.data, 'review', args.project, '.plan-sync.lock');
  fs.mkdirSync(path.dirname(lock), { recursive: true });
  const holder = spawn('python3', ['-c', 'import fcntl, sys\nf = open(sys.argv[1], "a")\nfcntl.flock(f, fcntl.LOCK_EX)\nprint("locked", flush=True)\nsys.stdin.read()', lock],
    { stdio: ['pipe', 'pipe', 'inherit'] });
  await new Promise((resolve) => holder.stdout.once('data', resolve));
  await page.waitForSelector(`${icon}[data-state=running]`, { timeout: 10000 });
  const running = await page.$eval(icon, (e) => ({ title: e.title, spin: getComputedStyle(e.querySelector('svg')).animationName, shown: !e.hidden }));
  // a new paragraph saved from the editor: the sync after the save gives it a node and its marker
  const file = plan.markers ? plan.markers.file : plan.paragraph.file;
  const words = 'A paragraph added for the plan sync check.';
  await openFile(file);
  await page.evaluate((w) => { const { cm } = window.reviewDesk; document.getElementById('message').textContent = '';
    cm.replaceRange(`\n\n${w}\n`, { line: cm.lastLine(), ch: cm.getLine(cm.lastLine()).length }); cm.focus(); }, words);
  await page.keyboard.press('Control+s');
  await page.waitForFunction(() => /Saved .* to the working tree/.test(document.getElementById('message').textContent));
  const stillRunning = await page.$eval(icon, (e) => e.dataset.state);
  holder.stdin.end();
  await new Promise((resolve) => holder.once('exit', resolve));
  await page.waitForSelector(`${icon}[data-state=ok]`, { timeout: 15000 });
  const done = await page.$eval(icon, (e) => ({ title: e.title, color: getComputedStyle(e).color, spin: getComputedStyle(e.querySelector('svg')).animationName }));
  const lines = fs.readFileSync(path.join(args.source, args.prefix, file), 'utf8').split('\n');
  const at = lines.indexOf(words);
  check('plan sync: the icon sits beside the build info icon and turns while a sync runs, "Syncing with plan tree" on hover',
    beside === 'plan-sync' && running.shown && running.spin === 'rd-spin' && /^Syncing with plan tree/.test(running.title) && stillRunning === 'running',
    JSON.stringify([beside, running, stillRunning]));
  check('plan sync: once it ran, a green tick, "Plan tree in sync" and what it changed on hover',
    done.color === await tokenColor('--ok') && done.spin === 'none' && /^Plan tree in sync/.test(done.title) && /new node \S+ under \S+ for the paragraph/.test(done.title),
    JSON.stringify(done));
  check('plan sync: the saved paragraph got its marker on disk', at > 0 && /^% plan: \S+$/.test(lines[at - 1]), JSON.stringify(lines.slice(Math.max(0, at - 2), at + 1)));
});

section('editor', 'editor search; Ctrl+wheel text size; layout changes keep the top line; logging in again after the session ended', async () => {
  await login();
  await openFile(plan.hitlFile);
  // editor search: whitespace-run matching, Enter steps and keeps the box, the "k of n" count, Esc closes
  {
    const before = await page.evaluate(async () => {
      const { S, cm, openFile } = window.reviewDesk;
      await openFile(S.current);                    // shows the editor
      const v = cm.getValue();
      cm.replaceRange('zqfirst zqsight\nzqfirst     zqsight\nzqfirst\n  zqsight\n', { line: 0, ch: 0 });
      cm.setCursor({ line: 0, ch: 0 }); cm.focus();
      return v;
    });
    const find = () => page.evaluate(() => {
      const { cm } = window.reviewDesk, c = document.querySelector('.CodeMirror-dialog .rd-find-count');
      return { open: !!document.querySelector('.CodeMirror-dialog input'), count: c && c.textContent,
        sel: cm.getSelection(), line: cm.getCursor('from').line, marks: document.querySelectorAll('.CodeMirror .cm-searching').length };
    });
    await page.keyboard.press('Control+f');
    await page.waitForSelector('.CodeMirror-dialog input');
    await page.keyboard.type('zqfirst zqsight');
    const typed = await find();
    check('editor search: Ctrl+F opens the box; typing counts and marks the matches and selects the first ("1 of 3")',
      typed.open && typed.count === '1 of 3' && typed.line === 0 && typed.marks >= 3, JSON.stringify(typed));
    await page.keyboard.press('Enter');
    const second = await find();
    await page.keyboard.press('Enter');
    const third = await find();
    check('editor search: a query with one space finds the words with several spaces and with a line break between them',
      second.sel === 'zqfirst     zqsight' && third.sel === 'zqfirst\n  zqsight', JSON.stringify([second.sel, third.sel]));
    check('editor search: Enter goes to the next match, keeps the box open and the count follows ("2 of 3", "3 of 3")',
      second.open && third.open && second.count === '2 of 3' && third.count === '3 of 3' && second.line === 1 && third.line === 2,
      JSON.stringify([second, third]));
    await page.keyboard.press('Enter');
    const wrapped = await find();
    await page.keyboard.press('Shift+Enter');
    const back = await find();
    check('editor search: Enter after the last match wraps to the first; Shift+Enter goes back',
      wrapped.count === '1 of 3' && back.count === '3 of 3' && back.open, JSON.stringify([wrapped.count, back.count]));
    await page.keyboard.press('Escape');
    const closed = await find();
    check('editor search: Esc closes the box and clears the match marks', !closed.open && closed.marks === 0, JSON.stringify(closed));
    await page.evaluate((v) => window.reviewDesk.cm.setValue(v), before);
  }

  // -- Ctrl+wheel over the editor sets its text size, not the page zoom; marks stay on their text; kept across a reload --
  {
    const t = await addComment(plan.clickLine, 'Font size check.');
    const sel = `.CodeMirror .rd-cmt[data-thread="${t.id}"]`;
    await page.click('.CodeMirror-line >> nth=0', { position: { x: 2, y: 2 } });
    await idle();
    const look = () => page.evaluate((s) => {
      const { cm } = window.reviewDesk, el = document.querySelector(s), line = document.querySelector('.CodeMirror-line');
      const r = el && el.getBoundingClientRect(), text = el && document.createRange();
      if (text) text.selectNodeContents(el);
      const tr = text && text.getClientRects()[0];
      // where CodeMirror computes the marked text is (its measured coordinates), and the line number beside it
      const m = el && cm.getAllMarks().find((k) => k.className && k.className.includes('rd-cmt')), from = m && m.find().from;
      const c = from && cm.charCoords(from, 'window');
      // the element under the middle of the first marked character, where CodeMirror says it is
      const hit = c && document.elementFromPoint(c.left + 2, (c.top + c.bottom) / 2);
      const num = from && [...document.querySelectorAll('.CodeMirror-linenumber')].find((n) => n.textContent === String(from.line + 1));
      const nr = num && num.getBoundingClientRect();
      return { font: parseFloat(getComputedStyle(line).fontSize), dpr: window.devicePixelRatio, vv: window.visualViewport.scale,
               mark: r && [r.left, r.top, r.height], text: tr && [tr.left, tr.top], cm: c && [c.left, c.top],
               hit: !!hit && !!hit.closest(s),
               num: nr && [nr.top, nr.height] };
    }, sel);
    const near = (a, b, tol = 1.5) => !!a && !!b && a.every((x, i) => Math.abs(x - b[i]) <= tol);
    // the mark over its text, CodeMirror's measured place of the text on the mark, its line number level with that line
    const aligned = (v) => !!v.mark && near(v.mark.slice(0, 2), v.text) && v.hit && !!v.cm && near([v.mark[0]], [v.cm[0]]) &&
      !!v.num && near([v.num[0]], [v.cm[1]]);
    const before = await look();
    const box = await page.$eval('.CodeMirror-scroll', (el) => { const r = el.getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 }; });
    await page.mouse.move(box.x, box.y);
    await page.keyboard.down('Control');
    await page.mouse.wheel(0, -100);
    await page.mouse.wheel(0, -100);
    await page.mouse.wheel(0, -100);
    await page.keyboard.up('Control');
    await idle();
    const grown = await look();
    check('Ctrl+wheel over the editor makes its text larger, the page zoom unchanged, the comment mark still over its text and line number',
      grown.font > before.font && grown.dpr === before.dpr && grown.vv === before.vv && aligned(before) && aligned(grown) &&
      grown.mark[2] > before.mark[2], JSON.stringify([before, grown]));
    await page.reload();
    await page.waitForSelector('.page[data-loaded]', { timeout: 60000 });
    await page.waitForFunction((f) => window.reviewDesk.S.current === f, plan.hitlFile, { timeout: 10000 }).catch(() => {});
    await page.waitForSelector(sel, { timeout: 10000 }).catch(() => {});
    await idle();
    const after = await look();
    check('the editor\'s text size survives a reload (per viewer, kept by the server), the comment mark still over its text',
      after.font === grown.font && aligned(after), JSON.stringify(after));
    // scrolled down: Ctrl+wheel does not scroll the text; the line at the top of the view stays there
    const topLine = () => page.evaluate(() => { const { cm } = window.reviewDesk; return cm.lineAtHeight(cm.getScrollInfo().top, 'local'); });
    // the file is short: padded at its end for this check, the padding removed after it
    const pad = await page.evaluate(() => {
      const { cm } = window.reviewDesk, end = cm.lineCount();
      const wasRO = cm.getOption('readOnly'); cm.setOption('readOnly', false);
      cm.replaceRange('\n' + Array.from({ length: 200 }, (_, k) => '% pad ' + k).join('\n'), { line: end });
      cm.setOption('readOnly', wasRO);
      const i = cm.getScrollInfo(); cm.scrollTo(null, (i.height - i.clientHeight) / 2);
      return end;
    });
    await idle();
    const top0 = await topLine();
    await page.mouse.move(box.x, box.y);
    await page.keyboard.down('Control');
    for (const dy of [-100, -100, 100]) await page.mouse.wheel(0, dy);
    await page.keyboard.up('Control');
    await idle();
    const top1 = await topLine();
    check('Ctrl+wheel does not scroll the editor: the line at the top of the view stays at the top',
      top0 > 0 && top1 === top0, JSON.stringify({ top0, top1 }));
    await page.evaluate((end) => {
      const { cm } = window.reviewDesk, wasRO = cm.getOption('readOnly'); cm.setOption('readOnly', false);
      cm.replaceRange('', { line: end - 1, ch: cm.getLine(end - 1).length }, { line: cm.lineCount() });
      cm.setOption('readOnly', wasRO);
    }, pad);
    await uiState(page, { editorFont: null });
  }

  // -- a layout change (PDF off and on, a window resize) keeps the line at the top of the editor's view --
  {
    // what is on screen: the line under the top edge of the editor's view, and how far down it that edge is
    const seen = () => page.evaluate(() => {
      const sc = document.querySelector('.CodeMirror-scroll').getBoundingClientRect();
      const code = document.querySelector('.CodeMirror-code').getBoundingClientRect();
      const el = document.elementFromPoint(code.left + 40, sc.top + 2), div = el && el.closest('.CodeMirror-code > div');
      const r = div && div.getBoundingClientRect(), num = div && div.querySelector('.CodeMirror-linenumber');
      return { line: num ? Number(num.textContent) : null, frac: r ? (sc.top - r.top) / r.height : null };
    });
    const same = (a, b) => a.line != null && a.line === b.line && Math.abs(a.frac - b.frac) < 0.1;
    // the file is short: padded at its end with long lines that wrap, the padding removed after the check
    const pad = await page.evaluate(() => {
      const { cm } = window.reviewDesk, end = cm.lineCount();
      const wasRO = cm.getOption('readOnly'); cm.setOption('readOnly', false);
      const long = (k) => '% pad ' + k + ' ' + Array.from({ length: 40 + (k % 7) * 10 }, (_, j) => 'word' + j).join(' ');
      cm.replaceRange('\n' + Array.from({ length: 200 }, (_, k) => long(k)).join('\n'), { line: end });
      cm.setOption('readOnly', wasRO);
      cm.refresh();
      const i = cm.getScrollInfo(); cm.scrollTo(null, (i.height - i.clientHeight) / 2 + 7);
      return end;
    });
    await idle();
    const s0 = await seen();
    await page.click('.pane-toggle[data-pane="pdf"]');
    await idle();
    const s1 = await seen();
    await page.click('.pane-toggle[data-pane="pdf"]');
    await idle();
    const s2 = await seen();
    const vp = page.viewportSize();
    await page.setViewportSize({ width: Math.round(vp.width * 0.75), height: vp.height });
    await idle();
    const s3 = await seen();
    await page.setViewportSize(vp);
    await idle();
    const s4 = await seen();
    await page.focus('.vsplit[data-left="editor"]');                 // the divider beside the editor, by keyboard
    for (let k = 0; k < 3; k++) await page.keyboard.press('Shift+ArrowLeft');
    await idle();
    const s5 = await seen();
    await page.click('.pane-toggle[data-pane="editor"]');            // the editor itself hidden and shown
    await page.click('.pane-toggle[data-pane="editor"]');
    await idle();
    const s6 = await seen();
    check('a layout change keeps the first visible line of the source: PDF off, PDF on, a narrower window, the window back, a divider moved, the source hidden and shown',
      s0.line > pad && [s1, s2, s3, s4, s5, s6].every((x) => same(s0, x)), JSON.stringify({ pad, s0, s1, s2, s3, s4, s5, s6 }));
    // other code that scrolls the editor keeps its own place: opening the file at a line shows that line,
    // also after a layout change that follows
    let at = pad + 150;
    await page.evaluate(([f, n]) => window.reviewDesk.openFile(f, { line: n }), [plan.hitlFile, at]);
    await idle();
    const o0 = await seen();
    const inView = () => page.evaluate((n) => {
      const sc = document.querySelector('.CodeMirror-scroll').getBoundingClientRect();
      const num = [...document.querySelectorAll('.CodeMirror-linenumber')].find((e) => e.textContent === String(n));
      const r = num && num.getBoundingClientRect();
      return !!r && r.top >= sc.top && r.bottom <= sc.bottom; }, at);
    const shown0 = await inView();
    await page.click('.pane-toggle[data-pane="pdf"]');
    await idle();
    const o1 = await seen();
    await page.click('.pane-toggle[data-pane="pdf"]');
    await idle();
    check('opening a file at a line scrolls to that line; a layout change after it keeps the first visible line',
      shown0 && o0.line !== s0.line && same(o0, o1) && await inView(), JSON.stringify({ at, o0, o1, shown0 }));
    // opened at a line while the editor is hidden (keep: the layout unchanged): shown again, it shows that line, not the old top
    at = pad + 60;
    await page.click('.pane-toggle[data-pane="editor"]');
    await page.evaluate(([f, n]) => window.reviewDesk.openFile(f, { line: n, keep: true }), [plan.hitlFile, at]);
    await page.click('.pane-toggle[data-pane="editor"]');
    await idle();
    const h0 = await seen();
    check('opened at a line while the source editor was hidden, the editor shown again shows that line',
      await inView() && h0.line !== o0.line, JSON.stringify({ at, h0 }));
    await page.evaluate((end) => {
      const { cm } = window.reviewDesk, wasRO = cm.getOption('readOnly'); cm.setOption('readOnly', false);
      cm.replaceRange('', { line: end - 1, ch: cm.getLine(end - 1).length }, { line: cm.lineCount() });
      cm.setOption('readOnly', wasRO);
    }, pad);
  }

  // the session ends (401): logging in again keeps the project and the unsaved edits
  await page.evaluate(() => { const { cm } = window.reviewDesk; cm.replaceRange('% unsaved\n', { line: 0, ch: 0 }); });
  const dirtyFile = (await state()).file;
  expect401 = true;
  await context.clearCookies();
  await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
  await page.waitForSelector('#login:not([hidden])');
  await page.fill('#login-name', args.user);
  await page.click('#login-form button[type=submit]');
  await page.waitForSelector('#login', { state: 'hidden' });
  await idle();   // the comments fetched again after the login
  expect401 = false;
  const kept = await page.evaluate(() => { const { S, cm } = window.reviewDesk; const e = S.docs.get(S.current);
    const out = { file: S.current, first: cm.getLine(0), dirty: !!(e && e.dirty) };
    if (e) e.doc.setValue(e.saved);
    return out; });
  check('logging in again after the session ended keeps the open file and its unsaved edit', kept.file === dirtyFile && kept.first === '% unsaved' && kept.dirty,
    JSON.stringify(kept));
});

// ---- run ------------------------------------------------------------------------
if (args.list) {
  for (const s of SECTIONS) console.log(`${s.name.padEnd(12)} ${s.what}`);
  process.exit(0);
}
const names = SECTIONS.map((s) => s.name);
const wanted = args.only ? args.only.split(',').map((x) => x.trim()).filter(Boolean) : names;
const unknown = wanted.filter((x) => !names.includes(x));
if (unknown.length) {
  console.error(`run.mjs: no section ${unknown.join(', ')}; the sections: ${names.join(', ')}`);
  process.exit(2);
}
// --shard I/N: every Nth of the chosen sections, from the Ith (1-based), in their order
let chosen = SECTIONS.filter((s) => wanted.includes(s.name));
if (args.shard) {
  const [i, n] = args.shard.split('/').map(Number);
  chosen = chosen.filter((_, k) => k % n === i - 1);
}
const require = createRequire(import.meta.url);
const pw = require(args.playwright || 'playwright-core');
const desk = new FreshDesk({ cli, pristine: args.pristine, data: args.data, source: args.source, config: args.config });
browser = await pw[args.browser || 'chromium'].launch({ headless: true, executablePath: args.exe || undefined });
for (const s of chosen) {
  const t0 = Date.now();
  try {
    args.base = await desk.start();
    await newPage();
    await s.run();
  } catch (e) {
    check(`section ${s.name} completed`, false, String(e.stack || e).split('\n').filter((l) => /Error|run.mjs/.test(l)).join(' @ '));
    try { await shot('failure'); } catch (e2) { /* no page */ }
  }
  if (context) { await context.close(); context = null; }   // before its server goes: no request of the page left to fail
  console.error(`section ${s.name}: ${((Date.now() - t0) / 1000).toFixed(1)} s`);
}
await desk.stop();
check('no errors in the browser console', errors.length === 0, errors.slice(0, 3).join(' | '));
await browser.close();
console.log(results.join('\n'));
console.log(failed ? `${failed} check(s) FAILED` : `all ${results.length} checks passed (${args.browser})`);
process.exit(failed ? 1 : 0);
