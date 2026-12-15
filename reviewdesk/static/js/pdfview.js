// The PDF pane: PDF.js's own viewer (PDFViewer, vendored pdf_viewer.js 3.11.174) does
// the lazy page rendering, zoom, text layer (select and copy) and hyperref links. This
// file adds the app's parts: SyncTeX highlight flash, double-click inverse search,
// comment pins and Alt+click on a word. Coordinates handed in and out are PDF points from
// the page's top-left corner, the same as the SyncTeX index.

import { ICON, ICON_OUTLINE } from './selcomment.js';   // the comment glyph (outline: a draft), for the pins

const V = '/static/vendor/pdfjs/';
const FLASH_MS = 1400;   // a SyncTeX highlight shows, then fades out (see .hl in app.css)

export class PdfView {
  constructor(container, handlers) {
    const { EventBus, PDFLinkService, PDFViewer, LinkTarget } = window.pdfjsViewer;
    this.el = container;
    this.on = handlers || {};
    this.doc = null;
    this.pins = [];
    this.spotMode = false;
    this.fitWidth = true;
    window.pdfjsLib.GlobalWorkerOptions.workerSrc = V + 'pdf.worker.min.js';
    // PDFViewer wants an absolutely positioned scroll container holding a .pdfViewer
    this.box = document.createElement('div');
    this.box.className = 'pdf-scroll';
    this.box.append(Object.assign(document.createElement('div'), { className: 'pdfViewer' }));
    container.append(this.box);
    this.bus = new EventBus();
    this.links = new PDFLinkService({ eventBus: this.bus, externalLinkTarget: LinkTarget.BLANK,
                                      externalLinkRel: 'noopener noreferrer' });
    this.viewer = new PDFViewer({ container: this.box, eventBus: this.bus, linkService: this.links,
                                  removePageBorders: true, imageResourcesPath: V + 'images/',
                                  annotationEditorMode: window.pdfjsLib.AnnotationEditorType.DISABLE });
    this.links.setViewer(this.viewer);
    // a page re-render clears what was drawn into its div, and a new scale moves it: draw it again
    const redraw = () => { this.redrawHighlights(); this.drawPins(); };
    this.bus.on('pagerendered', redraw);
    this.bus.on('scalechanging', redraw);
    this.box.addEventListener('scroll', () => this.reportPage(), { passive: true });
    // Ctrl+wheel (or a trackpad pinch) zooms the PDF, not the browser page; a wheel notch is
    // one zoom-button step, a pinch's small deltas zoom smoothly
    this.box.addEventListener('wheel', (ev) => {
      if (!ev.ctrlKey && !ev.metaKey) return;
      ev.preventDefault();
      const d = Math.max(-100, Math.min(100, ev.deltaMode ? ev.deltaY * 33 : ev.deltaY));
      if (d && this.doc) this.zoom(Math.pow(1.2, -d / 100), ev);
    }, { passive: false });
    // Like Overleaf: a click or drag selects text, a double-click (or Ctrl+click) is inverse search.
    this.box.addEventListener('dblclick', (ev) => this.pointer(ev, 'inverse'));
    this.box.addEventListener('click', (ev) => {   // capture: before a link under the pointer navigates
      if (ev.target.closest('.pin, .change-bar, .status-mark')) return;   // status marks: .status-mark
      if (this.spotMode || ev.altKey) this.pointer(ev, 'word');
      else if (ev.ctrlKey || ev.metaKey) this.pointer(ev, 'inverse');
      else return;
      ev.stopPropagation();
    }, true);
    new ResizeObserver(() => this.resized()).observe(this.box);
  }

  // A hidden pane has width 0 and loses its scroll position: the place is kept
  // while the pane is shown (`kept`, see reportPage) and put back when it is shown
  // again, before any jump made then. The width is fitted again when it changes.
  resized() {
    if (!this.box.clientWidth) this.away = true;
    else if (this.back()) this.restore(this.kept);
    else if (this.doc && this.fitWidth) this.fit();
  }

  // shown again after being hidden: fit the new width; true when that happened
  back() {
    if (!this.away || !this.box.clientWidth) return false;
    this.away = false;
    if (this.doc && this.fitWidth) this.fit();
    return true;
  }

