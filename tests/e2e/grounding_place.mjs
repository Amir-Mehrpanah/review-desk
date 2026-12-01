// Where every citation grounding icon sits in the PDF (used by run.mjs; also runs alone
// against any server:
//   node grounding_place.mjs --base URL --project NAME --exe BROWSER --playwright DIR).
// The truth is the build's: each drawn item's `at` (a record's or an unchecked
// citation's, Grounding.pdfItems) is where TeX put the end of its label
// (citemarks.py), and publish checks every mark against the PDF's word boxes (the
// bundle's citemarks.json `check`; run.mjs asserts it). Here: every typeset position of
// every record has exactly its icon there, its left 1 px past the label's end (one icon
// width more per earlier key of a key list) and its bottom 0.35 em above the baseline.
// pdf.js's text layer is not used: it lays glyphs out with a substitute font and is off
// by several px.
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

// The pages with typeset citations of records, each rendered in turn.
export async function checkPlacement(page) {
  await page.waitForFunction(() => window.reviewDesk.grounding && window.reviewDesk.grounding.pdfItems().length, null, { timeout: 30000 });
  const pages = await page.evaluate(() => [...new Set(window.reviewDesk.grounding.pdfItems().map(([, a]) => a.page))].sort((a, b) => a - b));
  const out = [];
  for (const n of pages) {
    await page.evaluate((n) => window.reviewDesk.pdf.scrollTo(n, 0), n);
    await page.waitForFunction((n) => { const v = window.reviewDesk.pdf.viewer.getPageView(n - 1);
      return v.renderingState === 3 && v.textLayer && v.textLayer.renderingDone &&
        document.querySelectorAll(`.page[data-page-number="${n}"] .gr-pdf`).length > 0; }, n, { timeout: 30000 }).catch(() => {});
    await page.waitForTimeout(150);
    out.push(...await page.evaluate(inPage, n));
  }
  return out;   // [{page, key, line, ok, why, ...}]
}

async function inPage(n) {
  const g = window.reviewDesk.grounding, pdf = window.reviewDesk.pdf;
  const pageEl = document.querySelector(`.page[data-page-number="${n}"]`);
  const view = (await pdf.doc.getPage(n)).view;
  const origin = pageEl.querySelector('.canvasWrapper').getBoundingClientRect();
  const icons = [...pageEl.querySelectorAll('.gr-pdf')];
  const res = [];
  for (const [c, at] of g.pdfItems()) {
    if (at.page !== n) continue;
    {
      const slot = c.cite ? c.cite.key_index : 0;
      const id = c.state ? c.ident : (c.id || '');
      const mine = icons.filter((el) => el.dataset.id === id && el.dataset.key === c.key).map((el) => el.getBoundingClientRect());
      const want = { left: origin.left + (at.x - view[0]) * pdf.scale + 1, bottom: origin.top + (view[3] - at.y - 0.35 * at.size) * pdf.scale };
      const ok = mine.some((ib) => Math.abs(ib.left - slot * (ib.width + 1) - want.left) <= 1 && Math.abs(ib.bottom - want.bottom) <= 1);
      res.push({ page: n, key: c.key, file: c.file, line: c.line, ok,
        why: ok ? '' : mine.length ? `icon not at its mark (want left ${Math.round(want.left)}, bottom ${Math.round(want.bottom)})` : 'no icon',
        icons: mine.map((ib) => [ib.left, ib.top, ib.right, ib.bottom].map(Math.round)) });
    }
  }
  return res;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const args = {};
  for (let i = 2; i < process.argv.length; i += 2) args[process.argv[i].replace(/^--/, '')] = process.argv[i + 1];
  const pw = createRequire(import.meta.url)(args.playwright || 'playwright-core');
  const browser = await pw.chromium.launch({ headless: true, executablePath: args.exe || undefined });
  const page = await (await browser.newContext({ viewport: { width: 1680, height: 1000 } })).newPage();
  await page.goto(args.base + '/?project=' + args.project);
  await page.waitForSelector('#login:not([hidden])');
  await page.fill('#login-name', args.user || 'Placement Check');
  await page.click('#login-form button[type=submit]');
  await page.waitForSelector('.page[data-loaded]', { timeout: 60000 });
  if (args.scale) {
    await page.evaluate((s) => { window.reviewDesk.pdf.viewer.currentScaleValue = s; }, args.scale);
    await page.waitForTimeout(500);
  }
  const res = await checkPlacement(page);
  for (const r of res) console.log(`${r.ok ? 'ok  ' : 'FAIL'} p${r.page} ${r.file}:${r.line} ${r.key}${r.ok ? '' : '  ' + r.why + '  ' + JSON.stringify(r.icons)}`);
  console.log(`${res.length} placed, ${res.filter((r) => r.ok).length} correct`);
  await browser.close();
  process.exit(res.every((r) => r.ok) ? 0 : 1);
}
