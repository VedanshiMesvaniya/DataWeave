import { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import dayjs from 'dayjs'
import { FileText, Loader2, X } from 'lucide-react'
import { getDocumentChunks } from '../services/api.js'

function formatBytes(bytes) {
  const value = Number(bytes)
  if (!value || value < 0) return '—'
  const units = ['B', 'KB', 'MB', 'GB']
  let size = value
  let unit = 0
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024
    unit += 1
  }
  return `${size < 10 && unit > 0 ? size.toFixed(1) : Math.round(size)} ${units[unit]}`
}

function fileExtension(name) {
  const dot = (name || '').lastIndexOf('.')
  return dot > 0 ? name.slice(dot + 1).toUpperCase() : 'FILE'
}

export default function DocumentDetailModal({ doc, onClose }) {
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [detail, setDetail] = useState(null)

  useEffect(() => {
    if (!doc?.id) return undefined
    let cancelled = false
    setLoading(true)
    setError('')
    setDetail(null)

    getDocumentChunks(doc.id)
      .then((data) => {
        if (!cancelled) setDetail(data)
      })
      .catch((err) => {
        console.error('Failed to load document details:', err)
        if (!cancelled) setError('Could not load chunk details from the vector store.')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })

    return () => {
      cancelled = true
    }
  }, [doc?.id])

  useEffect(() => {
    if (!doc) return undefined
    const onKeyDown = (event) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [doc, onClose])

  if (!doc) return null

  const meta = detail?.document || doc
  const chunks = detail?.chunks || []
  const versions = detail?.versions || []

  return createPortal(
    <div className="dialog-backdrop" role="presentation" onClick={onClose}>
      <div
        className="dialog-card doc-detail-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="doc-detail-title"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="doc-detail-modal__header">
          <div className="doc-detail-modal__title-group">
            <span className="doc-detail-modal__icon" aria-hidden="true">
              <FileText size={18} />
            </span>
            <div className="doc-detail-modal__title-wrap">
              <p className="dialog-card__eyebrow">Document details</p>
              <h3 id="doc-detail-title" className="doc-detail-modal__title">
                {meta.name}
              </h3>
            </div>
          </div>
          <button
            type="button"
            className="doc-detail-modal__close"
            onClick={onClose}
            aria-label="Close document details"
          >
            <X size={20} />
          </button>
        </div>

        <div className="doc-detail-modal__meta-grid">
          <div className="doc-detail-stat">
            <span className="doc-detail-stat__label">Type</span>
            <strong className="doc-detail-stat__value">{fileExtension(meta.name)}</strong>
          </div>
          <div className="doc-detail-stat">
            <span className="doc-detail-stat__label">Size</span>
            <strong className="doc-detail-stat__value">{formatBytes(meta.sizeBytes)}</strong>
          </div>
          <div className="doc-detail-stat">
            <span className="doc-detail-stat__label">Chunks</span>
            <strong className="doc-detail-stat__value">{meta.chunks ?? chunks.length}</strong>
          </div>
          <div className="doc-detail-stat">
            <span className="doc-detail-stat__label">Versions</span>
            <strong className="doc-detail-stat__value">{meta.versionCount ?? (versions.length || 1)}</strong>
          </div>
          <div className="doc-detail-stat doc-detail-stat--wide">
            <span className="doc-detail-stat__label">Added</span>
            <strong className="doc-detail-stat__value">
              {meta.ingestedAt ? dayjs(meta.ingestedAt).format('MMM D, YYYY · HH:mm') : '—'}
            </strong>
          </div>
          <div className="doc-detail-stat doc-detail-stat--wide">
            <span className="doc-detail-stat__label">Document ID</span>
            <strong className="doc-detail-stat__value doc-detail-stat__value--mono">
              {meta.id}
            </strong>
          </div>
        </div>

        <div className="doc-detail-modal__chunks-section">
          <div className="doc-detail-modal__section-head">
            <span>Stored chunks</span>
            <span className="doc-detail-modal__chunk-count">
              {loading ? 'Loading…' : `${chunks.length} loaded`}
            </span>
          </div>

          <div className="doc-detail-modal__chunks scrollbar-auto">
            {loading ? (
              <div className="doc-detail-modal__state">
                <Loader2 size={18} className="spin" />
                <span>Loading chunks…</span>
              </div>
            ) : error ? (
              <p className="doc-detail-modal__state doc-detail-modal__state--error">{error}</p>
            ) : chunks.length === 0 ? (
              <p className="doc-detail-modal__state">No stored chunks found for this document.</p>
            ) : (
              chunks.map((chunk, idx) => (
                <article key={chunk.chunk_id || idx} className="doc-chunk-item">
                  <div className="doc-chunk-item__head">
                    <span className="doc-chunk-item__index">Chunk {idx + 1}</span>
                    <span className="doc-chunk-item__meta">
                      {chunk.chunk_type || 'prose'}
                      {chunk.page_number ? ` · Page ${chunk.page_number}` : ''}
                      {chunk.token_count ? ` · ${chunk.token_count} tok` : ''}
                    </span>
                  </div>
                  <p className="doc-chunk-item__content">{chunk.content}</p>
                </article>
              ))
            )}
          </div>
        </div>
      </div>
    </div>,
    document.body,
  )
}