  // `place` (see place()): its zoom is applied in the pagesinit handler, before the first render
  async load(url, place) {
    const old = this.doc;
    this.doc = await window.pdfjsLib.getDocument({
      url, cMapUrl: V + 'cmaps/', cMapPacked: true, standardFontDataUrl: V + 'standard_fonts/',
      isEvalSupported: false, disableAutoFetch: true, disableStream: true,
      rangeChunkSize: 262144, withCredentials: true,
    }).promise;
    // the final scale is set synchronously on pagesinit, before PDF.js queues its first render
    const ready = new Promise((resolve) => this.bus.on('pagesinit', () => {
      if (place && place.fitWidth === false && place.zoom) this.setScale(place.zoom);
      else if (this.fitWidth) this.fit(); else this.setScale(this.userScale);
      this.restore(place);   // at its page too, before the first render
      resolve();
    }, { once: true }));
    this.viewer.setDocument(this.doc);
    this.links.setDocument(this.doc, null);
    if (old) old.destroy().catch(() => { /* closing */ });
    await ready;
    return this.doc.numPages;
  }

  get count() { return this.viewer.pagesCount; }
  // CSS pixels per PDF point (PDF.js draws a point as 96/72 px at 100 %)
  get scale() { return this.viewer.currentScale * window.pdfjsLib.PixelsPerInch.PDF_TO_CSS_UNITS; }
  get pages() {
    return Array.from({ length: this.count }, (_, i) => ({ n: i + 1, el: this.viewer.getPageView(i).div }));
  }
  pageEl(n) { const v = this.viewer.getPageView(n - 1); return v ? v.div : null; }
  // page n's box in PDF points [x0, y0, x1, y1] (y up), or null: PDF coordinates -> the page's
  // (x - box[0], box[3] - y)
  pageBox(n) { const v = this.viewer.getPageView(n - 1); return v && v.viewport ? v.viewport.viewBox : null; }

  // a fixed zoom (1 = 100 %), or fit() the page width as the pane resizes
  setScale(value) {
    this.fitWidth = false;
    this.viewer.currentScale = this.userScale = Math.max(0.25, Math.min(3, value || 1));
  }

  fit() {
    this.fitWidth = true;
    this.viewer.currentScaleValue = 'page-width';
  }

  // zoom by a factor; with a pointer event `at`, the point under the pointer stays in place
  zoom(factor, at) {
    const page = at && at.target.closest && at.target.closest('.page'), r = page && page.getBoundingClientRect();
    this.setScale(this.viewer.currentScale * factor);
    if (!r) return;
    const s = page.getBoundingClientRect();
    this.box.scrollLeft += s.left - r.left + (at.clientX - r.left) * (s.width / r.width - 1);
    this.box.scrollTop += s.top - r.top + (at.clientY - r.top) * (s.height / r.height - 1);
  }

  // offset of page n's top inside the scroll container (its offsetParent)
  top(n) { return this.pageEl(n).offsetTop; }

