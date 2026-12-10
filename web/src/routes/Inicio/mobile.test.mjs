import assert from 'node:assert/strict';
import test from 'node:test';
import { AR, HOME, LIGHT, TV, setupRoute, skip } from '../harness.mjs';

// Início no celular (09/12/2026): aparelhos em blocos no topo, modos depois, câmera num cartão curto, sem lab nem filtros.
const home = HOME([LIGHT('quarto-luz', 'Luz do quarto', { power: true, brightness: 70 }), LIGHT('banheiro-luz', 'Luz do banheiro', { power: false }), AR({ power: null }), TV()]);
const render = (polls = {}) => { const t = setupRoute({ home, layout: 'mobile', polls }); return t.render(t.load(t.src('routes/Inicio/Inicio.jsx')).default); };

test('celular: blocos dos aparelhos vêm antes dos modos; luz acende no toque e tem atalho para brilho', { skip }, () => {
  const html = render();
  const tiles = html.indexOf('aria-label="Aparelhos"');
  assert.ok(tiles > 0 && tiles < html.indexOf('aria-label="Modos"'), 'aparelhos antes dos modos');
  assert.match(html, /aria-pressed="true" aria-label="Apagar luz do quarto"/);
  assert.match(html, /Acesa · 70%/);
  assert.match(html, /aria-label="Acender luz do banheiro"/);
  assert.match(html, /href="#\/luzes\/quarto-luz" aria-label="Brilho e cor: luz do quarto"/);
  assert.match(html, /href="#\/clima"[\s\S]*?Sem confirmação/, 'ar sem estado leva ao Clima e não inventa desligado');
});

test('celular: sem filtros, sem home lab e sem pessoas quando ninguém tem posição', { skip }, () => {
  const html = render({ '/api/location': { data: { people: [{ id: 'a', name: 'Ana' }], places: [] }, stale: false, at: 1, reload() {} } });
  assert.ok(!/aria-label="Mostrar aparelhos"/.test(html));
  assert.ok(!/aria-label="Home lab"/.test(html));
  assert.ok(!/aria-label="Pessoas"/.test(html));
  const located = render({ '/api/location': { data: { people: [{ id: 'a', name: 'Ana', last: { tst: Math.floor(Date.now() / 1000) } }], places: [] }, stale: false, at: 1, reload() {} } });
  assert.match(located, /aria-label="Pessoas"/);
});

test('celular: último movimento em linha, com câmera e "Novo"', { skip }, () => {
  const motion = { data: { events: [{ id: '1796850000-abcdef', camera: 'cam2', start: Math.floor(Date.now() / 1000) - 60, count: 3, photo: true }], unseenBy: { cam2: 1 } }, stale: false, at: 1, reload() {} };
  const html = render({ '/api/motion': motion });
  assert.match(html, /class="motion-row card" href="#\/cameras\/cam2"/);
  assert.match(html, /src="\/api\/motion\/1796850000-abcdef\.jpg"/);
  assert.match(html, /3 disparos/);
  assert.match(html, />Novo</);
});
