import { Outlet, NavLink, useNavigate, useLocation } from 'react-router-dom'
import { useAuth } from '../lib/auth'
import { LayoutDashboard, HardHat, LogOut, Menu, X, Users, Bell, BellOff, Star, BookUser, ClipboardList, CalendarDays, AlertTriangle, StickyNote, LayoutGrid, Clock, UserCog, ChevronDown, Settings, Wrench } from 'lucide-react'
import { useState, useEffect } from 'react'
import { useQuery } from 'react-query'
import { registraPushNotifications, disattivaPushNotifications, supportaNotifiche, risincronizzaPush } from '../lib/push'
import api from '../lib/api'
import Avatar from './Avatar'

// Menù raggruppato per area: le voci sciolte in cima (Dashboard, Cantieri) e in
// fondo (account) restano sempre visibili, le altre stanno in gruppi richiudibili.
const navGruppi = [
  { id: 'principale', items: [
    { to: '/', label: 'Dashboard', icon: LayoutDashboard, end: true },
    { to: '/cantieri', label: 'Cantieri', icon: HardHat, roles: ['admin','capo_cantiere','capo_cantiere_sub','direzione_lavori','amministrazione','architetto','responsabile_sicurezza','artigiano','fornitore','cliente'] },
  ]},
  { id: 'squadre', titolo: 'Squadre e ore', icon: Wrench, items: [
    { to: '/gantt-operatori', label: 'Gantt Operatori', icon: LayoutGrid, roles: ['admin','capo_cantiere','capo_cantiere_sub','amministrazione'] },
    { to: '/rapportini', label: 'Rapportini', icon: ClipboardList, roles: ['admin','capo_cantiere','capo_cantiere_sub','direzione_lavori','amministrazione','artigiano'] },
    { to: '/ore-lavorate', label: 'Ore Lavorate', icon: Clock, roles: ['admin', 'amministrazione', 'artigiano', 'operativo', 'capo_cantiere', 'capo_cantiere_sub'] },
  ]},
  { id: 'ufficio', titolo: 'Rubrica e appunti', icon: BookUser, items: [
    { to: '/artigiani', label: 'Rubrica', icon: BookUser, roles: ['admin','capo_cantiere','capo_cantiere_sub','direzione_lavori','amministrazione'] },
    { to: '/appunti', label: 'Appunti', icon: StickyNote, roles: ['admin', 'amministrazione'] },
  ]},
  { id: 'admin', titolo: 'Amministrazione', icon: Settings, items: [
    { to: '/utenti', label: 'Utenti', icon: Users, adminOnly: true },
    { to: '/error-log', label: 'Error Log', icon: AlertTriangle, adminOnly: true },
  ]},
  // Per tutti: preferenze personali (quali notifiche ricevere)
  { id: 'account', items: [
    { to: '/account', label: 'Il mio account', icon: UserCog },
  ]},
]

// Con poche voci (operativi, clienti, fornitori…) i gruppi sarebbero solo ingombro
const SOGLIA_GRUPPI = 7

function filtraNav(items, utente) {
  const isOperativo = utente?.ruolo === 'artigiano' && utente?.tipo_professione === 'Operativo Interno'
  return items.filter(i => {
    if (i.adminOnly) return utente?.ruolo === 'admin'
    if (i.roles) return i.roles.includes(utente?.ruolo)
    return true
  }).filter(i => {
    // operativo interno: dashboard (registrazione rapportini) + registro ore personali
    if (isOperativo) return i.to === '/' || i.to === '/ore-lavorate' || i.to === '/account'
    return true
  })
}

// true se il percorso attuale corrisponde alla voce (stessa logica di NavLink)
const voceAttiva = (to, end, path) => end ? path === to : (path === to || path.startsWith(to + '/'))

