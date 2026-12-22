import { useEffect, useMemo, useState } from 'react';
import { usePoll } from '../core/hooks.js';
import { background, litLamps } from './atmosphere.js';

const minuteNow = () => { const now = new Date(); return now.getHours() * 60 + now.getMinutes(); };

/** Fundo vivo atrás do painel. Os dois temas vão prontos no estilo e o CSS escolhe; a troca é só opacidade (a camada nova
 *  aparece sobre a antiga). Decorativo: fora da leitura de tela, sem toque e parado com "menos movimento". */
export default function Atmosphere({ devices }) {
  const [minutes, setMinutes] = useState(minuteNow);
  useEffect(() => {
    const timer = setInterval(() => setMinutes(minuteNow()), 60000);
    return () => clearInterval(timer);
  }, []);
  const lamps = useMemo(() => litLamps(devices), [devices]);
  const weather = usePoll('/api/weather', 900000).data?.now?.kind; // sem previsão, fica só a hora
  const dark = background('dark', minutes, lamps, weather);
  const light = background('light', minutes, lamps, weather);
  // Duas camadas fixas: a de cima só muda de opacidade. A cor nova entra sempre na que está escondida.
  const [paint, setPaint] = useState({ under: { dark, light }, over: { dark, light }, top: false });
  const current = paint.top ? paint.over : paint.under;
  useEffect(() => {
    if (current.dark === dark && current.light === light) return;
    setPaint((old) => (old.top ? { ...old, under: { dark, light }, top: false } : { ...old, over: { dark, light }, top: true }));
  }, [dark, light, current]);
  const vars = (layer) => ({ '--air-dark': layer.dark, '--air-light': layer.light });
  return (
    <div className="air" aria-hidden="true">
      <i style={vars(paint.under)} />
      <i className="over" style={{ ...vars(paint.over), opacity: paint.top ? 1 : 0 }} />
    </div>
  );
}
