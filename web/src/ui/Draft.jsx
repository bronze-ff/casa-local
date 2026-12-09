import { useEffect, useRef, useState } from 'react';
import { IconButton, Chip, Slider } from './kit.jsx';
import { afterReport, isDirty, stepDraft } from './draft.js';
import { fmtNum } from '../core/format.js';

const NUDGE_WAIT = 700; // ms: toques seguidos em −/+ viram um comando só

/**
 * Brilho: arrastar mostra o valor na hora e ENVIA ao soltar o dedo; atalhos enviam no toque; −/+ esperam os toques
 * seguidos acabarem e enviam uma vez. A linha de baixo diz o que a luz informou quando ainda difere do pedido.
 * Só o brilho usa este controle. Quem decide o comando é `onApply(valor)`.
 */
export function Draft({ label = 'Brilho', reported, min = 1, max = 100, unit = '%', presets = [10, 25, 50, 75, 100], onApply, busy = false, disabled = false, reason }) {
  const [state, setState] = useState({ draft: Number.isFinite(reported) ? reported : min, touched: false });
  const timer = useRef(null);
  const latest = useRef(state.draft); // valor do último ajuste, lido ao soltar o dedo (antes do React redesenhar)
  latest.current = state.touched ? latest.current : state.draft;
  useEffect(() => { setState((old) => afterReport(old, reported)); }, [reported]);
  useEffect(() => () => clearTimeout(timer.current), []);
  const dirty = isDirty(reported, state.draft);
  const locked = disabled || busy;
  const edit = (draft) => { latest.current = draft; setState({ draft, touched: true }); };
  const apply = (value) => {
    clearTimeout(timer.current);
    if (!locked && isDirty(reported, value)) onApply?.(value);
  };
  const pick = (value) => { edit(value); apply(value); };
  const nudge = (delta) => {
    const value = stepDraft(state.draft, delta, { min, max });
    edit(value);
    clearTimeout(timer.current);
    timer.current = setTimeout(() => apply(value), NUDGE_WAIT);
  };
  const known = Number.isFinite(reported);
  const status = busy ? `Enviando ${fmtNum(state.draft)}${unit}…`
    : reason ? reason
      : dirty && state.touched ? `A luz ainda informa ${known ? `${fmtNum(reported)}${unit}` : 'nada'}.`
        : known ? 'Solte o dedo para aplicar.' : 'A luz não informou o brilho.';
  return (
    <div className="draft">
      <div className="row sp">
        <span className="cap">{label}</span>
        {/* O valor atual já aparece grande no cartão; aqui só o que está sendo escolhido e ainda difere dele. */}
        <span className={`num m v${dirty ? '' : ' same'}`} aria-live="polite">{fmtNum(state.draft)}<span className="u">{unit}</span></span>
      </div>
      <div className="row">
        <IconButton icon="minus" label={`Diminuir ${label.toLowerCase()}`} disabled={locked} onClick={() => nudge(-10)} />
        <div className="grow"><Slider label={label} value={state.draft} min={min} max={max} disabled={locked} onChange={edit} onRelease={() => apply(latest.current)} /></div>
        <IconButton icon="plus" label={`Aumentar ${label.toLowerCase()}`} disabled={locked} onClick={() => nudge(10)} />
      </div>
      <div className="row wrap presets">{presets.map((value) => <Chip key={value} pressed={state.draft === value} disabled={locked} onClick={() => pick(value)}>{value}{unit}</Chip>)}</div>
      <p className="hint" role="status">{status}</p>
    </div>
  );
}
