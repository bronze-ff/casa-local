// Fundo vivo (parte pura, testável no Node): a hora dá o tom das três manchas do fundo e cada lâmpada acesa soma um brilho.
// Regra de leitura: só o TOM muda. A claridade de cada mancha nunca passa da mancha cinza equivalente de --page (theme.css),
// então o texto continua tão legível quanto no fundo parado. Conferido ponto a ponto em atmosphere.test.mjs.

/** Minuto do dia -> tom das manchas [alto à esquerda, alto à direita, embaixo]. Entre duas linhas, mistura. */
const SKY = [
  [0, ['#4A5688', '#3E4A78', '#39406A']],      // madrugada: azul fundo
  [300, ['#4F5A8C', '#54527F', '#3C4470']],
  [380, ['#C78F78', '#B47F98', '#6E7BA0']],    // amanhecer: pêssego e rosa
  [540, ['#8FB0C4', '#CDB98F', '#7F98A6']],    // manhã: azul claro e sol
  [780, ['#9DB4B8', '#C7BA98', '#8B9C9C']],    // meio do dia: quase neutro
  [990, ['#C0A877', '#CB9C64', '#93877A']],    // tarde: dourado
  [1100, ['#D0824F', '#BC6468', '#6F5A86']],   // pôr do sol
  [1200, ['#6E5F9E', '#8E5F7C', '#474F84']],   // anoitecer: violeta
  [1320, ['#4A5688', '#3E4A78', '#39406A']],
  [1440, ['#4A5688', '#3E4A78', '#39406A']],
];

/** Mesmas posições e forças das manchas de --page. `limit` é o cinza que cada uma substitui. */
export const BLOBS = {
  dark: {
    base: ['#4A4A48', '#343433', '#2A2A29'], gradient: 'linear-gradient(165deg, #4A4A48 0%, #343433 55%, #2A2A29 100%)',
    spots: [
      { size: [55, 45], at: [22, 8], alpha: 0.55, limit: '#8C8A84' },
      { size: [45, 40], at: [88, 18], alpha: 0.45, limit: '#787064' },
      { size: [70, 55], at: [60, 100], alpha: 0.6, limit: '#62625E' },
    ],
  },
  light: {
    base: ['#EDEDEA', '#DCDCD8'], gradient: 'linear-gradient(160deg, #EDEDEA 0%, #DCDCD8 100%)',
    spots: [
      { size: [60, 50], at: [18, 12], alpha: 0.85, limit: '#E9E9E6' },
      { size: [50, 45], at: [85, 20], alpha: 0.55, limit: '#D6CDC0' },
      { size: [70, 60], at: [70, 95], alpha: 0.65, limit: '#BEBEB8' },
    ],
  },
};
const LAMP_SPOTS = [[6, 84], [97, 72], [50, 100]];
const LAMP_LIMIT = { dark: '#62625E', light: '#D2D2CC' }; // no claro, soma-se à mancha de baixo: precisa ser mais clara que ela
const WARM = '#FFC98A'; // lâmpada em branco: o brilho aparece quente, como na tela Luzes

const channels = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
const toLinear = (v) => (v / 255 <= 0.04045 ? v / 255 / 12.92 : ((v / 255 + 0.055) / 1.055) ** 2.4);
const toByte = (v) => Math.round(255 * (v <= 0.0031308 ? v * 12.92 : 1.055 * v ** (1 / 2.4) - 0.055));
export const luminance = (rgb) => { const [r, g, b] = rgb.map(toLinear); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
const mix = (a, b, t) => a.map((v, i) => Math.round(v + (b[i] - v) * t));

/** Leva a cor à claridade do cinza que ela substitui: escurecendo (tema escuro) ou clareando para o branco (tema claro). */
function match(rgb, limit, theme) {
  const target = luminance(channels(limit));
  const own = luminance(rgb);
  if (theme === 'dark') return own <= target ? rgb : rgb.map((v) => Math.floor(toByte(toLinear(v) * (target / own)) * 0.995));
  if (own >= target) return rgb;
  let low = 0; let high = 1;
  for (let i = 0; i < 20; i += 1) { const half = (low + high) / 2; if (luminance(mix(rgb, [255, 255, 255], half)) < target) low = half; else high = half; }
  return mix(rgb, [255, 255, 255], high);
}

/** Tempo lá fora: puxa os tons da hora para o cinza da nuvem, o azul da chuva ou o roxo do temporal. Parado, sem gotas nem raios. */
const WEATHER = { partly: ['#A9B0B4', 0.2], cloudy: ['#90979B', 0.6], fog: ['#A9ABAA', 0.7], rain: ['#5F7F9E', 0.72], storm: ['#5B5488', 0.8], snow: ['#B9C6D2', 0.7] };

/** Tons da hora, em passos de 10 min (o fundo não muda a cada segundo). */
export function skyAt(minutes) {
  const at = Math.floor((((minutes % 1440) + 1440) % 1440) / 10) * 10;
  const next = SKY.findIndex(([when]) => when > at);
  const [from, a] = SKY[next - 1];
  const [to, b] = SKY[next];
  return a.map((hex, i) => mix(channels(hex), channels(b[i]), (at - from) / (to - from)));
}

/** Lâmpadas que estão acesas DE VERDADE: aparelho respondendo e power confirmado. Sem leitura não há brilho. */
export function litLamps(devices) {
  return (devices || [])
    .filter((d) => d.kind === 'light')
    .map((d, index) => ({ d, index }))
    .filter(({ d }) => (d.connection === 'online' || d.connection === 'preview') && d.state?.power === true)
    .slice(0, LAMP_SPOTS.length)
    .map(({ d, index }) => {
      const rgb = /^#[0-9a-f]{6}$/i.test(d.state.colorHex || '') ? channels(d.state.colorHex) : channels(WARM);
      const white = Math.max(...rgb) - Math.min(...rgb) < 24;
      const level = Number.isFinite(d.state.brightness) ? Math.max(0, Math.min(100, d.state.brightness)) : 100;
      return { rgb: white ? channels(WARM) : rgb, strength: Math.round((0.35 + 0.65 * (level / 100)) * 20) / 20, at: LAMP_SPOTS[index % LAMP_SPOTS.length] };
    });
}

/** Camadas do fundo, da de cima para a de baixo: { size, at, rgb, alpha }. */
export function layers(theme, minutes, lamps = [], weather = null) {
  const { spots } = BLOBS[theme];
  const [cloud, strength] = WEATHER[weather] ?? ['#000000', 0];
  const sky = skyAt(minutes).map((rgb) => mix(rgb, channels(cloud), strength));
  const glow = lamps.map((lamp) => ({ size: [42, 46], at: lamp.at, rgb: match(lamp.rgb, LAMP_LIMIT[theme], theme), alpha: Math.round(lamp.strength * (theme === 'dark' ? 0.62 : 0.6) * 100) / 100 }));
  const tint = spots.map((spot, i) => {
    return { size: spot.size, at: spot.at, rgb: match(sky[i], spot.limit, theme), alpha: spot.alpha };
  });
  return [...glow, ...tint];
}

/** Texto CSS do fundo inteiro (opaco). */
export function background(theme, minutes, lamps, weather) {
  const parts = layers(theme, minutes, lamps, weather).map(({ size, at, rgb, alpha }) => `radial-gradient(${size[0]}% ${size[1]}% at ${at[0]}% ${at[1]}%, rgba(${rgb.join(', ')}, ${alpha}), transparent 70%)`);
  return [...parts, BLOBS[theme].gradient].join(', ');
}
