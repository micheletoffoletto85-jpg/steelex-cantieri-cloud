// Controllo nuova versione: quando l'app torna in primo piano confronta il bundle
// pubblicato su Vercel con quello caricato; se è cambiato ricarica la pagina,
// così una scheda lasciata aperta non resta mai con la versione vecchia.
function scriptAttuale() {
  const s = document.querySelector('script[type="module"][src*="/assets/"]')
  return s ? new URL(s.getAttribute('src'), location.href).pathname : null
}

async function controlla() {
  const mio = scriptAttuale()
  if (!mio) return // in sviluppo (vite dev) non c'è il bundle
  try {
    const html = await fetch('/', { cache: 'no-store' }).then(r => r.text())
    const m = html.match(/<script[^>]+type="module"[^>]+src="([^"]*\/assets\/[^"]+)"/)
    if (m && new URL(m[1], location.href).pathname !== mio) location.reload()
  } catch { /* offline: riproverò */ }
}

export function avviaControlloVersione() {
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') controlla()
  })
  window.addEventListener('focus', controlla)
  setInterval(() => { if (document.visibilityState === 'visible') controlla() }, 10 * 60 * 1000)
}
