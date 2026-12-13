// ACARS <-> Volanta sync (8 Dec 2026): tlxVolSync() from index.html on the real telex log shape.
const fs = require('fs'), path = require('path');
const html = fs.readFileSync(path.join(__dirname, '..', 'index.html'), 'utf8');
function grab(name){
  const i = html.indexOf('function ' + name + '(');
  if (i < 0) throw new Error('missing ' + name);
  let d = 0, j = html.indexOf('{', i);
  for (let k = j; k < html.length; k++){ if (html[k] === '{') d++; else if (html[k] === '}' && --d === 0) return html.slice(i, k + 1); }
}
const MONTHS = ['JAN','FEB','MAR','APR','MAY','JUN','JUL','AUG','SEP','OCT','NOV','DEC'];
const padZ = n => String(n).padStart(2, '0');
const VOL_AC = { A321:'A321-200', A333:'A330-300', A332:'A330-200', DH8D:'Q400' };
eval(['tlxGroups','tlxVolSync','flownTime','volHHMM','volMin','volEntry','flownVolSync'].map(grab).join(';') +
  ';globalThis.tlxGroups=tlxGroups;globalThis.tlxVolSync=tlxVolSync;globalThis.flownVolSync=flownVolSync;');
let pass = 0, fail = 0;
function check(name, got, want){
  const ok = JSON.stringify(got) === JSON.stringify(want);
  console.log((ok ? 'PASS ' : 'FAIL ') + name + ': ' + JSON.stringify(got) + (ok ? '' : '  (want ' + JSON.stringify(want) + ')'));
  ok ? pass++ : fail++;
}
const H = 3600;
function m(rel, fk, t, type){ return { id:rel + '-' + type + t, rel, flightKey:fk, created:t, sentAt:t, status:'sent', type, to:fk ? fk.split(' ')[0] : '', text:'' }; }
const msgs = [
  m('R1', 'ACAB57X MZBZ-CYUL', 100*H, 'RLS'),          // crashed attempt
  m('R2', 'ACAB57X MZBZ-CYUL', 104*H, 'REQ'),          // re-flight
  m('R2', 'ACAB57X MZBZ-CYUL', 107*H, 'GATE'),
  m('R3', 'ACAT41O CYYZ-CYOW', 60*H, 'RLS'),           // deleted in Volanta
  m('R4', 'ACAX79B CYYZ-MZBZ', 80*H, 'RLS'),
  m('R5', '', 50*H, 'RLS'),                            // test release, no flight
  m('R6', 'ACAN1 CYOW-CYYZ', 120*H, 'RLS'),            // after the last Volanta flight: not synced yet
  m('R7', 'ACOLD CYUL-CYYZ', 5*H, 'RLS'),              // before the list's window
];
const vol = { since:10*H, syncedAt:115*H, flights:[
  { cs:'ACAB57X', dep:'MZBZ', dest:'CYUL', off:105*H, on:109*H },
  { cs:'ACAX79B', dep:'CYYZ', dest:'MZBZ', off:81*H, on:85*H },
  { cs:'ACZZZ', dep:'CYUL', dest:'CYHZ', off:90*H, on:91*H, deleted:true } ]};
const g = tlxGroups(msgs, null, null);
let r = tlxVolSync(g, vol, null, null);
check('shown: re-flight, matched, not yet synced, older than the list', r.shown.map(x => x.rel).sort(), ['R2','R4','R6','R7']);
check('hidden: crashed attempt, deleted flight, test release', r.hidden.map(x => x.rel).sort(), ['R1','R3','R5']);
r = tlxVolSync(g, vol, 'R3', null);
check('the open flight is always shown', r.shown.map(x => x.rel).indexOf('R3') >= 0, true);
r = tlxVolSync(g, null, null, null);
check('no Volanta list: nothing hidden', [r.shown.length, r.hidden.length], [g.length, 0]);
r = tlxVolSync(g, { since:0, flights:[{ cs:'ACAB57X', dep:'MZBZ', dest:'CYUL', off:200*H, on:204*H }] }, null, null);
check('a block more than 24 h before off-block is not that flight', r.hidden.map(x => x.rel).indexOf('R2') >= 0, true);
r = tlxVolSync(tlxGroups([m('R9', '', 100*H, 'RLS')], null, null), { since:0, flights:[{ cs:'ACQ1', dep:'CYOW', dest:'CYYZ', off:100*H, on:101*H }] }, null,
  rel => rel === 'R9' ? { cs:'acq1', dep:'CYOW', dest:'CYYZ' } : null);