function MenuNav({ utente, nonLette, mobile, onNaviga }) {
  const { pathname } = useLocation()
  const gruppi = navGruppi
    .map(g => ({ ...g, items: filtraNav(g.items, utente) }))
    .filter(g => g.items.length)
  const totale = gruppi.reduce((n, g) => n + g.items.length, 0)
  const raggruppa = totale >= SOGLIA_GRUPPI

  // Gruppi aperti: ricordati sul dispositivo; quello della pagina attuale è sempre aperto
  const [aperti, setAperti] = useState(() => {
    try { return JSON.parse(localStorage.getItem('menu_gruppi_aperti')) || {} } catch { return {} }
  })
  const toggle = id => setAperti(a => {
    const n = { ...a, [id]: !a[id] }
    try { localStorage.setItem('menu_gruppi_aperti', JSON.stringify(n)) } catch {}
    return n
  })

  const classeVoce = ({ isActive }) => mobile
    ? `flex items-center gap-3 px-3 py-3 rounded-lg font-medium transition-colors ${isActive ? 'bg-steelex-orange text-white' : 'text-gray-700 hover:bg-gray-100'}`
    : `flex items-center gap-3 px-3 py-2.5 rounded-xl font-medium transition-colors text-sm ${isActive ? 'bg-steelex-orange text-white shadow-sm' : 'text-gray-300 hover:bg-white/10 hover:text-white'}`

  const voce = ({ to, label, icon: Icon, end }, rientrata) => (
    <NavLink key={to} to={to} end={end} onClick={onNaviga}
      className={p => `${classeVoce(p)} ${rientrata ? (mobile ? 'pl-6' : 'pl-5') : ''}`}>
      <div className="relative">
        {!mobile && to === '/account' ? <Avatar utente={utente} size={22} ingrandibile={false} /> : <Icon size={mobile ? 20 : 18} />}
        {!mobile && to === '/' && nonLette > 0 && (
          <span className="absolute -top-1.5 -right-1.5 w-4 h-4 bg-red-500 rounded-full text-white text-[9px] font-bold flex items-center justify-center">
            {nonLette > 9 ? '9+' : nonLette}
          </span>
        )}
      </div>
      {label}
    </NavLink>
  )

  if (!raggruppa) return gruppi.flatMap(g => g.items).map(i => voce(i, false))

  return gruppi.map(g => {
    if (!g.titolo) return <div key={g.id} className="space-y-1">{g.items.map(i => voce(i, false))}</div>
    const contieneAttiva = g.items.some(i => voceAttiva(i.to, i.end, pathname))
    const aperto = contieneAttiva || !!aperti[g.id]
    const IconaG = g.icon
    return (
      <div key={g.id} className="space-y-1">
        <button type="button" onClick={() => !contieneAttiva && toggle(g.id)}
          className={`w-full flex items-center gap-3 px-3 rounded-lg font-semibold transition-colors ${
            mobile ? 'py-3 text-sm text-gray-500 hover:bg-gray-100' : 'py-2 text-xs text-gray-400 hover:bg-white/10 hover:text-white'
          } ${contieneAttiva ? (mobile ? 'text-gray-800' : 'text-white') : ''}`}>
          <IconaG size={mobile ? 18 : 16} />
          <span className="flex-1 text-left">{g.titolo}</span>
          <ChevronDown size={16} className={`transition-transform ${aperto ? 'rotate-180' : ''} ${contieneAttiva ? 'opacity-30' : ''}`} />
        </button>
        {aperto && g.items.map(i => voce(i, true))}
      </div>
    )
  })
}

