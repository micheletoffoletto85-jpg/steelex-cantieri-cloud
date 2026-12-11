import { useState } from 'react'
import { createPortal } from 'react-dom'
import { useQuery, useQueryClient } from 'react-query'
import { Camera, Video, X, Play, Trash2, Loader2, ChevronLeft, ChevronRight } from 'lucide-react'
import toast from 'react-hot-toast'
import api from '../lib/api'

// Stato di fatto: foto e video del sopralluogo (admin, amministrazione, capo
// cantiere). Gli operatori lo vedono nella scheda Lavoro, dopo posizione e meteo.

function Miniatura({ e, onClick }) {
  return (
    <button onClick={onClick} className="relative flex-shrink-0 w-28 h-28 rounded-xl overflow-hidden bg-gray-100">
      {e.tipo === 'video' ? (
        <>
          <video src={`${e.url}#t=0.5`} preload="metadata" muted playsInline className="w-full h-full object-cover" />
          <span className="absolute inset-0 flex items-center justify-center">
            <span className="w-10 h-10 rounded-full bg-black/60 flex items-center justify-center">
              <Play size={18} className="text-white ml-0.5" fill="white" />
            </span>
          </span>
        </>
      ) : (
        <img src={e.url} alt={e.nota || 'Stato di fatto'} loading="lazy" className="w-full h-full object-cover" />
      )}
      {e.nota && (
        <span className="absolute bottom-0 inset-x-0 bg-black/55 text-white text-[10px] leading-tight px-1.5 py-1 line-clamp-2 text-left">
          {e.nota}
        </span>
      )}
    </button>
  )
}

function Visore({ elementi, indice, onChiudi, onCambia }) {
  const e = elementi[indice]
  return createPortal(
    <div className="fixed inset-0 z-[100] bg-black/90 flex flex-col" onClick={onChiudi}>
      <div className="flex items-center justify-between p-3 text-white" onClick={ev => ev.stopPropagation()}>
        <p className="text-sm">{indice + 1} / {elementi.length}</p>
        <button onClick={onChiudi} className="p-3 rounded-full bg-white/15" aria-label="Chiudi"><X size={22} /></button>
      </div>
      <div className="flex-1 flex items-center justify-center px-2 min-h-0" onClick={ev => ev.stopPropagation()}>
        {e.tipo === 'video'
          ? <video key={e.url} src={e.url} controls autoPlay playsInline className="max-w-full max-h-full rounded-lg" />
          : <img src={e.url} alt="" className="max-w-full max-h-full object-contain rounded-lg" />}
      </div>
      <div className="p-3 text-center text-white" onClick={ev => ev.stopPropagation()}>
        {e.nota && <p className="text-sm font-medium">{e.nota}</p>}
        <p className="text-xs text-white/60">
          {e.autore || ''}
        </p>
        {elementi.length > 1 && (
          <div className="flex justify-center gap-4 mt-3">
            <button onClick={() => onCambia((indice - 1 + elementi.length) % elementi.length)}
              className="w-12 h-12 rounded-full bg-white/15 flex items-center justify-center" aria-label="Precedente"><ChevronLeft size={22} /></button>
            <button onClick={() => onCambia((indice + 1) % elementi.length)}
              className="w-12 h-12 rounded-full bg-white/15 flex items-center justify-center" aria-label="Successiva"><ChevronRight size={22} /></button>
          </div>
        )}
      </div>
    </div>,
    document.body
  )
}

// Galleria in sola lettura (scheda Lavoro degli operatori)
export function GalleriaStatoDiFatto({ elementi = [], titolo = true }) {
  const [aperto, setAperto] = useState(null)
  if (!elementi.length) return null
  return (
    <div className="card space-y-2">
      {titolo && (
        <div>
          <p className="font-bold text-gray-900 flex items-center gap-2"><Camera size={18} className="text-steelex-orange" /> Stato di fatto</p>
          <p className="text-xs text-gray-500">Com'era il cantiere al sopralluogo. Tocca per ingrandire o guardare il video.</p>
        </div>
      )}
      <div className="flex gap-2 overflow-x-auto pb-1">
        {elementi.map((e, i) => <Miniatura key={e.id} e={e} onClick={() => setAperto(i)} />)}
      </div>
      {aperto !== null && <Visore elementi={elementi} indice={aperto} onChiudi={() => setAperto(null)} onCambia={setAperto} />}
    </div>
  )
}

