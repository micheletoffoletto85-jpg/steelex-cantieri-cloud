import { useState, useRef } from 'react'
import { useQuery, useQueryClient } from 'react-query'
import { Camera, FileUp, Loader2, ClipboardList, ChevronDown, CheckCircle2, Calendar, Receipt } from 'lucide-react'
import toast from 'react-hot-toast'
import dayjs from 'dayjs'
import api from '../lib/api'
import MeteoMappa from '../components/MeteoMappa'
import { GalleriaStatoDiFatto } from '../components/StatoDiFatto'

/* Scheda "Lavoro" del cantiere — pensata per gli operatori in cantiere:
   dove si trova, che tempo fa, cosa c'è da fare (le voci del preventivo così
   come sono scritte, senza prezzi) e il tasto per caricare la bolla del fornitore. */

const fmtQ = (q) => (q == null ? '' : Number(q).toLocaleString('it-IT', { maximumFractionDigits: 2 }))

export default function LavoroTab({ cantiere }) {
  const id = cantiere.id
  const { data, isLoading, isError } = useQuery(['lavoro', id],
    () => api.get(`/cantieri/${id}/lavoro`).then(r => r.data), { staleTime: 60000 })

  if (isLoading) return <div className="text-center py-8 text-gray-400">Caricamento…</div>
  if (isError || !data) return <div className="text-center py-8 text-red-400">Non riesco a caricare il lavoro del cantiere</div>

  return (
    <div className="space-y-4">
      <MeteoMappa cantiere={cantiere} posizionePrima />
      <GalleriaStatoDiFatto elementi={data.stato_di_fatto || []} />
      {data.miei_turni.length > 0 && <MieiTurni turni={data.miei_turni} />}
      <DaFare lavorazioni={data.lavorazioni} />
      {data.puo_caricare_bolle && <CaricaBolla cantiereId={id} />}
      <MieBolle cantiereId={id} />
    </div>
  )
}

function MieiTurni({ turni }) {
  return (
    <div className="card space-y-2">
      <p className="text-xs font-semibold text-gray-400 uppercase tracking-wide flex items-center gap-1.5">
        <Calendar size={13} /> Quando sei qui
      </p>
      <div className="divide-y divide-gray-100">
        {turni.map(g => (
          <div key={g.data} className="py-2">
            <p className="text-sm font-bold text-gray-800 capitalize">
              {dayjs(g.data).isSame(dayjs(), 'day') ? 'Oggi' : dayjs(g.data).format('dddd D MMMM')}
            </p>
            {g.turni.map(t => (
              <p key={t.turno} className="text-sm text-gray-600 flex items-start gap-1.5">
                <span className="text-[10px] font-bold text-gray-400 w-14 flex-shrink-0 mt-0.5">
                  {t.turno === 'M' ? 'MATTINA' : 'POMERIGG.'}
                </span>
                <span className="flex-1">
                  {t.cosa || <span className="text-gray-300 italic">—</span>}
                  {t.note && <span className="block text-xs text-gray-400">{t.note}</span>}
                </span>
              </p>
            ))}
          </div>
        ))}
      </div>
    </div>
  )
}

function DaFare({ lavorazioni }) {
  const [aperta, setAperta] = useState(null)
  const { voci, extra } = lavorazioni
  return (
    <div className="card space-y-3">
      <div>
        <p className="font-bold text-gray-900 flex items-center gap-2"><ClipboardList size={18} className="text-steelex-orange" /> Da fare in questo cantiere</p>
        <p className="text-xs text-gray-400 mt-0.5">Le lavorazioni del preventivo accettato, scritte come nel preventivo. Tocca una riga per leggerla tutta.</p>
      </div>
      {voci.length === 0 && extra.length === 0 && (
        <p className="text-sm text-gray-400 text-center py-3">Nessuna lavorazione caricata per questo cantiere: chiedi in ufficio.</p>
      )}
      <ol className="space-y-1.5">
        {voci.map((v, i) => (
          <Voce key={i} n={i + 1} v={v} aperta={aperta === `v${i}`} onClick={() => setAperta(aperta === `v${i}` ? null : `v${i}`)} />
        ))}
      </ol>
      {extra.length > 0 && (
        <div className="pt-2 border-t border-gray-100 space-y-1.5">
          <p className="text-xs font-semibold text-amber-700 uppercase tracking-wide">Lavori extra accettati</p>
          <ol className="space-y-1.5">
            {extra.map((v, i) => (
              <Voce key={i} n={`E${i + 1}`} v={v} extra aperta={aperta === `e${i}`} onClick={() => setAperta(aperta === `e${i}` ? null : `e${i}`)} />
            ))}
          </ol>
        </div>
      )}
    </div>
  )
}

