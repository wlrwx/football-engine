(function() {
  // ===== THEME TOGGLE (LIGHT / DARK) =====
  var themeBtn = document.getElementById('theme-toggle');
  function applyTheme(t) {
    document.documentElement.setAttribute('data-theme', t);
    if (themeBtn) themeBtn.textContent = (t === 'dark') ? '☀ 亮色' : '☾ 暗黑';
  }
  var savedTheme = '';
  try { savedTheme = localStorage.getItem('fe_theme') || ''; } catch (e) {}
  if (!savedTheme && window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches) {
    savedTheme = 'dark';
  }
  applyTheme(savedTheme || 'light');
  if (themeBtn) {
    themeBtn.addEventListener('click', function() {
      var next = document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
      applyTheme(next);
      try { localStorage.setItem('fe_theme', next); } catch (e) {}
    });
  }

  // ===== DATE JUMP =====
  var dateLabel = document.getElementById('date-jump-label');
  var dateInput = document.getElementById('date-jump');
  if (dateLabel && dateInput) {
    dateLabel.addEventListener('click', function() {
      try { if (dateInput.showPicker) dateInput.showPicker(); else { dateInput.focus(); dateInput.click(); } }
      catch (err) { try { dateInput.focus(); } catch (e2) {} }
    });
    dateInput.addEventListener('change', function() {
      var v = this.value;
      var dates = window.ALL_DATES || [];
      if (!v || !dates.length) return;
      var best = dates[0], bestGap = Infinity;
      for (var i = 0; i < dates.length; i++) {
        var g = Math.abs(new Date(dates[i]) - new Date(v));
        if (g < bestGap) { bestGap = g; best = dates[i]; }
      }
      if (best) location.href = best + '.html';
    });
  }
  document.addEventListener('click', function(e) {
    var d = document.querySelector('.date-all');
    if (d && !d.contains(e.target)) d.removeAttribute('open');
  });

  // ===== PAGE TABS =====
  document.querySelectorAll('.page-tab-btn').forEach(function(btn) {
    btn.addEventListener('click', function() {
      var panelId = this.getAttribute('data-panel');
      document.querySelectorAll('.page-tab-btn').forEach(function(b) { b.classList.remove('active'); });
      this.classList.add('active');
      document.querySelectorAll('.page-tab-panel').forEach(function(p) { p.classList.remove('active'); });
      var panel = document.getElementById(panelId);
      if (panel) panel.classList.add('active');
      window.scrollTo({ top: 0, behavior: 'smooth' });
    });
  });

  // ===== CLICKABLE FOCUS RADAR -> SCROLL & EXPAND =====
  document.querySelectorAll('.focus-col[data-target-mid]').forEach(function(card) {
    card.addEventListener('click', function() {
      var mid = this.getAttribute('data-target-mid');
      if (!mid) return;
      var sec = document.querySelector('.league-section[data-mid="' + CSS.escape(mid) + '"]');
      if (!sec) return;
      sec.classList.remove('hidden');
      var matchEl = sec.querySelector('.match');
      if (matchEl) {
        ensureDetail(matchEl);
        matchEl.classList.add('expanded');
        matchEl.classList.remove('flash-highlight');
        void matchEl.offsetWidth;
        matchEl.classList.add('flash-highlight');
      }
      sec.scrollIntoView({ behavior: 'smooth', block: 'center' });
    });
  });

  // ===== MATCH CARD EXPAND & INNER TABS =====
  // 2026-12 重构：展开抽屉内容放在 <template> 里，首次展开才插入 DOM。
  // 重日页(30场)的 DOM 节点由约 1.6 万降到约 3 千，低端手机首屏渲染明显更快；标签切换改为事件委托。
  function ensureDetail(matchEl) {
    var d = matchEl && matchEl.querySelector('.match-detail');
    if (!d || d.getAttribute('data-ready') === '1') return;
    var t = d.querySelector('template.detail-tpl');
    if (t) { d.appendChild(t.content.cloneNode(true)); t.remove(); }
    d.setAttribute('data-ready', '1');
  }
  document.querySelectorAll('.match-header').forEach(function(header) {
    header.addEventListener('click', function() {
      var m = this.closest('.match');
      ensureDetail(m);
      m.classList.toggle('expanded');
    });
  });
  document.addEventListener('click', function(e) {
    var btn = e.target.closest && e.target.closest('.tab-btn');
    if (!btn) return;
    e.stopPropagation();
    var panel = btn.closest('.match-detail');
    if (!panel) return;
    var tabId = btn.getAttribute('data-tab');
    panel.querySelectorAll('.tab-btn').forEach(function(b) { b.classList.remove('active'); });
    panel.querySelectorAll('.tab-content').forEach(function(c) { c.classList.remove('active'); });
    btn.classList.add('active');
    var target = panel.querySelector('#' + tabId);
    if (target) target.classList.add('active');
  });

  // ===== STARRED MATCHES (localStorage) =====
  var starredSet = {};
  try {
    var rawStars = JSON.parse(localStorage.getItem('fe_starred_matches') || '[]');
    if (Array.isArray(rawStars)) rawStars.forEach(function(id) { starredSet[id] = true; });
  } catch (e) {}
  function syncStars() {
    var starCnt = 0;
    document.querySelectorAll('.star-btn').forEach(function(b) {
      var mid = b.getAttribute('data-star-mid') || '';
      var on = !!starredSet[mid];
      b.classList.toggle('starred', on);
      b.textContent = on ? '★' : '☆';
      var sec = b.closest('.league-section');
      if (sec) sec.setAttribute('data-starred', on ? '1' : '0');
      if (on) starCnt++;
    });
    var cntEl = document.getElementById('qf-star-cnt');
    if (cntEl) cntEl.textContent = String(starCnt);
  }
  document.querySelectorAll('.star-btn').forEach(function(b) {
    b.addEventListener('click', function(e) {
      e.stopPropagation();
      var mid = this.getAttribute('data-star-mid') || '';
      if (!mid) return;
      if (starredSet[mid]) delete starredSet[mid];
      else starredSet[mid] = true;
      try { localStorage.setItem('fe_starred_matches', JSON.stringify(Object.keys(starredSet))); } catch (err) {}
      syncStars();
      applyBoardFilters();
    });
  });

  // ===== JOINT LEAGUE + QUICK FILTER + SEARCH + SORT =====
  var activeLeague = 'all';
  var activeQf = 'all';
  var searchQuery = '';
  var searchInp = document.getElementById('match-search');

  function applyBoardFilters() {
    var q = (searchQuery || '').trim().toLowerCase();
    document.querySelectorAll('.league-section').forEach(function(sec) {
      var lgOk = (activeLeague === 'all')
        || (sec.getAttribute('data-league') === activeLeague)
        || (activeLeague === 'value' && sec.getAttribute('data-value') === '1');
      var qfOk = true;
      if (activeQf === 'single') qfOk = sec.getAttribute('data-single') === '1';
      else if (activeQf === 'ev') qfOk = sec.getAttribute('data-has-ev') === '1';
      else if (activeQf === 'steady') {
        var mp = parseFloat(sec.getAttribute('data-max-prob') || '0');
        qfOk = mp >= 0.58 && sec.getAttribute('data-risk') === '0';
      } else if (activeQf === 'conf') qfOk = parseFloat(sec.getAttribute('data-max-prob') || '0') >= 0.60;
      else if (activeQf === 'draw') qfOk = sec.getAttribute('data-drawzone') === '1';
      else if (activeQf === 'risk') qfOk = sec.getAttribute('data-risk') === '1';
      else if (activeQf === 'settled') qfOk = sec.getAttribute('data-settled') === '1';
      else if (activeQf === 'unsettled') qfOk = sec.getAttribute('data-settled') !== '1';
      else if (activeQf === 'starred') qfOk = sec.getAttribute('data-starred') === '1';

      var qOk = true;
      if (q) {
        var hay = (sec.getAttribute('data-search') || '').toLowerCase();
        qOk = hay.indexOf(q) !== -1;
      }
      sec.classList.toggle('hidden', !(lgOk && qfOk && qOk));
    });
  }
  syncStars();
  if (searchInp) {
    searchInp.addEventListener('input', function() {
      searchQuery = this.value || '';
      applyBoardFilters();
    });
  }
  document.querySelectorAll('.league-btn').forEach(function(btn) {
    btn.addEventListener('click', function() {
      activeLeague = this.getAttribute('data-league') || 'all';
      document.querySelectorAll('.league-btn').forEach(function(b) { b.classList.remove('active'); });
      this.classList.add('active');
      applyBoardFilters();
    });
  });
  document.querySelectorAll('.qf-btn').forEach(function(btn) {
    btn.addEventListener('click', function() {
      activeQf = this.getAttribute('data-qf') || 'all';
      document.querySelectorAll('.qf-btn').forEach(function(b) { b.classList.remove('active'); });
      this.classList.add('active');
      applyBoardFilters();
    });
  });
  document.querySelectorAll('.sort-btn').forEach(function(btn) {
    btn.addEventListener('click', function() {
      var mode = this.getAttribute('data-sort') || 'time';
      document.querySelectorAll('.sort-btn').forEach(function(b) { b.classList.remove('active'); });
      this.classList.add('active');
      var board = document.getElementById('match-board');
      if (!board) return;
      var items = Array.prototype.slice.call(board.querySelectorAll('.league-section'));
      items.sort(function(a, b) {
        if (mode === 'num') {
          return parseInt(a.getAttribute('data-num-order') || '0', 10) - parseInt(b.getAttribute('data-num-order') || '0', 10);
        }
        if (mode === 'ev') {
          var diff = parseFloat(b.getAttribute('data-best-ev') || '0') - parseFloat(a.getAttribute('data-best-ev') || '0');
          if (Math.abs(diff) > 1e-6) return diff;
        }
        if (mode === 'conf') {
          var cd = parseFloat(b.getAttribute('data-max-prob') || '0') - parseFloat(a.getAttribute('data-max-prob') || '0');
          if (Math.abs(cd) > 1e-6) return cd;
        }
        return parseInt(a.getAttribute('data-time-order') || '0', 10) - parseInt(b.getAttribute('data-time-order') || '0', 10);
      });
      items.forEach(function(el) { board.appendChild(el); });
    });
  });

  // ===== 新数据提示：轮询 report-status.json，generated_at 变化时提示刷新（file:// 下不启用） =====
  (function() {
    if (!window.fetch || location.protocol === 'file:') return;
    var base = null, toast = null;
    function poll() {
      fetch('report-status.json?ts=' + Date.now(), { cache: 'no-store' })
        .then(function(r) { return r.json(); })
        .then(function(j) {
          var g = j && j.generated_at;
          if (!g) return;
          if (base === null) { base = g; return; }
          if (g !== base && !toast) {
            toast = document.createElement('div');
            toast.className = 'fresh-toast';
            toast.textContent = '有新数据 · 点击刷新';
            toast.addEventListener('click', function() { location.reload(); });
            document.body.appendChild(toast);
          }
        }).catch(function() {});
    }
    poll();
    setInterval(poll, 300000);
  })();

  // ===== PARLAY CALCULATOR 2.0 (M串N + DUTCHING + SAVED SLIPS) =====
  var slipSelections = {};
  var slipLastSummary = '';
  var activeSlipTab = 'current';
  var selectedPassKey = 'full';

  function escHtml(s) {
    return String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }
  function calProb(rawProb, isTop) {
    var p = parseFloat(rawProb) || 0;
    var PC = window.PARLAY_CAL;
    if (!p || !PC || !PC.table || !isTop) return p;
    var tbl = PC.table, keys = Object.keys(tbl);
    for (var i = 0; i < keys.length; i++) {
      var lo = parseFloat(keys[i]);
      var hi = lo >= 0.70 ? 1.01 : lo + 0.05;
      if (p >= lo - 1e-6 && p < hi) return Math.max(0.03, Math.min(0.96, parseFloat(tbl[keys[i]]) || p));
    }
    if (PC.overall) return Math.min(p, Math.max(p * 0.92, parseFloat(PC.overall)));
    return p;
  }

  function passModesForCount(m) {
    if (m <= 1) return [{ key: '1x1', label: '单关', sizes: [1] }];
    if (m === 2) return [{ key: '2x1', label: '2串1', sizes: [2] }];
    if (m === 3) return [
      { key: '3x1', label: '3串1', sizes: [3] },
      { key: '3x3', label: '3串3(错1可中)', sizes: [2] },
      { key: '3x4', label: '3串4(2+3串)', sizes: [2, 3] }
    ];
    if (m === 4) return [
      { key: '4x1', label: '4串1', sizes: [4] },
      { key: '4x4', label: '4串4(错1)', sizes: [3] },
      { key: '4x6', label: '4串6(双串)', sizes: [2] },
      { key: '4x11', label: '4串11(全容错)', sizes: [2, 3, 4] }
    ];
    return [
      { key: m + 'x1', label: m + '串1', sizes: [m] },
      { key: m + 'x' + m, label: m + '串' + m + '(错1)', sizes: [m - 1] }
    ];
  }

  function subsetsOfSize(arr, k) {
    var res = [];
    function bt(start, cur) {
      if (cur.length === k) { res.push(cur.slice()); return; }
      for (var i = start; i <= arr.length - (k - cur.length); i++) {
        cur.push(arr[i]); bt(i + 1, cur); cur.pop();
      }
    }
    bt(0, []);
    return res;
  }

  function syncOddCellClasses() {
    document.querySelectorAll('.odd-cell').forEach(function(btn) {
      var k = btn.getAttribute('data-mid') + '|' + btn.getAttribute('data-mkt') + '|' + btn.getAttribute('data-sel');
      btn.classList.toggle('selected', !!slipSelections[k]);
    });
  }

  function loadSavedSlips() {
    try {
      var arr = JSON.parse(localStorage.getItem('fe_saved_slips') || '[]');
      return Array.isArray(arr) ? arr : [];
    } catch (e) { return []; }
  }
  function saveSlipsList(arr) {
    try { localStorage.setItem('fe_saved_slips', JSON.stringify(arr.slice(0, 30))); } catch (e) {}
  }

  function evalSelectionResult(sel, res) {
    if (!res || res.home_score === null || res.home_score === undefined) return null;
    var hs = parseInt(res.home_score, 10), as = parseInt(res.away_score, 10);
    if (sel.mkt === 'had') {
      var act = hs > as ? 'h' : (hs === as ? 'd' : 'a');
      return sel.sel === act;
    }
    if (sel.mkt === 'hhad') {
      var hcap = 0;
      if (sel.hcap !== undefined && sel.hcap !== null && String(sel.hcap) !== '') {
        var parsed = parseFloat(sel.hcap);
        hcap = isNaN(parsed) ? 0 : parsed;
      } else {
        var lbl = String(sel.mktLabel || '');
        var mc = lbl.match(/主(让|受)(\d+(?:\.\d+)?)/);
        if (mc) {
          hcap = (mc[1] === '让' ? -1 : 1) * parseFloat(mc[2]);
        } else if (lbl.indexOf('平手') >= 0) {
          hcap = 0;
        } else {
          var m = lbl.match(/([+-]?\d+(?:\.\d+)?)/);
          hcap = m ? parseFloat(m[1]) : 0;
        }
      }
      var diff = (hs - as) + hcap;
      var hact = diff > 0 ? 'hh' : (diff === 0 ? 'hd' : 'ha');
      return sel.sel === hact;
    }
    if (sel.mkt === 'crs') return sel.sel === (hs + ':' + as);
    if (sel.mkt === 'ttg') {
      var tot = Math.min(7, hs + as);
      return String(sel.sel) === String(tot);
    }
    return null;
  }

  function renderSavedSlipsView() {
    var body = document.getElementById('slip-body');
    var passBar = document.getElementById('slip-pass-bar');
    var foot = document.getElementById('slip-foot');
    if (passBar) passBar.innerHTML = '';
    if (foot) foot.style.display = 'none';
    if (!body) return;
    var slips = loadSavedSlips();
    var resultsMap = window.PAGE_RESULTS || {};
    if (!slips.length) {
      body.innerHTML = '<div class="slip-warn">暂无已保存模拟票。在当前选单点击「存票夹」，次日结算后自动批改盈亏。</div>';
      return;
    }
    var html = '';
    slips.forEach(function(sp, idx) {
      var allSettled = true, anyHit = true;
      var legNotes = [];
      (sp.legs || []).forEach(function(leg) {
        var r = resultsMap[leg.mid];
        var ok = evalSelectionResult(leg, r);
        if (ok === null) allSettled = false;
        else if (!ok) anyHit = false;
        var mark = ok === true ? '✓' : (ok === false ? '✗' : '…');
        legNotes.push(escHtml((leg.jc || leg.match) + ' ' + leg.selLabel + '@' + leg.odd.toFixed(2) + ' ' + mark));
      });
      var stCls = !allSettled ? 'pending' : (anyHit ? 'won' : 'lost');
      var stTxt = !allSettled ? '待结算' : (anyHit ? ('命中 · 约¥' + (sp.minRet || 0).toFixed(0)) : '未中');
      html += '<div class="saved-card">'
        + '<div class="saved-top"><span>' + escHtml(sp.date + ' · ' + sp.passLabel + ' · ¥' + sp.cost) + '</span>'
        + '<span class="saved-status ' + stCls + '">' + stTxt + '</span></div>'
        + '<div style="color:var(--text-secondary);line-height:1.45">' + legNotes.join('<br>') + '</div>'
        + '<div style="margin-top:4px;text-align:right"><button type="button" class="slip-mini-btn" data-del-saved="' + idx + '">删除</button></div>'
        + '</div>';
    });
    body.innerHTML = html;
    body.querySelectorAll('[data-del-saved]').forEach(function(b) {
      b.addEventListener('click', function() {
        var i = parseInt(this.getAttribute('data-del-saved'), 10);
        var arr = loadSavedSlips();
        arr.splice(i, 1);
        saveSlipsList(arr);
        renderSavedSlipsView();
      });
    });
  }

  function renderSlip() {
    syncOddCellClasses();
    var fab = document.getElementById('slip-fab');
    var panel = document.getElementById('slip-panel');
    var fabCnt = document.getElementById('slip-fab-cnt');
    var body = document.getElementById('slip-body');
    var metrics = document.getElementById('slip-metrics');
    var passBar = document.getElementById('slip-pass-bar');
    var foot = document.getElementById('slip-foot');
    var multInp = document.getElementById('slip-mult');
    if (!fab || !panel || !body || !metrics) return;

    var grouped = {}, matchOrder = [];
    Object.keys(slipSelections).forEach(function(k) {
      var s = slipSelections[k];
      if (!grouped[s.mid]) { grouped[s.mid] = []; matchOrder.push(s.mid); }
      grouped[s.mid].push(s);
    });
    var mCount = matchOrder.length;
    var savedCount = loadSavedSlips().length;
    fabCnt.textContent = mCount + '场';
    fab.classList.toggle('visible', mCount > 0 || savedCount > 0);

    if (activeSlipTab === 'saved') {
      renderSavedSlipsView();
      return;
    }
    if (foot) foot.style.display = 'flex';
    if (mCount === 0) {
      if (passBar) passBar.innerHTML = '';
      body.innerHTML = '<div class="slip-warn">点击赛程中的胜平负、让球、波胆或总进球赔率格开始模拟组票。</div>';
      metrics.innerHTML = '';
      slipLastSummary = '';
      return;
    }

    var modes = passModesForCount(mCount);
    var curMode = modes.find(function(x) { return x.key === selectedPassKey; }) || modes[0];
    selectedPassKey = curMode.key;

    if (passBar) {
      passBar.innerHTML = modes.map(function(md) {
        return '<button type="button" class="pass-pill' + (md.key === curMode.key ? ' active' : '') + '" data-pass="' + md.key + '">' + escHtml(md.label) + '</button>';
      }).join('');
      passBar.querySelectorAll('.pass-pill').forEach(function(btn) {
        btn.addEventListener('click', function() {
          selectedPassKey = this.getAttribute('data-pass');
          renderSlip();
        });
      });
    }

    var mult = Math.max(1, parseInt((multInp && multInp.value) || '1', 10) || 1);
    var hasNonSingle = false, hasMixedMarket = false;
    var bodyHtml = '', summaryParts = [];
    var matchMeta = [];

    matchOrder.forEach(function(mid) {
      var items = grouped[mid], mkts = {}, mMin = Infinity, mMax = 0, mExp = 0, mHit = 0;
      var chipsHtml = '', txtParts = [];
      items.forEach(function(s) {
        mkts[s.mkt] = true;
        if (s.single !== '1') hasNonSingle = true;
        if (s.odd < mMin) mMin = s.odd;
        if (s.odd > mMax) mMax = s.odd;
        var cp = calProb(s.prob, s.isTop === '1');
        mExp += cp * s.odd;
        mHit += cp;
        var prefix = (s.mkt !== 'had') ? (s.mktLabel + '·') : '';
        chipsHtml += '<button type="button" class="slip-chip" data-slip-key="' + escHtml(s.key) + '">'
          + escHtml(prefix + s.selLabel + ' ' + s.odd.toFixed(2)) + ' ×</button>';
        txtParts.push(prefix + s.selLabel + s.odd.toFixed(2));
      });
      if (Object.keys(mkts).length > 1) hasMixedMarket = true;

      // Dutching 等额回报配平器（同场同玩法双选/三选防平时）
      var dutchHtml = '';
      if (items.length >= 2 && Object.keys(mkts).length === 1) {
        var invSum = items.reduce(function(acc, x) { return acc + 1 / x.odd; }, 0);
        var synthOdd = 1 / invSum;
        var budget = 100;
        var allocs = items.map(function(x) {
          var st = Math.max(2, Math.round((budget * (1 / x.odd) / invSum) / 2) * 2);
          return x.selLabel + ' ¥' + st;
        });
        dutchHtml = '<div class="slip-dutch">⚖ <b>双选配平 (Dutching)</b> · 等效赔率 <b>' + synthOdd.toFixed(2)
          + '</b> · 覆盖胜率 ' + (Math.min(0.98, mHit) * 100).toFixed(0) + '%<br>按¥100等额回报分配：' + allocs.join(' + ') + '</div>';
      }

      matchMeta.push({ mid: mid, count: items.length, minOdd: mMin, maxOdd: mMax, exp: mExp, hit: Math.min(0.95, mHit) });
      var headText = (items[0].jc ? (items[0].jc + ' · ') : '') + items[0].match;
      bodyHtml += '<div class="slip-match"><div class="slip-match-head"><span class="slip-match-name">' + escHtml(headText)
        + '</span></div><div class="slip-chips">' + chipsHtml + '</div>' + dutchHtml + '</div>';
      summaryParts.push((items[0].jc || items[0].match) + '[' + txtParts.join('/') + ']');
    });

    if (mCount === 1 && hasNonSingle) bodyHtml += '<div class="slip-warn">⚠ 所选含非单关玩法，体彩至少需 2 场串关</div>';
    if (hasMixedMarket) bodyHtml += '<div class="slip-warn">⚠ 同场混选不同玩法不可合串，出票需拆单</div>';
    if (mCount > 8) bodyHtml += '<div class="slip-warn">⚠ 已超体彩过关 8 场上限</div>';
    body.innerHTML = bodyHtml;
    body.querySelectorAll('.slip-chip').forEach(function(chip) {
      chip.addEventListener('click', function() {
        delete slipSelections[this.getAttribute('data-slip-key')];
        renderSlip();
      });
    });

    // 按当前 M串N 过关方式枚举全部子串
    var totalCombos = 0, minSubRet = Infinity, maxTotalRet = 0, expRetTotal = 0;
    curMode.sizes.forEach(function(k) {
      var subs = subsetsOfSize(matchMeta, k);
      subs.forEach(function(sub) {
        var c = 1, loO = 1, hiO = 1, ex = 1;
        sub.forEach(function(mm) { c *= mm.count; loO *= mm.minOdd; hiO *= mm.maxOdd; ex *= mm.exp; });
        totalCombos += c;
        if (loO < minSubRet) minSubRet = loO;
        maxTotalRet += hiO;
        expRetTotal += ex;
      });
    });

    var cost = 2 * totalCombos * mult;
    var minRet = 2 * mult * (isFinite(minSubRet) ? minSubRet : 0);
    var maxRet = 2 * mult * maxTotalRet;
    var expRet = 2 * mult * expRetTotal;
    var calEv = cost > 0 ? (expRet / cost - 1) : 0;
    var fullHitProb = matchMeta.reduce(function(acc, mm) { return acc * mm.hit; }, 1);
    var retText = Math.abs(maxRet - minRet) < 0.05 ? ('¥' + minRet.toFixed(2)) : ('¥' + minRet.toFixed(2) + '~' + maxRet.toFixed(2));
    var evColor = calEv >= 0 ? 'var(--green)' : 'var(--red)';

    metrics.innerHTML = ''
      + '<div class="slip-metric"><div class="k">' + escHtml(curMode.label) + ' · 组合与投入</div><div class="v">' + totalCombos + '注 × ' + mult + '倍 = ¥' + cost + '</div></div>'
      + '<div class="slip-metric"><div class="k">预计奖金区间</div><div class="v">' + retText + '</div></div>'
      + '<div class="slip-metric"><div class="k">全中校准命中率</div><div class="v">' + (Math.min(0.99, fullHitProb) * 100).toFixed(1) + '%</div></div>'
      + '<div class="slip-metric"><div class="k">校准预期 EV</div><div class="v" style="color:' + evColor + '">' + (calEv >= 0 ? '+' : '') + (calEv * 100).toFixed(1) + '%</div></div>';

    slipLastSummary = summaryParts.join(' × ') + ' | ' + curMode.label + ' · ' + totalCombos + '注×' + mult + '倍=¥' + cost + ' · 奖金' + retText;
    panel.dataset.lastCost = String(cost);
    panel.dataset.lastMinRet = String(minRet);
    panel.dataset.lastPass = curMode.label;
  }

  document.querySelectorAll('.odd-cell').forEach(function(btn) {
    btn.addEventListener('click', function(e) {
      e.stopPropagation();
      if (this.disabled) return;
      var odd = parseFloat(this.getAttribute('data-odd') || '0');
      if (!odd || odd <= 1.0) return;
      var mid = this.getAttribute('data-mid') || '';
      var mkt = this.getAttribute('data-mkt') || 'had';
      var sel = this.getAttribute('data-sel') || '';
      var key = mid + '|' + mkt + '|' + sel;
      if (slipSelections[key]) {
        delete slipSelections[key];
      } else {
        slipSelections[key] = {
          key: key, mid: mid,
          jc: this.getAttribute('data-jc') || '',
          match: this.getAttribute('data-match') || '',
          mkt: mkt, mktLabel: this.getAttribute('data-mkt-label') || '',
          hcap: this.getAttribute('data-hcap') || '',
          sel: sel, selLabel: this.getAttribute('data-sel-label') || '',
          odd: odd, prob: parseFloat(this.getAttribute('data-prob') || '0'),
          isTop: this.getAttribute('data-is-top') || '0',
          single: this.getAttribute('data-single') || '0'
        };
        activeSlipTab = 'current';
        syncSlipTabButtons();
        var panel = document.getElementById('slip-panel');
        if (panel && Object.keys(slipSelections).length === 1) panel.classList.add('open');
      }
      renderSlip();
    });
  });

  function syncSlipTabButtons() {
    document.querySelectorAll('.slip-tab-btn').forEach(function(b) {
      b.classList.toggle('active', b.getAttribute('data-slip-tab') === activeSlipTab);
    });
  }
  document.querySelectorAll('.slip-tab-btn').forEach(function(b) {
    b.addEventListener('click', function() {
      activeSlipTab = this.getAttribute('data-slip-tab') || 'current';
      syncSlipTabButtons();
      renderSlip();
    });
  });

  var fab = document.getElementById('slip-fab');
  var panel = document.getElementById('slip-panel');
  var clearBtn = document.getElementById('slip-clear');
  var closeBtn = document.getElementById('slip-close');
  var multInp = document.getElementById('slip-mult');
  var copyBtn = document.getElementById('slip-copy');
  var saveBtn = document.getElementById('slip-save');
  if (fab && panel) fab.addEventListener('click', function() { panel.classList.toggle('open'); renderSlip(); });
  if (closeBtn && panel) closeBtn.addEventListener('click', function() { panel.classList.remove('open'); });
  if (clearBtn) clearBtn.addEventListener('click', function() { slipSelections = {}; renderSlip(); });
  if (multInp) multInp.addEventListener('input', renderSlip);
  if (saveBtn) {
    saveBtn.addEventListener('click', function() {
      var legs = Object.keys(slipSelections).map(function(k) { return slipSelections[k]; });
      if (!legs.length || !panel) return;
      var arr = loadSavedSlips();
      arr.unshift({
        date: window.PAGE_DATE || '',
        passLabel: panel.dataset.lastPass || '串关',
        cost: parseFloat(panel.dataset.lastCost || '0'),
        minRet: parseFloat(panel.dataset.lastMinRet || '0'),
        legs: legs
      });
      saveSlipsList(arr);
      var prev = this.textContent;
      this.textContent = '已存 ✓';
      var selfBtn = this;
      setTimeout(function() { selfBtn.textContent = prev; }, 1200);
      renderSlip();
    });
  }
  if (copyBtn) {
    copyBtn.addEventListener('click', function() {
      if (!slipLastSummary) return;
      var btnEl = this;
      var done = function() {
        var prev = btnEl.textContent;
        btnEl.textContent = '已复制 ✓';
        setTimeout(function() { btnEl.textContent = prev; }, 1400);
      };
      if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(slipLastSummary).then(done, done);
      else done();
    });
  }

  // ===== BRIEF SHARE CARD MODAL =====
  var briefOpenBtn = document.getElementById('brief-modal-open');
  var briefModal = document.getElementById('brief-modal');
  var briefCloseBtn = document.getElementById('brief-modal-close');
  var briefCopyBtn = document.getElementById('brief-copy-btn');
  if (briefOpenBtn && briefModal) {
    briefOpenBtn.addEventListener('click', function() { briefModal.classList.add('open'); });
    briefModal.addEventListener('click', function(e) { if (e.target === briefModal) briefModal.classList.remove('open'); });
  }
  if (briefCloseBtn && briefModal) briefCloseBtn.addEventListener('click', function() { briefModal.classList.remove('open'); });
  if (briefCopyBtn) {
    briefCopyBtn.addEventListener('click', function() {
      var pre = document.getElementById('brief-pre-text');
      if (!pre) return;
      var btn = this;
      var done = function() { var p = btn.textContent; btn.textContent = '已复制 ✓'; setTimeout(function() { btn.textContent = p; }, 1400); };
      if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(pre.textContent || '').then(done, done);
      else done();
    });
  }
  renderSlip();
})();