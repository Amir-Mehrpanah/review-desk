// Editing near and inside a citation keeps the editor's grounding icons exact (used by run.mjs):
// typing away from a \cite leaves its icon drawn the whole time (sampled every 10 ms: during
// the 300 ms debounce, after the save and before the live poll brings the new blob's places,
// and after); typing inside a \cite removes its icon at once, and the icon is back at that
// \cite once the saved text is placed. Each edit is undone in the editor and saved again.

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
  check('grounding edit: a character typed away from a \\cite keeps its editor icon throughout (in the debounce, after the save before the poll, after)',
    inDebounce.shown && inDebounce.dirty && afterDebounce.shown && beforePoll.shown && !beforePoll.placed && placedAway &&
    s1.n > 20 && s1.shown === s1.n, JSON.stringify({ inDebounce, afterDebounce, beforePoll, placedAway, s1 }));
  await removeAt(where.away, where.awayCh, 1);
  await save();
  await placed('checked');

  // 2. a space typed inside the \cite's braces (the key unchanged, the record's anchor not): its icon
  // goes at once and is back after the save is placed, now "not checked" (the text changed)
  await typeAt(where.line, where.brace + 1, ' ');
  const gone = await state();
  await page.waitForTimeout(400);
  const goneDebounce = await state();
  await save();
  const goneBeforePoll = await state();
  const back = await placed('unchecked');
  const at = await page.evaluate((key) => { const { cm } = window.reviewDesk;
    const m = cm.getAllMarks().find((x) => x.replacedWith && x.replacedWith.dataset.key === key); const p = m && m.find();
    return p && cm.getRange({ line: p.line, ch: 0 }, p); }, key);
  check('grounding edit: typing inside a \\cite removes its icon until the saved text is placed, then it is back right after that \\cite',
    !gone.shown && !goneDebounce.shown && !goneBeforePoll.shown && !goneBeforePoll.placed && back && !!at && at.endsWith(`\\cite{ ${key}}`),
    JSON.stringify({ gone, goneDebounce, goneBeforePoll, back, at }));
  await removeAt(where.line, where.brace + 1, 1);
  await save();
  check('grounding edit: both edits undone and saved: the verdict icon is back', await placed('checked'), '');
}