  currentPage() {
    const y = this.box.scrollTop + this.box.clientHeight / 3;
    let lo = 0, hi = this.count - 1;
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      if (this.top(mid + 1) <= y) lo = mid; else hi = mid - 1;
    }
    return this.count ? lo + 1 : 0;
  }

  reportPage() {
    if (this.away || !this.box.clientWidth) return;
    this.kept = this.place();
    const n = this.currentPage();
    if (n !== this.lastReported && this.on.page) { this.lastReported = n; this.on.page(n); }
  }

  // Scroll so that point y (PDF points from the page top) is a third down the pane.
  scrollTo(n, y, onlyIfHidden) {
    if (!this.count) return;
    this.back();
    const at = this.top(Math.max(1, Math.min(n, this.count))) + (y || 0) * this.scale;
    if (onlyIfHidden && at > this.box.scrollTop + 20 && at < this.box.scrollTop + this.box.clientHeight - 60) return;
    this.box.scrollTop = Math.max(0, at - (y ? this.box.clientHeight / 3 : 8));
    this.reportPage();
  }

  // Where the reader is: page, offset into it (PDF points), zoom (1 = 100 %; with
  // fitWidth the zoom follows the pane). For reloading a PDF in place: restore(place).
  place() {
    if (!this.box.clientWidth) return this.kept || null;     // hidden: the place it had
    const n = this.currentPage();
    return { page: n, offset: n ? (this.box.scrollTop - this.top(n)) / this.scale : 0,
             zoom: this.viewer.currentScale, fitWidth: this.fitWidth, left: this.box.scrollLeft };
  }

  restore(place) {
    if (!this.box.clientWidth) { this.kept = place; return; }   // hidden: put back when shown
    this.back();
    if (!place || !place.page || !this.count) return;
    if (place.fitWidth === false && place.zoom) this.setScale(place.zoom);
    else if (place.fitWidth && !this.fitWidth) this.fit();
    this.box.scrollTop = this.top(Math.min(place.page, this.count)) + (place.offset || 0) * this.scale;
    this.box.scrollLeft = place.left || 0;
    this.reportPage();
  }

  // rects: [{page, x, y, w, h}] in PDF points. Replaces the previous highlight.
  // The boxes flash and fade (like Overleaf); a new call restarts the flash. `rects`
  // stays set after the fade, for the tests and for redrawing within the flash.
  highlight(rects) {
    this.rects = rects || [];
    this.flashUntil = performance.now() + FLASH_MS;
    this.redrawHighlights(true);
  }

  redrawHighlights(fresh) {
    for (const old of this.el.querySelectorAll('.hl')) old.remove();
    clearTimeout(this.flashTimer);
    const left = (this.flashUntil || 0) - performance.now();
    if (left <= 0) return;                     // the flash is over: a zoom does not bring it back
    this.flashTimer = setTimeout(() => { for (const old of this.el.querySelectorAll('.hl')) old.remove(); }, left + 50);
    for (const r of this.rects || []) {
      const page = this.pageEl(r.page);
      if (!page) continue;
      const box = document.createElement('div');
      box.className = 'hl';
      if (!fresh) box.style.animationDelay = `-${FLASH_MS - left}ms`;   // continue the running fade
      box.style.left = (r.x * this.scale - 2) + 'px';
      box.style.top = (r.y * this.scale - 1) + 'px';
      box.style.width = (Math.max(r.w, 4) * this.scale + 4) + 'px';
      box.style.height = (Math.max(r.h, 4) * this.scale + 2) + 'px';
      page.appendChild(box);
    }
  }

  // pins: [{id, page, x, y, resolved, draft, label, line}]: the comment glyph at the editor's size,
  // fixed on screen (app.css .pin). A source comment's pin (line) starts at x and is centred
  // vertically on y, the middle of its typeset line, so it sits on that line just after its
  // text; an older comment on a PDF spot has its tail on the spot (x, y).
  setPins(pins) { this.pins = pins || []; this.drawPins(); }

  drawPins() {
    for (const old of this.el.querySelectorAll('.pin')) old.remove();
    for (const pin of this.pins) {
      const page = this.pageEl(pin.page);
      if (!page) continue;
      const el = document.createElement('button');
      el.type = 'button';
      el.className = 'pin' + (pin.resolved ? ' resolved' : '') + (pin.draft ? ' draft' : '') + (pin.working ? ' working' : '') + (pin.active ? ' active' : '') + (pin.line ? ' on-line' : '');
      el.style.left = (pin.x * this.scale) + 'px';
      el.style.top = (pin.y * this.scale) + 'px';
      el.dataset.label = pin.label || 'Comment';   // shown on a held hover or focus (commentmarks.js)
      el.setAttribute('aria-label', el.dataset.label);
      el.innerHTML = pin.draft ? ICON_OUTLINE : ICON;   // the comment glyph: blue, grey once resolved; a draft's an outline
      el.dataset.thread = pin.id;
      el.addEventListener('click', (ev) => { ev.stopPropagation(); if (this.on.pin) this.on.pin(pin.id); });
      el.addEventListener('dblclick', (ev) => ev.stopPropagation());
      page.appendChild(el);
    }
  }

  setSpotMode(on) {
    this.spotMode = on;
    this.el.classList.toggle('spot-mode', on);
  }

  pointer(ev, kind) {
    const el = ev.target.closest('.page');
    if (!el) return;
    const box = el.getBoundingClientRect();
    const where = { page: Number(el.dataset.pageNumber),
                    x: (ev.clientX - box.left) / this.scale, y: (ev.clientY - box.top) / this.scale };
    ev.preventDefault();
    if (kind === 'word') {   // onText: on the text layer's text (no word in a margin or a figure)
      this.setSpotMode(false);
      where.onText = !!ev.target.closest('.textLayer span');
      if (this.on.word) this.on.word(where);
    } else if (this.on.inverse) {
      window.getSelection().removeAllRanges();
      this.on.inverse(where);
    }
  }
}
