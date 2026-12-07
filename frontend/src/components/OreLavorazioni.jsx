import { useEffect, useState } from 'react'
import { useQuery, useQueryClient } from 'react-query'
import { Minus, Plus, Check, Pencil, Loader2 } from 'lucide-react'
import toast from 'react-hot-toast'
import api from '../lib/api'

// Ore della giornata divise sulle voci del computo del cantiere.
// L'IA propone, l'operatore conferma o corregge con i bottoni − / +
// (mezz'ora alla volta, bottoni grandi: si usa con i guanti).
const NUM = n => Number(n || 0).toLocaleString('it-IT', { maximumFractionDigits: 2 })

export default function OreLavorazioni({ rapportinoId, compatto = false }) {
  const qc = useQueryClient()
  const chiave = ['ore-lavorazioni', rapportinoId]
  const { data, isLoading } = useQuery(chiave,
    () => api.get(`/rapportini/${rapportinoId}/ore-lavorazioni`, { timeout: 90000 }).then(r => r.data),
    { enabled: !!rapportinoId, staleTime: 60000, retry: 1 })
  const [ore, setOre] = useState({})
  const [modifica, setModifica] = useState(false)
  const [tutte, setTutte] = useState(false)
  const [salvo, setSalvo] = useState(false)

  useEffect(() => {
    if (!data) return
    setOre(Object.fromEntries((data.righe || []).map(x => [x.chiave, Number(x.ore) || 0])))
    setModifica(!data.confermate)
  }, [data])

  if (isLoading) {
    return (
      <div className="flex items-center gap-2 text-sm text-gray-500 py-2">
        <Loader2 size={16} className="animate-spin" /> Preparo le lavorazioni del cantiere…
      </div>
    )
  }
  if (!data?.voci?.length) return null

  const totale = data.ore_totali != null ? Number(data.ore_totali) : null
  const assegnate = Object.values(ore).reduce((s, x) => s + (Number(x) || 0), 0)
  const mancano = totale != null ? Math.round((totale - assegnate) * 100) / 100 : null
  const giusto = totale != null ? Math.abs(mancano) < 0.01 : assegnate > 0
  const titolo = Object.fromEntries(data.voci.map(v => [v.chiave, v.titolo]))

  const cambia = (k, delta) => setOre(o => {
    const n = Math.max(0, Math.round(((Number(o[k]) || 0) + delta) * 100) / 100)
    return { ...o, [k]: n }
  })
  const scrivi = (k, testo) => {
    const n = parseFloat(String(testo).replace(',', '.'))
    setOre(o => ({ ...o, [k]: Number.isFinite(n) && n >= 0 ? n : 0 }))
  }

  const conferma = async () => {
    setSalvo(true)
    try {
      const righe = Object.entries(ore).filter(([, o]) => o > 0).map(([chiave, o]) => ({ chiave, ore: o }))
      const r = await api.put(`/rapportini/${rapportinoId}/ore-lavorazioni`, { righe })
      qc.setQueryData(chiave, r.data)
      setModifica(false)
      toast.success('Ore per lavorazione salvate')
    } catch (e) {
      toast.error(e?.response?.data?.detail || 'Salvataggio non riuscito, riprova')
    } finally {
      setSalvo(false)
    }
  }

  // ── Già confermate: riepilogo ──
  if (!modifica) {
    const righe = Object.entries(ore).filter(([, o]) => o > 0)
    return (
      <div className={`rounded-xl border border-green-200 bg-green-50 ${compatto ? 'p-2.5' : 'p-3'} space-y-1.5`}>
        <div className="flex items-center justify-between gap-2">
          <p className="text-xs font-bold text-green-800 flex items-center gap-1"><Check size={14} /> Ore per lavorazione</p>
          <button onClick={() => setModifica(true)} className="text-xs text-green-700 font-semibold flex items-center gap-1 px-2 py-1 rounded-lg hover:bg-green-100">
            <Pencil size={12} /> Modifica
          </button>
        </div>
        <ul className="text-xs text-green-900 space-y-0.5">
          {righe.map(([k, o]) => (
            <li key={k} className="flex justify-between gap-3"><span className="truncate">{titolo[k] || k}</span><strong className="flex-shrink-0">{NUM(o)} h</strong></li>
          ))}
        </ul>
        {data.da && <p className="text-[11px] text-green-700">Confermate da {data.da}</p>}
      </div>
    )
  }

  // ── Da confermare: voci con − / + ──
  const conOre = data.voci.filter(v => (ore[v.chiave] || 0) > 0)
  const visibili = tutte || conOre.length === 0 ? data.voci : conOre
  const nascoste = data.voci.length - visibili.length

  return (
    <div className="rounded-2xl border-2 border-steelex-orange/30 bg-white p-3 space-y-3">
      <div>
        <p className="font-bold text-gray-900">Su cosa hai lavorato?</p>
        <p className="text-xs text-gray-500">
          {totale != null
            ? <>Dividi le tue <strong>{NUM(totale)} ore</strong> tra le lavorazioni del cantiere. Ho già fatto una proposta: controlla e conferma.</>
            : <>Scrivi quante ore hai fatto su ogni lavorazione.</>}
        </p>
      </div>

      <div className="space-y-2">
        {visibili.map(v => (
          <div key={v.chiave} className={`flex items-center gap-2 rounded-xl px-2 py-1.5 ${(ore[v.chiave] || 0) > 0 ? 'bg-gray-100' : 'bg-gray-50'}`}>
            <div className="flex-1 min-w-0">
              <p className="text-sm font-medium text-gray-800 leading-tight line-clamp-2">{v.titolo}</p>
              {v.q > 0 && <p className="text-[11px] text-gray-400">{NUM(v.q)} {v.um}</p>}
            </div>
            <button type="button" onClick={() => cambia(v.chiave, -0.5)} aria-label="Togli mezz'ora"
              className="w-11 h-11 rounded-xl bg-white border border-gray-300 flex items-center justify-center active:bg-gray-200 flex-shrink-0">
              <Minus size={18} />
            </button>
            <input inputMode="decimal" value={ore[v.chiave] ? String(ore[v.chiave]).replace('.', ',') : ''} placeholder="0"
              onChange={e => scrivi(v.chiave, e.target.value)}
              className="w-14 h-11 text-center text-base font-bold border border-gray-300 rounded-xl flex-shrink-0" />
            <button type="button" onClick={() => cambia(v.chiave, 0.5)} aria-label="Aggiungi mezz'ora"
              className="w-11 h-11 rounded-xl bg-steelex-orange text-white flex items-center justify-center active:opacity-80 flex-shrink-0">
              <Plus size={18} />
            </button>
          </div>
        ))}
      </div>

      {nascoste > 0 && (
        <button type="button" onClick={() => setTutte(true)} className="w-full py-2.5 rounded-xl border border-dashed border-gray-300 text-sm text-gray-600 font-medium">
          + Altre lavorazioni del cantiere ({nascoste})
        </button>
      )}

      <div className={`text-sm font-semibold text-center rounded-xl py-2 ${giusto ? 'bg-green-50 text-green-700' : 'bg-amber-50 text-amber-700'}`}>
        {totale == null ? `Assegnate ${NUM(assegnate)} h`
          : giusto ? `✓ ${NUM(assegnate)} h su ${NUM(totale)} h`
            : mancano > 0 ? `Mancano ${NUM(mancano)} h (assegnate ${NUM(assegnate)} su ${NUM(totale)})`
              : `${NUM(-mancano)} h in più (assegnate ${NUM(assegnate)} su ${NUM(totale)})`}
      </div>

      <button type="button" onClick={conferma} disabled={!giusto || salvo}
        className="w-full py-3.5 rounded-xl bg-steelex-orange text-white font-bold text-base disabled:opacity-40 flex items-center justify-center gap-2">
        {salvo ? <Loader2 size={18} className="animate-spin" /> : <Check size={18} />} Conferma ore
      </button>
    </div>
  )
}
