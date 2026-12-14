// The Show toggles "Diff bars" and "Diff underline" (used by run.mjs, the example paper).
// Against a base made here (git commit-tree in the throwaway clone, so HEAD and the working
// tree stay as they are) whose copy of the hitl item's line has a word the file no longer has
// ("whole") and lacks one it has ("short"): with the underline on, the added word is
// underlined and the removed one struck through in the editor and in the PDF, the PDF marks
// exactly where the server placed them (from the build's word marks, diffmarks.py) and that
// exactly at the typeset words (pdftotext's word boxes of the bundle's PDF; pdf.js's text
// layer uses a substitute font and is off by several px). The two toggles are independent,
// hide what they name in both panes and are remembered per viewer (a second page of the
// same browser context loads them).
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

// ctx: {page, context, args, plan, check, settingClick, errors}
export async function checkDiffUnderline({ page, context, args, plan, check, settingClick, errors }) {
  const git = (argv, input, env) => execFileSync('git', ['-C', args.source, ...argv],
    { input: input == null ? undefined : input, env: { ...process.env, ...(env || {}) } }).toString().trim();
  const rel = path.join(args.prefix || '', plan.hitlFile);
  const now = fs.readFileSync(path.join(args.source, rel), 'utf8');   // the file as built (no desk save of it yet)
  const old = now.replace('gives the contribution. It is short on purpose', 'gives the whole contribution. It is on purpose');
  const index = { GIT_INDEX_FILE: path.join(args.data, 'e2e-underline.index') };
  git(['read-tree', 'HEAD'], null, index);
  git(['update-index', '--cacheinfo', `100644,${git(['hash-object', '-w', '--stdin'], old)},${rel}`], null, index);
  const fake = git(['commit-tree', git(['write-tree'], null, index), '-p', 'HEAD', '-m', 'e2e: a base for the diff underline']);

  const pressed = (p) => p.evaluate(() => ['diff-bars', 'diff-underline'].map((id) => document.getElementById(id).getAttribute('aria-pressed')).join());
  const first = await pressed(page);
  const kept = await page.evaluate(([id, sha]) => {
    const { S, diff } = window.reviewDesk, item = S.hitl.items.find((i) => i.id === id), was = item.base;
    item.base = sha; diff.reset(); return was;
  }, [plan.hitl, fake]);
  await settingClick('#diff-underline');
  await page.waitForSelector('.CodeMirror .rd-diff-strike', { timeout: 10000 }).catch(() => {});
  await page.waitForSelector('.diff-strike', { timeout: 10000 }).catch(() => {});
  const shown = () => page.evaluate(() => ({
    uline: [...document.querySelectorAll('.CodeMirror .rd-diff-uline')].map((e) => e.textContent).join('|'),
    strike: [...document.querySelectorAll('.CodeMirror .rd-diff-strike')].map((e) => e.textContent).join('|'),
    pdfUline: document.querySelectorAll('.diff-uline').length, pdfStrike: [...document.querySelectorAll('.diff-strike')].map((e) => e.textContent).join('|'),
    bars: document.querySelectorAll('.change-bar').length, gutter: window.reviewDesk.cm.getOption('gutters').includes('rd-diff'),
    marks: document.querySelectorAll('.CodeMirror .rd-diff-mark').length }));
  const both = await shown();
  const editorText = await page.evaluate(() => window.reviewDesk.cm.getValue());
  check('diff underline: in the editor the added word is underlined and the removed word is a red struck-through widget at its place, the text unchanged',
    /short/.test(both.uline) && both.strike === 'whole' && editorText.includes('gives the contribution. It is short on purpose'),
    JSON.stringify(both));
  check('Show: "Diff bars" and "Diff underline" toggles (bars on, underline off by default); with the underline on the bars stay',
    first === 'true,false' && await pressed(page) === 'true,true' && both.bars > 0 && both.gutter && both.marks > 0, `${first} ${JSON.stringify(both)}`);

  // the PDF: each mark where the server placed it (1 px), and that at the typeset word (pdftotext, 0.5 pt)
  const placed = await page.evaluate(() => {
    const { pdf } = window.reviewDesk;
    return [...document.querySelectorAll('.diff-uline, .diff-strike')].map((el) => {
      const n = Number(el.closest('.page').dataset.pageNumber), box = pdf.pageBox(n);
      const p = pdf.pageEl(n).getBoundingClientRect(), r = el.getBoundingClientRect();
      // back to PDF points: the element's left edge, and its top (an underline) or bottom (a removed text)
      const strike = el.classList.contains('diff-strike');
      return { kind: strike ? 'removed' : 'added', page: n, text: el.textContent, x: box[0] + (r.left - p.left) / pdf.scale,
               x1: box[0] + (r.right - p.left) / pdf.scale, y: box[3] - ((strike ? r.bottom : r.top) - p.top) / pdf.scale };
    });
  });
  const marks = await page.evaluate(() => window.reviewDesk.diff.results.flatMap((r) => r.hunks.flatMap((h) => h.word_marks || [])));
  const bundle = await page.evaluate(() => window.reviewDesk.S.manifest.bundle_id);
  const pdfFile = path.join(args.data, 'bundles', args.project, bundle, 'document.pdf');
  const boxes = (n) => {
    const xml = execFileSync('pdftotext', ['-bbox', '-f', String(n), '-l', String(n), pdfFile, '-']).toString();
    const height = Number(/<page width="[\d.]+" height="([\d.]+)"/.exec(xml)[1]);
    return [...xml.matchAll(/xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">([^<]*)</g)]
      .map((m) => ({ x0: +m[1], x1: +m[3], bottom: height - +m[4], top: height - +m[2], word: m[5] }));
  };
  const added = marks.find((m) => m.kind === 'added'), removed = marks.find((m) => m.kind === 'removed');
  const elAdded = placed.find((p) => p.kind === 'added' && added && p.page === added.page && Math.abs(p.x - added.x0) <= 1);
  const elRemoved = placed.find((p) => p.kind === 'removed');
  const words = added ? boxes(added.page) : [];
  const short = words.find((w) => w.word === 'short' && added && Math.abs(w.x0 - added.x0) <= 0.5 && Math.abs(w.x1 - added.x1) <= 0.5 &&
                                  w.bottom <= added.y && added.y <= w.top);
  const before = removed && boxes(removed.page).find((w) => w.word === 'the' && Math.abs(w.x1 - removed.x) <= 0.5 && w.bottom <= removed.y && removed.y <= w.top);
  const after = removed && boxes(removed.page).find((w) => /^contribution/.test(w.word) && Math.abs(w.x0 - removed.x) <= 0.5);
  check('diff underline: in the PDF the added word is underlined exactly under its typeset box (from its start to its end mark) and the removed word is drawn in red, struck through, exactly at its place',
    marks.filter((m) => m.kind === 'added').length === 1 && !!short && !!elAdded && Math.abs(elAdded.x1 - added.x1) <= 1 &&
    Math.abs(elAdded.y - added.y) <= 1 && !!removed && removed.text === 'whole' && !!(before || after) && !!elRemoved &&
    elRemoved.text === 'whole' && Math.abs(elRemoved.x - removed.x) <= 1 && Math.abs(elRemoved.y - (removed.y + removed.up)) <= 1 &&
    await page.evaluate(() => getComputedStyle(document.querySelector('.diff-strike')).textDecorationLine) === 'line-through',
    JSON.stringify({ marks, placed, short, before, after }));
  // a click on the removed word opens the change view, as the bar does
  await page.click('.diff-strike');
  const pop = await page.evaluate(() => { const p = document.getElementById('change-pop'); return p.matches(':popover-open') && p.querySelector('.rd-diff-old').textContent; });
  await page.keyboard.press('Escape');
  check('diff underline: a click on a PDF mark opens the change view with the old text', typeof pop === 'string' && pop.includes('whole'), JSON.stringify(pop));

  // bars off: gone from the gutter and the PDF, the underline stays
  await settingClick('#diff-bars');
  const noBars = await shown();
  check('Show: "Diff bars" off hides the change bars in the gutter and the PDF; the underline stays (the toggles are independent)',
    await pressed(page) === 'false,true' && noBars.bars === 0 && !noBars.gutter && noBars.pdfUline > 0 && noBars.strike === 'whole', JSON.stringify(noBars));
  // remembered: a second page of this browser (same viewer) starts with them
  for (let i = 0; i < 50; i++) {   // polled here: waitForFunction does not await an async predicate (it passed at once)
    const off = await page.evaluate(async (proj) => {
      const t = ((await (await fetch(`/api/p/${encodeURIComponent(proj)}/ui/state`, { credentials: 'same-origin' })).json()).toggles) || {};
      return t.diffBars === false;
    }, args.project);
    if (off) break;
    await page.waitForTimeout(100);
  }
  const q = await context.newPage();
  q.on('pageerror', (e) => errors.push(String(e)));
  await q.goto(page.url());
  await q.waitForSelector('.plan-row', { timeout: 30000 }).catch(() => {});
  const again = await pressed(q).catch((e) => String(e));
  const stored = await q.evaluate(async (proj) => {   // what the server keeps for this viewer
    const t = ((await (await fetch(`/api/p/${encodeURIComponent(proj)}/ui/state`, { credentials: 'same-origin' })).json()).toggles) || {};
    return [t.diffBars === false ? 'off' : 'on', t.diffUnderline === false ? 'off' : 'on'].join();
  }, args.project);
  await q.close();
  check('Show: the diff toggles are remembered per viewer across a reload', again === 'false,true' && stored === 'off,on', `${again} ${stored}`);
  // underline off too: nothing of either; then the bars back
  await settingClick('#diff-underline');
  const none = await shown();
  await settingClick('#diff-bars');
  const barsOnly = await shown();
  check('Show: with both off neither shows; bars on alone brings back only the bars',
    none.uline === '' && none.strike === '' && none.pdfUline === 0 && none.pdfStrike === '' && none.bars === 0 &&
    barsOnly.bars > 0 && barsOnly.gutter && barsOnly.pdfUline === 0 && barsOnly.strike === '' && await pressed(page) === 'true,false',
    JSON.stringify({ none, barsOnly }));
  await page.evaluate(([id, was]) => {
    const { S, diff } = window.reviewDesk, item = S.hitl.items.find((i) => i.id === id);
    item.base = was; diff.reset();
  }, [plan.hitl, kept]);
}
