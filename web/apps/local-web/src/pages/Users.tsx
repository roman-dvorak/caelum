import { useCallback, useEffect, useState } from 'react'
import type { ApiKeySummary, CreatedApiKey, Role, UserSummary } from '@caelum/api-client'
import {
  Button,
  Field,
  Loading,
  Message,
  PageHeader,
  Panel,
  TrashIcon,
  DOCS_URL,
  formatTimestamp,
  inputClass,
} from '@caelum/ui'
import { useAuth } from '../authContext.ts'
import { localApiClient } from '../services/client.ts'

export function Users() {
  const { context } = useAuth()
  const [users, setUsers] = useState<UserSummary[] | null>(null)
  const [message, setMessage] = useState<{ kind: 'error' | 'success'; text: string } | null>(null)

  const [reloadToken, setReloadToken] = useState(0)
  const load = useCallback(async () => setReloadToken((n) => n + 1), [])

  useEffect(() => {
    let cancelled = false

    async function run() {
      try {
        const next = await localApiClient.listUsers()
        if (!cancelled) setUsers(next)
      } catch (err) {
        if (!cancelled) {
          setMessage({ kind: 'error', text: err instanceof Error ? err.message : String(err) })
        }
      }
    }

    void run()
    return () => {
      cancelled = true
    }
  }, [reloadToken])

  // Stable, because the API keys panel re-fetches when it changes.
  const report = useCallback(
    (err: unknown) => setMessage({ kind: 'error', text: err instanceof Error ? err.message : String(err) }),
    [],
  )

  return (
    <>
      <PageHeader
        title="Accounts"
        description="Administrators control the camera; viewers only see the preview. Account details are stored outside the main config, so they never appear in the Settings editor."
      />

      {message ? <Message kind={message.kind}>{message.text}</Message> : null}

      <div className="mt-4 grid gap-4 lg:grid-cols-[1fr_20rem]">
        <Panel title="Users" bodyClassName="">
          {users === null ? (
            <div className="p-4">
              <Loading />
            </div>
          ) : (
            <table className="w-full border-collapse text-sm">
              <thead>
                <tr className="text-left text-label-sm tracking-[0.08em] text-ink-muted uppercase">
                  <th className="px-4 py-2 font-medium">User</th>
                  <th className="px-2 py-2 font-medium">Role</th>
                  <th className="hidden px-2 py-2 font-medium sm:table-cell">Last login</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {users.map((user) => (
                  <tr key={user.username} className="border-t border-border-subtle">
                    <td className="px-4 py-2 font-mono text-ink">
                      {user.username}
                      {user.username === context?.username ? (
                        <span className="ml-2 text-xs text-ink-muted">(you)</span>
                      ) : null}
                    </td>
                    <td className="px-2 py-2">
                      <select
                        value={user.role}
                        onChange={(e) => {
                          localApiClient
                            .updateUser(user.username, { role: e.target.value as Role })
                            .then(load)
                            .catch(report)
                        }}
                        className="border border-border bg-surface-0 px-2 py-1 text-xs text-ink rounded-md"
                      >
                        <option value="admin">admin</option>
                        <option value="viewer">viewer</option>
                      </select>
                    </td>
                    <td className="hidden px-2 py-2 font-mono text-xs text-ink-muted sm:table-cell">
                      {formatTimestamp(user.last_login_at)}
                    </td>
                    <td className="px-2 py-2 text-right">
                      {user.username === context?.username ? null : (
                        <button
                          type="button"
                          title={`Delete ${user.username}`}
                          onClick={() => {
                            if (!window.confirm(`Delete account "${user.username}"?`)) return
                            localApiClient.deleteUser(user.username).then(load).catch(report)
                          }}
                          className="p-1 text-ink-muted transition hover:text-error"
                        >
                          <TrashIcon size={15} />
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Panel>

        <div className="flex flex-col gap-4">
          <CreateUserForm
            onCreated={() => {
              setMessage({ kind: 'success', text: 'Account created.' })
              void load()
            }}
            onError={report}
          />
          <ChangePasswordForm
            onDone={() => setMessage({ kind: 'success', text: 'Password changed. Other sessions signed out.' })}
            onError={report}
          />
        </div>
      </div>

      <ApiKeys users={users ?? []} currentUser={context?.username ?? ''} onError={report} />
    </>
  )
}

function ApiKeys({
  users,
  currentUser,
  onError,
}: {
  users: UserSummary[]
  currentUser: string
  onError: (err: unknown) => void
}) {
  const [keys, setKeys] = useState<ApiKeySummary[] | null>(null)
  const [reloadToken, setReloadToken] = useState(0)
  const [name, setName] = useState('')
  const [owner, setOwner] = useState('')
  const [created, setCreated] = useState<CreatedApiKey | null>(null)

  useEffect(() => {
    let cancelled = false
    localApiClient
      .listApiKeys()
      .then((next) => {
        if (!cancelled) setKeys(next)
      })
      .catch((err: unknown) => {
        if (!cancelled) onError(err)
      })
    return () => {
      cancelled = true
    }
  }, [reloadToken, onError])

  const reload = () => setReloadToken((n) => n + 1)

  return (
    <div className="mt-4 grid gap-4 lg:grid-cols-[1fr_20rem]">
      <Panel title="API keys" bodyClassName="">
        <p className="px-4 pt-3 text-xs text-ink-muted">
          For scripts and integrations: send <code className="font-mono">Authorization: Bearer &lt;key&gt;</code>. A
          key acts as its account and stays valid until revoked.{' '}
          <a
            href={`${DOCS_URL}/guide/api.html`}
            target="_blank"
            rel="noreferrer noopener"
            className="text-sky underline-offset-4 hover:underline"
          >
            API guide
          </a>
        </p>
        {created ? (
          <div className="m-4 flex flex-col gap-2">
            <Message kind="success">Key “{created.name}” created. Copy it now — it will not be shown again.</Message>
            <input
              readOnly
              value={created.key}
              onFocus={(e) => e.currentTarget.select()}
              className={`${inputClass} font-mono text-xs`}
            />
          </div>
        ) : null}
        {keys === null ? (
          <div className="p-4">
            <Loading />
          </div>
        ) : keys.length === 0 ? (
          <p className="px-4 py-3 text-sm text-ink-muted">No API keys yet.</p>
        ) : (
          <table className="mt-2 w-full border-collapse text-sm">
            <thead>
              <tr className="text-left text-label-sm tracking-[0.08em] text-ink-muted uppercase">
                <th className="px-4 py-2 font-medium">Name</th>
                <th className="px-2 py-2 font-medium">Account</th>
                <th className="hidden px-2 py-2 font-medium sm:table-cell">Last used</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {keys.map((key) => (
                <tr key={key.id} className="border-t border-border-subtle">
                  <td className="px-4 py-2 text-ink">
                    {key.name}
                    <span className="ml-2 font-mono text-xs text-ink-muted">{key.id}</span>
                  </td>
                  <td className="px-2 py-2 font-mono text-xs">{key.username}</td>
                  <td className="hidden px-2 py-2 font-mono text-xs text-ink-muted sm:table-cell">
                    {key.last_used_at ? formatTimestamp(key.last_used_at) : 'never'}
                  </td>
                  <td className="px-2 py-2 text-right">
                    <button
                      type="button"
                      title={`Revoke ${key.name}`}
                      onClick={() => {
                        if (!window.confirm(`Revoke API key "${key.name}"? Scripts using it stop working.`)) return
                        localApiClient
                          .deleteApiKey(key.id)
                          .then(() => {
                            if (created?.id === key.id) setCreated(null)
                            reload()
                          })
                          .catch(onError)
                      }}
                      className="p-1 text-ink-muted transition hover:text-error"
                    >
                      <TrashIcon size={15} />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Panel>

      <Panel title="Create API key">
        <form
          className="flex flex-col gap-3"
          onSubmit={(event) => {
            event.preventDefault()
            localApiClient
              .createApiKey(name, owner || currentUser)
              .then((next) => {
                setCreated(next)
                setName('')
                reload()
              })
              .catch(onError)
          }}
        >
          <Field label="Name" hint="What uses it, e.g. “observatory roof script”.">
            <input className={inputClass} value={name} onChange={(e) => setName(e.target.value)} required />
          </Field>
          <Field label="Acts as" hint="Pick a viewer account for read-only access.">
            <select value={owner || currentUser} onChange={(e) => setOwner(e.target.value)} className={inputClass}>
              {users.map((user) => (
                <option key={user.username} value={user.username}>
                  {user.username} ({user.role})
                </option>
              ))}
            </select>
          </Field>
          <Button type="submit" variant="primary">
            Create key
          </Button>
        </form>
      </Panel>
    </div>
  )
}

function CreateUserForm({
  onCreated,
  onError,
}: {
  onCreated: () => void
  onError: (err: unknown) => void
}) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [role, setRole] = useState<Role>('viewer')

  return (
    <Panel title="Add account">
      <form
        className="flex flex-col gap-3"
        onSubmit={(event) => {
          event.preventDefault()
          localApiClient
            .createUser(username, password, role)
            .then(() => {
              setUsername('')
              setPassword('')
              onCreated()
            })
            .catch(onError)
        }}
      >
        <Field label="Username">
          <input
            className={inputClass}
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            autoComplete="off"
            required
          />
        </Field>
        <Field label="Password" hint="At least 8 characters.">
          <input
            className={inputClass}
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete="new-password"
            required
          />
        </Field>
        <Field label="Role">
          <select
            value={role}
            onChange={(e) => setRole(e.target.value as Role)}
            className={inputClass}
          >
            <option value="viewer">viewer — preview only</option>
            <option value="admin">admin — full control</option>
          </select>
        </Field>
        <Button type="submit" variant="primary">
          Create account
        </Button>
      </form>
    </Panel>
  )
}

function ChangePasswordForm({
  onDone,
  onError,
}: {
  onDone: () => void
  onError: (err: unknown) => void
}) {
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')

  return (
    <Panel title="Change your password">
      <form
        className="flex flex-col gap-3"
        onSubmit={(event) => {
          event.preventDefault()
          localApiClient
            .changePassword(current, next)
            .then(() => {
              setCurrent('')
              setNext('')
              onDone()
            })
            .catch(onError)
        }}
      >
        <Field label="Current password">
          <input
            className={inputClass}
            type="password"
            value={current}
            onChange={(e) => setCurrent(e.target.value)}
            autoComplete="current-password"
            required
          />
        </Field>
        <Field label="New password" hint="Signs out every other device.">
          <input
            className={inputClass}
            type="password"
            value={next}
            onChange={(e) => setNext(e.target.value)}
            autoComplete="new-password"
            required
          />
        </Field>
        <Button type="submit">Change password</Button>
      </form>
    </Panel>
  )
}
