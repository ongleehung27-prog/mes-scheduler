/* Process-flow scheduling engine. Times are minutes since T0 (midnight Singapore time of the start date). */
var P = { openH: 7, closeH: 23, days: [0, 1, 1, 1, 1, 1, 0], dow0: 1, tf: 1, p90: false, holdF: 1, wait: 0 };

function nextOpen(t) {
  var d = Math.floor(t / 1440);
  for (var i = 0; i < 500; i++) {
    if (P.days[(P.dow0 + d) % 7]) {
      var o = d * 1440 + P.openH * 60, c = d * 1440 + P.closeH * 60;
      if (t < o) return o;
      if (t < c) return t;
    }
    d++;
    t = d * 1440;
  }
  return t;
}

function openMinutesBetween(a, b) {
  var s = 0;
  for (var d = Math.floor(a / 1440); d * 1440 < b; d++) {
    if (!P.days[(P.dow0 + d) % 7]) continue;
    var o = Math.max(a, d * 1440 + P.openH * 60), c = Math.min(b, d * 1440 + P.closeH * 60);
    if (c > o) s += c - o;
  }
  return s;
}

function addOpen(t, m) {
  t = nextOpen(t);
  for (var i = 0; i < 2000 && m > 0; i++) {
    var d = Math.floor(t / 1440), c = d * 1440 + P.closeH * 60, room = c - t;
    if (m <= room) return t + m;
    m -= room;
    t = nextOpen(c);
  }
  return t;
}

function stepMin(st) {
  return (P.p90 ? (st.m90 || st.m) : st.m) * P.tf;
}

function adjustStart(eq, t, down) {
  for (var i = 0; i < 20; i++) {
    t = nextOpen(t);
    if (down && down.eq === eq && t >= down.a && t < down.b) { t = down.b; continue; }
    break;
  }
  return t;
}

function cmpArr(a, b) {
  for (var i = 0; i < a.length; i++) {
    if (a[i] < b[i]) return -1;
    if (a[i] > b[i]) return 1;
  }
  return 0;
}

function remainingWork(s) {
  var r = 0;
  for (var k = s.step; k < s.j.route.length; k++) r += stepMin(s.j.route[k]);
  return Math.max(r, 1);
}

var RULES = {
  fifo: function (s, T) { return [s.ready, s.i]; },
  edd: function (s, T) { return [s.j.due, s.i]; },
  pri: function (s, T) { return [s.j.pri, s.j.due, s.i]; },
  spt: function (s, T) { return [stepMin(s.j.route[s.step]), s.i]; },
  cr: function (s, T) { return [(s.j.due - T) / remainingWork(s), s.i]; }
};

/* jobs: [{id, wo, product, route:[{p,e,m,m90}], rel, due, pri, startStep}] ; caps: {eqId: capacity} */
function simulate(jobs, caps, rule, down) {
  var slots = {}, busy = {};
  Object.keys(caps).forEach(function (k) {
    slots[k] = []; busy[k] = 0;
    for (var i = 0; i < Math.max(1, caps[k]); i++) slots[k].push(0);
  });
  var st = jobs.map(function (j, i) {
    var s0 = j.startStep || 0;
    return { j: j, i: i, step: s0, ready: j.rel, done: j.route.length <= s0, segs: [], comp: j.rel };
  });
  var left = 0, n, k;
  for (n = 0; n < st.length; n++) {
    if (!st[n].done) left++;
    for (k = 0; k < st[n].j.route.length; k++) {
      var eq0 = st[n].j.route[k].e;
      if (!slots[eq0]) { slots[eq0] = [0]; busy[eq0] = 0; caps[eq0] = 1; }
    }
  }
  var rf = RULES[rule] || RULES.edd, guard = 0;
  while (left > 0 && guard++ < 3000000) {
    var cand = {};
    for (n = 0; n < st.length; n++) {
      var s = st[n];
      if (s.done) continue;
      var e = s.j.route[s.step].e;
      if (cand[e] === undefined || s.ready < cand[e]) cand[e] = s.ready;
    }
    var bestE = null, bestT = Infinity;
    Object.keys(cand).forEach(function (e) {
      var minFree = Math.min.apply(null, slots[e]);
      var T = adjustStart(e, Math.max(minFree, cand[e]), down);
      if (T < bestT) { bestT = T; bestE = e; }
    });
    var pick = null, pv = null;
    for (n = 0; n < st.length; n++) {
      var c = st[n];
      if (c.done || c.j.route[c.step].e !== bestE || c.ready > bestT) continue;
      var v = rf(c, bestT);
      if (pick === null || cmpArr(v, pv) < 0) { pick = c; pv = v; }
    }
    var arr = slots[bestE], si = -1;
    for (k = 0; k < arr.length; k++) {
      if (arr[k] <= bestT && (si < 0 || arr[k] > arr[si])) si = k;
    }
    if (si < 0) si = 0;
    var stp = pick.j.route[pick.step], dur = stepMin(stp), end = bestT + dur;
    if (down && down.eq === bestE && bestT < down.a && end > down.a) end += down.b - down.a;
    arr[si] = end;
    busy[bestE] += dur;
    pick.segs.push({ e: bestE, lane: si, s: bestT, t: end, step: pick.step, p: stp.p });
    pick.step++;
    if (pick.step < pick.j.route.length) {
      var nx = pick.j.route[pick.step];
      pick.ready = addOpen(end, (nx.h === undefined ? 30 : nx.h) * P.holdF + P.wait);
    }
    pick.comp = end;
    if (pick.step >= pick.j.route.length) { pick.done = true; left--; }
  }
  var makespan = 0, late = 0, tard = 0, leadSum = 0, first = Infinity, cnt = 0;
  st.forEach(function (s) {
    s.lead = s.comp - s.j.rel;
    s.late = s.comp > s.j.due + 1e-6;
    s.tard = s.late ? s.comp - s.j.due : 0;
    if (s.segs.length) {
      cnt++;
      if (s.comp > makespan) makespan = s.comp;
      if (s.late) late++;
      tard += s.tard;
      leadSum += s.lead;
      if (s.segs[0].s < first) first = s.segs[0].s;
    }
  });
  if (first === Infinity) first = 0;
  var util = {}, openMin = Math.max(1, openMinutesBetween(first, makespan));
  Object.keys(caps).forEach(function (k2) { util[k2] = Math.min(1, busy[k2] / (caps[k2] * openMin)); });
  return { st: st, makespan: makespan, first: first, count: cnt, late: late, tard: tard,
           avgLead: cnt ? leadSum / cnt : 0, util: util, busy: busy };
}
