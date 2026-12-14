/* Tests for functions in index.html, run with Node. Loads the functions straight out of
   the page's <script>, so it tests the file Dispatcher serves. Writes nothing.
   Run:  node tests/t_page.js */
'use strict';
const fs = require('fs'), path = require('path');
const page = fs.readFileSync(path.join(__dirname, '..', 'index.html'), 'utf8');
const mainAt = page.indexOf('<script>') + 8;                     /* the main script (the plain <script> tag) */
const script = page.slice(mainAt, page.indexOf('</script>', mainAt));

let passed = 0; const failed = [];
function check(name, got, want){
  const ok = JSON.stringify(got) === JSON.stringify(want);
  console.log((ok ? 'PASS ' : 'FAIL ') + name + ': ' + JSON.stringify(got) + (ok ? '' : '  (want ' + JSON.stringify(want) + ')'));
  if (ok) passed++; else failed.push(name);
}
/* One top-level function (or const) of the page, by name: text up to the next top-level line. */
function grab(decl){
  const i = script.indexOf(decl);
  if (i < 0) throw new Error('not found in index.html: ' + decl);
  const rest = script.slice(i), m = rest.slice(1).search(/\n(function |const |let |var |\/\*|\$\()/);
  return m < 0 ? rest : rest.slice(0, m + 1);
}
function load(decls, extra){
  if (decls.indexOf('function fltPrefix(') < 0 && decls.indexOf('function callsignFor(') < 0) extra = (extra || '') + '\n' + grab('function fltPrefix(');   /* used by every panel that prints a flight number */
  return new Function((extra || '') + '\n' + decls.map(grab).join('\n') +
    '\nreturn {' + decls.map(function(d){ return d.match(/(?:function|const|var)\s+(\w+)/)[1]; }).join(',') + '};')();
}

// ── 5. hhmm(): total minutes are rounded first ───────────────────────────────
const T = load(['function padZ(', 'function hhmm(']);
check('5 1.995 h', T.hhmm(1.995), '2h 00min');
check('5 0.9999 h', T.hhmm(0.9999), '1h 00min');
check('5 2.5 h', T.hhmm(2.5), '2h 30min');
check('5 0 h', T.hhmm(0), '0h 00min');
check('5 1.25 h', T.hhmm(1.25), '1h 15min');
check('5 10.9917 h (10h 59.5min rounds up)', T.hhmm(10.9917), '11h 00min');

// ── 9. SimBrief URL: no cpt; date (SimBrief "date", e.g. 11JUL13) from the UTC STD ──
const SB = load(['function padZ(', 'const MONTHS', 'const SPD', 'const SB_TYPE', 'function sbDate(', 'function simbriefFileURL('],
  "var PILOT = globalThis.SBP = { airlineIcao:'ACA', types:{} }; function fltOf(R){ return '848'; } function csOf(R){ return 'ACA848'; }");
function release(stdIso){
  const d = new Date(stdIso);
  return { acKey:'A321', nm:400, dep:'CYYZ', dest:'CYOW', pax:150, std:d.getTime(), stamp:d.getTime() - 3600e3,
           depH:d.getUTCHours(), depM:d.getUTCMinutes() };
}
function params(url){ const q = {}; new URL(url).searchParams.forEach(function(v, k){ q[k] = v; }); return q; }
const p1 = params(SB.simbriefFileURL(release('2026-11-27T14:35:00Z')));
check('9 no cpt parameter', 'cpt' in p1, false);
check('9 date in SimBrief form', p1.date, '27NOV26');
check('9 deph/depm unchanged', [p1.deph, p1.depm], ['14', '35']);
check('9 A321: SimBrief\'s own type when the pilot has no airframe', p1.type, 'A321');
SBP.types = { A321:'111_222', XLR:'111_333' };
check('9 A321: the pilot\'s own airframe', params(SB.simbriefFileURL(release('2026-11-27T14:35:00Z'))).type, '111_222');
const p2 = params(SB.simbriefFileURL(release('2026-11-28T00:20:00Z')));   // released 23:20Z, STD after midnight
check('9 STD after 0000Z is filed on the next date', [p2.date, p2.deph, p2.depm], ['28NOV26', '00', '20']);
function withFreight(ac, kg){ return Object.assign(release('2026-11-27T14:35:00Z'), { acKey:ac, freight:kg }); }
check('9 cargo: release without a freight field (older) -> none sent', 'cargo' in p1, false);
check('9 cargo: 1,200 kg -> cargo=1.2', params(SB.simbriefFileURL(withFreight('A321', 1200))).cargo, '1.2');
check('9 cargo: 9,300 kg -> cargo=9.3', params(SB.simbriefFileURL(withFreight('A330', 9300))).cargo, '9.3');
check('9 cargo: none booked -> no cargo parameter', 'cargo' in params(SB.simbriefFileURL(withFreight('A321', 0))), false);
check('9 cargo: pax still sent unchanged', params(SB.simbriefFileURL(withFreight('A321', 1200))).pax, '150');

// ── 10. freight model and local clock ───────────────────────────────────────
const FR = load(['const FREIGHT', 'function isLongHaul(', 'function freightKg(']);
function seq(){ const a = Array.prototype.slice.call(arguments); let i = 0; return function(){ return a[i++ % a.length]; }; }
check('10 A321: none booked when the draw is under 10%', FR.freightKg('A321', 150, false, seq(0.05)), 0);
check('10 A321: lowest draw 300 kg', FR.freightKg('A321', 150, false, seq(0.5, 0)), 300);
check('10 A321: highest draw 1,400 kg (100 kg steps, never over 1,500)', FR.freightKg('A321', 196, false, seq(0.5, 0.999)), 1400);
check('10 A330 long-haul, full cabin: capped by payload (39,000 - 29,700 = 9,300)', FR.freightKg('A330', 297, true, seq(0.5, 0.999)), 9300);
check('10 A330 long-haul, light cabin: up to 14,900', FR.freightKg('A330', 200, true, seq(0.5, 0.999)), 14900);
check('10 A330 medium-haul: 3,000 to 8,000', [FR.freightKg('A330', 250, false, seq(0.5, 0)), FR.freightKg('A330', 250, false, seq(0.5, 0.999))], [3000, 7900]);
check('10 Q400 full cabin: capped by 8,424 kg payload at 102 kg a seat -> 400', FR.freightKg('Q400', 78, false, seq(0.5, 0.999)), 400);
check('10 XLR full cabin: at most 1,000 kg, inside 23,000 kg payload', FR.freightKg('XLR', 182, true, seq(0.5, 0.999)), 900);
check('10 Q400: none booked when the draw is under 30%', FR.freightKg('Q400', 50, false, seq(0.29)), 0);
check('10 unknown type: none', FR.freightKg('B738', 100, false), 0);
check('10 long-haul regions', ['europe-central', 'north-africa', 'south-america', 'caribbean', 'canada-qc', 'us-west', 'pacific'].map(FR.isLongHaul),
      [true, true, true, false, false, false, false]);
/* every route, every type, 2,000 random draws at the largest cabin the model allows (98%) and at full */
const RT = load(['const ROUTES']).ROUTES;
let worst = { over:0, n:0 };
Object.keys(RT).forEach(function(st){ ['A321', 'A330', 'Q400', 'XLR'].forEach(function(ty){ (RT[st][ty] || []).forEach(function(){
  const F = FR.FREIGHT[ty], cap = { A321:196, A330:297, Q400:78, XLR:182 }[ty];
  for (let k = 0; k < 20; k++){
    [Math.round(cap * 0.98), cap, Math.round(cap * 0.4)].forEach(function(pax){
      const kg = FR.freightKg(ty, pax, k % 2 === 0);
      worst.n++;
      if (kg < 0 || kg % 100 || kg > F.cap || pax * F.paxKg + kg > F.payloadMax) worst.over++;
    });
  }
}); }); });
check('10 no draw breaks a hold or payload limit (' + worst.n + ' draws)', worst.over, 0);

/* ── 11. network (2 Dec 2026 update) ──────────────────────────────────────── */
const NET = load(['const ROUTES', 'const COORD'], '');
const TYPESN = ['A330', 'A321', 'XLR', 'Q400'], LIMIT = { A321:2450, Q400:600, XLR:4700, A330:6350 };
let asym = [], wrongType = [], tooFar = [], badDist = [], noCoord = [];
function gcnm(a, b){ const p1 = a[0] * Math.PI / 180, p2 = b[0] * Math.PI / 180, dl = (b[1] - a[1]) * Math.PI / 180;
  const h = Math.pow(Math.sin((p2 - p1) / 2), 2) + Math.cos(p1) * Math.cos(p2) * Math.pow(Math.sin(dl / 2), 2);
  return 2 * 3440.065 * Math.asin(Math.min(1, Math.sqrt(h))); }
Object.keys(NET.ROUTES).forEach(function(st){ TYPESN.forEach(function(ty){ (NET.ROUTES[st][ty] || []).forEach(function(r){
  if (r[3] !== ty) wrongType.push(st + '>' + r[0]);
  if (!(NET.ROUTES[r[0]] && (NET.ROUTES[r[0]][ty] || []).some(function(x){ return x[0] === st; }))) asym.push(ty + ' ' + st + '>' + r[0]);
  if (r[2] > LIMIT[ty]) tooFar.push(ty + ' ' + st + '>' + r[0] + ' ' + r[2]);
  if (!NET.COORD[st] || !NET.COORD[r[0]]) noCoord.push(st + '>' + r[0]);
  else if (Math.abs(gcnm(NET.COORD[st], NET.COORD[r[0]]) - r[2]) > 1) badDist.push(st + '>' + r[0]);
}); }); });
check('11 every sector is listed at both ends with the same type', asym, []);
check('11 type field matches its list', wrongType, []);
check('11 no sector beyond the type limit (A321 2,450 / Q400 600 / XLR 4,700 nm)', tooFar, []);
check('11 stored distances match the great circle between COORD points', badDist, []);
check('11 every station has a position', noCoord, []);
check('11 XLR flies Montreal-Toulouse and Toronto-Manchester', [NET.ROUTES.CYUL.XLR.some(function(r){ return r[0] === 'LFBO'; }), NET.ROUTES.CYYZ.XLR.some(function(r){ return r[0] === 'EGCC'; })], [true, true]);
check('11 no A321ceo transatlantic except St. John\'s-Heathrow', Object.keys(NET.ROUTES).filter(function(st){ return /^[EL]/.test(st); }).map(function(st){ return st + ':' + NET.ROUTES[st].A321.map(function(r){ return r[0]; }).join('/'); }).filter(function(x){ return !/:$/.test(x); }), ['EGLL:CYYT']);

const TZ = load(['const STN_TZ', 'function localHour(']);
check('10 CYUL 22:26Z on 2 Dec = 17 local (evening peak)', TZ.localHour('CYUL', new Date('2026-12-02T22:26:00Z')), 17);
check('10 CYUL 12:00Z on 1 Jul = 08 local (EDT)', TZ.localHour('CYUL', new Date('2026-07-01T12:00:00Z')), 8);
check('10 CYYT 22:26Z = 18 local (UTC-3:30)', TZ.localHour('CYYT', new Date('2026-12-02T22:26:00Z')), 18);
check('10 CYXJ in July = UTC-7 all year', TZ.localHour('CYXJ', new Date('2026-07-01T12:00:00Z')), 5);
check('10 CYVR in July = UTC-7 (PDT)', TZ.localHour('CYVR', new Date('2026-07-01T12:00:00Z')), 5);
check('10 CYVR Dec 2025 = UTC-8 (PST)', TZ.localHour('CYVR', new Date('2025-12-02T12:00:00Z')), 4);
check('10 CYVR Dec 2026 = UTC-7 (B.C. year-round time from 1 Nov 2026)', TZ.localHour('CYVR', new Date('2026-12-02T12:00:00Z')), 5);
check('10 LIRF 22:26Z = 23 local', TZ.localHour('LIRF', new Date('2026-12-02T22:26:00Z')), 23);
check('10 midnight local reads 0, not 24', TZ.localHour('CYYZ', new Date('2026-12-03T05:00:00Z')), 0);
check('10 unknown station falls back to UTC', TZ.localHour('XXXX', new Date('2026-12-02T22:26:00Z')), 22);
const deps = Object.keys(RT).filter(function(k){ return ['A330', 'A321', 'Q400'].some(function(t){ return (RT[k][t] || []).length; }); });
const noZone = deps.filter(function(k){
  if (!TZ.STN_TZ[k]) return true;
  try { new Intl.DateTimeFormat('en-GB', { timeZone:TZ.STN_TZ[k] }); return false; } catch(e){ return true; }
});
check('10 all ' + deps.length + ' departure stations have a valid time zone', noZone, []);
check('10 buildRelease reads the departure local hour', /H = localHour\(dep, now\)/.test(script), true);
check('9 XLR files with the pilot\'s own airframe', params(SB.simbriefFileURL(withFreight('XLR', 600))).type, '111_333');
SBP.types = {};
check('9 XLR: SimBrief\'s own type without one', params(SB.simbriefFileURL(withFreight('XLR', 600))).type, 'A21N');
check('no name, account or folder of one pilot in the page', (fs.readFileSync(path.join(__dirname, '..', 'index.html'), 'utf8').match(/[A-Za-z]:[\\\/]+Users[\\\/]+(?!Public)\w|SteamLibrary/gi) || []).length, 0);
check('9 XLR freight sent', params(SB.simbriefFileURL(withFreight('XLR', 600))).cargo, '0.6');
check('9 single-digit day is padded', SB.sbDate({ std:Date.parse('2027-01-05T08:00:00Z') }), '05JAN27');

/* ── 12. route idents (2 Dec 2026): one flight number and one callsign per route ── */
const RI = load(['const ROUTES', 'const DIAL', 'const NATION', 'function nationOf(', 'function nationLetter(', 'function inNANP(',
  'function isCanadian(', 'function dialOf(', 'function twoDigits(', 'function firstDigit(', 'function serial3(',
  'function callsignFor(', 'function flightNumberFor(', 'const ROUTE_IDENT', 'function routeIdent('], "var PILOT = { airlineIcao:'QFX' };");
(function(){
  const keys = [], groupOf = { A321:'M', A330:'M', XLR:'M', Q400:'X' };
  Object.keys(RI.ROUTES).forEach(function(a){ Object.keys(RI.ROUTES[a]).forEach(function(t){
    RI.ROUTES[a][t].forEach(function(r){ keys.push([a, r[0], t]); }); }); });
  const missing = keys.filter(function(k){ const id = RI.routeIdent(k[0], k[1], k[2]); return !id || !id.flt || !id.cs; });
  check('12 every network route has a fixed flight number and callsign', missing.length, 0);
  const byFlt = {}, byCs = {}, dupF = [], dupC = [];
  Object.keys(RI.ROUTE_IDENT).forEach(function(k){
    const id = RI.ROUTE_IDENT[k], g = k.slice(-1);
    const f = g + id.flt; if (byFlt[f] && byFlt[f] !== k) dupF.push(k + ' = ' + byFlt[f]); byFlt[f] = k;
    if (byCs[id.cs] && byCs[id.cs] !== k) dupC.push(k + ' = ' + byCs[id.cs]); byCs[id.cs] = k;
  });
  check('12 no flight number is used by two routes', dupF, []);
  check('12 no callsign is used by two routes', dupC, []);
  const shape = Object.keys(RI.ROUTE_IDENT).filter(function(k){ return !/^QFX[A-Z0-9]{4}$/.test(RI.ROUTE_IDENT[k].cs); });
  check('12 every callsign is this install\'s airline code + 4 characters (7 in all)', shape, []);
  check('12 no callsign and no flight prefix of a real airline is written in the page', /'ACA'|'AC '|>AC </.test(script), false);
  const range = Object.keys(RI.ROUTE_IDENT).filter(function(k){
    const n = +RI.ROUTE_IDENT[k].flt; return k.slice(-1) === 'M' ? !(n >= 100 && n <= 999) : !(n >= 8000 && n <= 8999); });
  check('12 mainline 100-999, Express (Q400) 8000-8999', range, []);
  const yulYow = RI.routeIdent('CYUL', 'CYOW', 'A321'), yulYvr = RI.routeIdent('CYUL', 'CYVR', 'A321'), yowYul = RI.routeIdent('CYOW', 'CYUL', 'A321');
  check('12 Montreal-Ottawa and Montreal-Vancouver no longer share a number', yulYow.flt !== yulYvr.flt, true);
  check('12 the two directions are consecutive numbers (even / odd)', Math.abs(+yulYow.flt - +yowYul.flt) === 1 && Math.min(+yulYow.flt, +yowYul.flt) % 2 === 0, true);
  check('12 A321 and A330 on the same route share the mainline number', RI.routeIdent('CYYZ', 'LFPG', 'A330') && RI.routeIdent('CYYZ', 'LFPG', 'A321') ?
    RI.routeIdent('CYYZ', 'LFPG', 'A330').flt === RI.routeIdent('CYYZ', 'LFPG', 'A321').flt : true, true);
  const q = RI.routeIdent('CYUL', 'CYYZ', 'Q400'), yulYyz = RI.routeIdent('CYUL', 'CYYZ', 'A321');
  check('12 the Q400 on the same route has its own Express number and callsign', !!q && !!yulYyz && q.flt !== yulYyz.flt && q.cs !== yulYyz.cs && +q.flt >= 8000, true);
  check('12 not in the network: null (the release falls back to the old rule)', RI.routeIdent('CYUL', 'ZZZZ', 'A321'), null);
  const again = load(['const ROUTES', 'const DIAL', 'const NATION', 'function nationOf(', 'function nationLetter(', 'function inNANP(',
    'function isCanadian(', 'function dialOf(', 'function twoDigits(', 'function firstDigit(', 'function serial3(',
    'function callsignFor(', 'function flightNumberFor(', 'const ROUTE_IDENT', 'function routeIdent('], "var PILOT = { airlineIcao:'QFX' };");
  check('12 the same table on every load', JSON.stringify(again.ROUTE_IDENT) === JSON.stringify(RI.ROUTE_IDENT), true);
})();

// ── page data sync (<script id="acStorage">): client logic against the real server merge ──
const syncSrc = (function(){
  const a = page.indexOf('<script id="acStorage">');
  if (a < 0) throw new Error('acStorage script not found');
  return page.slice(a + '<script id="acStorage">'.length, page.indexOf('</script>', a));
})();
const cp = require('child_process'), os = require('os');
const APPPY = path.join(__dirname, '..', 'Dispatcher.pyw');
const SRVDIR = fs.mkdtempSync(path.join(os.tmpdir(), 'acsyncjs_'));
function pySync(body){                  /* Dispatcher.pyw sync_storage() on a TEMP folder */
  const code = 'import importlib.machinery as m, importlib.util as u, json, sys; sys.dont_write_bytecode = True; ' +
    'l = m.SourceFileLoader("a", r"' + APPPY + '"); s = u.spec_from_loader("a", l); a = u.module_from_spec(s); l.exec_module(a); ' +
    'b = json.load(sys.stdin); print(json.dumps(a.sync_storage(r"' + SRVDIR + '", b.get("changes") or [], b.get("since"))))';
  return JSON.parse(cp.execFileSync('python', ['-I', '-B', '-c', code], { input:JSON.stringify(body), encoding:'utf8' }));
}
function browser(initial){
  /* one browser: its own Storage class (the script hooks the prototype), sync XHR and fetch
     answered by the real server merge, timers run on demand */
  function Storage(){ this._d = {}; }
  Storage.prototype.getItem = function(k){ return k in this._d ? this._d[k] : null; };
  Storage.prototype.setItem = function(k, v){ this._d[k] = String(v); };
  Storage.prototype.removeItem = function(k){ delete this._d[k]; };
  Storage.prototype.clear = function(){ this._d = {}; };
  Storage.prototype.key = function(i){ return Object.keys(this._d)[i] || null; };
  Object.defineProperty(Storage.prototype, 'length', { get:function(){ return Object.keys(this._d).length; } });
  const ls = new Storage(); Object.keys(initial || {}).forEach(function(k){ ls._d[k] = initial[k]; });
  const timers = [], remote = [];
  function XHR(){}
  XHR.prototype.open = function(m, u){ this.u = u; };
  XHR.prototype.setRequestHeader = function(){};
  XHR.prototype.send = function(body){ this.status = 200; this.responseText = JSON.stringify(pySync(JSON.parse(body))); };
  const win = { localStorage:ls, addEventListener:function(){}, acOnRemote:function(keys){ remote.push(keys.slice().sort()); } };
  const fetch = function(u, o){ const r = pySync(JSON.parse(o.body)); return Promise.resolve({ json:function(){ return Promise.resolve(r); } }); };
  new Function('window', 'location', 'Storage', 'XMLHttpRequest', 'fetch', 'setTimeout', syncSrc)
    (win, { protocol:'http:', hostname:'127.0.0.1' }, Storage, XHR, fetch, function(fn){ timers.push(fn); return timers.length; });
  return {
    ls:ls, win:win, remote:remote,
    data:function(k){ return ls._d[k] == null ? null : (/^\[/.test(ls._d[k]) ? JSON.parse(ls._d[k]) : ls._d[k]); },
    settle:async function(){ for (let i = 0; i < 6; i++){ timers.splice(0).forEach(function(f){ f(); }); await new Promise(function(r){ setImmediate(r); }); } },
    poll:async function(){ win.AC_STORAGE.syncNow(); await this.settle(); }
  };
}
const ids = function(list){ return (list || []).map(function(r){ return r.id || ('R' + r.stamp); }); };
const R = function(stamp, extra){ return Object.assign({ stamp:stamp, dep:'CYOW', dest:'CYYZ', acKey:'A321' }, extra || {}); };
const F = function(id, extra){ return Object.assign({ id:id, date:'2026-11-2' + id.slice(-1), dep:'CYUL', dest:'KMIA', ac:'A321-200' }, extra || {}); };

async function syncTests(){
  const L = new Function('window', 'location', 'Storage', 'XMLHttpRequest', 'fetch', 'setTimeout', syncSrc + '; return window.AC_SYNC_LIB;');
  const lib = L({}, { protocol:'file:', hostname:'' }, function(){}, function(){}, function(){}, function(){});
  const d = lib.diff({ 'ac.log':JSON.stringify([R(2), R(1)]), 'ac.textScale':'1.2', 'ac.fmsAuto':'1' },
                     { 'ac.log':JSON.stringify([R(1), R(0)]) }, 77);
  check('sync lib: only real changes, records by id, per-device keys left out',
        d.map(function(c){ return c.k + ':' + (c.id || '') + (c.del ? ':del' : ''); }).sort(), ['ac.fmsAuto:', 'ac.log:R0:del', 'ac.log:R2']);
  check('sync lib: rebuild sorts newest first and caps the release log at 25',
        JSON.parse(lib.build({ keys:{}, lists:{ 'ac.log':Object.fromEntries(Array.from({ length:30 }, function(_, i){ return ['R' + i, { t:1, r:R(i) }]; })) } })['ac.log']).length, 25);

  // 1. the app window (existing data, never synced) and the tablet (empty) start
  const app = browser({ 'ac.log':JSON.stringify([R(1)]), 'ac.flown':JSON.stringify([F('F1')]), 'ac.textScale':'1.1', 'ac.dep':'CYUL' });
  const tab = browser({});
  check('two clients: the tablet starts with the app window\'s data', [ids(tab.data('ac.log')), ids(tab.data('ac.flown'))], [['R1'], ['F1']]);
  check('two clients: per-device settings stay on their device', [tab.data('ac.textScale'), tab.data('ac.dep'), app.data('ac.textScale')], [null, null, '1.1']);
  // 2. the app adds a flight; the tablet picks it up on its poll and is told what changed
  app.ls.setItem('ac.flown', JSON.stringify([F('F2'), F('F1')])); await app.settle();
  await tab.poll();
  check('two clients: a new flight reaches the other client', ids(tab.data('ac.flown')), ['F2', 'F1']);
  check('two clients: the page is told which keys changed', tab.remote[tab.remote.length - 1], ['ac.flown']);
  // 3. both change different things at the same time
  app.ls.setItem('ac.flown', JSON.stringify([F('F3'), F('F2')]));                            /* removes F1, adds F3 */
  tab.ls.setItem('ac.log', JSON.stringify([R(1, { ff:{ times:{ out:{ z:'12:00' } } } })]));  /* OUT captured on the tablet */
  await Promise.all([app.settle(), tab.settle()]);
  await app.poll(); await tab.poll();
  check('two clients: concurrent changes to different data both survive (app view)', [ids(app.data('ac.flown')), app.data('ac.log')[0].ff], [['F3', 'F2'], { times:{ out:{ z:'12:00' } } }]);
  check('two clients: concurrent changes to different data both survive (tablet view)', [ids(tab.data('ac.flown')), tab.data('ac.log')[0].ff], [['F3', 'F2'], { times:{ out:{ z:'12:00' } } }]);
  // 4. both edit the same flight: the later edit wins on both
  app.ls.setItem('ac.flown', JSON.stringify([F('F3'), F('F2', { punctuality:'Late' })])); await app.settle();
  await new Promise(function(r){ setTimeout(r, 5); });
  tab.ls.setItem('ac.flown', JSON.stringify([F('F3'), F('F2', { punctuality:'Early' })])); await tab.settle();
  await app.poll(); await tab.poll();
  check('two clients: the same record edited on both: the newer edit wins everywhere',
        [app.data('ac.flown')[1].punctuality, tab.data('ac.flown')[1].punctuality], ['Early', 'Early']);
  // 5. a client that comes back with an old copy does not undo newer data
  const stale = browser({ 'ac.flown':JSON.stringify([F('F1')]), 'ac.sync.shadow':JSON.stringify({ 'ac.flown':JSON.stringify([F('F1')]) }), 'ac.sync.version':'1' });
  await app.poll();
  check('two clients: a stale third copy re-sends nothing it did not change (F1 stays removed)',
        [ids(stale.data('ac.flown')), ids(app.data('ac.flown'))], [['F3', 'F2'], ['F3', 'F2']]);
  // 6. an edit made while a sync is in flight is not lost
  app.ls.setItem('ac.flown', JSON.stringify([F('F4'), F('F3'), F('F2')]));
  const p = app.settle();
  app.ls.setItem('ac.flown', JSON.stringify([F('F5'), F('F4'), F('F3'), F('F2')]));
  await p; await app.settle(); await tab.poll();
  check('two clients: an edit during a sync is kept and sent next', ids(tab.data('ac.flown')), ['F5', 'F4', 'F3', 'F2']);
}

// ── tablet detection ─────────────────────────────────────────────────────────
const TD = load(['function isTabletViewport(']);
check('tablet: AviTab 1024x614 (fixed 0.6 aspect) and 1024x640', [TD.isTabletViewport(1024, 614), TD.isTabletViewport(1024, 640)], [true, true]);
check('tablet: desktop sizes are not', [TD.isTabletViewport(1920, 1080), TD.isTabletViewport(2560, 1048), TD.isTabletViewport(1600, 1000), TD.isTabletViewport(1384, 861)], [false, false, false, false]);
check('tablet: a phone is not', TD.isTabletViewport(412, 915), false);

// ── logbook columns ──────────────────────────────────────────────────────────
const LBX = load(['function padZ(', 'function hhmm(', 'function hm(', 'const esc =', 'function lbPunClass(', 'function ldgPlace(', 'function lbDetail(', 'function lbRowHtml(', 'function lbLandTot('],
  'var LB_HEAD = ' + JSON.stringify(page.match(/var LB_HEAD = ('[^\n]*\n[^\n]*\n[^\n]*);/)[1]) + ';');
const LB_HEAD_HTML = eval(page.match(/var LB_HEAD = ('[^\n]*\n[^\n]*\n[^\n]*);/)[1]);
const heads = (LB_HEAD_HTML.match(/<span class="lb-[a-z]+">[^<]*<\/span>/g) || []).map(function(x){ return x.replace(/<[^>]+>/g, '').replace(/&nbsp;/g, ''); });
check('logbook: columns date, callsign, route, type, block, fpm, punctuality (+ remove)', heads, ['Date', 'Callsign', 'Route', 'Type', 'Block', 'fpm', 'Punct', '']);
const vrow = LBX.lbRowHtml({ id:'v1', source:'volanta', date:'2026-11-24', depZ:'23:25', cs:'ACAM513M', dep:'CYUL', dest:'KMIA', ac:'A321-200',
                             blockMin:192, landingFpm:-225, punctuality:'Delayed' });
const cells = function(h){ return (h.match(/<span class="lb-[a-z]+[^"]*">/g) || []).map(function(x){ return x.match(/lb-[a-z]+/)[0]; }); };
check('logbook: a row has exactly those cells, in that order', cells(vrow), ['lb-date', 'lb-tm', 'lb-cs', 'lb-route', 'lb-type', 'lb-sub', 'lb-blk', 'lb-ldg', 'lb-pun', 'lb-x']);
check('logbook: no OUT/OFF/ON/IN/planned columns any more', /lb-(out|off|on|in|plan|vs)\b/.test(vrow), false);
check('logbook: the V tag replaces the word Volanta (the word only in the hover text)',
      [/<span class="vtag"[^>]*>V<\/span>/.test(vrow), vrow.replace(/title="[^"]*"/g, '').indexOf('Volanta')], [true, -1]);
check('logbook: block, landing rate and punctuality values', [/lb-blk">3h 12min</.test(vrow), /lb-ldg">-225</.test(vrow), /lb-pun late">Delayed</.test(vrow)], [true, true, true]);
const own = LBX.lbRowHtml({ id:'R9', date:'2026-11-26', flt:'612', cs:'ACA612', dep:'CYOW', dest:'CYYZ', ac:'A321-200', out:'14:00', off:'14:12',
                            on:'14:58', 'in':'15:04', blockMin:64, airMin:46, planMin:60, planSrc:'OFP' });
check('logbook: own flight: OUT/OFF/ON/IN, planned, vs plan and air in the hover detail',
      (own.match(/title="([^"]*)"/) || [])[1], 'AC 612 · OUT 14:00Z · OFF 14:12Z · ON 14:58Z · IN 15:04Z · Planned 1h 00min (OFP) · vs plan +4 min · Air 0h 46min');
check('logbook: own flight without a landing rate or punctuality shows dashes', [/lb-ldg">—</.test(own), /lb-pun none">—</.test(own)], [true, true]);
// ── touchdown rate from ACD_touchdown.lua (server snapshot "landing") into the logbook ──
const ownTd = LBX.lbRowHtml({ id:'R10', date:'2026-12-03', flt:'612', cs:'ACA612', dep:'CYOW', dest:'CYYZ', ac:'A321-200', out:'14:00', off:'14:12',
                              on:'14:58', 'in':'15:04', blockMin:64, airMin:46, planMin:60, planSrc:'OFP', landingFpm:-182, landingG:1.21, bounces:0 });
check('touchdown: own flight shows its rate in the fpm column', /lb-ldg">-182</.test(ownTd), true);
check('touchdown: rate and g in the hover detail, no bounce text when none',
      (ownTd.match(/title="([^"]*)"/) || [])[1], 'AC 612 · OUT 14:00Z · OFF 14:12Z · ON 14:58Z · IN 15:04Z · Planned 1h 00min (OFP) · vs plan +4 min · Air 0h 46min · Touchdown -182 fpm · 1.21 g');
check('touchdown: one bounce / two bounces wording',
      [/Touchdown -301 fpm · 1.40 g · 1 bounce"/.test(LBX.lbRowHtml({ id:'a', landingFpm:-301, landingG:1.4, bounces:1 })),
       /Touchdown -301 fpm · 1.40 g · 2 bounces"/.test(LBX.lbRowHtml({ id:'b', landingFpm:-301, landingG:1.4, bounces:2 }))], [true, true]);
check('touchdown: g unknown -> rate only', /title="Touchdown -150 fpm"/.test(LBX.lbRowHtml({ id:'c', landingFpm:-150, landingG:null, bounces:0 })), true);
check('touchdown: Volanta rows unchanged (no Touchdown text)', /Touchdown/.test(vrow), false);
// ── landing report (8 Dec 2026): where it touched down, logbook totals ──
check('landing place: runway, past threshold, left of centreline, nose, pitch, speed',
      LBX.ldgPlace('24R', 599, -18.9, 15.2, 3.6, 131.4), 'RWY 24R · 599 m past the threshold · 18.9 m left of the centreline · nose 15.2° right of the runway · pitch 3.6° · 131 kt');
check('landing place: short of the threshold, right, nose under 3° not shown', LBX.ldgPlace('07', -12, 2.4, 2.0, null, null), 'RWY 07 · 12 m short of the threshold · 2.4 m right of the centreline');
check('landing place: under half a metre = on the centreline', LBX.ldgPlace('25', 300, -0.3, 0, null, null), 'RWY 25 · 300 m past the threshold · on the centreline');
check('landing place: no runway -> only pitch and speed', LBX.ldgPlace(null, 5, 5, 5, 4, 130), 'pitch 4.0° · 130 kt');
check('landing place in the hover detail after the touchdown',
      /Touchdown -325 fpm · 1.77 g · RWY 24R · 599 m past the threshold/.test(LBX.lbRowHtml({ id:'d', landingFpm:-325, landingG:1.77, bounces:0, landingRwy:'24R', landingPastM:599, landingOffM:-18.9 })), true);
const tot = LBX.lbLandTot([{ landingFpm:-100 }, { landingFpm:-300 }, { landingFpm:20 }, { landingFpm:null }, {}]);
check('logbook totals: landings, average and softest; a rate above 0 is left out', tot.replace(/<[^>]+>/g, ''), 'Landings 2Average -200 fpmSoftest -100 fpm');
check('logbook totals: no rates -> nothing', LBX.lbLandTot([{}, { landingFpm:5 }]), '');
function ffRel(){
  return { stamp:1, dep:'CYOW', dest:'CYYZ', acKey:'A321', ff:{ times:{
    out:{ z:'14:00', sim:1796306400, wall:1796306400 }, off:{ z:'14:12', sim:1796307120, wall:1796307120 },
    on:{ z:'14:58', sim:1796309880, wall:1796309880 }, 'in':{ z:'15:04', sim:1796310240, wall:1796310240 } } } };
}
const FCX = new Function("var FLEET = { A321:{ short:'A321-200' } }, flown = [], FLOWN_KEY = 'ac.flown', FLOWN_MAX = 500, ffState = {}, saved = {};" +
  "var store = { set:function(k, v){ saved[k] = v; } }; function fltOf(R){ return '612'; } function csOf(R){ return 'ACA612'; }" +
  "function plannedFor(R){ return { min:60, src:'OFP' }; } function saveLog(){} function ffSync(){} function paintFlown(){}\n" +
  grab('function minsBetween(') + '\n' + grab('function ffId(') + '\n' + grab('function ffClose(') +
  "\nreturn { close:function(R, s){ flown = []; ffClose(R, s); return JSON.parse(saved['ac.flown'])[0]; } };")();
const e1 = FCX.close(ffRel(), { xp:{ tail:'C-FGKN' }, landing:{ fpm:-182, g:1.21, bounces:0, wall:1796309878 } });
check('touchdown: ffClose stores rate, g and bounces from the snapshot', [e1.landingFpm, e1.landingG, e1.bounces, e1.blockMin, e1.airMin], [-182, 1.21, 0, 64, 46]);
const e2 = FCX.close(ffRel(), { xp:{ tail:'C-FGKN' }, landing:null });
check('touchdown: no landing in the snapshot -> no rate fields (dash in the logbook)', ['landingFpm' in e2, 'landingG' in e2, 'bounces' in e2], [false, false, false]);
const e3 = FCX.close(ffRel(), { xp:{}, landing:{ fpm:-240, g:null, bounces:2 } });
check('touchdown: g missing kept as null, bounces kept', [e3.landingFpm, e3.landingG, e3.bounces], [-240, null, 2]);
const e4 = FCX.close(ffRel(), { xp:{}, landing:{ fpm:'x' } });
check('touchdown: a non-number rate is ignored', 'landingFpm' in e4, false);
const e5 = FCX.close(ffRel(), { xp:{} });
check('touchdown: older server (no landing key) -> unchanged entry', 'landingFpm' in e5, false);
// ── taxi map zoom kept (session only) ──
function tmHarness(){
  return new Function(
    "var TM = { geo:{ bounds:[0, 0, 3000, 2000] }, mode:'follow', disp:{ x:100, y:200, hdg:90 }, live:{ ok:true, gs_kt:0 }, R:null, along:0," +
    " sAuto:0, view:{ manual:false, cx:0, cy:0, s:0, rot:0, last:0 }, k:1, W:1000, H:700, zoomMul:{ brief:1, follow:1 } };" +
    "var TM_RM = { matches:true }, writes = [], acState = { st:null };" +
    "var store = { get:function(k){ return k === 'ac.ui.mapNorth' ? '0' : null; }, set:function(k, v){ writes.push(k); } };" +
    "function tmStandFor(){ return null; } function tmCompanyStand(){ return null; } function tmNextStep(){ return null; } function tmDirty(){}\n" +
    ['function tmZoomKey(', 'function tmClampS(', 'function tmBriefScale(', 'function tmFollowScale(', 'function tmBaseScale(',
     'function tmAutoView(', 'function tmXf(', 'function tmS2W(', 'function tmZoomAt('].map(grab).join('\n') +
    "\nreturn { TM:TM, writes:writes, auto:tmAutoView, zoomAt:tmZoomAt };")();
}
{
  const H = tmHarness(), near = (a, b) => Math.abs(a - b) < 1e-9;
  const s0 = H.auto().s;
  check('zoom: default follow scale unchanged (H*0.7/150)', near(s0, 700 * 0.7 / 150), true);
  Object.assign(H.TM.view, H.auto()); H.TM.view.manual = true;
  H.zoomAt(500, 490, 0.5);
  check('zoom: wheel out halves the view and sets the follow factor 0.5', [near(H.TM.view.s, s0 * 0.5), near(H.TM.zoomMul.follow, 0.5)], [true, true]);
  H.TM.view.manual = false;
  check('zoom: kept after the automatic view comes back', near(H.auto().s, s0 * 0.5), true);
  H.TM.live.gs_kt = 30;
  check('zoom: still follows speed, at the pilot\'s factor', near(H.auto().s, 700 * 0.7 / 570 * 0.5), true);
  H.TM.mode = 'brief';
  check('zoom: the airport overview keeps its own factor (1)', near(H.auto().s, 700 * 0.92 / 3000), true);
  H.TM.mode = 'follow';
  check('zoom: follow factor still there after the overview', near(H.TM.zoomMul.follow, 0.5), true);
  H.TM.view.manual = true; Object.assign(H.TM.view, { s:H.auto().s });
  for (let i = 0; i < 400; i++) H.zoomAt(500, 490, 0.5);
  check('zoom: clamped at the far end', [near(H.TM.view.s, 0.02), near(H.auto().s, 0.02)], [true, true]);
  check('zoom: never written to storage (a restart brings the default back)', H.writes, []);
  check('zoom: a fresh start begins at factor 1', near(tmHarness().auto().s, s0), true);
}
// ── decline the next assignment ──
function nxHarness(){
  return new Function(
    "var data = {}, posts = [], painted = 0, FF_LOCAL = true;" +
    "var store = { get:function(k){ return k in data ? data[k] : null; }, set:function(k, v){ data[k] = String(v); }, del:function(k){ delete data[k]; }," +
    " json:function(k, d){ try { return k in data ? JSON.parse(data[k]) : d; } catch (e) { return d; } } };" +
    "function fetch(u, o){ posts.push([u, JSON.parse(o.body)]); return { catch:function(){} }; } function paintNext(){ painted++; }" +
    "function ffOpenRelease(){ throw new Error('must not be reached'); }\n" +
    ['var NEXT_KEY', 'var NEXT_DECLINED_KEY', 'function pendingNext(', 'function acDeclineNext(', 'function acBuildNext(', 'function acPostNext('].map(grab).join('\n') +
    "\nreturn { data:data, posts:posts, painted:function(){ return painted; }, decline:acDeclineNext, build:acBuildNext };")();
}
{
  const N = nxHarness();
  check('decline: nothing pending -> nothing sent', [N.decline(), N.posts.length], [false, 0]);
  N.data['ac.next'] = JSON.stringify({ parent:'R42', none:true, reason:'x' });
  check('decline: pending leg dropped, server told, card repainted', [N.decline(), 'ac.next' in N.data, N.data['ac.nextDeclined'], N.posts, N.painted()],
        [true, false, 'R42', [['/acars/next', { parent:'R42', none:true, reason:'DECLINED BY CREW' }]], 1]);
  N.build({ id:'R42', dest:'CYUL', eta:1 });
  check('decline: the same flight is never rebuilt', [N.posts.length, 'ac.next' in N.data], [1, false]);
}

// ── logbook: Volanta merge and header totals ─────────────────────────────────
const LB = load(['function flownTime(', 'function flownKey(', 'function mergeVolanta(', 'function flownKind(', 'function flownTotals(']);
/* the real entries: Dispatcher.pyw's volanta_import() on the real CSV (read only) */
const real = JSON.parse(require('child_process').execFileSync('python', ['-I', '-B', '-c',
  'import importlib.machinery as m, importlib.util as u, json, sys; sys.dont_write_bytecode = True; ' +
  'l = m.SourceFileLoader("a", r"' + path.join(__dirname, '..', 'Dispatcher.pyw') + '"); s = u.spec_from_loader("a", l); ' +
  'a = u.module_from_spec(s); l.exec_module(a); print(json.dumps(a.volanta_import()["entries"]))'], { encoding:'utf8' }));
let r1 = LB.mergeVolanta([], real);
check('volanta: first import into an empty logbook', [r1.imported, r1.skipped, r1.list.length], [72, 0, 72]);
let r2 = LB.mergeVolanta(r1.list, real);
check('volanta: a second run changes nothing', [r2.imported, r2.skipped, JSON.stringify(r2.list) === JSON.stringify(r1.list)], [0, 72, true]);
check('volanta: newest first', [r1.list[0].date + ' ' + r1.list[0].depZ, r1.list[71].date + ' ' + r1.list[71].depZ], ['2026-11-24 23:25', '2025-12-21 07:24']);
const closed = { id:'R1', date:'2026-11-24', flt:'848', cs:'ACA848', dep:'CYUL', dest:'KMIA', ac:'A321-200', out:'23:25', off:'23:41', on:'02:40', 'in':'02:48', blockMin:203 };
const closed2 = { id:'R2', date:'2026-11-26', flt:'612', cs:'ACA612', dep:'CYOW', dest:'CYYZ', ac:'A321-200', out:'14:00', blockMin:61 };
let r3 = LB.mergeVolanta([closed2, closed], real);
check('volanta: a flight already logged (same date, departure time, dep, dest) is skipped',
      [r3.imported, r3.skipped, r3.list.length, r3.list.filter(function(e){ return e.id === 'R1'; }).length], [71, 1, 73, 1]);
check('volanta: existing flights are kept and still newest first', [r3.list[0].id, r3.list[1].id], ['R2', 'R1']);
const TOT = LB.flownTotals(r1.list);
check('totals: flights and block, split A321 / A330', [TOT.n, TOT.b, TOT.A321.n, TOT.A321.b + TOT.A330.b === TOT.b, TOT.A330.n], [72, 19623, 28, true, 44]);
check('FLOWN_MAX (500) leaves room for all of them', /var FLOWN_KEY = 'ac\.flown', FLOWN_MAX = 500;/.test(page) && r3.list.length <= 500, true);
check('page: import button, square toggle and minimised state key present',
      [page.indexOf('id="volImport"') > -1, page.indexOf('class="hd-tog" id="flownTog"') > -1, page.indexOf("FLOWN_MIN_KEY = 'ac.flownMin'") > -1], [true, true, true]);

// ── page load / tablet sync: a closed newest release is not put back on the desk (3 Dec 2026) ──
/* Runs the page's own boot-restore block and window.acOnRemote, cut out of index.html, with the
   real arrivalStation(), paintReturns(), ffOpenRelease() and ffId(); the DOM and painters are stubs. */
function cut(from, to){
  const i = script.indexOf(from);
  if (i < 0) throw new Error('not found in index.html: ' + from);
  const j = script.indexOf(to, i);
  if (j < 0) throw new Error('end not found in index.html: ' + to);
  return script.slice(i, j + to.length);
}
function deskWith(log){
  const src =
    "var lastRelease = null, lastClosed = null, simPos = null, flown = [], NEWLOG = [];\n" +
    "var ROUTES = { CYUL:{}, CYHZ:{}, CYYZ:{} }, FLEET = { A321:{ short:'A321' } };\n" +
    "var LOG_KEY = 'ac.log', FLOWN_KEY = 'ac.flown', NEXT_KEY = 'ac.next', window = {};\n" +
    "var shown = [], retCalls = [], other = [], el = {};\n" +
    "function $(id){ return el[id] || (el[id] = { id:id, dataset:{}, textContent:'', innerHTML:'', className:'' }); }\n" +
    "var store = { json:function(k, d){ return k === LOG_KEY ? NEWLOG : d; } };\n" +
    "function showRelease(R, note){ shown.push(note); lastRelease = R; paintReturns(); }\n" +
    "function returnOptions(from, ac){ retCalls.push([from, ac]); return []; }\n" +
    "function esc(s){ return s; } function hhmm(h){ return '' + h; } function commas(n){ return '' + n; }\n" +
    "function paintLog(){ other.push('paintLog'); } function syncControls(){ other.push('syncControls'); }\n" +
    "function paintFlown(){} function paintNext(){ other.push('paintNext'); }\n" +
    "var logbook = LOG;\n" +
    [grab('function arrivalStation('), grab('function paintReturns('), grab('function ffId('), grab('function ffOpenRelease(')].join('\n') + '\n' +
    cut('/* The last release is restored', '\nsyncControls();') + '\n' +
    cut('window.acOnRemote = function', '\n};') + '\n' +
    "return { get lastRelease(){ return lastRelease; }, shown:shown, retCalls:retCalls, el:el, other:other,\n" +
    "  arrivalStation:arrivalStation, ffOpenRelease:ffOpenRelease, remote:function(nl){ NEWLOG = nl; window.acOnRemote([LOG_KEY]); },\n" +
    "  setPos:function(icao){ simPos = icao ? { icao:icao } : null; } };";
  return new Function('LOG', src)(log);
}
const CLOSED = { stamp:1796263415899, dep:'CYUL', dest:'CYHZ', acKey:'A321',
                 ff:{ closed:true, times:{ out:{ z:'2000' }, off:{ z:'2010' }, on:{ z:'2200' }, 'in':{ z:'2206' } } } };
const OPEN = { stamp:1796263500000, dep:'CYHZ', dest:'CYYZ', acKey:'A321', ff:{ closed:false, times:{} } };
const PLAIN = { stamp:1796263600000, dep:'CYYZ', dest:'CYUL', acKey:'A321' };            // no ff at all
let D;
try { D = deskWith([CLOSED, OPEN]); } catch(e){ check('closed-release restore logic loads from index.html', String(e), 'loaded'); }
if (D){
  // (a) closed newest release
  check('closed (a): its release card is not shown', D.shown, []);
  check('closed (a): lastRelease stays null (pilot line: awaiting release)', D.lastRelease, null);
  check('closed (a): ffOpenRelease() is null, so the next Request makes a fresh release', D.ffOpenRelease(), null);
  check('closed (a): #output / #outNote untouched (standing by)', [D.el.output && D.el.output.textContent, D.el.outNote && D.el.outNote.textContent], [undefined, undefined]);
  check('closed (a): return-list station = its destination', D.arrivalStation(), 'CYHZ');
  check('closed (a): the return list is painted out of CYHZ', [D.retCalls[D.retCalls.length - 1], D.el.retList && D.el.retList.dataset.from], [['CYHZ', 'A321'], 'CYHZ']);
  D.setPos('CYYZ');
  check('closed (a): same X-Plane rule: on the ground at another station -> that station', D.arrivalStation(), 'CYYZ');
  D.setPos('CYUL');
  check('closed (a): at its own departure after flying it -> that station (flown)', D.arrivalStation(), 'CYUL');
  D.setPos(null);
  check('closed (a): syncControls still runs at boot', D.other.indexOf('syncControls') > -1, true);
  // tablet sync: a newer closed release arrives -> still not shown; a newer open one -> shown
  const CLOSED2 = { stamp:1796263700000, dep:'CYHZ', dest:'CYYZ', acKey:'A321', ff:{ closed:true, times:{ 'in':{ z:'0100' } } } };
  D.remote([CLOSED2, CLOSED, OPEN]);
  check('closed (sync): a closed newest release from the tablet is not shown', [D.shown, D.lastRelease], [[], null]);
  check('closed (sync): return list follows it (CYYZ)', D.arrivalStation(), 'CYYZ');
  const OPEN2 = { stamp:1796263800000, dep:'CYYZ', dest:'CYOW', acKey:'A321', ff:{ closed:false } };
  D.remote([OPEN2, CLOSED2, CLOSED, OPEN]);
  check('closed (sync): an open newest release from the tablet is shown as before', [D.shown, D.lastRelease === OPEN2], [['synced · latest release'], true]);
  // (b) open newest release, and one with no ff yet: restored as before
  const B = deskWith([OPEN, CLOSED]);
  check('closed (b): open newest release is shown as before', [B.shown, B.lastRelease === OPEN, B.ffOpenRelease() === OPEN], [['restored · last release'], true, true]);
  check('closed (b): its return list starts from its destination', B.arrivalStation(), 'CYYZ');
  const B2 = deskWith([PLAIN]);
  check('closed (b): newest release with no ff is shown as before', [B2.shown, B2.lastRelease === PLAIN], [['restored · last release'], true]);
  // (c) empty logbook
  const C = deskWith([]);
  check('closed (c): empty logbook -> standing by', [C.shown, C.lastRelease, C.arrivalStation(), C.ffOpenRelease()], [[], null, null, null]);
}

// ── 13. taxi map: projection, satnav steps, off route, labels, strips, contrast (3 Dec 2026) ──
/* Pure functions of the live taxi map, cut out of index.html; fixtures from Prompt 4
   (tests/fixtures: cyul_airport.json and the CYUL / CYHZ routes from Log_ATC.txt). */
let TM = null;
try {
  TM = load(['const TM_SIZE_W', 'function tmStripWidth(', 'function tmProj(', 'function tmBearing(', 'function tmTurnKind(',
             'function tmSegDist(', 'function tmNamedEdges(', 'function tmLegName(', 'function tmPointAt(',
             'function tmRouteSteps(', 'function tmAlong(', 'function tmNextStep(', 'function tmRound10(',
             'function tmOffRoute(', 'function tmEdgeLabels(', 'function tmLum(', 'function tmContrast(',
             'const TM_THEMES', 'function tmTextPairs(', 'function tmCompanyStand(', 'function tmClearanceNames(']);
} catch(e){ check('13 taxi map functions load from index.html', String(e), 'loaded'); }
if (TM){
  const FX = path.join(__dirname, 'fixtures');
  const AP = JSON.parse(fs.readFileSync(path.join(FX, 'cyul_airport.json'), 'utf8'));
  const RC = JSON.parse(fs.readFileSync(path.join(FX, 'atc_taxi_cyul.json'), 'utf8'));
  const RH = JSON.parse(fs.readFileSync(path.join(FX, 'atc_taxi_cyhz.json'), 'utf8'));
  const P = TM.tmProj(AP.ref);
  function hav(a, b){                                       /* great circle metres, for the projection check */
    const R = 6371008.8, r = Math.PI / 180, dl = (b[0] - a[0]) * r, dn = (b[1] - a[1]) * r;
    const h = Math.sin(dl / 2) ** 2 + Math.cos(a[0] * r) * Math.cos(b[0] * r) * Math.sin(dn / 2) ** 2;
    return 2 * R * Math.asin(Math.sqrt(h));
  }
  // projection
  const pts = AP.runways.flatMap(r => r.ends.map(e => [e.lat, e.lon])).concat(AP.stands.map(s => [s.lat, s.lon]),
              RC.wpts.map(w => [w.lat, w.lon]));
  const worst = Math.max.apply(null, pts.map(p => { const q = P.inv.apply(null, P.fwd(p[0], p[1])); return hav(p, q); }));
  check('13 projection round trip at CYUL under 0.1 m (' + pts.length + ' points)', worst < 0.1, true);
  const e0 = AP.runways[0].ends, a0 = P.fwd(e0[0].lat, e0[0].lon), b0 = P.fwd(e0[1].lat, e0[1].lon);
  check('13 projection: runway 06R/24L length within 0.2 % of the great circle',
        Math.abs(Math.hypot(a0[0] - b0[0], a0[1] - b0[1]) / hav([e0[0].lat, e0[0].lon], [e0[1].lat, e0[1].lon]) - 1) < 0.002, true);
  check('13 projection: east is +x, north is +y', [P.fwd(AP.ref[0], AP.ref[1] + 0.01)[0] > 0, P.fwd(AP.ref[0] + 0.01, AP.ref[1])[1] > 0], [true, true]);
  // turn kinds
  check('13 turn kinds (25 degree rule)', [10, -24, 25, -30, 60, -90, 170, -175].map(TM.tmTurnKind),
        ['straight', 'straight', 'slight right', 'slight left', 'right', 'left', 'uturn', 'uturn']);
  // CYUL departure route
  const RCs = TM.tmRouteSteps(RC, AP, P);
  console.log('     CYUL steps: ' + RCs.steps.map(s => s.text + ' @' + Math.round(s.at)).join(' | '));
  /* Prompt 7: an unnamed leg takes a nearby edge's name only when the clearance lists it, so the
     F edges 6-13 m beside the route (852-925 m) no longer name it. */
  check('13 clearance taxiway list and runways', [TM.tmClearanceNames(RC.clearance), TM.tmClearanceNames(RH.clearance), TM.tmClearanceNames('taxi to runway 24L')],
        [{ taxi:['B', 'W', 'E', 'A4', 'A'], runways:['24L'] }, { taxi:['B', 'A'], runways:[] }, null]);
  check('13 CYUL stretch names: exactly the clearance B, W, E, A4, A', RCs.stretches.map(s => s.name), ['B', 'W', 'E', 'A4', 'A']);
  const order = ['B', 'W', 'E', 'A4', 'A'];
  check('13 CYUL: the clearance taxiways B W E A4 A come in that order', RCs.stretches.map(s => s.name)
        .reduce(function(k, n){ return n === order[k] ? k + 1 : k; }, 0), order.length);
  check('13 CYUL last instruction', RCs.steps[RCs.steps.length - 1].text, 'Hold short of runway 24L');
  check('13 CYUL route ends at the hold point, not on the runway', RCs.end.kind + ' ' + RCs.end.name, 'hold 24L');
  check('13 CYUL turn texts name the taxiways', RCs.steps.filter(s => s.kind === 'turn').map(s => s.name), ['W', 'E', 'A4', 'A']);
  // CYHZ arrival route (no airport data in the test: names from the route's seg names only)
  const PH = TM.tmProj([RH.wpts[0].lat, RH.wpts[0].lon]);
  const RHs = TM.tmRouteSteps(RH, null, PH);
  check('13 CYHZ ends "Gate 16"', [RHs.steps[RHs.steps.length - 1].text, RHs.end.kind], ['Gate 16', 'gate']);
  /* with the CYHZ airport (global apt.dat): X-Plane's own route uses seg A only and its unnamed legs
     have no named edge within 15 m, so the clearance's B never appears; reported, not forced (Prompt 7) */
  const APH = JSON.parse(fs.readFileSync(path.join(FX, 'cyhz_airport.json'), 'utf8')), PH2 = TM.tmProj(APH.ref);
  const RH2 = TM.tmRouteSteps(RH, APH, PH2);
  check('13 CYHZ with airport data: stretch names from X-Plane\'s route, ends "Gate 16"',
        [RH2.stretches.map(s => s.name), RH2.steps[RH2.steps.length - 1].text], [['A'], 'Gate 16']);
  const noVia = Object.assign({}, RC, { clearance:'taxi to runway 24L' });
  check('13 a clearance without "via" keeps today\'s naming (nearest same-way edge within 15 m)',
        TM.tmRouteSteps(noVia, AP, P).stretches.map(s => s.name), ['B', 'W', 'E', 'F', 'E', 'A4', 'A']);
  // distance to the next turn
  const W = RCs.steps.find(s => s.name === 'W');
  const at = TM.tmPointAt(RCs, W.at - 100);
  const al = TM.tmAlong(RCs, at[0], at[1], 0);
  const nx = TM.tmNextStep(RCs, al.s);
  check('13 100 m before the turn onto W: next step W at 100 m', [nx.step.name, nx.dist, Math.round(al.d)], ['W', 100, 0]);
  const nx2 = TM.tmNextStep(RCs, W.at + 1);
  check('13 just past W: the next step is E, then-step follows', [nx2.step.name, nx2.then && nx2.then.name], ['E', 'A4']);
  check('13 distances round to 10 m', [104, 105.1, 6, 0].map(TM.tmRound10), [100, 110, 10, 0]);
  const last = TM.tmNextStep(RCs, RCs.total - 30);
  check('13 30 m from the hold point: hold short, 30 m, no then-step', [last.step.text, last.dist, last.then], ['Hold short of runway 24L', 30, null]);
  // off route: more than 25 m for 5 s
  let o = TM.tmOffRoute(null, 30, 1000);
  const seq = [];
  seq.push(o.off); o = TM.tmOffRoute(o, 31, 5999); seq.push(o.off); o = TM.tmOffRoute(o, 31, 6000); seq.push(o.off);
  o = TM.tmOffRoute(o, 20, 6500); seq.push(o.off); o = TM.tmOffRoute(o, 25, 20000); seq.push(o.off);
  check('13 off route: 30 m at 0 s no, 4.999 s no, 5 s yes, back within 25 m no, exactly 25 m never', seq, [false, false, true, false, false]);
  const ahead = TM.tmPointAt(RCs, W.at - 99), ux = ahead[0] - at[0], uy = ahead[1] - at[1], ul = Math.hypot(ux, uy);
  const side = TM.tmAlong(RCs, at[0] - uy / ul * 40, at[1] + ux / ul * 40, al.s);       // 40 m to the left of the route
  check('13 off route: perpendicular distance measured from the route', side.d > 25, true);
  // same-name merge
  const syn = { gate:null, runway:null, wpts:[
    { lat:0, lon:0, seg:'A' }, { lat:0.001, lon:0, seg:'A' }, { lat:0.001, lon:-0.001, seg:'B' },  // north, A bends left to west
    { lat:0.002, lon:-0.001, seg:'' }, { lat:0.002, lon:0, seg:'' } ] };                               // B: north (right turn), then east
  const SY = TM.tmRouteSteps(syn, null, TM.tmProj([0, 0]));
  check('13 same-name merge: a bend inside A is no instruction; A -> B is one turn right',
        [SY.stretches.map(s => s.name), SY.steps.filter(s => s.kind === 'turn').map(s => s.turn + ' ' + s.text)],
        [['A', 'B'], ['right Right onto B']]);
  check('13 a leg without a seg name and no taxi edge near it stays with the previous name', SY.stretches.length, 2);
  // runway crossing
  const xap = { ref:[0, 0], taxi:{ nodes:{}, edges:[] }, runways:[{ width_m:45, ends:[{ id:'09', lat:0.0015, lon:-0.01 }, { id:'27', lat:0.0015, lon:0.005 }] }] };
  const xr = { gate:'5', runway:null, wpts:[{ lat:0, lon:0, seg:'C' }, { lat:0.003, lon:0, seg:'C' }, { lat:0.003, lon:0.001, seg:'' }] };
  const XS = TM.tmRouteSteps(xr, xap, TM.tmProj([0, 0]));
  const cross = XS.steps.find(s => s.kind === 'cross');
  check('13 a route across a runway gets "Cross runway" with the nearer end', cross && [cross.text, Math.round(cross.at)], ['Cross runway 27', 167]);
  // labels: the name field only, never the size field
  const L = TM.tmEdgeLabels(AP, P), named = new Set(AP.taxi.edges.filter(e => e.name).map(e => e.name));
  check('13 CYUL labels: every label text is an edge name', L.length > 20 && L.every(l => named.has(l.text)), true);
  const lap = { ref:[0, 0], taxi:{ nodes:{ 1:[0, 0], 2:[0.001, 0], 3:[0.002, 0], 4:[0.002, 0.001] },
               edges:[{ a:'1', b:'2', name:'', size:'E' }, { a:'2', b:'3', name:'W', size:'C' }, { a:'3', b:'4', name:'W', size:'C' }] } };
  check('13 an unnamed edge with size E gets no label; one W label per stretch',
        TM.tmEdgeLabels(lap, TM.tmProj([0, 0])).map(l => l.text), ['W']);
  check('13 runway edges get no taxiway label', L.some(l => /\//.test(l.text)), false);
  // strips
  check('13 strip widths by ICAO size letter', ['A', 'B', 'C', 'D', 'E', 'F'].map(TM.tmStripWidth), [7.5, 10.5, 15, 18, 23, 25]);
  check('13 strip width: unknown size letter -> C (15 m)', [TM.tmStripWidth(''), TM.tmStripWidth(undefined), TM.tmStripWidth('e')], [15, 15, 23]);
  // contrast
  check('13 contrast formula: black on white is 21:1', Math.round(TM.tmContrast('#000000', '#ffffff') * 10) / 10, 21);
  ['dark', 'light'].forEach(function(th){
    const pairs = TM.tmTextPairs(th);
    const low = pairs.filter(p => TM.tmContrast(p[0], p[1]) < 4.5).map(p => p[2] + ' ' + TM.tmContrast(p[0], p[1]).toFixed(2));
    check('13 ' + th + ' theme: every text colour pair at 4.5:1 or more (' + pairs.length + ' pairs)', low, []);
  });
  check('13 theme colours as specified', [TM.TM_THEMES.dark.ground, TM.TM_THEMES.dark.taxiway, TM.TM_THEMES.light.pavement, TM.TM_THEMES.light.runway],
        ['#111111', '#2d2d2d', '#f6f6f4', '#a7aaa8']);
  // company stand the page knows
  check('13 company stand: from ATC gate state, else from the GATE telex',
        [TM.tmCompanyStand({ atcGate:{ name:'16', reserved:'2C' } }),
         TM.tmCompanyStand({ messages:[{ type:'GATE', text:'AC801 ARRIVAL INFO\nGATE...........C15\n' }] }),
         TM.tmCompanyStand({ messages:[{ type:'GATE', text:'STAND............2C\n' }] }), TM.tmCompanyStand({})],
        ['2C', 'C15', '2C', null]);
}

// ── 14. tablet: default text size, brightness, telex auto-open (3 Dec 2026) ──
let TB = null;
try {
  TB = load(['const TAB_SCALE', 'function tsStart(', 'const TAB_BRIGHT_LEVELS', 'function tabBrightGet(', 'function tabBrightNext(',
             'function tabBrightSet(', 'const TAB_BRIGHT =', 'function tabBrightPairs(', 'function tabBrightApply(', 'function tabTelexOpen(',
             'function tmLum(', 'function tmContrast('],
    "var mem = {}; var store = { get:function(k){ return k in mem ? mem[k] : null; }, set:function(k, v){ mem[k] = String(v); } };");
} catch(e){ check('14 tablet functions load from index.html', String(e), 'loaded'); }
if (TB){
  check('14 tablet default scale is one of 120/130/140 %', [1.2, 1.3, 1.4].indexOf(TB.TAB_SCALE) > -1, true);
  check('14 nothing stored: tablet starts at the tablet default, app window at 100 %',
        [TB.tsStart(null, true, false), TB.tsStart(null, false, false)], [TB.TAB_SCALE, 1]);
  check('14 a stored value wins on the tablet', [TB.tsStart('0.9', true, false), TB.tsStart('1.6', true, true), TB.tsStart('1', true, true)], [0.9, 1.6, 1]);
  check('14 a "1" the old page wrote by itself (no user marker) counts as never set', [TB.tsStart('1', true, false), TB.tsStart('1', false, false)], [TB.TAB_SCALE, 1]);
  check('14 junk stored -> default', TB.tsStart('abc', true, false), TB.TAB_SCALE);
  // brightness
  const order = [TB.tabBrightGet()];
  for (let i = 0; i < 3; i++){ TB.tabBrightSet(TB.tabBrightNext(TB.tabBrightGet())); order.push(TB.tabBrightGet()); }
  check('14 brightness: default Bright, cycles Brightest, Normal, Bright', order, ['bright', 'brightest', 'normal', 'bright']);
  TB.tabBrightSet('brightest');
  check('14 brightness persists in ac.tabBright', TB.tabBrightGet(), 'brightest');
  const low = TB.tabBrightPairs().filter(p => TB.tmContrast(p[0], p[1]) < 7).map(p => p.join(' on ') + ' ' + TB.tmContrast(p[0], p[1]).toFixed(2));
  check('14 Bright palette: every text/background pair at 7:1 or more (' + TB.tabBrightPairs().length + ' pairs)', low, []);
  check('14 Bright body text is #ffffff', TB.TAB_BRIGHT.vars['--bone'] + ' ' + TB.TAB_BRIGHT.vars['--ink'], '#ffffff #ffffff');
  function fakeRoot(){
    const cls = new Set(), st = {};
    return { cls, st, classList:{ toggle:function(c, on){ if (on) cls.add(c); else cls.delete(c); } },
             style:{ setProperty:function(k, v){ st[k] = v; }, removeProperty:function(k){ delete st[k]; } } };
  }
  const app = fakeRoot();
  ['normal', 'bright', 'brightest'].forEach(function(l){ TB.tabBrightApply(app, false, l); });
  check('14 app window (not tablet): no classes, no filter, no variables, at every level', [[...app.cls], app.st], [[], {}]);
  const tab = fakeRoot();
  TB.tabBrightApply(tab, true, 'brightest');
  check('14 tablet Brightest: bright variables + filter class', [[...tab.cls].sort(), tab.st['--bone']], [['tbright', 'tbrightest'], '#ffffff']);
  TB.tabBrightApply(tab, true, 'normal');
  check('14 tablet Normal: colours as the app', [[...tab.cls], tab.st], [[], {}]);
  TB.tabBrightApply(tab, true, 'bright'); TB.tabBrightApply(tab, false, 'bright');
  check('14 leaving tablet mode removes it all', [[...tab.cls], tab.st], [[], {}]);
  // telex auto-open
  const M = [{ id:'m3' }, { id:'m2' }, { id:'m1' }];                  /* newest first, as the list shows them */
  check('14 telex: first paint opens nothing', TB.tabTelexOpen(undefined, M, true), null);
  check('14 telex: a new message opens only the newest row', TB.tabTelexOpen({ m1:1, m2:1 }, M, true), 'm3');
  check('14 telex: two new at once -> only the newest', TB.tabTelexOpen({ m1:1 }, M, true), 'm3');
  check('14 telex: nothing new -> nothing changes', TB.tabTelexOpen({ m1:1, m2:1, m3:1 }, M, true), null);
  check('14 telex: app window keeps today\'s behaviour (no auto-open)', TB.tabTelexOpen({ m1:1, m2:1 }, M, false), null);
}

// ── 15. Company ACARS telex list: one block per flight, one-line summaries, RESEND only where allowed (3 Dec 2026) ──
let TX = null;
try { TX = load(['const MONTHS', 'function padZ(', 'function tlxKv(', 'function tlxSummary(', 'function tlxCanResend(', 'function tlxGroups(']); }
catch(e){ check('15 telex list functions load from index.html', String(e), 'loaded'); }
if (TX){
  const LOGS = JSON.parse(fs.readFileSync(path.join(__dirname, 'fixtures', 'acars_log_sample.json'), 'utf8'));
  /* the logbook knows the 3 Dec release only (the others fall back to flightKey, then "Without a flight") */
  function relInfo(rel){ return rel === 'R1796263415899' ? { cs:'ACAM51H', flt:'AC801', dep:'CYUL', dest:'CYHZ', t:Date.UTC(2026, 11, 3, 2, 18) } : null; }
  const G = TX.tlxGroups(LOGS, relInfo, 'R1796263415899');
  /* asked for 5 groups; the sample holds 4 releases (rel): R1795586019318, R1795586031966 (RLS, TEST, DLA),
     R1796250296329 and R1796263415899, so one block per flight gives 4. Reported, not forced. */
  check('15 sample: one block per flight (4 releases in the 10 messages)', G.length, 4);
  check('15 headers, newest flight on top', G.map(g => g.title), [
    'ACAM51H · AC801 · CYUL-CYHZ · 03 DEC', 'ACAM51S · AC517 · CYUL-CYYT · 02 DEC', 'ACAM51E · AC517 · CYUL-CYEG · 25 NOV', 'Without a flight']);
  check('15 counts per block', G.map(g => g.msgs.length), [5, 1, 3, 1]);
  check('15 newest first inside a block', G[0].msgs.map(m => m.type), ['NEXT', 'GATE', 'ACK', 'REQ', 'RLS']);
  check('15 open: the open flight and the newest block; older closed', G.map(g => g.open), [true, false, false, false]);
  const G2 = TX.tlxGroups(LOGS, relInfo, null);
  check('15 no flight open: only the newest block open', G2.map(g => g.open), [true, false, false, false]);
  const F = LOGS.map(m => Object.assign({}, m)); F[4].status = 'failed'; F[4].error = 'Hoppie not reachable';
  check('15 a failed telex is counted in its header', TX.tlxGroups(F, relInfo, null)[1].failed, 1);
  // summaries
  const by = id => LOGS.find(m => m.id === id);
  check('15 summaries per type', [
    TX.tlxSummary(by('R1796263415899-RLS')), TX.tlxSummary(by('R1795586019318-RLS')), TX.tlxSummary(by('R1796263415899-GATE')),
    TX.tlxSummary(by('R1796263415899-NEXT')), TX.tlxSummary(by('R1796263415899-ACK-WX-1796265085')), TX.tlxSummary(by('R1795586031966-DLA')),
    TX.tlxSummary(by('RX-1796265085263-484')), TX.tlxSummary(by('TEST-1795587765')),
    TX.tlxSummary({ type:'STND', text:'AC801 STAND CHANGE' }), TX.tlxSummary({ type:'GATE', text:'AC801 ARRIVAL INFO\nGATE TBA' })],
    ['release CYUL-CYHZ', 'release CYUL-CYEG', 'stand 2C', 'AC424 CYHZ-CYYT 0445Z', 'answer to WX', 'delay notice',
     'request WX from ACAM51H', 'ACADSP WIDTH TEST', 'ATC gate differs', 'stand TBA']);
  // RESEND only where allowed
  const S = { flight:'R1796263415899', callsign:'ACAM51H' };
  check('15 RESEND: the open flight\'s outbound telexes to the current callsign only',
        LOGS.filter(m => TX.tlxCanResend(m, S)).map(m => m.type), ['RLS', 'ACK', 'GATE', 'NEXT']);
  check('15 RESEND: none with another callsign, none with no flight open',
        [LOGS.filter(m => TX.tlxCanResend(m, { flight:'R1796263415899', callsign:'ACAM51J' })).length, LOGS.filter(m => TX.tlxCanResend(m, {})).length], [0, 0]);
}

// ── focus: keepsFocus() decides which clicked element keeps the keyboard ─────────
/* A SELECT must keep focus: blurring it as it opens closes its list (Aircraft dropdown). */
let KF = null;
try { KF = load(['function keepsFocus(']); } catch(e){ check('keepsFocus loads from index.html', String(e), 'loaded'); }
if (KF){
  check('keepsFocus: SELECT', KF.keepsFocus({ tagName:'SELECT' }), true);
  check('keepsFocus: text INPUT', KF.keepsFocus({ tagName:'INPUT', type:'text' }), true);
  check('keepsFocus: checkbox INPUT', KF.keepsFocus({ tagName:'INPUT', type:'checkbox' }), false);
  check('keepsFocus: BUTTON', KF.keepsFocus({ tagName:'BUTTON' }), false);
  check('keepsFocus: TEXTAREA', KF.keepsFocus({ tagName:'TEXTAREA' }), true);
  check('keepsFocus: null', KF.keepsFocus(null), false);
}

// ── taxi map smooth motion (8 Dec 2026: sample buffer, drawn slightly in the past) ──
function motHarness(rm){
  return new Function("var TM = { disp:null, mot:null }, TM_RM = { matches:" + (rm ? 'true' : 'false') + " };\n" +
    ['var LB_N', 'function lbNew(', 'function lbPush(', 'function lbDelay(', 'function lbClock(', 'function lbPick(', 'function lbHdg(',
     'var TM_MOT_TAU', 'function tmWrap180(', 'function tmMotAt(', 'function tmMotTake(', 'function tmMoving('].map(grab).join('\n') +
    "\nreturn { TM:TM, at:tmMotAt, take:tmMotTake, moving:tmMoving };")();
}
{
  const M = motHarness(false), near = (a, b, e) => Math.abs(a - b) < (e || 1e-6), kt15 = 15 * 0.514444;
  const S = (t, x, y, hdg, gs) => [{ x:x, y:y, hdg:hdg }, { ok:true, t:t, gs_kt:gs, hdg:hdg, ground:true }];
  const T = 1000;                                                     /* server seconds; arrival = t * 1000 + 10 ms */
  M.take(...S(T, 0, 0, 0, 15), T * 1000 + 10, false);
  check('motion: first fix is placed at once', [M.TM.disp.x, M.TM.disp.y], [0, 0]);
  M.take(...S(T + 0.2, 0, kt15 * 0.2, 0, 15), (T + 0.2) * 1000 + 10, true);
  check('motion: second fix: still drawn on the first (no jump), the clock now runs 1.5 intervals behind', [near(M.TM.disp.y, 0), near(M.at(M.TM.mot, (T + 0.2) * 1000 + 10).y, 0)], [true, true]);
  M.take(...S(T + 0.4, 0, kt15 * 0.4, 0, 15), (T + 0.4) * 1000 + 10, true);
  const p = M.at(M.TM.mot, (T + 0.45) * 1000 + 10);
  check('motion: drawn 1.5 sample intervals in the past, between real samples (0.15 s at 15 kt)', near(p.y, kt15 * 0.15, 0.05), true);
  check('motion: still drawing while samples ahead differ', !!M.moving((T + 0.45) * 1000 + 10), true);
  check('motion: buffer dry: predicted ahead from the measured track, at most 0.5 s past the last sample', near(M.at(M.TM.mot, (T + 9) * 1000).y, kt15 * 0.9, 0.01), true);
  const D = motHarness(false);
  D.take(...S(T, 0, 0, 0, 15), T * 1000 + 10, false);
  D.take(...S(T + 0.2, 0, 1, 0, 15), (T + 0.2) * 1000 + 10, true);
  const before = JSON.stringify(D.TM.mot.s);
  D.take(...S(T + 0.2, 0, 99, 0, 15), (T + 0.3) * 1000, true);
  check('motion: the same sample twice (same t) is taken once', JSON.stringify(D.TM.mot.s), before);
  M.take(...S(T + 0.6, 500, 500, 90, 15), (T + 0.6) * 1000 + 10, true);
  check('motion: a jump over 200 m is placed at once', [M.TM.disp.x, M.TM.disp.y], [500, 500]);
  M.take(...S(T + 0.8, 500, 500, 90, 0), (T + 0.8) * 1000 + 10, true);
  M.take(...S(T + 1.0, 500, 500, 90, 0), (T + 1.0) * 1000 + 10, true);
  M.at(M.TM.mot, 5e6);
  check('motion: parked = no drift, drawing stops', [near(M.at(M.TM.mot, 5e6 + 100).x, 500), !!M.moving(5e6 + 100)], [true, false]);
  M.take(...S(T + 5, 600, 500, 90, 15), (T + 5) * 1000 + 10, true);
  check('motion: a gap over 3 s places the next fix at once', [M.TM.disp.x, M.TM.disp.y], [600, 500]);
  const W = motHarness(false);
  W.take(...S(T, 0, 0, 90, 5), T * 1000 + 10, false);
  W.take(...S(T + 0.2, 0, 0, 350, 5), (T + 0.2) * 1000 + 10, true);
  W.take(...S(T + 0.4, 0, 0, 350, 5), (T + 0.4) * 1000 + 10, true);
  const hw = W.at(W.TM.mot, (T + 0.4) * 1000 + 10).hdg;
  check('motion: heading wraps the short way (90 -> 350 turns left, through 40, not 220)', hw > 340 || hw < 90, true);
  const R = motHarness(true);
  R.take(...S(T, 0, 0, 0, 15), T * 1000 + 10, true);
  R.take(...S(T + 0.25, 0, 5, 0, 15), (T + 0.25) * 1000 + 10, true);
  check('motion: reduced motion places each fix, no prediction', [R.TM.disp.y, near(R.at(R.TM.mot, (T + 0.5) * 1000).y, 5), !!R.moving((T + 0.5) * 1000)], [5, true, false]);
  check('motion: samples are timed by the server "t", not by when they arrive', /var t = typeof v\.t === 'number' && isFinite\(v\.t\) \? v\.t \* 1000 : now;/.test(page), true);
  check('motion: poll at most 10 a second, one at a time, 10 s while X-Plane is off', [/var TM_POLL_MS = 100;/.test(page), /var ms = !v\.ok \? 10000 : Math\.max\(0, TM_POLL_MS - \(Date\.now\(\) - t0\)\);/.test(page), /if \(TM\.liveBusy\)\{ TM\.liveTimer = setTimeout\(tmLivePoll, 100\); return; \}/.test(page)], [true, true, true]);
  check('motion: no heading-based velocity left in the taxi map or the globe', /vx:spd \* Math\.sin|tgDest\(f\.lat, f\.lon, f\.hdg/.test(page), false);
}
// ── smooth motion from a short sample buffer (8 Dec 2026): five acceptance tests ──
// Samples carry the server's own time "t" (s); they arrive 5-40 ms later (network jitter). Every frame
// (60 a second) computes what tmFrame / tgFrame would draw. Seeded random: the same run every time.
// Functions missing from the page are skipped when loading, so these run (and fail) on older pages too.
function smRand(seed){ return function(){ seed |= 0; seed = seed + 0x6D2B79F5 | 0; let t = Math.imul(seed ^ seed >>> 15, 1 | seed);
  t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; }; }
function smLoad(decls, extra, ret){
  return new Function(extra + '\n' + decls.filter(function(d){ return script.indexOf(d) >= 0; }).map(grab).join('\n') + '\nreturn ' + ret + ';')();
}
const SM_TM = ['var LB_N', 'function lbNew(', 'function lbPush(', 'function lbDelay(', 'function lbClock(', 'function lbPick(', 'function lbHdg(',
               'var TM_MOT_TAU', 'function tmWrap180(', 'function tmMotAt(', 'function tmMotTake(', 'function tmMoving('];
function smTaxi(){
  return smLoad(SM_TM, "var TM = { disp:null, mot:null }, TM_RM = { matches:false };",
                "{ TM:TM, at:tmMotAt, take:tmMotTake }");
}
/* run a taxi scenario: pos(tSec) -> {x, y, hdg, gs}; samples every lo..hi ms (server time), frames at 60 Hz */
function smRunTaxi(pos, opt){
  const M = smTaxi(), rnd = smRand(opt.seed || 7), T0 = 1.0e9, frames = [];
  const arrivals = [];
  for (let ts = 0; ts <= opt.secs * 1000 + 1000; ts += opt.lo + rnd() * (opt.hi - opt.lo))
    arrivals.push({ ts:ts, at:ts + 5 + rnd() * 35 });
  arrivals.sort(function(a, b){ return a.at - b.at; });
  let k = 0, prevOk = false;
  for (let fr = 0; fr * 1000 / 60 <= opt.secs * 1000; fr++){
    const now = T0 + fr * 1000 / 60;
    while (k < arrivals.length && T0 + arrivals[k].at <= now){
      const a = arrivals[k++], p = pos(a.ts / 1000);
      M.take({ x:p.x, y:p.y, hdg:p.hdg }, { ok:true, t:(T0 + a.ts) / 1000, gs_kt:p.gs, hdg:p.hdg, ground:true }, T0 + a.at, prevOk);
      prevOk = true;
    }
    if (M.TM.mot && M.TM.disp) M.TM.disp = M.at(M.TM.mot, now);
    if (M.TM.disp) frames.push({ t:fr / 60, x:M.TM.disp.x, y:M.TM.disp.y, hdg:M.TM.disp.hdg, gs:M.TM.disp.gs });
  }
  return frames;
}
{
  // 1. constant 15 kt, samples every 150-450 ms at random: every frame step within 10 % of the mean
  const v = 15 * 0.514444, tr = 30 * Math.PI / 180;
  const fr = smRunTaxi(function(t){ return { x:v * t * Math.sin(tr), y:v * t * Math.cos(tr), hdg:30, gs:15 }; }, { secs:11.5, lo:150, hi:450, seed:11 })
    .filter(function(f){ return f.t >= 1.5; });                     /* 1.5 s to fill the buffer (first fix + first measured speed) */
  const st = []; for (let i = 1; i < fr.length; i++) st.push(Math.hypot(fr[i].x - fr[i - 1].x, fr[i].y - fr[i - 1].y));
  const mean = st.reduce(function(a, b){ return a + b; }, 0) / st.length, worst = Math.max.apply(null, st.map(function(s){ return Math.abs(s / mean - 1); }));
  console.log('     smooth 1: ' + st.length + ' frame steps over 10 s, mean ' + mean.toFixed(4) + ' m, worst ' + (worst * 100).toFixed(2) + ' %');
  check('smooth 1: 15 kt, samples every 150-450 ms at random: each frame step within 10 % of the mean (10 s, 60 fps)', st.length >= 595 && worst <= 0.10, true);
}
{
  // 2. pushback at 3 kt, nose north (heading 0), moving south: distance along the track never decreases
  const v = 3 * 0.514444;
  const fr = smRunTaxi(function(t){ return { x:0, y:-v * t, hdg:0, gs:3 }; }, { secs:10, lo:150, hi:450, seed:23 });
  let back = 0, worst = 0;
  for (let i = 1; i < fr.length; i++){ const d = (-fr[i].y) - (-fr[i - 1].y); if (d < -1e-9){ back++; worst = Math.min(worst, d); } }
  console.log('     smooth 2: ' + fr.length + ' frames, ' + back + ' backward steps, worst ' + worst.toFixed(4) + ' m');
  check('smooth 2: pushback 3 kt with the heading opposite the track: distance along the track never decreases', back, 0);
}
{
  // 3. 0 to 20 kt in 10 s: the follow zoom changes less than 0.5 % between any two frames, no snap
  const H = smLoad(SM_TM.concat(['function tmZoomKey(', 'function tmClampS(', 'function tmBriefScale(', 'function tmFollowScale(', 'function tmBaseScale(', 'var TM_ZOOM_TAU', 'function tmAutoView(']),
    "var TM = { disp:null, mot:null, geo:{ bounds:[0, 0, 3000, 2000] }, mode:'follow', live:{ ok:true, gs_kt:0 }, R:null, along:0, sAuto:0, k:1, W:1000, H:700, zoomMul:{ brief:1, follow:1 } };" +
    "var TM_RM = { matches:false }, acState = { st:null }, store = { get:function(k){ return k === 'ac.ui.mapNorth' ? '0' : null; }, set:function(){} };" +
    "function tmStandFor(){ return null; } function tmCompanyStand(){ return null; } function tmNextStep(){ return null; } function tmDirty(){}",
    "{ TM:TM, at:tmMotAt, take:tmMotTake, auto:tmAutoView }");
  const rnd = smRand(31), T0 = 2.0e9, arr = [];
  for (let ts = 0; ts <= 11000; ts += 150 + rnd() * 300) arr.push({ ts:ts, at:ts + 5 + rnd() * 35 });
  arr.sort(function(a, b){ return a.at - b.at; });
  const kt = function(t){ return Math.min(20, Math.max(0, t * 2)); }, y = function(t){ return 0.514444 * (t < 10 ? t * t : 100 + 20 * (t - 10)); };
  let k = 0, prevOk = false, last = null, worst = 0, n = 0;
  for (let fr = 0; fr <= 60 * 11; fr++){
    const now = T0 + fr * 1000 / 60;
    while (k < arr.length && T0 + arr[k].at <= now){
      const a = arr[k++], t = a.ts / 1000, v = { ok:true, t:(T0 + a.ts) / 1000, gs_kt:kt(t), hdg:0, ground:true };
      H.TM.live = v; H.take({ x:0, y:y(t), hdg:0 }, v, T0 + a.at, prevOk); prevOk = true;
    }
    if (H.TM.mot && H.TM.disp) H.TM.disp = H.at(H.TM.mot, now);
    if (!H.TM.disp) continue;
    const s = H.auto(now).s;
    if (last && fr / 60 >= 0.5){ worst = Math.max(worst, Math.abs(s / last - 1)); n++; }
    last = s;
  }
  console.log('     smooth 3: ' + n + ' frames, largest zoom change between frames ' + (worst * 100).toFixed(3) + ' %');
  check('smooth 3: 0 to 20 kt in 10 s: the zoom changes by less than 0.5 % between any two frames (no snap)', n > 600 && worst < 0.005, true);
}
{
  // 4. a 90 degree turn in 6 s at 15 kt: the drawn heading changes less than 2 degrees between frames
  const v = 15 * 0.514444, R = v * 6 / (Math.PI / 2);
  const pos = function(t){ const a = Math.min(Math.max(t - 1, 0), 6) / 6 * Math.PI / 2, before = Math.min(t - 1, 0) * v, after = Math.max(t - 7, 0) * v;
    return { x:R - R * Math.cos(a) + after, y:R * Math.sin(a) + before, hdg:a * 180 / Math.PI, gs:15 }; };
  const fr = smRunTaxi(pos, { secs:9, lo:150, hi:450, seed:47 });
  let worst = 0; for (let i = 1; i < fr.length; i++) worst = Math.max(worst, Math.abs(((fr[i].hdg - fr[i - 1].hdg) % 360 + 540) % 360 - 180));
  console.log('     smooth 4: ' + fr.length + ' frames, largest heading change between frames ' + worst.toFixed(3) + ' deg');
  check('smooth 4: 90 degree turn in 6 s: drawn heading changes less than 2 degrees between frames', fr.length > 400 && worst < 2, true);
}
{
  // 5. globe at 450 kt, 1 Hz samples: the step between frames is constant within 5 %
  const G = smLoad(['var LB_N', 'function lbNew(', 'function lbPush(', 'function lbDelay(', 'function lbClock(', 'function lbPick(', 'function lbHdg(',
                    'var TG_D', 'function tgWrap(', 'function tgVec(', 'function tgLL(', 'function tgDot(', 'function tgCross(', 'function tgNorm(', 'function tgAng(', 'function tgSlerp(', 'function tgDest(',
                    'var TG_DELAY', 'function tgPlaneAt(', 'function tgTake('],
    "var TG = { fix:null, off:{ dlat:0, dlon:0, dh:0, t:0 } }, MOTION_RM = { matches:false }; function tgTrackAdd(){} function tgSunVec(){ return [1, 0, 0]; } function tgSet(){}",
    "{ TG:TG, take:tgTake, at:tgPlaneAt, vec:tgVec, ang:tgAng, dest:tgDest, NM:TG_NM }");
  const rnd = smRand(59), T0 = 3.0e9, arr = [];
  for (let ts = 0; ts <= 13000; ts += 1000) arr.push({ ts:ts, at:ts + 5 + rnd() * 55 });
  let k = 0, prev = null; const st = [];
  for (let fr = 0; fr <= 60 * 13; fr++){
    const now = T0 + fr * 1000 / 60;
    while (k < arr.length && T0 + arr[k].at <= now){
      const a = arr[k++], p = G.dest(45, -73, 45, 450 * a.ts / 3600000);
      G.take({ ok:true, ground:false, lat:p[0], lon:p[1], hdg:45, gs_kt:450, alt_ft:35000, t:(T0 + a.ts) / 1000, zsec:0, doy:1 }, T0 + a.at);
    }
    const pl = G.at(now);
    if (!pl) continue;
    if (prev && fr / 60 >= 3) st.push(G.ang(G.vec(prev.lat, prev.lon), G.vec(pl.lat, pl.lon)) * G.NM * 1852);
    prev = pl;
  }
  const mean = st.reduce(function(a, b){ return a + b; }, 0) / st.length, worst = Math.max.apply(null, st.map(function(s){ return Math.abs(s / mean - 1); }));
  console.log('     smooth 5: ' + st.length + ' frame steps over 10 s, mean ' + mean.toFixed(3) + ' m (450 kt / 60 = 3.858 m), worst ' + (worst * 100).toFixed(2) + ' %');
  check('smooth 5: globe at 450 kt with 1 Hz samples: the step between frames is constant within 5 %', st.length >= 595 && worst <= 0.05, true);
}
// ── taxi map without shimmer (8 Dec 2026): whole device pixels, nothing under 1 device pixel, fading fine patterns ──
{
  const X = smLoad(['function tmLineW(', 'function tmFade(', 'function tmSignBox(', 'function tmKeepFirst(', 'function tmStandGap('], '',
    "{ lineW:typeof tmLineW === 'function' ? tmLineW : null, fade:typeof tmFade === 'function' ? tmFade : null, box:typeof tmSignBox === 'function' ? tmSignBox : null," +
    " keep:typeof tmKeepFirst === 'function' ? tmKeepFirst : null, gap:typeof tmStandGap === 'function' ? tmStandGap : null }");
  const rnd = smRand(5), isInt = (v) => Math.abs(v - Math.round(v)) < 1e-9;
  let snapOk = !!X.box, widthOk = !!X.box;
  for (let i = 0; X.box && i < 2000; i++){
    const k = [1, 1.25, 1.5, 1.875, 2.25][i % 5], tw = 10 + rnd() * 80, b = X.box(rnd() * 1500 - 100, rnd() * 900 - 100, tw, k);
    if (![b.x, b.y, b.ty, b.r[0], b.r[1], b.r[2], b.r[3], b.w, b.h].every(isInt)) snapOk = false;
    if (b.w < tw + 10 * k - 1e-9 || b.h < 17 * k - 1 || Math.abs((b.r[0] + b.r[2]) / 2 - b.x) > 1e-9) widthOk = false;
  }
  check('pixel snap: signs and labels sit on whole device pixels (box, anchor, text line) at k 1 to 2.25', snapOk, true);
  check('pixel snap: a sign box still holds its text and stays centred on its anchor', widthOk, true);
  let thinOk = !!X.lineW;
  for (let i = 0; X.lineW && i < 2000; i++){
    const s = Math.exp(rnd() * 9 - 5), k = 1 + rnd() * 2, m = rnd() * 3;
    if (X.lineW(m, 1 * k, s) * s < 1 - 1e-9 || X.lineW(m, 0.2, s) * s < 1 - 1e-9) thinOk = false;
  }
  check('no stroke thinner than 1 device pixel at any zoom (0.007 to 55 px per metre)', thinOk, true);
  check('fade threshold: gone under 3 device pixels of spacing, full from 6, smooth between',
        X.fade ? [X.fade(1), X.fade(2.99), X.fade(3), X.fade(4.5), X.fade(6), X.fade(40)] : null, [0, 0, 0, 0.5, 1, 1]);
  check('fade: never jumps (0.1 px more spacing changes the alpha by at most 0.034)',
        X.fade ? Array.from({ length:100 }, (_, i) => Math.abs(X.fade(2 + i * 0.1 + 0.1) - X.fade(2 + i * 0.1))).every(d => d <= 0.034) : false, true);
  check('labels: the ones shown last frame are placed first, in their own order; the rest keep theirs',
        X.keep ? X.keep(['a', 'b', 'c', 'd', 'e'], (x) => x, new Set(['d', 'b'])) : null, ['b', 'd', 'a', 'c', 'e']);
  check('stand spacing: median distance to the nearest stand (default 40 m)',
        X.gap ? [X.gap([{ x:0, y:0 }, { x:30, y:0 }, { x:60, y:0 }, { x:200, y:0 }]), X.gap([{ x:0, y:0 }])] : null, [30, 40]);
  check('canvas size from the device-pixel box (ResizeObserver), else the zoomed rectangle times DPR',
        [/box:'device-pixel-content-box'/.test(page), /cv\.getBoundingClientRect\(\)/.test(page.slice(page.indexOf('function tmResize('), page.indexOf('function tmZoomKey(')))], [true, true]);
}
// ── globe, 8 Dec 2026: the sharp window wherever the 4k map gives under one texel a device pixel; place names, style 2 ──
{
  const G = load(['var TG_D = ', 'var TG_LABEL_STYLE', 'var TG_SHARP', 'var TG_WIN_AREA', 'function tgDetWant1(', 'function tgDetWant(', 'function tgDetOk1(',
                  'function tgDetOk(', 'function tgDetSize(', 'var TG_LFADE_IN', 'function tgLabelPlace('], 'var TG = {};');
  const cam = (pxDeg, lat, lon, W, H) => ({ R:pxDeg / (Math.PI / 180), W:W || 1246, H:H || 1003, cx:(W || 1246) / 2, cy:(H || 1003) / 2, lat:lat == null ? 50 : lat, lon:lon == null ? -35 : lon });
  check('globe switches near the top: TG_LABEL_STYLE = 2 (1 = old labels), TG_SHARP = true; the old label code is kept',
        [/\nvar TG_LABEL_STYLE = 2;/.test(script), /\nvar TG_SHARP = true;/.test(script), /if \(TG_LABEL_STYLE !== 2\)\{/.test(script), /function tgDetWant1\(/.test(script)], [true, true, true, true]);
  check('sharp window: off while the 4k map gives a texel a device pixel (under 11.38 px a degree), on above',
        [G.tgDetWant(cam(11.0)), !!G.tgDetWant(cam(11.5)), !!G.tgDetWant(cam(13)), !!G.tgDetWant(cam(120))], [null, true, true, true]);
  check('sharp window: built at 1.5 x the screen, never past the 60 px a degree of the source (no upscaling)',
        [G.tgDetWant(cam(13)).res, G.tgDetWant(cam(30)).res, G.tgDetWant(cam(120)).res], [19.5, 45, 60]);
  const sz = [G.tgDetSize({ lonSpan:20, latSpan:12, res:60 }, 16384), G.tgDetSize({ lonSpan:360, latSpan:180, res:60 }, 16384), G.tgDetSize({ lonSpan:360, latSpan:40, res:60 }, 4096)];
  check('sharp window size: as asked when small; capped by MAX_TEXTURE_SIZE a side and 24 megapixels, aspect kept',
        [[sz[0].w, sz[0].h, sz[0].res], sz[1].w * sz[1].h <= 24e6 + 1e4 && sz[1].w <= 16384, sz[2].w <= 4096, Math.abs(sz[1].w / sz[1].h - 2) < 0.01], [[1200, 720, 60], true, true, true]);
  const c0 = cam(13), w0 = G.tgDetWant(c0), det = { lonMin:w0.lonMin, latMax:w0.latMax, lonSpan:w0.lonSpan, latSpan:w0.latSpan, res:w0.res };
  const lonFree = Math.min(det.lonSpan / 2 - w0.vis.lonHalf, 999);
  const camE = cam(13, 50, -35 + (lonFree - det.lonSpan * 0.03)), c1 = cam(13, 50, -34);
  check('sharp window: kept while the view is well inside; rebuilt before an edge (and its blend band) can show; rebuilt sharper on zoom-in',
        [G.tgDetOk(det, w0, c0), G.tgDetOk(det, G.tgDetWant(c1), c1), det.lonSpan >= 359.9 || !G.tgDetOk(det, G.tgDetWant(camE), camE), G.tgDetOk(det, G.tgDetWant(cam(20)), cam(20))],
        [true, true, true, false]);
  const cN = cam(60, 45, -75), wN = G.tgDetWant(cN), detN = { lonMin:wN.lonMin, latMax:wN.latMax, lonSpan:wN.lonSpan, latSpan:wN.latSpan, res:wN.res };
  const cN2 = cam(60, 45, -75 + (detN.lonSpan / 2 - wN.vis.lonHalf) - detN.lonSpan * 0.03);
  check('sharp window at a close view: the visible part must stay 6 % inside the window', [G.tgDetOk(detN, wN, cN), G.tgDetOk(detN, G.tgDetWant(cN2), cN2)], [true, false]);

  const P = G.tgLabelPlace, W = 1200, H = 800;
  const C = (key, x, y, o) => Object.assign({ key, t:'c', p:[x, y, 1], w:60, h:16, r:2.5, f:1 }, o || {});
  const run = (cs, boxes, prev, now, rm) => P(cs, boxes || [], prev || {}, now || 0, W, H, 1, !!rm, 140);
  const r1 = run([C('a', 500, 300)]), r2 = run([C('a', 500, 300)], [[507, 290, 600, 310]]), r3 = run([C('a', 500, 300)], [[400, 280, 600, 320]]);
  check('city: dot on the place, name to the right when free (6 px gap at 1x)', [r1.placed[0].side, r1.placed[0].tx, r1.placed[0].x, r1.placed[0].y], [1, 506, 500, 300]);
  check('city: name to the left when the right is taken', [r2.placed[0].side, r2.placed[0].tx], [-1, 434]);
  check('city: left out when both sides are taken', r3.placed.length, 0);
  check('city: name to the left at the right edge of the globe', run([C('a', 1180, 300)]).placed[0].side, -1);
  check('city: keeps the left side from the last frame while it is free (no flipping)', run([C('a', 500, 300)], [], { a:{ x:500, y:300, side:-1, t0:0, a:1 } }, 16).placed[0].side, -1);
  check('earlier candidates win: two cities on one spot, the first one is shown', run([C('a', 500, 300), C('b', 500, 300)]).placed.map(o => o.q.key), ['a']);
  const rnd = smRand(11), cs = [], fixed = [[100, 100, 300, 160], [900, 600, 1200, 800]];
  for (let i = 0; i < 400; i++){
    const t = i % 7 === 0 ? 'k' : i % 11 === 0 ? 'm' : 'c';
    cs.push(C('L' + i, rnd() * W, rnd() * H, { t, w:Math.round(30 + rnd() * 130), h:t === 'c' ? 16 : 20, r:t === 'c' ? 2.2 + rnd() : 0 }));
  }
  const boxes = fixed.map(b => b.slice()), rr = run(cs, boxes);
  const pb = rr.placed.map(o => o.box), over = (a, b) => a[0] < b[2] && a[2] > b[0] && a[1] < b[3] && a[3] > b[1];
  let ovl = 0, inb = true, ints = true;
  for (let i = 0; i < pb.length; i++){
    for (let j = i + 1; j < pb.length; j++) if (over(pb[i], pb[j])) ovl++;
    fixed.forEach(f => { if (over(pb[i], f)) ovl++; });
    if (pb[i][0] < 2 || pb[i][1] < 2 || pb[i][2] > W - 2 || pb[i][3] > H - 2) inb = false;
    const o = rr.placed[i]; if (![o.x, o.y, o.tx].every(Number.isInteger)) ints = false;
  }
  check('400 random labels: no two placed labels overlap, none covers the pins or the card, all inside, at most 140', [ovl, inb, rr.placed.length > 40 && rr.placed.length <= 140], [0, true, true]);
  check('labels sit on whole device pixels (dot centre and text edge) from fractional positions', ints, true);
  const rrAgain = run(cs, fixed.map(b => b.slice()));
  check('same input, same placement (stable order between frames)', JSON.stringify(rrAgain.placed.map(o => [o.q.key, o.x, o.y, o.side])) === JSON.stringify(rr.placed.map(o => [o.q.key, o.x, o.y, o.side])), true);
  const jit = cs.map(q => Object.assign({}, q, { p:[q.p[0] + (rnd() - 0.5) * 0.6, q.p[1] + (rnd() - 0.5) * 0.6, 1] }));
  const rj = run(jit, fixed.map(b => b.slice()), rr.state, 16);
  check('next frame with 0.3 px of camera noise: same labels, same sides, same pixels (no jitter)',
        JSON.stringify(rj.placed.map(o => [o.q.key, o.x, o.y, o.side])) === JSON.stringify(rr.placed.map(o => [o.q.key, o.x, o.y, o.side])), true);
  const mv = cs.map(q => Object.assign({}, q, { p:[q.p[0] + 3.4, q.p[1] - 2.2, 1] })), rm2 = run(mv, fixed.map(b => b.slice()), rr.state, 16);
  const kept = rm2.placed.filter(o => rr.state[o.q.key]);
  check('the map moves 3.4 / -2.2 px: labels follow it by whole pixels, keeping their side', kept.length > 20 && kept.every(o => o.x === Math.round(o.q.p[0]) && o.y === Math.round(o.q.p[1]) && o.side === rr.state[o.q.key].side), true);
  const f0 = run([C('a', 500, 300)], [], {}, 1000), fOne = run([C('a', 500, 300)], [], f0.state, 1160);
  let st = f0.state; for (let t = 1016; t <= 1160; t += 16) st = run([C('a', 500, 300)], [], st, t).state;
  check('fade in by time, not frames: 0 at first, half after 160 ms whether 1 or 10 frames were drawn, full after 320 ms',
        [f0.placed[0].a, fOne.placed[0].a, st.a.a, run([C('a', 500, 300)], [], f0.state, 1320).placed[0].a, f0.fading], [0, 0.5, 0.5, 1, true]);
  const full = { a:{ x:500, y:300, side:1, t0:0, a:1 } }, g1 = run([C('a', 500, 300, { hide:true })], [], full, 5000), g2 = run([C('a', 500, 300, { hide:true })], [], g1.state, 5110);
  check('fade out by time: a label leaving the zoom level fades over 220 ms in place, then is gone',
        [g1.placed.length, g1.ghosts[0].a, g2.ghosts[0].a, run([C('a', 500, 300, { hide:true })], [], g2.state, 5230).ghosts.length], [0, 1, 0.5, 0]);
  check('reduced motion (app setting): labels show at once, nothing fades', [run([C('a', 500, 300)], [], {}, 0, true).placed[0].a, run([C('a', 500, 300, { hide:true })], [], full, 0, true).ghosts.length], [1, 0]);
  const ctry = run([C('city', 500, 300), C('k1', 520, 300, { t:'k', w:140, h:20 })]);
  const cb = ctry.placed.map(o => o.box);
  check('country names never cover a city name: the country moves a line up or down, else is left out',
        [ctry.placed.map(o => o.q.key), ctry.placed[1] && ctry.placed[1].ty !== 300, cb.length === 2 && !over(cb[0], cb[1]),
         run([C('city', 500, 300), C('k1', 520, 300, { t:'k', w:140, h:20 })], [[380, 250, 700, 285], [380, 315, 700, 350]]).placed.map(o => o.q.key)],
        [['city', 'k1'], true, true, ['city']]);
  const k0 = run([C('k1', 520, 300, { t:'k', w:140, h:20 })], [[440, 290, 600, 310]]), k1 = run([C('k1', 520, 300, { t:'k', w:140, h:20 })], [], k0.state, 16);
  check('a country moved off its line stays there next frame while that is free (no hopping)', [k0.placed[0].side, k1.placed[0].side], [-1, -1]);
}
// ── taxi map empty state: the airline logo, sized ──
check('empty state: logo element present, decorative', /<img class="tm-logo" id="tmLogo" alt="" aria-hidden="true"/.test(page), true);
check('empty state: logo size clamp(72px,12vmin,120px)', /\.tm-logo\{[^}]*width:clamp\(72px,12vmin,120px\)/.test(page), true);
// ── airborne globe map ──
{
  const G = load(['var TG_D', 'function tgWrap(', 'function tgVec(', 'function tgLL(', 'function tgDot(', 'function tgCross(', 'function tgNorm(', 'function tgAng(', 'function tgSlerp(', 'function tgDest(', 'function tgSegDist(', 'function tgSunVec(', 'function tgBasis(', 'function tgProj(', 'function tgAutoCam('],
    'var TG = {}; var MOTION_RM = { matches:false };');
  const near = (a, b, e) => Math.abs(a - b) <= e;
  const d1 = G.tgDest(0, 0, 90, 60);
  check('globe: 60 NM east along the equator is a degree (R = 3440.065 NM)', [near(d1[0], 0, 1e-9), near(d1[1], 60 / 60.04, 0.0002)], [true, true]);
  const d2 = G.tgDest(45, -73, 0, 600);
  check('globe: 600 NM due north is about 10 degrees of latitude', [near(d2[0], 45 + 600 / 60.04, 0.002), near(d2[1], -73, 1e-6)], [true, true]);
  check('globe: date line wraps', [G.tgWrap(181), G.tgWrap(-181), G.tgWrap(540)], [-179, 179, 180 === G.tgWrap(540) ? 180 : -180]);
  const ll = G.tgLL(G.tgVec(-33.9, 151.2));
  check('globe: lat/lon round trip', [near(ll[0], -33.9, 1e-9), near(ll[1], 151.2, 1e-9)], [true, true]);
  const sol = G.tgLL(G.tgSunVec(43200, 354)), equ = G.tgLL(G.tgSunVec(43200, 78));
  check('globe: sun over the Tropic of Capricorn at the December solstice, noon UTC near Greenwich', [near(sol[0], -23.4, 0.4), near(sol[1], 0, 1.5)], [true, true]);
  check('globe: sun over the equator in March', near(equ[0], 0, 0.8), true);
  const s18 = G.tgLL(G.tgSunVec(18 * 3600, 341));
  check('globe: 18Z puts the sun 90 degrees west', near(s18[1], -90, 3), true);
  const A = G.tgVec(0, 0), B = G.tgVec(0, 10);
  check('globe: distance to an arc', [near(G.tgSegDist(A, B, G.tgVec(0, 5)), 0, 1e-9), near(G.tgSegDist(A, B, G.tgVec(1, 5)) / G.TG_D, 1, 1e-6), near(G.tgSegDist(A, B, G.tgVec(0, 12)) / G.TG_D, 2, 1e-6)], [true, true, true]);
  const P = G.tgVec(37, -77), O = G.tgVec(45.47, -73.74), D = G.tgVec(28.43, -81.31), cam = G.tgAutoCam(1256, 972, P, { A:O, B:D });
  const c = Object.assign({}, cam, { cx:628, cy:972 * 0.47, B:G.tgBasis(cam.lat, cam.lon) });
  const on = [P, O, D].map(v => G.tgProj(c, v)).every(p => p[2] > 0 && p[0] > 0 && p[0] < 1256 && p[1] > 0 && p[1] < 972);
  check('globe: the camera keeps both airports and the aircraft in view', on, true);
}
// ── SimBrief navlog for the globe route ──
{
  const R = load(['function ofpRoute(']);
  check('navlog fixes to [lat, lon]', R.ofpRoute({ navlog:{ fix:[{ pos_lat:'45.5', pos_long:'-73.7' }, { pos_lat:'', pos_long:'1' }, { pos_lat:null, pos_long:null }, { pos_lat:'91', pos_long:'0' }, { pos_lat:'0', pos_long:'0', ident:'abc' }] } }), [[45.5, -73.7, ''], [0, 0, 'ABC']]);
  check('navlog that is the list itself (SimBrief json=v2)', R.ofpRoute({ navlog:[{ pos_lat:'1', pos_long:'2', ident:'A' }, { pos_lat:'3', pos_long:'4', ident:'B' }] }), [[1, 2, 'A'], [3, 4, 'B']]);
  check('navlog with one fix (an object, not a list)', R.ofpRoute({ navlog:{ fix:{ pos_lat:'10', pos_long:'20' } } }), [[10, 20, '']]);
  check('no navlog: no route', [R.ofpRoute({}), R.ofpRoute({ navlog:{ fix:[] } })], [null, null]);
}
check('globe: assets only from /globe/, the plane and the map follow /xp/live in the air', [/fetch\('\/globe\/' \+ name\)/.test(page), /TM\.live = v;\s*tgTake\(v, now\);/.test(page), /tlfSync\(tmLoaded\(\), false\);\s*if \(TG\.on\)/.test(page)], [true, true, true]);
check('motion follows the app setting, not Windows (prefers-reduced-motion is no longer read)', [/prefers-reduced-motion/.test(page.replace(/\/\*[\s\S]*?\*\//g, '')), /var TM_RM = MOTION_RM;/.test(page)], [false, true]);
// ── map logo reveal (rebuilt 10 Dec 2026): smooth, once per start, then the content at once ──
{
  const L = load(['var TLF_T', 'function tlfEase(', 'function tlfPhase(']), ph = [];
  for (let t = -0.2; t <= 3; t += 1 / 75) ph.push(L.tlfPhase(t));
  const keys = ['ring', 'leaf', 'glow'];
  check('logo reveal: ring, leaf and glow only ever grow (no flash, no step back)', keys.map(k => ph.every((p, i) => !i || p[k] >= ph[i - 1][k])), [true, true, true]);
  check('logo reveal: no frame changes a part by more than 4 %', keys.map(k => ph.every((p, i) => !i || p[k] - ph[i - 1][k] < 0.04)), [true, true, true]);
  check('logo reveal: starts empty, is complete before the hold ends', [ph[0], L.tlfPhase(L.TLF_T.hold)], [{ ring:0, leaf:0, glow:0 }, { ring:1, leaf:1, glow:1 }]);
  /* the state machine, with the drawing left out */
  const M = function(){ return new Function("var window = {}; var el = { hidden:true, style:{}, setAttribute:function(){}, removeAttribute:function(){} }, $ = function(){ return el; }, TM_RM = { matches:false }, log = [];" +
    "var requestAnimationFrame = function(){ return 1; }, cancelAnimationFrame = function(){}, tlfPrep = function(){ return false; }, tlfStill = function(){}, tlfLoop = function(){}, tmDirty = function(){};" +
    grab('var TLF = {') + grab('var TLF_T') + grab('function tlfSet(') + grab('function tlfSync(') + 'return { TLF:TLF, sync:tlfSync, set:tlfSet, rm:TM_RM, el:el };')(); };
  let m = M(); m.sync(false, true); const first = m.TLF.st; m.set('idle'); m.sync(true, true); const again = [m.TLF.st, m.el.hidden]; m.sync(false, true); const none = m.TLF.st;
  check('logo reveal: plays on the first opening only; reopened it shows the map, or the still logo without an airport', [first, again, none], ['play', ['idle', true], 'still']);
  m = M(); m.sync(false, true); m.sync(true, false); const mid = m.TLF.st; m.set('still'); m.sync(true, false);
  check('logo reveal: an airport found during it does not cut it off; found later, the logo fades to the map', [mid, m.TLF.st], ['play', 'out']);
  m = M(); m.rm.matches = true; m.sync(true, true); const r1 = m.el.hidden; m.sync(false, false); const r2 = m.TLF.st; m.sync(true, false);
  check('logo reveal: reduced motion: no reveal, no fade', [r1, r2, m.TLF.st], [true, 'still', 'idle']);
  check('logo reveal: "Loading" text out of the flow (the logo never moves), layer never blocks the map', [/\.tm-empty-txt\{position:absolute;/.test(page), /\.tm-empty\[data-fx\]\{pointer-events:none\}/.test(page)], [true, true]);
}
// ── header and map toggles (10 Dec 2026) ──
check('header: DISPATCHER, label above clock, no date under it',
      [/appbar-title">DISPATCHER</.test(page), /clock-lbl">Zulu time<\/div>\s*<div class="clock" id="clock">/.test(page), /datedsp/.test(page)], [true, true, false]);
check('map toggles: both full height and the same width', [/\.tm-edge\{[^}]*top:0;bottom:0;width:var\(--tab-w\);height:auto/.test(page), /\.tm-expand\{[^}]*top:0;bottom:0;[^}]*width:var\(--tab-w\);height:auto/.test(page), /--tab-h/.test(page)], [true, true, false]);
{
  const T = load(['const TM_THEMES']).TM_THEMES, css = [page.match(/:root\{--map-bg:(#\w+)/)[1], page.match(/data-maptheme=light\]\{--map-bg:(#\w+)/)[1]];
  check('map ground: the canvas, the logo layer and the folded strip share one colour per theme', css, [T.dark.ground, T.light.ground]);
}
check('map heights divide 100vh by the text size (no gap at the bottom)', (page.match(/100vh \/ var\(--tsz, 1\)/g) || []).length >= 4, true);

// ── layout (8 Dec 2026): desk columns, smooth changes, header map button, taxi-map header ──
check('desk columns: open = 3 columns (pilot file under the lists), folded = 2 columns (lists under the desk, pilot file right)',
      [/\['dc2', \['section\.sectors', 'section\.returns', 'aside\.file'\]\]/.test(page),
       /\['dc1', \['main', 'section\.sectors', 'section\.returns', '#flownPanel'\]\]/.test(page),
       /\['dc3', \['#ffPanel', '#acPanel', 'aside\.file'\]\]/.test(page)], [true, true, true]);
check('OFP moved to the header: chip and drop-down, buttons kept with their ids',
      [/<button type="button" class="ofp-chip" id="ofpChip"/.test(page), /id="ofpPop"[\s\S]*id="syncBtn"[\s\S]*id="ofpStationBtn"[\s\S]*id="srcSave"[\s\S]*<\/header>/.test(page),
       /<aside class="file">[\s\S]*?Last SimBrief OFP[\s\S]*?<\/aside>/.test(page)], [true, true, false]);
check('desk columns give way to the tablet and the map column first', [/if \(on\) deskApply\(true\);/.test(page), /if \(wide\) deskApply\(true\);/.test(page)], [true, true]);
check('logbook fold and map show/hide go through smoothLayout', [/smoothLayout\(paintFlownMin\)/.test(page), /smoothLayout\(tmLayout\)/.test(page)], [true, true]);
check('MAP tab: left edge, half way down, eggshell letters turning red on hover, no arrow; the page (title bar too) moves right',
      [/<\/section>\s*<button type="button" id="tmExpand" class="tm-expand" aria-label="Show map" title="Show map" hidden>MAP<\/button>/.test(page), /\.tm-expand\{position:fixed;left:0;top:0;bottom:0[^}]*color:#f0ead6[^}]*font:700 24\.408px/.test(page), /\.tm-expand:hover,\.tm-edge:hover\{[^}]*color:var\(--red-txt\)/.test(page), /html\.maptab body\{padding-left:var\(--tab-w\)\}/.test(page), /html\.maptab \.appbar\{margin-left/.test(page)], [true, true, true, true, false]);
check('settings button: cog and SETTINGS in eggshell, nothing from the OFP in it', [/id="ofpChip"[^>]*><svg class="cog"[\s\S]{0,900}?<span class="k">SETTINGS<\/span><span class="dot" id="syncDot"/.test(page), /\.ofp-chip > \.k\{color:var\(--egg\)\}/.test(page), /ofpChipLeg|ofpChipTxt/.test(page)], [true, true, false]);
check('pilot file opens from the name', [/<h1 class="pilot-name" id="pilotName"><button type="button" class="pilot-btn" id="pilotBtn"/.test(page), /id="pilotPop"[\s\S]*id="pRatings"[\s\S]*<\/header>/.test(page), (page.match(/id="pRatings"/g) || []).length], [true, true, 1]);
{
  const RI = load(['const esc', 'function releaseSheet(', 'function releaseInto('],
    "var PILOT = { rank:'F/O', first:'A', last:'B', homeIcao:'CYOW', simbrief:{ pilotId:'' } }; function stdText(R){ return R.std; } function fltOf(){ return '848'; } function csOf(){ return 'ACA848'; }" +
    "function commas(n){ return String(n).replace(/\\B(?=(\\d{3})+$)/g, ','); } function hhmm(){ return '2h 30min'; } function cityOf(){ return 'Phoenix'; } function zText(t){ return t + 'Z'; }");
  const R = { dep:'KPHX', dest:'CYVR', destCity:'Vancouver <x>', std:'10DEC 1800Z', acLabel:'Airbus A321-200', pax:150, cap:190, lf:.79, freight:1200, nm:1068, hrs:2.5, utc:'10 DEC 1700Z' };
  const o = {}; RI.releaseInto(o, R);
  check('release: the two airports stand alone in the mustard band, every fact once, text escaped',
    [(o.innerHTML.match(/<b>(KPHX|CYVR)/g) || []).length, (o.innerHTML.match(/<dt>/g) || []).length, o.innerHTML.indexOf('<x>'), /Vancouver &lt;x&gt;/.test(o.innerHTML), /1,200 kg/.test(o.innerHTML), /1,978 km/.test(o.innerHTML)], [2, 10, -1, true, true, true]);
  RI.releaseInto(o, Object.assign({}, R, { freight:undefined, std:'', dly:{ kind:'STD', time:'1820', min:20 } }));
  check('release: unknown freight and time are said, a delay gets its own line', [/Not known/.test(o.innerHTML), /Not set/.test(o.innerHTML), /class="all"><dt>Revised STD<\/dt><dd>1820Z/.test(o.innerHTML)], [true, true, true]);
  check('copy takes the text release, not the sheet', /renderRelease\(lastRelease\) : \$\('output'\)\.textContent/.test(script), true);
}
// ── planned, crew aboard, installed aircraft, troubleshooter (10 Dec 2026) ──
{
  const G = load(['function stageOf(']).stageOf, g = function(R, k, on){ const x = G(R, k, on); return ['plan', 'file', 'reroll', 'cont', 'change', 'crew'].filter(function(n){ return x[n]; }).join(' '); };
  const crew = { crew:{ at:1, by:'batt' } }, out = { ff:{ times:{ out:{} } } };
  check('stage: nothing on the desk', g(null), 'plan');
  check('stage: a release, not filed', g({}, ''), 'plan file reroll cont');
  check('stage: filed -> the Dispatch section goes', g({}, 'K1'), 'file reroll cont change');
  check('stage: filed, crew aboard -> filing and reroll go', g(crew, 'K1'), 'change crew');
  check('stage: crew aboard, no plan at all -> it can still be filed', g(crew, ''), 'file change crew');
  check('stage: out of the gate -> nothing can be filed', g(out, ''), 'change crew');
  check('stage: closed -> free for the next flight', g({ crew:{}, ff:{ closed:true, times:{ out:{}, 'in':{} } } }, 'K1'), 'plan cont');
  check('stage: Change flight opens it; the same plan does not close it again', g({ planOpen:{ ofp:'K1' } }, 'K1'), 'plan file reroll cont');
  check('stage: ... a new plan does', g({ planOpen:{ ofp:'K1' } }, 'K2'), 'file reroll cont change');
  check('stage: ... and so does a new sign of the crew', g({ planOpen:{ ofp:'K1' }, crew:{ at:9 } }, 'K1'), 'file change crew');
  check('stage: switched off -> as before', g(Object.assign({}, crew), 'K1', false), 'plan file reroll cont');
  check('every way to replace a flight asks the stage first', [/if \(!opts\.ok && !stageNow\(\)\.plan\) return;/.test(script), /if \(!stageNow\(\)\.reroll\) return;/.test(script), /!stageNow\(\)\.cont\) return;/.test(script), /!stageNow\(\)\.file\) return;/.test(script)], [true, true, true, true]);
}
{
  const V = load(['const FLEET=', 'const VARIANTS', 'const NATIVE', 'const FLEET_OF', 'function fleetFrom(', 'function netOf(', 'function autoTypes(']);
  const F = V.fleetFrom;
  check('aircraft: nothing known, or nothing that fits -> the airline\'s four', [F(null), F([]), F(['C172'])], [V.NATIVE, V.NATIVE, V.NATIVE]);
  check('aircraft: this PC', F(['A321', 'A333', 'DH8D', 'B738', 'B744', 'C172']), ['A330', 'A321', 'XLR', 'Q400', 'B738', 'B744']);
  check('aircraft: a Boeing pilot sees Boeings only', F(['B738', 'B77W']), ['B738', 'B77W']);
  check('aircraft: Auto keeps the airline\'s own types when they are there', V.autoTypes(['A330', 'A321', 'XLR', 'Q400', 'B738', 'B744']), ['A330', 'A321', 'XLR', 'Q400']);
  check('aircraft: Auto uses another one where nothing else flies its sectors', V.autoTypes(['A321', 'B738', 'B77W']), ['A321', 'B77W']);
  check('aircraft: every variant is complete and flies a known network', Object.keys(V.VARIANTS).filter(function(k){ const v = V.VARIANTS[k], f = V.FLEET[k]; return !(/^[A-Z0-9]{4}$/.test(k) && v[1] > 50 && v[2] > .7 && v[2] < .9 && v[3] > v[1] * 90 && v[4] > 1500 && (v[5] === 'A321' || v[5] === 'A330') && f.code === k && f.short && !/^(Airbus|Boeing)/.test(f.short)); }), []);
  check('aircraft: the list shows the marker only', /o\.textContent = k === 'Q400' \? 'Q400' : FLEET\[k\]\.short/.test(script) && !/ACA-[ACQ]\d?<\/option>/.test(page) && !/sectors?'\s*:\s*' sector/.test(script), true);
}
{
  const D = load(['const esc', 'var DOC_WORD', 'function docHtml(']), q = { id:'xp', name:'X-Plane', st:'bad', say:'Off <b>', steps:[], alt:['By hand.'], fix:{ id:'port', label:'Use port 8087' } };
  const J = { now:'xp', checks:[{ id:'app', name:'Dispatcher', st:'ok', say:'Fine', steps:[], alt:[], fix:null }, q] };
  const a = D.docHtml(J, { work:'', tried:'', note:'' }), b = D.docHtml(J, { work:'', tried:'port', note:'Port is busy' }), c = D.docHtml(J, { work:'port', tried:'', note:'' });
  check('troubleshooter: the fault, its button, no steps by hand yet, text escaped', [/<h3>X-Plane<\/h3>/.test(a), /data-fix="port">Use port 8087/.test(a), /By hand/.test(a), /Off <b>/.test(a)], [true, true, false, false]);
  check('troubleshooter: the button did not help -> why, and the way by hand', [/Port is busy/.test(b), /<li><span>By hand\.<\/span>/.test(b)], [true, true]);
  check('troubleshooter: no second click while it works', /data-fix="port" disabled>Working/.test(c), true);
  check('troubleshooter: nothing wrong', /Nothing is wrong/.test(D.docHtml({ now:null, checks:[J.checks[0]] }, {})), true);
  check('troubleshooter: the server is gone', /Close Dispatcher/.test(D.docHtml(null, {})), true);
}
// ── load panel (10 Dec 2026) ────────────────────────────────────────────────
const LDP = (function(){
  const a = script.indexOf('var LD_FRAME'), b = script.indexOf("var LD = { j:null");
  return new Function(grab('function commas(') + '\n' + grab('const FLEET') + '\n' + grab('const FREIGHT') + '\n' + script.slice(a, b) + '\nreturn { ldAisle, ldFit, ldCorners, ldSeats, ldOrder, ldPax, ldWeights, ldDraw, ldHalf, LD_TYPE, LD_FRAME, FLEET };')();
})();
const LT = ['A321', 'XLR', 'A330', 'Q400'];
check('load: every cabin has exactly the seats of the fleet table', LT.map(function(t){ return LDP.ldSeats(t).length; }), LT.map(function(t){ return LDP.FLEET[t].cap; }));
check('load: no seat twice, none outside the fuselage, none on top of another', LT.map(function(t){
  const s = LDP.ldSeats(t), F = LDP.LD_FRAME[LDP.LD_TYPE[t].frame], ids = new Set(s.map(function(q){ return q[0] + q[1]; }));
  const out = s.filter(function(q){ return Math.abs(q[3]) + .2 > LDP.ldHalf(F, q[2]); }).length;
  let hit = 0; s.forEach(function(a, i){ s.slice(i + 1).forEach(function(b){ if (Math.abs(a[2] - b[2]) < .5 && Math.abs(a[3] - b[3]) < .42) hit++; }); });
  return [ids.size === s.length, out, hit]; }), LT.map(function(){ return [true, 0, 0]; }));
check('load: fill order is a permutation, the same for the same release', LT.map(function(t){ const n = LDP.FLEET[t].cap, o = LDP.ldOrder(n, 1796942000000); return new Set(o).size === n && Math.min.apply(0, o) === 0 && Math.max.apply(0, o) === n - 1 && String(o) === String(LDP.ldOrder(n, 1796942000000)); }), [true, true, true, true]);
check('load: the drawing has one mark per seat', LT.map(function(t){ return (LDP.ldDraw(t, 470, 430, true).html.match(/class="ld-s"/g) || []).length; }), LT.map(function(t){ return LDP.FLEET[t].cap; }));
{
  const R = { acKey:'A321', pax:147, freight:600, payload:15300, stamp:1 };
  const slm = function(o){ return Object.assign({ total:147, done:0, boarding:0, deboarding:0, boarded:0, deboarded:0, actual:0 }, o); };
  const j = function(o){ return Object.assign({ ok:true, icao:'A321', stations:[-500, 0, 0, 0, 0], fuel:[0, 5000, 5000], gross:60000, cgM:.1, cgMac:25, max:100956, slm:null, toliss:null }, o); };
  const p = function(o, r, t){ const x = LDP.ldPax(o, t || 'A321', r === undefined ? R : r); return [x.live, x.on, x.about, x.phase]; };
  check('load: X-Plane closed', p({ ok:false, state:'not_running' }), [false, 0, false, 'X-Plane is not running']);
  check('load: another aircraft loaded is never shown as aboard', p(j({ icao:'B738', toliss:{ pax:150 } })), [false, 0, false, 'X-Plane has B738 loaded']);
  check('load: boarding counts up', p(j({ slm:slm({ boarding:1, done:96 }) })), [true, 96, false, 'Boarding']);
  check('load: boarded = the dispatched passengers', p(j({ slm:slm({ boarded:1, done:147, actual:147 }) })), [true, 147, false, 'Boarding complete']);
  check('load: deboarding counts down', p(j({ slm:slm({ deboarding:1, boarded:1, done:40 }) })), [true, 107, false, 'Deboarding']);
  check('load: deboarded and empty', p(j({ slm:slm({ boarded:1, deboarded:1, done:147 }), toliss:{ pax:0 } })), [true, 0, false, 'Deboarded']);
  check('load: no SimLoad, the ToLiss number', p(j({ toliss:{ pax:150 } })), [true, 150, false, 'From the ToLiss']);
  check('load: SimLoad set up but not boarding yet: nobody aboard, though the ToLiss holds the weights (11 Dec 2026)', p(j({ ground:true, slm:slm({ total:144 }), toliss:{ pax:144 } })), [true, 0, false, 'Waiting for boarding']);
  check('load: the same in flight (a reloaded SimLoad): the ToLiss number', p(j({ ground:false, slm:slm({ total:144 }), toliss:{ pax:144 } })), [true, 144, false, 'From the ToLiss']);
  check('load: ToLiss chosen in Settings: its number, whatever SimLoad says', LDP.ldPax(j({ ground:true, slm:slm({ total:144 }), toliss:{ pax:144 } }), 'A321', R, 'toliss').on, 144);
  check('load: never more than the seats', p(j({ toliss:{ pax:500 } }))[1], 196);
  check('load: a SimLoad count that differs from the release is said', LDP.ldPax(j({ slm:slm({ total:150, boarding:1, done:3 }) }), 'A321', R).why, 'SimLoad 150, release 147');
  const q = { acKey:'Q400', pax:66, freight:600, stamp:1 };
  check('load: Dash 8 from its payload less the freight, marked about', p(j({ icao:'DH8D', stations:[3300, 3414] }), q, 'Q400'), [true, 60, true, 'Estimated from payload']);
  check('load: Dash 8 never above the booked number', p(j({ icao:'DH8D', stations:[4000, 4400] }), q, 'Q400')[1], 66);
  check('load: A330 from its cabin stations only', p(j({ icao:'A333', stations:[6000, 9000, 8000, 3000, 4000, 0] }), { pax:230, freight:7000, stamp:1 }, 'A330'), [true, 230, true, 'Estimated from payload']);
  const W = LDP.ldWeights(j({ stations:[-500, 6200, 3400, 300, 300] }), 'A321', R, true);
  check('load: payload leaves out the empty-weight correction; zero fuel = gross - fuel', W.rows.map(function(r){ return r[1]; }), ['10,200 kg', '50,000 kg', '10,000 kg', '60,000 kg', '100,956 kg']);
  check('load: CG in and out of the aircraft file limits; none claimed for the Dash 8', [W.cg.out, LDP.ldWeights(j({ cgM:.9 }), 'A321', R, true).cg.out, LDP.ldWeights(j({ cgM:9 }), 'Q400', q, true).cg.out], [false, true, false]);
  check('load: the aircraft never touches the corner texts or the panel edge, at every panel size the page has', LT.map(function(x){ let bad = 0; for (let w = 334; w <= 900; w += 19) for (let h = w < 440 ? 440 : 312; h <= 900; h += 29){ const f = LDP.ldFit(x, w, h, LDP.ldCorners(x)); if (!f.clear || f.k * 44 < 100) bad++; } return bad; }), [0, 0, 0, 0]);
  check('load: row numbers stand clear of every seat', LT.map(function(x){ return LDP.ldSeats(x).filter(function(q){ return Math.abs(q[3] - LDP.ldAisle(x, q[0])) < .4; }).length; }), [0, 0, 0, 0]);
  check('texts taken out: option counts, Volanta sync line, OUT hint, load title and status square', [/secMeta|retMeta/, /not in Volanta' \+/, /OUT logs when/, /ldDot/, /acVolShow/].map(function(r){ return r.test(page); }), [false, false, false, false, false]);
  check('settings holds company messages and the Hoppie logon, once each; order clock, settings, text size', [/id="ofpPop"[\s\S]*id="acSw"[\s\S]*id="acKeySave"[\s\S]*<\/header>/.test(page), (page.match(/id="acSw"/g) || []).length, (page.match(/id="acKey"/g) || []).length, page.indexOf('id="clock"') < page.indexOf('id="ofpChip"') && page.indexOf('id="ofpPop"') < page.indexOf('id="tsDown"')], [true, 1, 1, true]);
  { const wait = j({ ground:true, stations:[-500, 7200, 7200, 400, 600], slm:slm({ total:144, cargo:1000, cargoFrac:0 }) });
    const st = function(o){ return LDP.ldWeights(o, 'A321', R, true).st.map(function(x){ return [x.name, x.text || x.kg]; }); };
    check('load: before SimLoad loads, cabin and holds are waiting, with its planned cargo (11 Dec 2026)', st(wait),
      [['Cabin fwd', 0], ['Cabin aft', 0], ['Hold fwd', 0], ['Hold aft', 0], ['Cargo planned', '1,000 kg'], ['Cargo', 'waiting for loading']]);
    check('load: while SimLoad loads, the holds from X-Plane and its progress', st(j({ ground:true, stations:[-500, 0, 0, 160, 240], slm:slm({ total:144, boarding:1, cargo:1000, cargoFrac:.4 }) })),
      [['Cabin fwd', 0], ['Cabin aft', 0], ['Hold fwd', 160], ['Hold aft', 240], ['Cargo planned', '1,000 kg'], ['Cargo', '40% loaded']]);
    check('load: cargo loaded, boarding not started: the holds count', st(j({ ground:true, stations:[-500, 0, 0, 400, 600], slm:slm({ total:144, cargo:1000, cargoFrac:1 }) })).slice(2),
      [['Hold fwd', 400], ['Hold aft', 600], ['Cargo planned', '1,000 kg'], ['Cargo', 'loaded']]);
    check('load: no SimLoad: X-Plane weights as before', st(j({ ground:true, stations:[-500, 7200, 7200, 400, 600] })), [['Cabin fwd', 7200], ['Cabin aft', 7200], ['Hold fwd', 400], ['Hold aft', 600]]);
    check('load: in flight: X-Plane weights', st(j({ ground:false, stations:[-500, 7200, 7200, 400, 600], slm:slm({ total:144, cargo:1000, cargoFrac:0 }) })).slice(0, 4), [['Cabin fwd', 7200], ['Cabin aft', 7200], ['Hold fwd', 400], ['Hold aft', 600]]);
    check('load: the weight totals stay what X-Plane really flies with', LDP.ldWeights(wait, 'A321', R, true).rows[0], ['Payload', '15,400 kg']); }
  check('load: planned figures before X-Plane is there', LDP.ldWeights({}, 'A321', R, false).rows, [['Planned payload', '15,300 kg'], ['Passengers', '14,700 kg'], ['Freight', '600 kg']]);
}
check('map column: header not sticky inside the non-scrolling shell', /html\.tm-wide \.topbar\{position:relative;top:auto\}/.test(page), true);
const GS = load(['function tmTurnKind(', 'function tmBearing(', 'function tmPointAt(', 'function tmNamedEdges(', 'function tmClearanceNames(', 'function tmLegName(', 'function tmSegDist(', 'function tmRouteSteps('], '');
const proj0 = { fwd:function(lat, lon){ return [lon * 100000, lat * 100000]; } };
const gsteps = GS.tmRouteSteps({ gate:'GATE 30', wpts:[{ lat:0, lon:0 }, { lat:0.001, lon:0 }] }, null, proj0).steps;
check('taxi map: X-Plane gate "GATE 30" reads "Gate 30" (no double word)', gsteps[gsteps.length - 1].text, 'Gate 30');
// ── X-Plane settings round (10 Dec 2026, evening) ──
{
  const W = "var COORD = {}, acState = {}, ffState = {}, FF_LOCAL = true; var tgD = Math.PI / 180;";
  const Q = load(['function digAny(', 'function dig(', 'function ofpRoute(', 'function ofpLoad(', 'function ofpTrim(', 'function loadFrom(', 'function rtPick(', 'function rtSwap(', 'function rtAtc(', 'function rtFix(',
                  'function acThisFlight(', 'var AC_NOLINK', 'function acLineOf(', 'function xsRows(', 'function xsPlug(', 'function flownKind(', 'const esc'], W);
  check('ofp load: kilograms, pounds, unit not said', [Q.ofpLoad({ params:{ units:'kgs' }, weights:{ pax_count:'147', freight_added:'600' } }), Q.ofpLoad({ params:{ units:'lbs' }, weights:{ pax_count:'147', freight_added:'1000' } }), Q.ofpLoad({ weights:{ pax_count:'147', freight_added:'1000' } }), Q.ofpLoad({})],
        [{ pax:147, kg:600 }, { pax:147, kg:454 }, { pax:147, kg:null }, { pax:null, kg:null }]);
  const R = { pax:150, freight:600 }, o = { load:{ pax:140, kg:900 } };
  const c1 = Q.loadFrom(R, o, 'ofp', false, 190);
  check('release takes the OFP load', c1, { pax:140, freight:900, deskLoad:{ pax:150, freight:600 }, loadSrc:'OFP' });
  const R2 = Object.assign({}, R, c1);
  check('... once; not after OUT; more passengers than seats is refused', [Q.loadFrom(R2, o, 'ofp', false, 190), Q.loadFrom(R, o, 'ofp', true, 190), Q.loadFrom(R, { load:{ pax:400, kg:1 } }, 'ofp', false, 190)], [null, null, null]);
  check('"The release" brings the desk numbers back', [Q.loadFrom(R2, o, 'release', false, 190).pax, Q.loadFrom(R2, o, 'release', false, 190).freight], [150, 600]);
  const S = { ofp:[[1, 1, 'A']], fms:[[2, 2, 'B']], atc:[[3, 3, 'C']] }, pick = function(s, x){ return Q.rtPick(s, x).src; };
  check('route source: automatic order, the chosen one first, the others step in', [pick('auto', S), pick('auto', { ofp:null, fms:S.fms, atc:S.atc }), pick('auto', { atc:S.atc }), pick('atc', S), pick('fms', { ofp:S.ofp, fms:[] }), pick('auto', {})], ['ofp', 'fms', 'atc', 'atc', 'ofp', 'direct']);
  check('ATC log from before the release is not used', [Q.rtAtc({ stamp:2e12 }, { atc:{ at:1e9, pts:[['X', 1, 2]] } }), Q.rtAtc({ stamp:2e12 }, { atc:{ at:2e9 + 5, pts:[['X', 1, 2]] } })], [null, [[1, 2, 'X']]]);
  check('names drawn: waypoints only', ['ABQ', 'TOC', 'TOD', 'CYYZ', ''].map(function(n){ return !!Q.rtFix(n, 'KPHX', 'CYYZ'); }), [true, false, false, false, false]);
  const legs = {}; for (let i = 0; i < 6; i++) legs['L' + i] = { keptAt:i };
  check('OFPs kept: the newest four', Object.keys(Q.ofpTrim(legs, 4)).sort(), ['L2', 'L3', 'L4', 'L5']);
  const M = [{ rel:'R1', id:1 }, { rel:'R2', id:2 }, { id:3 }];
  check('messages: the open flight only; none open: none', [Q.acThisFlight(M, 'R2').map(function(m){ return m.id; }), Q.acThisFlight(M, null), /var AC_THIS_FLIGHT_ONLY = true;/.test(page)], [[2], [], true]);
  const L = function(s){ return Q.acLineOf(s, true).txt.replace(/<[^>]+>/g, ''); }, on = { flight:'R', simUp:true, configured:true, features:{} };
  check('message line: Dash 8, no code, sending off', [L(Object.assign({}, on, { ac:'DH8D', desk:true, deskWhy:'aircraft' })), L(Object.assign({}, on, { desk:true, deskWhy:'logon' })), L(Object.assign({}, on, { desk:true, deskWhy:'off' }))],
        ["Shown on this page only · the Dash 8's FMS has no company datalink", 'Shown on this page only · no Hoppie logon code yet (Settings)', 'Shown on this page only · sending to the MCDU is off (Settings)']);
  check('message line: online', L(Object.assign({}, on, { ac:'A321', callsign:'ACA1', online:true })), 'Datalink connected · ACA1 online');
  const row = function(s, v, k){ return Q.xsRows(Object.assign({ plugins:{}, dirOk:true, dir:'D', fmsDir:true, atcLog:true, port:8086 }, s), v || {}).filter(function(q){ return q[0] === k; })[0].slice(1); };
  check('settings: plain X-Plane', [row({ state:'connected', version:'12.4.0', icao:'A333', toliss:null }, {}, 'X-Plane'), row({ state:'connected', toliss:null }, {}, 'Passengers'), row({ state:'connected', toliss:null }, {}, 'Stand'), row({ state:'connected', toliss:null }, {}, 'Callsign')],
        [['Connected, 12.4.0, A333 loaded', 'ok'], ['Payload weight in X-Plane', ''], ['Airport data', ''], ['The release', '']]);
  const pf = function(f, k, st){ return row({ state:st || 'not_running', pluginFile:f, link:k || {} }, {}, 'Plugin'); }, up = { connected:true, fresh:true, on:true, ver:'1.0.0' };
  check('settings: the plugin', [pf('absent'), pf('ok'), pf('ok', up, 'connected'), pf('old', up, 'connected')[0], pf('ok', { on:true }, 'connected')[0], pf('ok', { on:false }, 'connected')[0], pf('none')[0]],
        [['Not installed', ''], ['Installed', ''], ['Connected, version 1.0.0', 'ok'], 'Connected, version 1.0.0. A newer one is ready', 'Installed, not connected. Restart X-Plane once', 'Installed, switched off here', 'Missing from the Dispatcher folder']);
  check('settings: landing rate, navigation data, weather', [row({ pluginFile:'ok' }, {}, 'Landing rate')[0], row({ pluginFile:'absent' }, {}, 'Landing rate')[0], row({ plugins:{ landing:true, fwl:true } }, {}, 'Landing rate')[0], row({ airac:{ cycle:'2612', custom:true } }, {}, 'Navigation data')[0], row({ weather:0, state:'connected' }, {}, 'Weather')[0], row({ weather:1 }, {}, 'Weather')[0]],
        ['Plugin', 'Not recorded: install the plugin', 'FlyWithLua script', 'AIRAC 2612', 'Preset in X-Plane, not the real weather', 'Real weather']);
  check('settings: a chosen plugin that is not there is said in red', [row({ state:'connected' }, { paxSrc:'slm' }, 'Passengers'), row({ state:'connected' }, { gateSrc:'tg' }, 'Stand'), row({ state:'blocked' }, {}, 'X-Plane')[1]], [['SimLoad Manager is not installed', 'bad'], ['Traffic Global is not installed', 'bad'], 'bad']);
  check('logbook: Dash 8 and XLR are counted', ['A321-200', 'A321XLR', 'A330-300', 'Q400', 'Dash 8 Q400', 'B77W'].map(function(a){ return Q.flownKind({ ac:a }); }), ['A321', 'A321', 'A330', 'Q400', 'Q400', null]);
  /* every switch and choice on the page exists on the server, and the other way round */
  const srv = fs.readFileSync(path.join(__dirname, '..', 'acars.py'), 'utf8'), lnk = fs.readFileSync(path.join(__dirname, '..', 'xplink.py'), 'utf8');
  const fb = srv.slice(srv.indexOf('FEATURES = {'), srv.indexOf('# taxiMap')), keys = (fb.match(/"(\w+)": (?:True|False)/g) || []).map(function(k){ return k.split('"')[1]; }).sort();
  check('settings: one switch for every feature', Array.from(page.matchAll(/type="checkbox" data-k="(\w+)"/g)).map(function(m){ return m[1]; }).sort(), keys);
  const cb = lnk.slice(lnk.indexOf('CHOICES = {'), lnk.indexOf('\n}', lnk.indexOf('CHOICES = {'))), ch = {};
  Array.from(cb.matchAll(/"(\w+)": \(([^)]*)\)/g)).forEach(function(m){ ch[m[1]] = (m[2].match(/"(\w+)"/g) || []).map(function(x){ return x.slice(1, -1); }).sort(); });
  const pg = {}; Array.from(page.matchAll(/<select data-s="(\w+)">(.*?)<\/select>/g)).forEach(function(m){ pg[m[1]] = Array.from(m[2].matchAll(/value="(\w+)"/g)).map(function(x){ return x[1]; }).sort(); });
  check('settings: the same choices as the server', Object.keys(ch).sort().map(function(k){ return [k, pg[k]]; }), Object.keys(ch).sort().map(function(k){ return [k, ch[k]]; }));
  check('a failed fetch or paste keeps the loaded OFP', [/clearTimeout\(timer\);\s*paintOFP\(lastOFP\);/.test(page), /paintOFP\(lastOFP\); setDot\('err'\);/.test(page), (page.match(/paintOFP\(null\)/g) || []).length], [true, true, 4]);
}
syncTests().catch(function(e){ check('sync tests ran', String(e), 'no error'); }).then(function(){
console.log(passed + ' passed, ' + failed.length + ' failed' + (failed.length ? ': ' + JSON.stringify(failed) : ''));
console.log(failed.length ? 'FAILURES' : 'ALL PASS');
process.exit(failed.length ? 1 : 0);
});
