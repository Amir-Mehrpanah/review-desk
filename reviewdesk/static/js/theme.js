// Review desk: colour theme and PDF dimming. A classic script loaded in <head>
// (the CSP forbids inline script), so data-theme is on <html> before the body
// is painted and a chosen dark theme never flashes light.
//   no data-theme      follow the system (prefers-color-scheme)
//   data-theme=light   light whatever the system says
//   data-theme=dark    dark whatever the system says
(function () {
  var THEME_KEY = 'rd-theme', DIM_KEY = 'rd-pdf-dim', ORDER = ['system', 'light', 'dark'];
  var root = document.documentElement;

  function load(key) { try { return localStorage.getItem(key); } catch (e) { return null; } }
  function store(key, value) {
    try { if (value == null) localStorage.removeItem(key); else localStorage.setItem(key, value); } catch (e) { /* private mode */ }
  }

  function current() {
    if (root.hasAttribute('data-view')) return root.getAttribute('data-theme') || 'system';   // the server rendered the theme
    var t = load(THEME_KEY); return t === 'light' || t === 'dark' ? t : 'system'; }
  function applyTheme(theme) {
    if (theme === 'light' || theme === 'dark') { if (root.getAttribute('data-theme') !== theme) root.setAttribute('data-theme', theme); }
    else if (root.hasAttribute('data-theme')) root.removeAttribute('data-theme');
  }
  function applyDim(on) {
    if (on) root.setAttribute('data-pdf-dim', ''); else root.removeAttribute('data-pdf-dim');
  }

  var theme = current();
  applyTheme(theme);
  applyDim(load(DIM_KEY) === '1');

  function wire() {
    var choice = document.getElementById('theme');   // the settings panel's Theme select
    if (choice) {
      if (choice.value !== theme) choice.value = theme;
      choice.addEventListener('change', function () {
        theme = ORDER.indexOf(choice.value) >= 0 ? choice.value : 'system';
        store(THEME_KEY, theme === 'system' ? null : theme);
        if (window.rdView) window.rdView.set({ theme: theme === 'system' ? null : theme }, { now: true });
        applyTheme(theme);
      });
    }
    var dim = document.getElementById('pdf-dim');
    if (dim) {
      var showDim = function () { dim.setAttribute('aria-pressed', root.hasAttribute('data-pdf-dim') ? 'true' : 'false'); };
      showDim();
      dim.addEventListener('click', function () {
        var on = !root.hasAttribute('data-pdf-dim');
        applyDim(on);
        store(DIM_KEY, on ? '1' : null);
        showDim();
      });
    }
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', wire);
  else wire();
})();
