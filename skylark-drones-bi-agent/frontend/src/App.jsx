import React, { useEffect, useRef, useState } from 'react'
import { sendChat, getExamples, getHealth } from './api.js'
import Message from './components/Message.jsx'

const FALLBACK_EXAMPLES = [
  'How is our pipeline looking?',
  'Which deals are at risk?',
  'What are our highest-value open deals?',
  'Which sectors have the strongest pipeline?',
  'Which work orders are delayed?',
  'What are our operational risks?',
  'Compare deals and work orders.',
  'Give me a leadership update.',
]

export default function App() {
  const [messages, setMessages] = useState([])
  const [input, setInput] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)
  const [examples, setExamples] = useState(FALLBACK_EXAMPLES)
  const [health, setHealth] = useState(null)
  const scrollRef = useRef(null)

  useEffect(() => {
    getExamples().then((r) => r.questions && setExamples(r.questions)).catch(() => {})
    getHealth().then(setHealth).catch(() => {})
  }, [])

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'smooth' })
  }, [messages, loading])

  async function ask(text) {
    const q = (text ?? input).trim()
    if (!q || loading) return
    setError(null)
    setInput('')
    const history = messages.map((m) => ({ role: m.role, content: m.content }))
    setMessages((m) => [...m, { role: 'user', content: q }])
    setLoading(true)
    try {
      const res = await sendChat(q, history)
      setMessages((m) => [...m, {
        role: 'assistant',
        content: res.answer,
        intent: res.intent,
        kpis: res.kpis,
        table: res.table,
        chart: res.chart,
        caveats: res.caveats,
        source: res.data_source,
      }])
    } catch (e) {
      setError(e.message || 'Something went wrong. Please try again.')
      setMessages((m) => [...m, {
        role: 'assistant',
        content: '⚠️ I hit an error reaching the analysis service. Please check the backend is running and try again.',
      }])
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="app">
      <header className="header">
        <div className="brand">
          <span className="logo">◈</span>
          <div>
            <h1>Skylark Drones BI Agent</h1>
            <p>Conversational business intelligence over your live monday.com boards</p>
          </div>
        </div>
        {health && (
          <div className={`status ${health.monday_configured ? 'ok' : 'warn'}`}>
            {health.monday_configured ? '● monday.com connected (read-only)' : '● monday.com token not set'}
          </div>
        )}
      </header>

      <div className="chat" ref={scrollRef}>
        {messages.length === 0 && (
          <div className="welcome">
            <h2>Ask a founder-level question</h2>
            <p>I read your Deals and Work Orders boards live, compute the metrics in Python, and explain the result.</p>
            <div className="examples">
              {examples.map((ex, i) => (
                <button key={i} className="example-chip" onClick={() => ask(ex)} disabled={loading}>
                  {ex}
                </button>
              ))}
            </div>
          </div>
        )}

        {messages.map((m, i) => <Message key={i} msg={m} />)}

        {loading && (
          <div className="msg-row assistant">
            <div className="avatar">AI</div>
            <div className="msg-content">
              <div className="bubble ai-bubble">
                <div className="typing"><span></span><span></span><span></span></div>
                <div className="typing-label">Reading monday.com and computing metrics…</div>
              </div>
            </div>
          </div>
        )}
      </div>

      {error && <div className="error-banner">{error}</div>}

      <div className="composer">
        <input
          value={input}
          placeholder="e.g. Which sectors have the strongest pipeline?"
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && ask()}
          disabled={loading}
        />
        <button onClick={() => ask()} disabled={loading || !input.trim()}>
          {loading ? '…' : 'Send'}
        </button>
      </div>
      <footer className="footer">
        Read-only • Metrics computed in Python • Never invents missing data
      </footer>
    </div>
  )
}
