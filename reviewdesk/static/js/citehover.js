// The citation hover card: holding the pointer on a citation link in the PDF (a
// hyperref link to cite.KEY or, with biblatex, cite.N@KEY) for DELAY ms shows the
// cited work as the bibliography has it: title, authors, venue and year, DOI.
// The card is the server's fragment ui/bib?key= (panes.bib_card, from the build's .bbl). The card stays while the pointer is on it (so its DOI
// link can be clicked) and goes on leaving, on scroll and on Esc; it shows only if
// the pointer is still on the link when the time is up. A citation link
// has an empty title, so the PDF pane's "Double-click ..." hint does not cover it.
// app: {pdf, S, api, delay}: delay, when given, replaces DELAY (the browser tests)
import { h } from './dom.js';

const DELAY = 2000;
const CITE = /^cite\.(?:\d+@)?(.+)$/;

export function citeKey(href) {
  if (!href || !href.includes('#')) return null;
  let dest = href.slice(href.indexOf('#') + 1);
  try { dest = decodeURIComponent(dest); } catch (e) { /* as it is */ }
  const m = CITE.exec(dest);
  return m ? m[1] : null;
}

export class CiteHover {
  constructor(app) {
    this.app = app;
    this.delay = app.delay || DELAY;
    this.timer = 0;
    this.hideTimer = 0;
    this.card = h('div', { id: 'cite-card', class: 'gr-pop cite-card', role: 'tooltip', hidden: true });
    this.card.addEventListener('mouseenter', () => clearTimeout(this.hideTimer));
    this.card.addEventListener('mouseleave', () => this.hideSoon());
    document.body.append(this.card);
    const el = app.pdf.el;
    el.addEventListener('mouseover', (ev) => {
      const a = ev.target.closest && ev.target.closest('.linkAnnotation > a');
      const key = a && citeKey(a.getAttribute('href'));
      if (!key) return;
      a.title = '';
      clearTimeout(this.hideTimer);
      if (this.link === a && !this.card.hidden) return;
      clearTimeout(this.timer);
      this.link = a;
      this.timer = setTimeout(() => this.show(key, a), this.delay);
    });
    el.addEventListener('mouseout', (ev) => {
      const a = ev.target.closest && ev.target.closest('.linkAnnotation > a');
      if (!a || a !== this.link || a.contains(ev.relatedTarget)) return;
      clearTimeout(this.timer);
      this.hideSoon();
    });
    el.addEventListener('scroll', () => { if (!this.card.hidden) this.hide(); }, true);
    document.addEventListener('keydown', (ev) => { if (ev.key === 'Escape') this.hide(); });
  }

  async show(key, a) {
    const { S } = this.app;
    let html = null;
    try {   // the entry's card as the server renders it (one fragment, not the whole bibliography)
      const r = await fetch(`/api/p/${S.project}/ui/bib?key=${encodeURIComponent(key)}`, { credentials: 'same-origin' });
      if (r.ok) html = await r.text();
    } catch (e) { /* no card */ }
    if (html === null) return;
    if (this.link !== a || !a.isConnected || !a.matches(':hover')) return;   // the pointer moved on (or the page scrolled under it)
    this.card.innerHTML = html;
    this.card.hidden = false;
    a.setAttribute('aria-describedby', 'cite-card');
    const r = a.getBoundingClientRect(), w = this.card.offsetWidth, ht = this.card.offsetHeight;
    this.card.style.left = Math.max(4, Math.min(r.left, window.innerWidth - w - 4)) + 'px';
    this.card.style.top = (r.bottom + ht + 6 < window.innerHeight ? r.bottom + 4 : Math.max(4, r.top - ht - 4)) + 'px';
  }

  hideSoon() { clearTimeout(this.hideTimer); this.hideTimer = setTimeout(() => this.hide(), 250); }

  hide() {
    clearTimeout(this.timer);
    clearTimeout(this.hideTimer);
    this.card.hidden = true;
    if (this.link) this.link.removeAttribute('aria-describedby');
    this.link = null;
  }
}
