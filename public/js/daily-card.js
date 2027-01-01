/* 일별 실적 카드 (크림슨 12/29: 텔레그램 실적카드와 똑같이 홈페이지에도).
   <div id="fkDailyCard"></div> 에 그린다. records.json(실적) + picks.json(3종목) + proof.json(증권사 체결 화면).
   그날 체결 화면이 있으면 카드 아래에 붙이고, 없으면 결과만 보인다. 장중 최저는 넣지 않는다 (크림슨 11/30). */
(function () {
  var box = document.getElementById('fkDailyCard');
  if (!box) return;
  var WD = '일월화수목금토';
  var SHORT = { KOSPI: '코스피200', K200: '코스피200', NQ: '나스닥', GC: '골드', ES: 'S&P500', CL: '크루드오일' };
  var ORDER = { NQ: 0, KOSPI: 1, K200: 1, ES: 2, GC: 3 };
  function j(u) { return fetch(u, { cache: 'no-store' }).then(function (r) { return r.ok ? r.json() : null; }).catch(function () { return null; }); }
  function todayKST() { return new Date(Date.now() + 9 * 3600e3).toISOString().slice(0, 10); }
  function money(v, cur) {
    var s = v > 0 ? '+' : (v < 0 ? '-' : ''), a = Math.abs(v);
    if (cur === 'KRW' && !a) return '0원';
    if (cur === 'KRW') return s + (a / 10000).toLocaleString('ko-KR', { maximumFractionDigits: 1 }) + '만원';
    return s + '$' + a.toLocaleString('en-US', { maximumFractionDigits: 0 });
  }
  function esc(t) { var d = document.createElement('div'); d.textContent = t == null ? '' : String(t); return d.innerHTML; }
  function label(d) { var x = new Date(d + 'T00:00:00Z'); return (x.getUTCMonth() + 1) + '월 ' + x.getUTCDate() + '일(' + WD[x.getUTCDay()] + ')'; }

  Promise.all([j('records.json'), j('picks.json'), j('proof.json')]).then(function (res) {
    var recs = (res[0] && res[0].records) || [], picksD = res[1] || {}, proof = (res[2] && res[2].days) || {};
    var picks = (picksD.picks || []).map(function (p) { return p.sym === 'K200' ? 'KOSPI' : p.sym; });
    var since = picksD.since || '', hist = picksD.history || [];
    /* 그날의 3종목: 지금 구성(since 부터) 또는 예전 구성(history). 예전 종목 기록은 지우지 않고 그날 구성대로 보여 줌 (크림슨 1/1) */
    function setOn(d) {
      if (!since || d >= since) return { syms: picks, from: since };
      for (var k = 0; k < hist.length; k++) { var h = hist[k]; if (d >= h.from && d <= h.to) return { syms: (h.syms || []).map(function (s) { return s === 'K200' ? 'KOSPI' : s; }), from: h.from }; }
      return { syms: picks, from: '' };
    }
    var today = todayKST(), byDay = {};
    recs.forEach(function (r) {
      if (!(r.kind === 'live' || r.kind === 'system') || r.date >= today) return;
      var sym = r.sym === 'K200' ? 'KOSPI' : r.sym;
      var on = setOn(r.date).syms;
      if (on.length && on.indexOf(sym) < 0) return;
      if (!Number(r.pnl) && !Number(r.min_pnl) && !proof[r.date]) return;   // 거래 없음 (체결 화면이 있는 날은 0원도 거래로 보임)
      (byDay[r.date] = byDay[r.date] || []).push({ sym: sym, name: r.name, pnl: Number(r.pnl), cur: r.cur });
    });
    var days = Object.keys(byDay).sort();
    if (!days.length) { box.style.display = 'none'; return; }
    var i = days.length - 1;

    function draw() {
      var d = days[i], rows = byDay[d].slice();
      var set = setOn(d);
      if (set.from && d >= set.from) set.syms.forEach(function (s) {
        if (!rows.some(function (r) { return r.sym === s; })) rows.push({ sym: s, none: true });
      });
      rows.sort(function (a, b) { return (a.none ? 9 : 0) - (b.none ? 9 : 0) || (ORDER[a.sym] == null ? 5 : ORDER[a.sym]) - (ORDER[b.sym] == null ? 5 : ORDER[b.sym]); });
      var w = rows.filter(function (r) { return !r.none && r.pnl > 0; }).length, l = rows.filter(function (r) { return !r.none && r.pnl < 0; }).length,
        z = rows.filter(function (r) { return !r.none && !r.pnl; }).length;
      var html = '<div class="fkdc-nav"><button type="button" data-k="-1"' + (i ? '' : ' disabled') + ' aria-label="이전 거래일">‹ 이전</button>' +
        '<span>일별 실적 카드</span><button type="button" data-k="1"' + (i < days.length - 1 ? '' : ' disabled') + ' aria-label="다음 거래일">다음 ›</button></div>' +
        '<div class="fkdc"><div class="fkdc-top"><b>FOKET</b> · 매일 공개 신호 기록</div>' +
        '<div class="fkdc-date">' + label(d) + '</div>' +
        '<div class="fkdc-sub">포켓 시그널 3종목 결과 · 수익 ' + w + ' · 손실 ' + l + (z ? ' · 보합 ' + z : '') + ' · 1계약 기준</div><div class="fkdc-rows">';
      rows.forEach(function (r) {
        var n = SHORT[r.sym] || r.name;
        html += r.none
          ? '<div class="fkdc-row off"><span class="n">' + esc(n) + '</span><span class="v">' + esc(((proof[d] || {}).status || {})[r.sym] || '신호 없음 · 거래 안 함') + '</span></div>'
          : '<div class="fkdc-row"><span class="n">' + esc(n) + '</span><span class="v ' + (r.pnl > 0 ? 'up' : (r.pnl < 0 ? 'dn' : '')) + '">' + money(r.pnl, r.cur) + '</span></div>';
      });
      html += '</div>';
      var p = proof[d];
      var shots = p ? (p.shots || (p.img ? [{ img: p.img, label: (p.broker || '') + ' 계좌' }] : [])) : [];
      if (shots.length) {
        html += '<div class="fkdc-proof"><div class="fkdc-ph"><span class="badge">증권사 계좌 체결 내역</span>' +
          '<span class="src">HTS 화면 일부 · 계좌 정보 줄 잘라 냄</span></div>';
        shots.forEach(function (sh) {
          html += (sh.label ? '<div class="lbl">' + esc(sh.label) + '</div>' : '') +
            '<a href="' + esc(sh.img) + '" target="_blank" rel="noopener"><img src="' + esc(sh.img) + '" alt="' + esc(label(d)) + ' ' + esc(sh.label || '') + ' 체결 화면" loading="lazy"></a>';
        });
        html += (p.caption ? '<div class="cap">' + esc(p.caption) + '</div>' : '') + '</div>';
      }
      html += '<div class="fkdc-foot"><div class="slogan">"어떤 천재의 트레이딩 로직도 AI의 무한 학습 실적결과를 이길 수 없습니다."</div>' +
        '<div class="disc">신호 기준 1계약 결과 · 과거 결과가 미래 수익을 보장하지 않으며, 선물·옵션은 원금 손실 위험이 큽니다.</div></div></div>';
      box.innerHTML = html;
      box.querySelectorAll('.fkdc-nav button').forEach(function (b) {
        b.onclick = function () { i = Math.max(0, Math.min(days.length - 1, i + Number(b.getAttribute('data-k')))); draw(); };
      });
    }
    draw();
  });
})();