check('no flightKey: callsign and route from the logbook release', r.shown.map(x => x.rel), ['R9']);

/* ── logbook ── */
const D = Date.UTC(2026, 11, 3) / 1000;          // 3 Dec 2026 00:00Z
const vf = (id, cs, dep, dest, off, on, extra) => Object.assign({ id, cs, dep, dest, off, toff:off + 600, ldg:on - 300, on,
  blk:on - off, air:on - off - 900, plan:on - off + 60, lr:-250, type:'A321', reg:'A321', deleted:false }, extra || {});
const VOL = { flights:[
  vf('v1', 'ACAM51H', 'CYUL', 'CYHZ', D + 2*H, D + 4*H),
  vf('v2', 'ACAX79B', 'CYYZ', 'MZBZ', D + 80*H, D + 84*H),
  vf('v3', 'ACAB57X', 'MZBZ', 'CYUL', D + 100*H, D + 104*H),
  vf('v4', 'AC330X', 'CYYZ', 'CYVR', D - 300*H, D - 295*H, { type:'A333', lr:null }),
  vf('v5', 'ACDEL', 'CYUL', 'CYYZ', D + 50*H, D + 51*H, { deleted:true }) ]};
const relId = t => 'R' + Math.round(t * 1000);
const book = [
  { id:relId(D + 105*H), date:'2026-12-08', cs:'ACNEW', dep:'CYUL', dest:'CYOW', out:'05:00', 'in':'06:00', blockMin:60 },  // after Volanta's last flight
  { id:relId(D + 79*H), date:'2026-12-06', cs:'ACAX79B', dep:'CYYZ', dest:'MZBZ', out:'08:00', 'in':'12:00', blockMin:240, landingFpm:-455 },
  { id:relId(D + 20*H), date:'2026-12-03', cs:'ACAT41O', dep:'CYYZ', dest:'CYOW', out:'21:00', 'in':'22:00', blockMin:60, landingFpm:-720 }, // deleted in Volanta
  { id:relId(D + 1*H), date:'2026-12-03', cs:'ACAM51H', dep:'CYUL', dest:'CYHZ', out:'02:00', 'in':'04:00', blockMin:120, landingFpm:null },
  { id:'volanta-2026-11-24-2325-CYUL-KMIA', source:'volanta', date:'2026-11-24', depZ:'23:25', cs:'ACAM513M', dep:'CYUL', dest:'KMIA', blockMin:192, punctuality:'Delayed' },
  { id:'volanta-2026-11-20-2200-CYYZ-CYVR', source:'volanta', date:'2026-11-20', depZ:'22:00', cs:'AC330X', dep:'CYYZ', dest:'CYVR', blockMin:280, punctuality:'On Time' } ];
// AC330X CSV row: 22:00Z on 20 Nov is v4's on-block? v4 on = D-295h = 20 Nov 17:00Z -> 5 h off: must NOT match (3 h window)
let L = flownVolSync(book, VOL, []);
check('logbook: Dispatcher flights in Volanta stay as they are (their own times)', L.list.filter(e => /^R/.test(e.id)).map(e => [e.cs, e.out]),
  [['ACNEW', '05:00'], ['ACAX79B', '08:00'], ['ACAM51H', '02:00']]);
check('logbook: taken out = deleted in Volanta, missing from Volanta, CSV row with no flight within 3 h', L.out.map(e => e.cs).sort(), ['AC330X', 'ACAM513M', 'ACAT41O']);
check('logbook: Volanta flights with no entry are added; a deleted Volanta flight is not', L.list.filter(e => e.volantaId).map(e => e.volantaId).sort(), ['v3', 'v4']);
check('logbook: landing rate from Volanta only where Dispatcher has none', L.list.filter(e => /^R/.test(e.id)).map(e => [e.cs, e.landingFpm, e.landingSrc || '']),
  [['ACNEW', undefined, ''], ['ACAX79B', -455, ''], ['ACAM51H', -250, 'Volanta']]);