// Card per chi carica (tab Foto: admin, amministrazione, capo cantiere)
export function StatoDiFattoCard({ cantiereId, utente, comprimi = f => f }) {
  const qc = useQueryClient()
  const [carico, setCarico] = useState(0)
  const [nota, setNota] = useState('')
  const chiave = ['stato-di-fatto', cantiereId]
  const { data } = useQuery(chiave, () => api.get(`/cantieri/${cantiereId}/stato-di-fatto`).then(r => r.data))
  if (!data) return null
  const caricati = data.elementi.filter(e => e.fonte === 'caricato')
  if (!data.puo_caricare && !data.elementi.length) return null

  const carica = async (files) => {
    setCarico(n => n + files.length)
    let ok = 0
    for (const f of files) {
      try {
        const video = (f.type || '').startsWith('video/') || /\.(mov|mp4|m4v|webm|3gp)$/i.test(f.name || '')
        if (video && f.size > 50 * 1024 * 1024) { toast.error(`${f.name}: video oltre 50 MB, accorcialo`); continue }
        const file = video ? f : await comprimi(f)
        const fd = new FormData(); fd.append('file', file); fd.append('nota', nota)
        await api.post(`/cantieri/${cantiereId}/stato-di-fatto`, fd,
          { headers: { 'Content-Type': 'multipart/form-data' }, timeout: 300000 })
        ok++
      } catch (e) {
        toast.error(e?.response?.data?.detail || `${f.name}: non caricato`)
      } finally { setCarico(n => n - 1) }
    }
    if (ok) { toast.success(ok > 1 ? `${ok} caricati` : 'Caricato'); setNota('') }
    qc.invalidateQueries(chiave)
  }

  const elimina = async (e) => {
    if (!window.confirm('Togliere questo elemento dallo stato di fatto?')) return
    try {
      await api.delete(`/cantieri/${cantiereId}/stato-di-fatto/${e.id}`)
      qc.invalidateQueries(chiave)
    } catch (err) { toast.error(err?.response?.data?.detail || 'Non tolto') }
  }

  const puoTogliere = e => ['admin', 'amministrazione'].includes(utente?.ruolo) || e.autore_id === utente?.id

  return (
    <div className="card space-y-3 border-l-4 border-l-steelex-orange">
      <div>
        <p className="font-bold text-gray-900 flex items-center gap-2"><Camera size={18} className="text-steelex-orange" /> Stato di fatto</p>
        <p className="text-xs text-gray-500">Foto e video del sopralluogo: gli operatori li vedono appena aprono il cantiere.</p>
      </div>
      {data.puo_caricare && (
        <div className="space-y-2">
          <input value={nota} onChange={e => setNota(e.target.value)} placeholder="Nota (facoltativa): es. bagno, parete nord…"
            className="input-field text-sm" maxLength={200} />
          <div className="grid grid-cols-2 gap-2">
            <label className={`flex items-center justify-center gap-2 py-3 rounded-xl bg-steelex-orange text-white font-semibold text-sm cursor-pointer ${carico ? 'opacity-50 pointer-events-none' : ''}`}>
              {carico ? <Loader2 size={16} className="animate-spin" /> : <Camera size={16} />}
              {carico ? `${carico} in caricamento…` : 'Foto'}
              <input type="file" accept="image/*,.heic,.heif" multiple className="hidden"
                onChange={e => { const f = Array.from(e.target.files); e.target.value = ''; if (f.length) carica(f) }} />
            </label>
            <label className={`flex items-center justify-center gap-2 py-3 rounded-xl border-2 border-steelex-orange text-steelex-orange font-semibold text-sm cursor-pointer ${carico ? 'opacity-50 pointer-events-none' : ''}`}>
              <Video size={16} /> Video
              <input type="file" accept="video/*" multiple className="hidden"
                onChange={e => { const f = Array.from(e.target.files); e.target.value = ''; if (f.length) carica(f) }} />
            </label>
          </div>
        </div>
      )}
      {caricati.length > 0 && (
        <div className="flex gap-2 overflow-x-auto pb-1">
          {caricati.map(e => (
            <div key={e.id} className="relative flex-shrink-0">
              <GalleriaUna e={e} />
              {puoTogliere(e) && (
                <button onClick={() => elimina(e)} aria-label="Togli"
                  className="absolute top-1 right-1 w-8 h-8 rounded-full bg-white/90 flex items-center justify-center shadow">
                  <Trash2 size={14} className="text-red-600" />
                </button>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

function GalleriaUna({ e }) {
  const [aperto, setAperto] = useState(false)
  return (
    <>
      <Miniatura e={e} onClick={() => setAperto(true)} />
      {aperto && <Visore elementi={[e]} indice={0} onChiudi={() => setAperto(false)} onCambia={() => {}} />}
    </>
  )
}
