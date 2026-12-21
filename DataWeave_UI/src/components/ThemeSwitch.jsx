import { useAppStore } from '../store/store.js'

export default function ThemeSwitch() {
  const settings = useAppStore((state) => state.settings)
  const updateSettings = useAppStore((state) => state.updateSettings)
  const current = settings?.theme || 'academic-dark'
  const isDark = current === 'academic-dark'

  const toggle = () => {
    updateSettings({ theme: isDark ? 'academic-light' : 'academic-dark' })
  }

  return (
    <button
      type="button"
      className="theme-pill-toggle"
      aria-pressed={isDark}
      onClick={toggle}
      aria-label={isDark ? 'Switch to Day Light theme' : 'Switch to Midnight theme'}
      title={isDark ? 'Midnight' : 'Day Light'}
    >
      <span className="theme-pill-toggle__icon theme-pill-toggle__icon--sun" aria-hidden="true">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round">
          <circle cx="12" cy="12" r="4.2" />
          <line x1="12" y1="2.5" x2="12" y2="5" />
          <line x1="12" y1="19" x2="12" y2="21.5" />
          <line x1="4.9" y1="4.9" x2="6.7" y2="6.7" />
          <line x1="17.3" y1="17.3" x2="19.1" y2="19.1" />
          <line x1="2.5" y1="12" x2="5" y2="12" />
          <line x1="19" y1="12" x2="21.5" y2="12" />
          <line x1="4.9" y1="19.1" x2="6.7" y2="17.3" />
          <line x1="17.3" y1="6.7" x2="19.1" y2="4.9" />
        </svg>
      </span>
      <span className="theme-pill-toggle__icon theme-pill-toggle__icon--moon" aria-hidden="true">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round">
          <path d="M20.5 14.5A8.5 8.5 0 0 1 9.5 3.5a8.5 8.5 0 1 0 11 11Z" />
        </svg>
      </span>
      <span className="theme-pill-toggle__thumb" aria-hidden="true" />
    </button>
  )
}
