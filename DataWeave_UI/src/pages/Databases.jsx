import { useCallback, useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { ArrowLeft, Database, KeyRound, Plus, RefreshCw, Trash2 } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { toast } from 'sonner'
import Button from '../components/Button.jsx'
import {
  createDatabase,
  deleteDatabase,
  getDatabaseEngines,
  getDatabases,
  syncDatabaseSchema,
  testDatabase,
} from '../services/api.js'
import { useAppStore } from '../store/store.js'

function buildDefaultParams(engine) {
  const params = {}
  for (const field of engine?.form_fields || []) {
    if (field.type === 'boolean') params[field.name] = Boolean(field.default)
    else params[field.name] = field.default ?? ''
  }
  return params
}

export default function Databases() {
  const navigate = useNavigate()
  const adminToken = useAppStore((state) => state.adminToken)
  const setAdminToken = useAppStore((state) => state.setAdminToken)
  const databases = useAppStore((state) => state.databases)
  const refreshDatabases = useAppStore((state) => state.refreshDatabases)

  const [tokenInput, setTokenInput] = useState(adminToken || '')
  const [engines, setEngines] = useState([])
  const [selectedEngineKey, setSelectedEngineKey] = useState('')
  const [dbId, setDbId] = useState('')
  const [displayName, setDisplayName] = useState('')
  const [params, setParams] = useState({})
  const [allowValueSampling, setAllowValueSampling] = useState(false)
  const [loading, setLoading] = useState(false)
  const [busyId, setBusyId] = useState(null)
  const [testing, setTesting] = useState(false)
  const [saving, setSaving] = useState(false)
  const [statusError, setStatusError] = useState('')
  const [testResult, setTestResult] = useState(null)
  const [deleteTarget, setDeleteTarget] = useState(null)

  const activeEngine = engines.find((e) => e.key === selectedEngineKey) || engines[0] || null

  const loadAll = useCallback(
    async (token) => {
      if (!token) {
        setEngines([])
        setStatusError('')
        return
      }
      setLoading(true)
      setStatusError('')
      try {
        const [engineData, dbData] = await Promise.all([
          getDatabaseEngines(token),
          getDatabases(token),
        ])
        const list = engineData?.engines || []
        setEngines(list)
        if (list.length && !selectedEngineKey) {
          setSelectedEngineKey(list[0].key)
          setParams(buildDefaultParams(list[0]))
        }
        useAppStore.setState({ databases: dbData?.databases || [] })
      } catch (err) {
        const detail =
          err?.response?.data?.detail ||
          'Could not load databases. Check your X-Admin-Token and DB_ADMIN_TOKEN setting.'
        setStatusError(detail)
        setEngines([])
      } finally {
        setLoading(false)
      }
    },
    [selectedEngineKey],
  )

  useEffect(() => {
    if (adminToken) loadAll(adminToken)
  }, [adminToken, loadAll])

  const handleSaveToken = async (event) => {
    event.preventDefault()
    const clean = tokenInput.trim()
    setAdminToken(clean)
    if (!clean) {
      setEngines([])
      useAppStore.setState({ databases: [] })
      return
    }
    await loadAll(clean)
  }

  const handleEngineChange = (nextKey) => {
    setSelectedEngineKey(nextKey)
    const eng = engines.find((e) => e.key === nextKey)
    setParams(buildDefaultParams(eng))
    setTestResult(null)
  }

  const handleParamChange = (name, value) => {
    setParams((prev) => ({ ...prev, [name]: value }))
    setTestResult(null)
  }

  const handleTest = async () => {
    if (!activeEngine || !adminToken) return
    setTesting(true)
    setTestResult(null)
    try {
      const res = await testDatabase({ engine: activeEngine.key, params }, adminToken)
      setTestResult(res)
      if (res.ok) toast.success('Connection test succeeded.')
      else toast.error(res.error || 'Connection test failed.')
    } catch (err) {
      const detail = err?.response?.data?.detail || 'Connection test failed.'
      setTestResult({ ok: false, error: detail })
      toast.error(detail)
    } finally {
      setTesting(false)
    }
  }

  const handleCreate = async (event) => {
    event.preventDefault()
    if (!activeEngine || !adminToken) return
    setSaving(true)
    try {
      const saved = await createDatabase(
        {
          db_id: dbId.trim(),
          engine: activeEngine.key,
          name: displayName.trim() || dbId.trim(),
          params,
          allow_value_sampling: allowValueSampling,
        },
        adminToken,
      )
      toast.success(`Saved database "${saved.db_id}".`)
      setDbId('')
      setDisplayName('')
      setParams(buildDefaultParams(activeEngine))
      setAllowValueSampling(false)
      setTestResult(null)
      await refreshDatabases(adminToken)
    } catch (err) {
      const detail = err?.response?.data?.detail || 'Could not save database.'
      toast.error(detail)
    } finally {
      setSaving(false)
    }
  }

  const handleSync = async (targetId) => {
    setBusyId(targetId)
    try {
      const res = await syncDatabaseSchema(targetId, adminToken)
      toast.success(`Synced ${res.tables_synced ?? 0} table(s) for "${targetId}".`)
    } catch (err) {
      toast.error(err?.response?.data?.detail || 'Schema sync failed.')
    } finally {
      setBusyId(null)
    }
  }

  const confirmDelete = async () => {
    if (!deleteTarget) return
    setBusyId(deleteTarget.db_id)
    try {
      await deleteDatabase(deleteTarget.db_id, adminToken)
      toast.success(`Deleted "${deleteTarget.db_id}".`)
      await refreshDatabases(adminToken)
    } catch (err) {
      toast.error(err?.response?.data?.detail || 'Delete failed.')
    } finally {
      setBusyId(null)
      setDeleteTarget(null)
    }
  }

  return (
    <section className="page settings-page databases-page">
      <div className="section__header settings-page__header">
        <div>
          <h2 className="section__title">Databases</h2>
          <p className="section__subtitle">
            Connect read-only databases and sync schemas per database ID.
          </p>
        </div>
        <Button variant="secondary" onClick={() => navigate('/chat')}>
          <ArrowLeft size={15} />
          <span>Back to Chat</span>
        </Button>
      </div>

      <section className="settings-panel">
        <div className="settings-panel__heading">
          <div className="settings-panel__title-wrap">
            <KeyRound size={16} />
            <h3 className="settings-panel__title">Admin Token</h3>
          </div>
          <span className="settings-panel__rule" />
        </div>
        <form className="db-token-row" onSubmit={handleSaveToken}>
          <input
            type="password"
            className="dialog-card__input"
            placeholder="Enter DB_ADMIN_TOKEN (stored for this tab only)"
            value={tokenInput}
            onChange={(e) => setTokenInput(e.target.value)}
            autoComplete="off"
          />
          <Button type="submit" variant="primary" disabled={loading}>
            {loading ? 'Checking…' : 'Unlock'}
          </Button>
        </form>
        {statusError ? <p className="db-error">{statusError}</p> : null}
      </section>

      {adminToken && !statusError ? (
        <>
          <section className="settings-panel">
            <div className="settings-panel__heading">
              <div className="settings-panel__title-wrap">
                <Database size={16} />
                <h3 className="settings-panel__title">Connected Databases</h3>
              </div>
              <span className="settings-panel__rule" />
            </div>

            <div className="doc-list">
              {databases.map((db) => (
                <div key={db.db_id} className="doc-row">
                  <div>
                    <p className="doc-row__title">
                      {db.name}{' '}
                      <span className="doc-row__badge">({db.db_id})</span>
                    </p>
                    <p className="doc-row__meta">
                      Engine: {db.engine} · Value sampling:{' '}
                      {db.allow_value_sampling ? 'On' : 'Off'}
                      {db.is_default ? ' · Default (.env)' : ''}
                    </p>
                  </div>
                  <div className="doc-row__actions">
                    <Button
                      variant="secondary"
                      disabled={busyId === db.db_id}
                      onClick={() => handleSync(db.db_id)}
                    >
                      <RefreshCw size={14} />
                      <span>{busyId === db.db_id ? 'Syncing…' : 'Sync Schema'}</span>
                    </Button>
                    {!db.is_default ? (
                      <Button
                        variant="danger"
                        disabled={busyId === db.db_id}
                        onClick={() => setDeleteTarget(db)}
                      >
                        <Trash2 size={14} />
                        <span>Delete</span>
                      </Button>
                    ) : null}
                  </div>
                </div>
              ))}
            </div>
          </section>

          <section className="settings-panel">
            <div className="settings-panel__heading">
              <div className="settings-panel__title-wrap">
                <Plus size={16} />
                <h3 className="settings-panel__title">Add Database Connection</h3>
              </div>
              <span className="settings-panel__rule" />
            </div>

            <form className="db-form" onSubmit={handleCreate}>
              <div className="grid">
                <div className="setting-row">
                  <label htmlFor="db-id">Database ID</label>
                  <input
                    id="db-id"
                    type="text"
                    placeholder="sales_2026"
                    value={dbId}
                    onChange={(e) => setDbId(e.target.value)}
                    pattern="[a-z0-9_-]{1,64}"
                    required
                  />
                </div>
                <div className="setting-row">
                  <label htmlFor="db-name">Display name</label>
                  <input
                    id="db-name"
                    type="text"
                    placeholder="Sales Database"
                    value={displayName}
                    onChange={(e) => setDisplayName(e.target.value)}
                  />
                </div>
              </div>

              <div className="setting-row">
                <label htmlFor="db-engine">Engine</label>
                <select
                  id="db-engine"
                  value={selectedEngineKey}
                  onChange={(e) => handleEngineChange(e.target.value)}
                >
                  {engines.map((eng) => (
                    <option key={eng.key} value={eng.key}>
                      {eng.name}
                    </option>
                  ))}
                </select>
              </div>

              {activeEngine ? (
                <div className="grid">
                  {activeEngine.form_fields.map((field) => (
                    <div key={field.name} className="setting-row">
                      <label htmlFor={`db-field-${field.name}`}>{field.label}</label>
                      {field.type === 'boolean' ? (
                        <input
                          id={`db-field-${field.name}`}
                          type="checkbox"
                          className="db-checkbox"
                          checked={Boolean(params[field.name])}
                          onChange={(e) => handleParamChange(field.name, e.target.checked)}
                        />
                      ) : (
                        <input
                          id={`db-field-${field.name}`}
                          type={field.type === 'password' ? 'password' : field.type === 'number' ? 'number' : 'text'}
                          placeholder={field.placeholder || ''}
                          required={field.required}
                          value={params[field.name] ?? ''}
                          onChange={(e) => handleParamChange(field.name, e.target.value)}
                        />
                      )}
                    </div>
                  ))}
                </div>
              ) : null}

              <label className="db-toggle">
                <input
                  type="checkbox"
                  checked={allowValueSampling}
                  onChange={(e) => setAllowValueSampling(e.target.checked)}
                />
                <span>
                  Allow value sampling (off by default — sampled column values are sent to AI
                  providers for exact-match grounding)
                </span>
              </label>

              {testResult ? (
                <p className={testResult.ok ? 'db-ok' : 'db-error'}>
                  {testResult.ok ? 'Connection OK.' : testResult.error || 'Connection failed.'}
                </p>
              ) : null}

              <div className="dialog-card__actions">
                <Button variant="secondary" disabled={testing || !activeEngine} onClick={handleTest}>
                  {testing ? 'Testing…' : 'Test Connection'}
                </Button>
                <Button type="submit" variant="primary" disabled={saving || !activeEngine}>
                  {saving ? 'Saving…' : 'Save Connection'}
                </Button>
              </div>
            </form>
          </section>
        </>
      ) : null}

      {deleteTarget
        ? createPortal(
            <div className="dialog-backdrop" role="presentation" onClick={() => setDeleteTarget(null)}>
              <div
                className="dialog-card"
                role="dialog"
                aria-modal="true"
                aria-labelledby="db-del-title"
                onClick={(event) => event.stopPropagation()}
              >
                <p className="dialog-card__eyebrow">Database action</p>
                <h3 id="db-del-title" className="dialog-card__title">
                  Delete saved database
                </h3>
                <p className="dialog-card__text">
                  Remove &quot;{deleteTarget.name}&quot; ({deleteTarget.db_id}), its cached
                  schemas, and local knowledge folder?
                </p>
                <div className="dialog-card__actions">
                  <Button variant="secondary" onClick={() => setDeleteTarget(null)}>
                    Cancel
                  </Button>
                  <Button variant="danger" onClick={confirmDelete}>
                    Delete
                  </Button>
                </div>
              </div>
            </div>,
            document.body,
          )
        : null}
    </section>
  )
}