const v3 = L.list.find(e => e.volantaId === 'v3');
check('logbook: added entry carries Volanta real UTC OUT/OFF/ON/IN, block, air, plan', [v3.date, v3.out, v3.off, v3.on, v3['in'], v3.blockMin, v3.airMin, v3.planMin, v3.ac],
  ['2026-12-07', '04:00', '04:10', '07:55', '08:00', 240, 225, 241, 'A321-200']);
check('logbook: newest first', L.list.map(e => e.date + ' ' + (e.depZ || e.out)), L.list.map(e => e.date + ' ' + (e.depZ || e.out)).slice().sort().reverse());
const L2 = flownVolSync(L.list, VOL, []);
check('logbook: a second run changes nothing', [L2.changed, L2.added, L2.updated, L2.out.length], [false, 0, 0, 0]);
const csv = [{ id:'volanta-2026-12-07-0800-MZBZ-CYUL', source:'volanta', date:'2026-12-07', depZ:'08:00', cs:'ACAB57X', dep:'MZBZ', dest:'CYUL', blockMin:225, punctuality:'Delayed' }];
L = flownVolSync(csv, VOL, []);
const re = L.list.find(e => e.volantaId === 'v3');
check('logbook: an old CSV row (time = on-block) is rebuilt from Volanta and keeps its punctuality', [re && re.id, re && re.out, re && re.punctuality, L.out.length], ['volanta-v3', '04:00', 'Delayed', 0]);
L = flownVolSync([], VOL, [{ id:'volanta-v3', volantaId:'v3', cs:'ACAB57X', dep:'MZBZ', dest:'CYUL', removedBy:'user' }]);
check('logbook: a flight removed by hand is not brought back', L.list.map(e => e.volantaId).indexOf('v3'), -1);
L = flownVolSync([], VOL, [{ id:'volanta-v3', volantaId:'v3', cs:'ACAB57X', dep:'MZBZ', dest:'CYUL', removedBy:'volanta' }]);
check('logbook: one the sync took out comes back when Volanta has it', L.list.map(e => e.volantaId).indexOf('v3') >= 0, true);
const dup = [volEntry(VOL.flights[2], null), { id:relId(D + 99*H), date:'2026-12-07', cs:'ACAB57X', dep:'MZBZ', dest:'CYUL', out:'04:00', 'in':'08:00', blockMin:240 }];
L = flownVolSync(dup, VOL, []);
check('logbook: Dispatcher closing a flight Volanta already gave: the Volanta copy goes, no duplicate',
  [L.list.filter(e => e.cs === 'ACAB57X').map(e => e.id), L.out.map(e => e.id)], [[relId(D + 99*H)], ['volanta-v3']]);
const early = { id:relId(D + 101*H), date:'2026-12-08', cs:'ACQ', dep:'CYUL', dest:'CYOW', out:'06:00', 'in':'07:00', blockMin:60, landingFpm:-200 };
L = flownVolSync([early], VOL, []);
check('logbook: released before Volanta\'s last flight, closed before the next sync: taken out for now', L.out.map(e => e.cs), ['ACQ']);
const VOL2 = { flights:VOL.flights.concat([vf('v6', 'ACQ', 'CYUL', 'CYOW', D + 106*H, D + 107*H)]) };
L = flownVolSync(L.list, VOL2, [Object.assign({}, early, { removedBy:'volanta', removedAt:1 })]);
check('logbook: ... and brought back as it was when Volanta has it (no Volanta copy)', [L.back, L.list.filter(e => e.cs === 'ACQ').map(e => [e.id, e.landingFpm, e.removedBy])],
  [[early.id], [[early.id, -200, undefined]]]);
L = flownVolSync(book, null, []);
check('logbook: no Volanta list: nothing changes', [L.changed, L.list === book], [false, true]);
console.log(pass + ' passed, ' + fail + ' failed'); console.log(fail ? 'FAILURES' : 'ALL PASS');
process.exit(fail ? 1 : 0);
