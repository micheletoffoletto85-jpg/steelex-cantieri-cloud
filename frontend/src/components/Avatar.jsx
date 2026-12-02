import { useState } from 'react'
import { createPortal } from 'react-dom'
import { X } from 'lucide-react'

// Foto profilo rotonda; senza foto mostra le iniziali.
// Se c'è la foto, al clic si apre ingrandita (tocca fuori o la X per chiudere).
export default function Avatar({ utente, size = 40, className = '', ingrandibile = true }) {
  const [aperta, setAperta] = useState(false)
  const iniziali = `${(utente?.nome || '?')[0] || ''}${(utente?.cognome || '')[0] || ''}`.toUpperCase()
  const stile = { width: size, height: size, fontSize: Math.round(size * 0.38) }
  if (utente?.foto_url) {
    const zoom = ingrandibile
    return (
      <>
        <img src={utente.foto_url} alt="" style={stile}
          onClick={zoom ? (e) => { e.stopPropagation(); setAperta(true) } : undefined}
          className={`rounded-full object-cover flex-shrink-0 ${zoom ? 'cursor-zoom-in' : ''} ${className}`} />
        {aperta && createPortal(
          <div className="fixed inset-0 z-[100] bg-black/80 flex flex-col items-center justify-center p-6"
            onClick={() => setAperta(false)}>
            <button className="absolute top-4 right-4 p-3 rounded-full bg-white/15 text-white" aria-label="Chiudi">
              <X size={24} />
            </button>
            <img src={utente.foto_url} alt="" className="max-w-[90vw] max-h-[75vh] rounded-2xl object-contain shadow-2xl" />
            <p className="mt-4 text-white font-medium text-lg">{utente.nome} {utente.cognome}</p>
            {utente.qualifica && <p className="text-white/70 text-sm">{utente.qualifica}</p>}
          </div>,
          document.body
        )}
      </>
    )
  }
  return (
    <div style={stile} className={`rounded-full bg-steelex-orange text-white font-semibold flex items-center justify-center flex-shrink-0 ${className}`}>
      {iniziali}
    </div>
  )
}
