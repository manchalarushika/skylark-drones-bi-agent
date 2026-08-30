// Central API client. Base URL comes from an env var at build time so the
// same frontend build can point at localhost or a hosted backend.
const BASE = import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000'

async function req(path, options = {}) {
  const res = await fetch(`${BASE}${path}`, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  })
  if (!res.ok) {
    let detail = `Request failed (${res.status})`
    try {
      const j = await res.json()
      detail = j.detail || j.answer || detail
    } catch (_) {}
    throw new Error(detail)
  }
  return res.json()
}

export const getHealth = () => req('/api/health')
export const getExamples = () => req('/api/examples')
export const testConnection = () => req('/api/connection')
export const sendChat = (message, history = []) =>
  req('/api/chat', { method: 'POST', body: JSON.stringify({ message, history }) })
