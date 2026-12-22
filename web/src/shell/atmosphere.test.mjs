import assert from 'node:assert/strict';
import { test } from 'node:test';
import { BLOBS, background, layers, litLamps, luminance, skyAt } from './atmosphere.js';

const rgb = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
const lamp = (id, state, extra = {}) => ({ id, kind: 'light', connection: 'online', state: { power: true, brightness: 100, colorHex: '#FFFFFF', ...state }, ...extra });

/** Cor final num ponto (x, y de 0 a 100), pela mesma conta do navegador: manchas elípticas que somem a 70% do raio. */
function colorAt(theme, spots, x, y) {
  const angle = ((theme === 'dark' ? 165 : 160) * Math.PI) / 180;
  const along = Math.max(0, Math.min(1, 0.5 + (((x - 50) / 100) * Math.sin(angle) - ((50 - y) / 100) * Math.cos(angle)) / (Math.abs(Math.sin(angle)) + Math.abs(Math.cos(angle)))));
  const stops = BLOBS[theme].base.map(rgb);
  const at = theme === 'dark' ? (along < 0.55 ? [0, along / 0.55] : [1, (along - 0.55) / 0.45]) : [0, along];
  let color = stops[at[0]].map((v, i) => v + (stops[at[0] + 1][i] - v) * at[1]);
  for (const { size, at: center, rgb: tint, alpha } of [...spots].reverse()) {
    const far = Math.hypot((x - center[0]) / size[0], (y - center[1]) / size[1]);
    const a = alpha * Math.max(0, 1 - far / 0.7);
    color = color.map((v, i) => v * (1 - a) + tint[i] * a);
  }
  return color;
}
const extreme = (theme, spots) => {
  const all = [];
  for (let x = 0; x <= 100; x += 5) for (let y = 0; y <= 100; y += 5) all.push(luminance(colorAt(theme, spots, x, y)));
  return theme === 'dark' ? Math.max(...all) : Math.min(...all);
};
const still = (theme) => BLOBS[theme].spots.map((s) => ({ ...s, rgb: rgb(s.limit) }));

test('em nenhuma hora nem com qualquer lâmpada o fundo fica pior para ler do que o fundo parado', () => {
  const sets = [[], ...['#FFFFFF', '#FFB86B', '#FF0000', '#0040FF', '#00FF60'].map((colorHex) => litLamps([lamp('a', { colorHex }), lamp('b', { colorHex })]))];
  const limits = { dark: extreme('dark', still('dark')), light: extreme('light', still('light')) };
  for (let minutes = 0; minutes < 1440; minutes += 30) {
    for (const lamps of sets) {
      for (const weather of lamps.length ? ['storm'] : [null, 'partly', 'cloudy', 'fog', 'rain', 'storm', 'snow']) {
        assert.ok(extreme('dark', layers('dark', minutes, lamps, weather)) <= limits.dark * 1.01, `escuro ${minutes} ${weather}`);
        assert.ok(extreme('light', layers('light', minutes, lamps, weather)) >= limits.light * 0.99, `claro ${minutes} ${weather}`);
      }
    }
  }
});

test('a hora muda o tom: madrugada é azul, pôr do sol é quente, e meia-noite emenda sem salto', () => {
  const [night] = skyAt(60);
  const [dusk] = skyAt(1100);
  assert.ok(night[2] > night[0], 'madrugada azul');
  assert.ok(dusk[0] > dusk[2], 'pôr do sol quente');
  assert.deepEqual(skyAt(1439), skyAt(0));
  assert.deepEqual(skyAt(1440), skyAt(0));
});

test('o tempo muda o tom, e sem previsão (ou tipo desconhecido) fica só a hora', () => {
  const plain = background('dark', 780, []);
  assert.equal(background('dark', 780, [], undefined), plain);
  assert.equal(background('dark', 780, [], 'granizo'), plain);
  assert.equal(background('dark', 780, [], 'clear'), plain);
  const seen = ['partly', 'cloudy', 'fog', 'rain', 'storm', 'snow'].map((kind) => background('dark', 780, [], kind));
  assert.equal(new Set([plain, ...seen]).size, 7);
  const [rain] = layers('dark', 1000, [], 'rain');
  assert.ok(rain.rgb[2] > rain.rgb[0], 'chuva azulada mesmo no fim de tarde');
});

test('muda no máximo a cada 10 minutos', () => {
  assert.equal(background('dark', 600, []), background('dark', 609, []));
  assert.notEqual(background('dark', 600, []), background('dark', 610, []));
});

test('só lâmpada comprovadamente acesa brilha: apagada, sem energia ou sem leitura não entram', () => {
  assert.equal(litLamps([lamp('a', { power: false }), lamp('b', { power: null }), lamp('c', {}, { connection: 'offline' }), lamp('d', {}, { connection: 'off' }), { id: 'tv', kind: 'tv', connection: 'online', state: { power: true } }]).length, 0);
  assert.deepEqual(litLamps(undefined), []);
});

test('o brilho segue a cor e a intensidade, e cada lâmpada fica sempre no mesmo canto', () => {
  const both = litLamps([lamp('a', { colorHex: '#FF0000', brightness: 10 }), lamp('b', { brightness: 100 })]);
  assert.deepEqual(both[0].rgb, [255, 0, 0]);
  assert.ok(both[0].strength < both[1].strength);
  const [alone] = litLamps([lamp('a', { power: false }), lamp('b', {})]);
  assert.deepEqual(alone.at, both[1].at);
});

test('cor ausente ou inválida não quebra o fundo', () => {
  const css = background('dark', 600, litLamps([lamp('a', { colorHex: null, brightness: null })]));
  assert.doesNotMatch(css, /NaN|undefined/);
});
