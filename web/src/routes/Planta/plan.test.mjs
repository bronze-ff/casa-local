import assert from 'node:assert/strict';
import { test } from 'node:test';
import { DEFAULT_ORDER, SLOTS, motionAges, roomsOf, swap, validOrder } from './plan.js';
import { diaryDays, diaryLines } from '../Inicio/diary.js';
import { actionKey, actionLabel, actionOf, sunriseEnd } from '../Central/central.js';

const LIGHT = { id: 'quarto-luz', kind: 'light', connection: 'online', state: { power: true, brightness: 50, colorHex: '#FF0000' } };
const quarto = (devices) => roomsOf(null, devices).find((r) => r.id === 'quarto');

test('planta: uma vaga por cômodo e linhas fechadas em 6 colunas', () => {
  assert.equal(SLOTS.length, DEFAULT_ORDER.length);
  assert.equal(new Set(DEFAULT_ORDER).size, DEFAULT_ORDER.length);
  let used = 0;
  for (const span of SLOTS) { used += span; assert.ok(used <= 6); used %= 6; }
  assert.equal(used, 0);
});

test('planta: trocar dois cômodos mexe só neles; ordem estragada volta para a original', () => {
  const next = swap(DEFAULT_ORDER, 'quarto', 'cam1');
  assert.equal(next[0], 'quarto');
  assert.equal(next[DEFAULT_ORDER.indexOf('quarto')], 'cam1');
  assert.deepEqual(swap(next, 'quarto', 'cam1'), DEFAULT_ORDER);
  for (const bad of [null, [], ['cam1'], DEFAULT_ORDER.map(() => 'cam1')]) assert.deepEqual(validOrder(bad), DEFAULT_ORDER);
});

test('planta: luz só conta como acesa com leitura; sem energia não vira "apagada"', () => {
  assert.equal(quarto([LIGHT]).lit, true);
  assert.match(quarto([LIGHT]).note, /acesa · 50%/);
  const cut = quarto([{ ...LIGHT, connection: 'offline' }]);
  assert.deepEqual([cut.lit, cut.reachable], [false, false]);
  assert.match(cut.note, /sem energia ou sem conexão/);
  assert.match(quarto([LIGHT, { id: 'ar', kind: 'climate', state: { power: true, temperature: 19 } }]).note, /ar em 19°/);
});

test('planta: movimento usa o relógio do DVR e fica com o mais recente de cada câmera', () => {
  const motion = { dvrOffset: 100, events: [{ camera: 'cam1', start: 0, end: 1000 }, { camera: 'cam1', start: 0, end: 500 }, { camera: 'cam2', start: 0, seen: 1090, end: null }, { camera: 'cam4', start: 0, seen: 100, end: null }] };
  assert.deepEqual(motionAges(motion, 1000), { cam1: 100, cam2: 0, cam4: 1000 });
  const rooms = roomsOf(null, [], [], motion, 1000);
  assert.equal(rooms.find((r) => r.id === 'cam2').active, true);
  assert.equal(rooms.find((r) => r.id === 'cam1').active, false);
  assert.equal(rooms.find((r) => r.id === 'cam1').note, 'há 2 min');
  assert.equal(rooms.find((r) => r.id === 'cam3').note, 'quieto na última hora');
});

test('diário: só conta o que foi medido, com a queda primeiro', () => {
  assert.deepEqual(diaryLines({ lights: {}, routines: [0, 0], outages: [], motion: { total: 0, cameras: {} }, ac: { hours: 0, cost: 0 } }), []);
  const lines = diaryLines({ lights: { 'quarto-luz': 125 }, routines: [2, 1], outages: [[0, 3600]], motion: { total: 3, cameras: { cam1: 1, cam2: 2 }, peakHour: 21 }, ac: { hours: 1.5, cost: 1.28 } }, { cam2: 'Calçada' });
  assert.deepEqual(lines.map(([icon]) => icon), ['bolt', 'cam', 'luz', 'snow', 'clock']);
  assert.match(lines[1][1], /3 movimentos.*Calçada \(2\).*21 h/);
  assert.match(lines[2][1], /2 h 5 min/);
  assert.match(lines[4][1], /3 rotinas rodaram, 1 com falha/);
});

test('diário: rótulos dos dias, inclusive na virada do mês', () => {
  assert.deepEqual(diaryDays({ today: '2027-01-01', days: [{ date: '2027-01-01' }, { date: '2026-12-31' }, { date: '2026-12-30' }] }).map((d) => d.label), ['Hoje', 'Ontem', '30/12']);
  assert.deepEqual(diaryDays(null), []);
});

test('despertar: vai e volta do formulário e mostra quando termina, passando da meia-noite', () => {
  const action = actionOf('despertar', null, { minutes: 20, brightness: 80 });
  assert.deepEqual(action, { type: 'sunrise', device: 'quarto-luz', minutes: 20, brightness: 80 });
  assert.equal(actionKey(action), 'despertar');
  assert.match(actionLabel(action, []), /20 min, até 80%/);
  assert.equal(sunriseEnd('23:50', 20), '00:10');
  assert.equal(sunriseEnd('', 20), null);
});
