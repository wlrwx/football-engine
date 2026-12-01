(function() {
  var themeBtn = document.getElementById('theme-toggle');
  function applyTheme(t) {
    document.documentElement.setAttribute('data-theme', t);
    if (themeBtn) themeBtn.textContent = (t === 'dark') ? '☀ 亮色' : '☾ 暗黑';
  }
  var saved = '';
  try { saved = localStorage.getItem('fe_theme') || ''; } catch (e) {}
  if (!saved && window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches) saved = 'dark';
  applyTheme(saved || 'light');
  if (themeBtn) {
    themeBtn.addEventListener('click', function() {
      var next = document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
      applyTheme(next);
      try { localStorage.setItem('fe_theme', next); } catch (e) {}
    });
  }
  document.querySelectorAll('.page-tab-btn').forEach(function(btn) {
    btn.addEventListener('click', function() {
      var id = this.getAttribute('data-panel');
      document.querySelectorAll('.page-tab-btn').forEach(function(b) { b.classList.remove('active'); });
      this.classList.add('active');
      document.querySelectorAll('.page-tab-panel').forEach(function(p) { p.classList.remove('active'); });
      var el = document.getElementById(id);
      if (el) el.classList.add('active');
      window.scrollTo({ top: 0, behavior: 'smooth' });
    });
  });
  var trSearch = document.getElementById('tr-league-search');
  if (trSearch) {
    trSearch.addEventListener('input', function() {
      var q = (this.value || '').trim().toLowerCase();
      document.querySelectorAll('#tr-betting .edge-table tr').forEach(function(tr, idx) {
        if (idx === 0 || tr.querySelector('th')) return;
        tr.style.display = (!q || (tr.textContent || '').toLowerCase().indexOf(q) !== -1) ? '' : 'none';
      });
    });
  }
})();