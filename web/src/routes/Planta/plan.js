// Esquema da casa (sem React): quais cômodos existem, em que vaga cada um fica e o que está acontecendo nele agora.
// As vagas têm tamanho fixo (colunas de 6); arrumar a planta é só trocar dois cômodos de vaga.

/** Vagas na ordem da tela, de cima (rua) para baixo (fundos). */
export const SLOTS = [3, 3, 3, 3, 2, 2, 2, 2, 2, 2, 2, 2, 2, 3, 3, 3, 3];
/** Arrumação inicial: um palpite pelos nomes das câmeras. O dono corrige em "Arrumar". */
export const DEFAULT_ORDER = ['cam1', 'cam8', 'cam2', 'cam3', 'cam4', 'cam9', 'cam6', 'cam11', 'cam5', 'cam7', 'cam14', 'cam15', 'cam13', 'quarto', 'banheiro', 'cam12', 'cam16'];
const ROOMS = { quarto: { name: 'Quarto', light: 'quarto-luz' }, banheiro: { name: 'Banheiro', light: 'banheiro-luz' } };
const INSIDE = new Set(['quarto', 'banheiro', 'cam14', 'cam15', 'cam16', 'cam13']);
export const ACTIVE_SECONDS = 45;
const OPEN_SECONDS = 300; // evento sem fim e sem disparo há mais que isto já acabou (mesma regra do servidor)

export const validOrder = (order) => (Array.isArray(order) && order.length === DEFAULT_ORDER.length && DEFAULT_ORDER.every((id) => order.includes(id)) ? order : DEFAULT_ORDER);

export function swap(order, a, b) {
  const next = [...order];
  const [i, j] = [next.indexOf(a), next.indexOf(b)];
  if (i < 0 || j < 0) return next;
  [next[i], next[j]] = [b, a];
  return next;
}

/** Último movimento por câmera: segundos desde então, no relógio do DVR. Em andamento conta como agora. */
export function motionAges(motion, now = Date.now() / 1000) {
  const ages = {};
  for (const e of motion?.events || []) {
    const clock = now + (motion.dvrOffset || 0);
    const quiet = clock - (e.seen ?? clock);
    const age = e.end != null ? Math.max(0, clock - e.end) : quiet > OPEN_SECONDS ? quiet : 0;
    if (ages[e.camera] === undefined || age < ages[e.camera]) ages[e.camera] = age;
  }
  return ages;
}

const ago = (s) => (s < ACTIVE_SECONDS ? 'movimento agora' : `há ${Math.max(1, Math.round(s / 60))} min`);

/** Cômodos prontos para desenhar, na ordem das vagas. */
export function roomsOf(order, devices = [], cameras = [], motion = null, now) {
  const ages = motionAges(motion, now);
  return validOrder(order).map((id, i) => {
    const base = { id, span: SLOTS[i], inside: INSIDE.has(id) };
    if (!ROOMS[id]) {
      const age = ages[id];
      return { ...base, kind: 'camera', name: cameras.find((c) => c.id === id)?.name ?? 'Câmera', active: age !== undefined && age < ACTIVE_SECONDS, note: !motion ? '' : age === undefined ? 'quieto na última hora' : ago(age) };
    }
    const light = devices.find((d) => d.id === ROOMS[id].light);
    const reachable = light && light.connection !== 'offline' && light.state?.power != null;
    const lit = !!reachable && light.state.power === true;
    const climate = id === 'quarto' ? devices.find((d) => d.kind === 'climate') : null;
    const air = climate?.state?.power === true ? ` · ar em ${climate.state.temperature ?? '—'}°` : '';
    return { ...base, kind: 'room', name: ROOMS[id].name, light, lit, reachable: !!reachable, colour: lit ? light.state.colorHex : null, glow: lit ? 0.35 + 0.65 * ((light.state.brightness ?? 100) / 100) : 0,
      note: `${!light ? 'sem lâmpada' : !reachable ? 'luz sem energia ou sem conexão' : lit ? `luz acesa · ${light.state.brightness ?? '—'}%` : 'luz apagada'}${air}` };
  });
}
