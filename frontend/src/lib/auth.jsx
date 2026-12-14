import { createContext, useContext, useState, useEffect } from 'react'
import { useQueryClient } from 'react-query'
import api from './api'

const AuthContext = createContext(null)

export function AuthProvider({ children }) {
  const [utente, setUtente] = useState(null)
  const [loading, setLoading] = useState(true)
  // Al cambio utente si buttano i dati in memoria: sullo stesso telefono il nuovo
  // utente non deve vedere (nemmeno per pochi minuti) quelli del precedente
  const queryClient = useQueryClient()

  useEffect(() => {
    const token = localStorage.getItem('token')
    if (token) {
      api.get('/auth/me', { timeout: 8000 })
        .then(r => setUtente(r.data))
        .catch(() => localStorage.removeItem('token'))
        .finally(() => setLoading(false))
    } else {
      setLoading(false)
    }
  }, [])

  const login = async (email, password) => {
    const r = await api.post('/auth/login', { email: (email || '').trim().toLowerCase(), password })
    queryClient.clear()
    localStorage.setItem('token', r.data.access_token)
    if (r.data.refresh_token) localStorage.setItem('refresh_token', r.data.refresh_token)
    setUtente(r.data.utente)
    return r.data.utente
  }

  const logout = () => {
    localStorage.removeItem('token')
    localStorage.removeItem('refresh_token')
    queryClient.clear()
    setUtente(null)
  }

  const aggiornaUtente = async (patch) => {
    const r = await api.patch('/auth/me', patch)
    setUtente(r.data)
    return r.data
  }

  return (
    <AuthContext.Provider value={{ utente, loading, login, logout, aggiornaUtente }}>
      {children}
    </AuthContext.Provider>
  )
}

export const useAuth = () => useContext(AuthContext)
