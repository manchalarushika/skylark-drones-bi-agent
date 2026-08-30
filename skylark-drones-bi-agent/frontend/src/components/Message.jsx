import React from 'react'
import ReactMarkdown from 'react-markdown'
import Chart from './Chart.jsx'

function KPICards({ kpis }) {
  if (!kpis || !kpis.length) return null
  return (
    <div className="kpi-grid">
      {kpis.map((k, i) => (
        <div className="kpi-card" key={i}>
          <div className="kpi-value">{k.value}</div>
          <div className="kpi-label">{k.label}</div>
          {k.hint && <div className="kpi-hint">{k.hint}</div>}
        </div>
      ))}
    </div>
  )
}

function DataTable({ table }) {
  if (!table || !table.columns) return null
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>{table.columns.map((c, i) => <th key={i}>{c}</th>)}</tr>
        </thead>
        <tbody>
          {table.rows.map((row, i) => (
            <tr key={i}>{row.map((cell, j) => <td key={j}>{String(cell)}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export default function Message({ msg }) {
  const isUser = msg.role === 'user'
  return (
    <div className={`msg-row ${isUser ? 'user' : 'assistant'}`}>
      <div className="avatar">{isUser ? 'You' : 'AI'}</div>
      <div className="msg-content">
        {isUser ? (
          <div className="bubble user-bubble">{msg.content}</div>
        ) : (
          <div className="bubble ai-bubble">
            <KPICards kpis={msg.kpis} />
            <div className="markdown">
              <ReactMarkdown>{msg.content}</ReactMarkdown>
            </div>
            {msg.chart && <Chart chart={msg.chart} />}
            <DataTable table={msg.table} />
            {msg.caveats && msg.caveats.length > 0 && (
              <div className="caveats">
                <strong>Data quality notes</strong>
                <ul>{msg.caveats.map((c, i) => <li key={i}>{c}</li>)}</ul>
              </div>
            )}
            {msg.source && <div className="source">Source: {msg.source}</div>}
          </div>
        )}
      </div>
    </div>
  )
}