function Voce({ n, v, aperta, onClick, extra }) {
  const lunga = v.descrizione && v.descrizione !== v.titolo
  return (
    <li>
      <button onClick={onClick} className={`w-full text-left flex items-start gap-3 rounded-xl px-3 py-3 min-h-[52px] ${extra ? 'bg-amber-50' : 'bg-gray-50'} active:bg-gray-100`}>
        <span className={`w-7 h-7 flex-shrink-0 rounded-full text-xs font-bold flex items-center justify-center ${extra ? 'bg-amber-200 text-amber-900' : 'bg-steelex-orange text-white'}`}>{n}</span>
        <span className="flex-1 min-w-0">
          <span className="block text-[15px] font-semibold text-gray-900 leading-snug">{v.titolo}</span>
          {aperta && lunga && <span className="block text-sm text-gray-600 mt-1.5 whitespace-pre-line">{v.descrizione}</span>}
        </span>
        {v.quantita != null && (
          <span className="flex-shrink-0 text-right">
            <span className="block text-[15px] font-bold text-gray-900 tnums">{fmtQ(v.quantita)}</span>
            <span className="block text-[11px] text-gray-500">{v.um}</span>
          </span>
        )}
        {lunga && <ChevronDown size={16} className={`flex-shrink-0 mt-1 text-gray-400 transition-transform ${aperta ? 'rotate-180' : ''}`} />}
      </button>
    </li>
  )
}

function CaricaBolla({ cantiereId }) {
  const qc = useQueryClient()
  const [stato, setStato] = useState('idle')   // idle | lettura
  const [letta, setLetta] = useState(null)
  const fotoRef = useRef(null)
  const fileRef = useRef(null)

  const invia = async (file) => {
    if (!file) return
    setStato('lettura'); setLetta(null)
    try {
      const fd = new FormData(); fd.append('file', file)
      const r = await api.post(`/cantieri/${cantiereId}/spese/da-documento`, fd,
        { headers: { 'Content-Type': 'multipart/form-data' }, timeout: 240000 })
      setLetta(r.data)
      qc.invalidateQueries(['bolle-mie', cantiereId])
      toast.success('Bolla caricata: l\'ufficio la trova nelle spese')
    } catch (e) {
      toast.error(e.response?.data?.detail || 'Caricamento non riuscito: riprova')
    } finally {
      setStato('idle')
      if (fotoRef.current) fotoRef.current.value = ''
      if (fileRef.current) fileRef.current.value = ''
    }
  }

  return (
    <div className="card space-y-3 border-2 border-steelex-orange/20">
      <p className="font-bold text-gray-900 flex items-center gap-2"><Receipt size={18} className="text-steelex-orange" /> Bolla del fornitore</p>
      {stato === 'lettura' ? (
        <div className="flex items-center justify-center gap-2 py-5 text-gray-600">
          <Loader2 size={22} className="animate-spin" /> Sto leggendo la bolla riga per riga…
        </div>
      ) : (
        <div className="grid grid-cols-2 gap-2">
          <button onClick={() => fotoRef.current?.click()} className="btn-primary !py-4 flex-col !gap-1">
            <Camera size={24} /> <span className="text-sm">Fotografa la bolla</span>
          </button>
          <button onClick={() => fileRef.current?.click()} className="btn-secondary !py-4 flex-col !gap-1">
            <FileUp size={24} /> <span className="text-sm">Da galleria / PDF</span>
          </button>
        </div>
      )}
      <input ref={fotoRef} type="file" accept="image/*" capture="environment" className="hidden" onChange={e => invia(e.target.files?.[0])} />
      <input ref={fileRef} type="file" accept="image/*,.pdf,.heic" className="hidden" onChange={e => invia(e.target.files?.[0])} />
      {letta && (
        <div className="rounded-xl bg-green-50 border border-green-200 p-3 space-y-1">
          <p className="text-sm font-semibold text-green-800 flex items-center gap-1.5"><CheckCircle2 size={16} /> Letta: {letta.righe.length} righe{letta.fornitore ? ` · ${letta.fornitore}` : ''}</p>
          {letta.righe.slice(0, 8).map(r => (
            <p key={r.id} className="text-xs text-green-900 flex justify-between gap-2">
              <span className="truncate">{r.descrizione}</span>
              <span className="whitespace-nowrap font-semibold">{r.quantita != null ? `${fmtQ(r.quantita)} ${r.um || ''}` : ''}</span>
            </p>
          ))}
          {letta.righe.length > 8 && <p className="text-xs text-green-700">… e altre {letta.righe.length - 8}</p>}
          <p className="text-[11px] text-green-700 pt-1">Se una riga è sbagliata non serve rifarla: la controlla l'ufficio.</p>
        </div>
      )}
    </div>
  )
}

function MieBolle({ cantiereId }) {
  const { data: bolle = [] } = useQuery(['bolle-mie', cantiereId],
    () => api.get(`/cantieri/${cantiereId}/bolle-mie`).then(r => r.data), { staleTime: 60000 })
  if (!bolle.length) return null
  return (
    <div className="card space-y-2">
      <p className="text-xs font-semibold text-gray-400 uppercase tracking-wide">Bolle che hai caricato qui</p>
      {bolle.map(b => (
        <div key={b.id} className="flex items-center justify-between gap-2 text-sm py-1">
          <span className="min-w-0 truncate">
            {b.data ? dayjs(b.data).format('DD/MM/YYYY') : '—'} · {b.fornitore || 'fornitore'}{b.numero_documento ? ` n° ${b.numero_documento}` : ''} · {b.righe.length} righe
          </span>
          <span className={`pill ${b.da_verificare ? 'pill-warn' : 'pill-ok'} flex-shrink-0`}>{b.da_verificare ? 'In verifica' : 'Verificata'}</span>
        </div>
      ))}
    </div>
  )
}
