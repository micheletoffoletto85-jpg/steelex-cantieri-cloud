// Foto profilo rotonda; senza foto mostra le iniziali
export default function Avatar({ utente, size = 40, className = '' }) {
  const iniziali = `${(utente?.nome || '?')[0] || ''}${(utente?.cognome || '')[0] || ''}`.toUpperCase()
  const stile = { width: size, height: size, fontSize: Math.round(size * 0.38) }
  if (utente?.foto_url) {
    return <img src={utente.foto_url} alt="" style={stile} className={`rounded-full object-cover flex-shrink-0 ${className}`} />
  }
  return (
    <div style={stile} className={`rounded-full bg-steelex-orange text-white font-semibold flex items-center justify-center flex-shrink-0 ${className}`}>
      {iniziali}
    </div>
  )
}
