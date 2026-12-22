import { useEffect, useState } from 'react';
import { get } from '../../core/api.js';
import { useHome, usePoll } from '../../core/hooks.js';
import { hrefFor } from '../../core/route.js';
import { useAction } from '../../ui/actions.js';
import { Icon } from '../../ui/Icon.jsx';
import { Banner, Button, Skeleton } from '../../ui/kit.jsx';
import { DEFAULT_ORDER, roomsOf, swap, validOrder } from './plan.js';

/** Conteúdo do cômodo: igual nos três usos (abrir câmera, ligar a luz, arrumar). */
const Inside = ({ room }) => (
  <>
    <span className="pl-ic" aria-hidden="true"><Icon name={room.kind === 'camera' ? 'cam' : 'luz'} size={18} /></span>
    <b className="pl-n">{room.name}</b>
    <span className="pl-v">{room.note}</span>
  </>
);

/**
 * Planta: a casa num esquema só, sem fotos (leve no celular). Tocar num cômodo com luz acende ou apaga; tocar numa câmera abre
 * o ao vivo. "Arrumar" troca dois cômodos de lugar e vale para todos os aparelhos, porque a ordem fica no servidor.
 */
export default function Planta() {
  const { home, stateError } = useHome();
  const preview = home?.mode === 'preview';
  const motion = usePoll(preview ? null : '/api/motion/recentes', 20000);
  const plan = usePoll('/api/plan', 300000);
  const [run, busy] = useAction();
  const [cameras, setCameras] = useState([]);
  const [draft, setDraft] = useState(null); // ordem em edição; null = usando a planta
  const [picked, setPicked] = useState(null);
  useEffect(() => { if (!preview) get('/api/cameras').then((d) => setCameras(d.cameras || [])).catch(() => {}); }, [preview]);

  if (!home) return <div className="col" role="status"><Skeleton height={320} /></div>;
  const blocked = !!stateError;
  const order = draft ?? validOrder(plan.data?.order);
  const rooms = roomsOf(order, home.devices, cameras, motion.data);
  const active = rooms.filter((r) => r.active).length;
  const lit = rooms.filter((r) => r.lit).length;
  const pick = (id) => {
    if (!picked) { setPicked(id); return; }
    if (picked !== id) setDraft(swap(order, picked, id));
    setPicked(null);
  };
  const save = async () => { if (await run('/api/plan', { order }, 'Planta salva.')) { await plan.reload(); setDraft(null); setPicked(null); } };
  const toggle = (room) => (blocked || busy ? null : run(`/api/devices/${room.light.id}/commands`, { action: 'set', values: { power: !room.lit } }));

  const tile = (room) => {
    const className = `pl-room ${room.inside ? 'in' : 'out'} ${room.active ? 'now' : ''} ${room.lit ? 'lit' : ''}`;
    const style = { gridColumn: `span ${room.span}`, '--pl-c': room.colour ?? undefined, '--pl-o': room.glow || undefined };
    if (draft) return <button key={room.id} type="button" className={className} style={style} aria-pressed={picked === room.id ? 'true' : 'false'} onClick={() => pick(room.id)}><Inside room={room} /></button>;
    if (room.kind === 'camera') return <a key={room.id} className={className} style={style} href={hrefFor('cameras', room.id)}><Inside room={room} /></a>;
    return <button key={room.id} type="button" className={className} style={style} aria-pressed={room.lit ? 'true' : 'false'} aria-label={`${room.lit ? 'Apagar' : 'Acender'} a luz: ${room.name}`} disabled={blocked || busy || !room.reachable} onClick={() => toggle(room)}><Inside room={room} /></button>;
  };

  return (
    <div className="col">
      {blocked && <Banner kind="warn" icon="off" title="Sem conexão com o PC de casa">Mostrando o último estado conhecido. Os comandos ficam bloqueados.</Banner>}
      {motion.data && !motion.data.connected && <Banner kind="warn" icon="off">O DVR não está avisando movimento agora.</Banner>}
      <div className="row sp wrap">
        <p className="sub">{draft ? (picked ? 'Agora toque no lugar para onde ele vai.' : 'Toque em dois cômodos para trocá-los de lugar.')
          : `${lit ? `${lit} ${lit === 1 ? 'luz acesa' : 'luzes acesas'}` : 'Tudo apagado'} · ${active ? `movimento em ${active} ${active === 1 ? 'lugar' : 'lugares'}` : 'sem movimento agora'}`}</p>
        {draft ? (
          <span className="row wrap">
            <Button variant="s" onClick={() => { setDraft(DEFAULT_ORDER); setPicked(null); }}>Ordem original</Button>
            <Button variant="s" onClick={() => { setDraft(null); setPicked(null); }}>Cancelar</Button>
            <Button variant="p" busy={busy} disabled={blocked} reason="Sem conexão com o painel." onClick={save}>Salvar</Button>
          </span>
        ) : <Button variant="s" icon="swap" disabled={blocked || !plan.data} reason="Sem conexão com o painel." onClick={() => { setDraft(order); setPicked(null); }}>Arrumar</Button>}
      </div>
      <section className="pl-grid" aria-label="Planta da casa">{rooms.map(tile)}</section>
      <p className="sub">É um esquema, não a planta medida. Toque numa câmera para ver ao vivo, ou num cômodo com luz para acender e apagar.</p>
    </div>
  );
}