export default function Layout() {
  const { utente, logout, aggiornaUtente } = useAuth()
  const navigate = useNavigate()
  const [menuOpen, setMenuOpen] = useState(false)
  const [notifiche, setNotifiche] = useState(null)

  useEffect(() => {
    if (!supportaNotifiche()) return
    if (!['admin','capo_cantiere','capo_cantiere_sub','direzione_lavori','fornitore','cliente'].includes(utente?.ruolo)) return
    // Ri-registra il dispositivo sul server a ogni apertura (auto-riparazione)
    risincronizzaPush().then(ok => setNotifiche(ok))
  }, [utente])

  const toggleNotifiche = async () => {
    if (notifiche) {
      await disattivaPushNotifications()
      setNotifiche(false)
    } else {
      const ok = await registraPushNotifications()
      setNotifiche(ok)
      if (ok) alert('✅ Notifiche attivate!')
      else alert('⚠️ Non è stato possibile attivare le notifiche.')
    }
  }

  const handleLogout = () => { logout(); navigate('/login') }
  const mostraNotificheBell = supportaNotifiche() && ['admin','capo_cantiere','capo_cantiere_sub','direzione_lavori','fornitore','cliente'].includes(utente?.ruolo)

  // Badge notifiche non lette
  const { data: notificheInApp = [] } = useQuery(
    'notifiche-inapp',
    () => api.get('/notifiche/inapp', { _skipLog: true }).then(r => r.data),
    { staleTime: 30000, refetchInterval: 60000, enabled: !!utente }
  )
  const nonLette = notificheInApp.filter(n => !n.letta).length

  return (
    <div className="h-screen flex flex-col bg-gray-50">

      {/* Header mobile (sm e sotto) */}
      <header className="sm:hidden bg-steelex-dark text-white px-4 py-3 flex items-center justify-between shadow-lg sticky top-0 z-50">
        <img src="/logo-steelex.png" alt="STEELEX" className="h-12" />
        <div className="flex items-center gap-1">
          <NavLink to="/account" className="p-1" title="Il mio account">
            <Avatar utente={utente} size={34} ingrandibile={false} className="ring-2 ring-white/40" />
          </NavLink>
          {mostraNotificheBell && (
            <button onClick={toggleNotifiche}
              className={`p-2 rounded-lg transition-colors ${notifiche ? 'text-steelex-orange' : 'text-gray-400'}`}>
              {notifiche ? <Bell size={20} /> : <BellOff size={20} />}
            </button>
          )}
          <button onClick={handleLogout} className="p-2 hover:bg-white/10 rounded-lg transition-colors">
            <LogOut size={20} />
          </button>
          <button onClick={() => setMenuOpen(!menuOpen)} className="p-2 hover:bg-white/10 rounded-lg transition-colors">
            {menuOpen ? <X size={20} /> : <Menu size={20} />}
          </button>
        </div>
      </header>

      {/* Menu mobile */}
      {menuOpen && (
        <div className="sm:hidden absolute top-14 left-0 right-0 bg-white border-b border-gray-200 p-3 z-40 flex flex-col gap-1 shadow-lg max-h-[calc(100vh-4rem)] overflow-y-auto">
          <MenuNav utente={utente} nonLette={nonLette} mobile onNaviga={() => setMenuOpen(false)} />
        </div>
      )}

      <div className="flex flex-1 overflow-hidden">

        {/* Sidebar desktop */}
        {/* Sidebar sempre visibile: la shell è alta quanto lo schermo, scorre solo il contenuto */}
        <aside className="hidden sm:flex flex-col w-60 bg-steelex-dark text-white flex-shrink-0 h-full">

          {/* Logo */}
          <div className="px-4 py-5 border-b border-white/10">
            <img src="/logo-steelex.png" alt="STEELEX Cantieri" className="h-14 w-auto" />
          </div>

          {/* Nav */}
          <nav className="flex-1 p-3 space-y-1 overflow-y-auto">
            <MenuNav utente={utente} nonLette={nonLette} />
          </nav>

          {/* Footer sidebar: utente + azioni */}
          <div className="p-3 border-t border-white/10 space-y-1">
            {mostraNotificheBell && (
              <>
                <button onClick={toggleNotifiche}
                  className={`w-full flex items-center gap-3 px-3 py-2.5 rounded-xl text-sm font-medium transition-colors ${
                    notifiche ? 'text-steelex-orange hover:bg-white/10' : 'text-gray-400 hover:bg-white/10 hover:text-white'
                  }`}>
                  {notifiche ? <Bell size={18} /> : <BellOff size={18} />}
                  {notifiche ? 'Notifiche attive' : 'Attiva notifiche'}
                </button>
                {notifiche && (
                  <button
                    onClick={async () => {
                      try {
                        const r = await api.post('/notifiche/test-push')
                        const d = r.data
                        let msg = `Subscription: ${d.subscriptions}\nVAPID sub: ${d.vapid_sub || '?'}\n\n`
                        if (d.risultati?.length) {
                          d.risultati.forEach(r => {
                            msg += `${r.ok ? '✅' : '❌'} ${(r.tipo||'').toUpperCase()} status=${r.status??'?'}\n`
                            if (!r.ok) msg += `  → ${r.errore||''}\n  → ${r.risposta||''}\n`
                          })
                        } else { msg += d.dettaglio || 'Nessuna subscription' }
                        alert(msg)
                      } catch {
                        alert('❌ Errore invio test push')
                      }
                    }}
                    className="w-full flex items-center gap-3 px-3 py-2 rounded-xl text-xs text-gray-500 hover:bg-white/10 hover:text-white transition-colors">
                    <Star size={14} /> Test notifica push
                  </button>
                )}
              </>
            )}
            {/* Lingua registrazione — solo per operativi */}
            {utente?.ruolo === 'artigiano' && (
              <div className="px-3 py-2">
                <p className="text-xs text-gray-500 mb-1.5">Lingua registrazione</p>
                <div className="flex flex-wrap gap-1">
                  {[
                    { code: 'it', label: '🇮🇹 IT' },
                    { code: 'ro', label: '🇷🇴 RO' },
                    { code: 'en', label: '🇬🇧 EN' },
                    { code: 'de', label: '🇩🇪 DE' },
                    { code: 'fr', label: '🇫🇷 FR' },
                    { code: 'pl', label: '🇵🇱 PL' },
                    { code: 'uk', label: '🇺🇦 UK' },
                  ].map(l => (
                    <button key={l.code}
                      onClick={() => aggiornaUtente({ lingua_preferita: l.code })}
                      className={`px-2 py-0.5 rounded text-xs font-medium transition-colors ${
                        (utente?.lingua_preferita || 'it') === l.code
                          ? 'bg-steelex-orange text-white'
                          : 'bg-white/10 text-gray-300 hover:bg-white/20'
                      }`}>
                      {l.label}
                    </button>
                  ))}
                </div>
              </div>
            )}
            <div className="flex items-center gap-3 px-3 py-2.5 rounded-xl hover:bg-white/10 cursor-pointer group" onClick={handleLogout}>
              <Avatar utente={utente} size={32} className="ring-1 ring-white/30" ingrandibile={false} />
              <div className="flex-1 min-w-0">
                <p className="text-sm font-medium text-white truncate">{utente?.nome} {utente?.cognome}</p>
                <p className="text-xs text-gray-400 capitalize">{utente?.ruolo?.replace('_', ' ')}</p>
              </div>
              <LogOut size={15} className="text-gray-400 group-hover:text-white flex-shrink-0" />
            </div>
          </div>
        </aside>

        {/* Contenuto principale */}
        <main className="flex-1 overflow-y-auto flex flex-col">
          <div className="p-4 sm:p-6 flex-1">
            <Outlet />
          </div>
          {/* Firma in fondo ad ogni pagina */}
          <div className="px-4 pb-4 pt-2 text-center">
            <p className="text-[11px] text-gray-500 tracking-wide">
              Powered by <span className="font-medium text-gray-600">Geom. Michele Toffoletto</span>
            </p>
          </div>
        </main>
      </div>
    </div>
  )
}
