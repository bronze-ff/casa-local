import { useState } from 'react';
import { usePoll } from '../../core/hooks.js';
import { Chip } from '../../ui/kit.jsx';
import { Icon } from '../../ui/Icon.jsx';
import { diaryDays, diaryLines } from './diary.js';

/** Diário da casa: o resumo de hoje e dos últimos dias. Uma leitura a cada 5 min; sem registro, o cartão não aparece. */
export function Diary({ names }) {
  const { data } = usePoll('/api/diary', 300000);
  const [date, setDate] = useState(null);
  const days = diaryDays(data).slice(0, 4);
  if (!days.length) return null;
  const day = days.find((d) => d.date === date) ?? days[0];
  const lines = diaryLines(day, names);
  return (
    <section className="col di-card" aria-label="Diário da casa">
      <h2 className="cap">Diário da casa</h2>
      {days.length > 1 && <div className="row wrap" role="group" aria-label="Escolher o dia">{days.map((d) => <Chip key={d.date} pressed={d.date === day.date} onClick={() => setDate(d.date)}>{d.label}</Chip>)}</div>}
      {lines.length ? <ul className="list-plain di-list">{lines.map(([icon, text]) => <li key={text}><Icon name={icon} size={18} /><span>{text}</span></li>)}</ul> : <p className="sub">Nada para contar ainda.</p>}
    </section>
  );
}
