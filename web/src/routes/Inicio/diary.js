// Diário (sem React): transforma o registro do dia em frases curtas. O que não foi medido não vira frase.
import { fmtTime } from '../../core/format.js';

const spell = (minutes) => (minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h${minutes % 60 ? ` ${minutes % 60} min` : ''}`);
const LIGHTS = { 'quarto-luz': 'do quarto', 'banheiro-luz': 'do banheiro' };

/** [ícone, texto] por linha, do mais útil para o menos. */
export function diaryLines(day, names = {}) {
  if (!day) return [];
  const lines = [];
  for (const [from, to] of day.outages || []) lines.push(['bolt', `Sem servidor das ${fmtTime(from)} às ${fmtTime(to)} (${spell(Math.round((to - from) / 60))}). Pode ter sido falta de energia.`]);
  const { motion, ac, lights = {}, routines = [0, 0] } = day;
  if (motion?.total) {
    const [camera, count] = Object.entries(motion.cameras).sort((a, b) => b[1] - a[1])[0];
    lines.push(['cam', `${motion.total} ${motion.total === 1 ? 'movimento' : 'movimentos'} nas câmeras, mais em ${names[camera] ?? 'uma câmera'} (${count}). Pico às ${motion.peakHour} h.`]);
  }
  const lit = Object.entries(lights).filter(([, minutes]) => minutes > 0).sort((a, b) => b[1] - a[1]);
  if (lit.length) lines.push(['luz', `Luz ${lit.map(([id, minutes]) => `${LIGHTS[id] ?? id} ${spell(minutes)}`).join(', ')}.`]);
  if (ac?.hours > 0) lines.push(['snow', `Ar ligado ${spell(Math.round(ac.hours * 60))}, cerca de ${ac.cost.toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' })} (estimado).`]);
  const [ok, failed] = routines;
  if (ok || failed) lines.push(['clock', `${ok + failed} ${ok + failed === 1 ? 'rotina rodou' : 'rotinas rodaram'}${failed ? `, ${failed} com falha` : ''}.`]);
  return lines;
}

/** Hoje, ontem e os outros dias guardados, com o rótulo do botão. */
export function diaryDays(data) {
  return (data?.days || []).map((day) => {
    const back = Math.round((Date.parse(`${data.today}T12:00:00Z`) - Date.parse(`${day.date}T12:00:00Z`)) / 864e5);
    const [, month, date] = day.date.split('-');
    return { ...day, label: back === 0 ? 'Hoje' : back === 1 ? 'Ontem' : `${date}/${month}` };
  });
}
