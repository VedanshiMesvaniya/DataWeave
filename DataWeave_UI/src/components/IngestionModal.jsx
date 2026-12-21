import { createPortal } from 'react-dom'
import { Loader2 } from 'lucide-react'
import Button from './Button.jsx'
import IngestionCard from './IngestionCard.jsx'
import { useAppStore } from '../store/store.js'

/**
 * Floating popup card for live document ingestion / replacement progress.
 * Stays open while running and closes when the user clicks OK after completion.
 */
export default function IngestionModal() {
  const activeIngestion = useAppStore((state) => state.activeIngestion)
  const dismissIngestion = useAppStore((state) => state.dismissIngestion)

  if (!activeIngestion) return null

  const running = activeIngestion.status === 'running'

  return createPortal(
    <div
      className="dialog-backdrop ingest-modal__backdrop"
      role="presentation"
      onClick={!running ? dismissIngestion : undefined}
    >
      <div
        className="dialog-card ingest-modal"
        role="dialog"
        aria-modal="true"
        aria-label="Document ingestion progress"
        onClick={(event) => event.stopPropagation()}
      >
        <IngestionCard message={activeIngestion} defaultOpen />
        <div className="ingest-modal__footer">
          <Button
            variant="primary"
            className="ingest-modal__ok"
            disabled={running}
            onClick={dismissIngestion}
          >
            {running ? (
              <>
                <Loader2 size={15} className="spin" />
                <span>Processing…</span>
              </>
            ) : (
              <span>OK</span>
            )}
          </Button>
        </div>
      </div>
    </div>,
    document.body,
  )
}
