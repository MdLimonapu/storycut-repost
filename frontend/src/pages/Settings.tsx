import { useEffect, useState } from "react"
import { Link, useSearchParams } from "react-router-dom"

import { Button, Input, Label, Switch } from "../components/ui"
import { api } from "../lib/api"

type Field = {
  key: string
  label: string
  secret: boolean
  group: string
  value: string
  mask: string
}

type Platform = { configured: boolean; connected: boolean }

const GROUPS: { id: string; title: string; connect?: string; hint: string }[] = [
  { id: "youtube", title: "YouTube", connect: "youtube", hint: "One Google login covers YouTube Shorts and normal videos." },
  { id: "tiktok", title: "TikTok", connect: "tiktok", hint: "Login Kit and the Content Posting API." },
  { id: "meta", title: "Facebook Page", connect: "meta", hint: "Graph API. Also the fallback path for a Page-linked Instagram account." },
  { id: "instagram", title: "Instagram", connect: "instagram", hint: "Instagram Login for a professional account. Reels need the public URL below." },
  { id: "x", title: "X", connect: "x", hint: "OAuth 2.0 with chunked video upload." },
]

export function Settings() {
  const [params] = useSearchParams()
  const [fields, setFields] = useState<Field[]>([])
  const [platforms, setPlatforms] = useState<Record<string, Platform>>({})
  const [redirects, setRedirects] = useState<Record<string, string>>({})
  const [draft, setDraft] = useState<Record<string, string>>({})
  const [error, setError] = useState(params.get("error") || "")
  const [note, setNote] = useState(params.get("connected") ? "Account connected." : "")
  const [busy, setBusy] = useState(false)
  const [learn, setLearn] = useState<{ hot: string; lastRun: string | null; lastNote: string; tracked: number; hints: string[]; hookTextDefault: boolean } | null>(null)
  const [learnBusy, setLearnBusy] = useState(false)

  useEffect(() => {
    api<{ hot: string; lastRun: string | null; lastNote: string; tracked: number; hints: string[]; hookTextDefault: boolean }>("/api/learnings")
      .then(setLearn)
      .catch(() => setLearn(null))
    api<{ fields: Field[]; platforms: Record<string, Platform>; redirects: Record<string, string> }>("/api/social/settings")
      .then((payload) => {
        setFields(payload.fields)
        setPlatforms(payload.platforms)
        setRedirects(payload.redirects)
      })
      .catch((err: Error) => setError(err.message))
  }, [])

  async function save(group: string) {
    setBusy(true)
    setError("")
    setNote("")
    const values: Record<string, string> = {}
    for (const field of fields.filter((item) => item.group === group)) {
      if (draft[field.key]) values[field.key] = draft[field.key]
    }
    try {
      await api("/api/social/settings", { method: "POST", body: JSON.stringify({ values }) })
      setNote("Saved. Blank secret fields keep the previous value.")
      setDraft({})
      const payload = await api<{ fields: Field[]; platforms: Record<string, Platform> }>("/api/social/settings")
      setFields(payload.fields)
      setPlatforms(payload.platforms)
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save")
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="mx-auto w-full max-w-3xl px-4 pb-16 sm:px-6">
      <Link to="/" className="text-sm text-primary">
        Back to shorts
      </Link>
      <h1 className="mt-3 font-display text-4xl tracking-tight">Settings</h1>
      <p className="mt-2 text-sm text-muted-foreground">
        Keys and connected accounts stay in the data volume and are not deleted after 48 hours or by Start fresh.
      </p>
      {error && <p className="mt-4 text-sm text-destructive">{error}</p>}
      {note && <p className="mt-4 text-sm text-accent">{note}</p>}
      <div className="mt-6 space-y-4">
        {GROUPS.map((group) => {
          const state = platforms[group.id]
          const uri = group.connect ? redirects[group.connect] : ""
          return (
            <section key={group.id} className="rounded-2xl border border-border bg-card p-4">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <h2 className="font-display text-2xl">{group.title}</h2>
                  <p className="text-xs text-muted-foreground">{group.hint}</p>
                </div>
                <span className="rounded-full bg-secondary px-2.5 py-1 text-xs">
                  {state?.connected ? "Connected" : state?.configured ? "Not connected" : "Missing keys"}
                </span>
              </div>
              {uri && (
                <p className="mt-3 break-all text-xs text-muted-foreground">
                  Redirect URI: <span className="text-foreground">{uri}</span>
                </p>
              )}
              <div className="mt-4 grid gap-3">
                {fields
                  .filter((field) => field.group === group.id)
                  .map((field) => (
                    <div key={field.key} className="space-y-1">
                      <Label htmlFor={field.key}>{field.label}</Label>
                      <Input
                        id={field.key}
                        type={field.secret ? "password" : "text"}
                        placeholder={field.secret ? field.mask || "Not set" : field.value || "Not set"}
                        value={draft[field.key] ?? (field.secret ? "" : field.value)}
                        onChange={(event) => setDraft({ ...draft, [field.key]: event.target.value })}
                      />
                    </div>
                  ))}
              </div>
              <div className="mt-4 flex flex-wrap gap-2">
                <Button type="button" disabled={busy} onClick={() => void save(group.id)}>
                  Save
                </Button>
                {group.connect && (
                  <Button type="button" variant="outline" disabled={!state?.configured} asChild>
                    <a href={`/connect/${group.connect}`}>{state?.connected ? "Reconnect" : "Connect"}</a>
                  </Button>
                )}
              </div>
            </section>
          )
        })}
      </div>
      <section className="mt-8 rounded-2xl border border-border bg-card p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="font-display text-2xl">Learnings</h2>
            <p className="text-xs text-muted-foreground">
              {learn ? `${learn.tracked} tracked posts` : "Loading"}
              {learn?.lastRun ? ` · last run ${new Date(learn.lastRun).toLocaleString()}` : ""}
              {learn?.lastNote ? ` · ${learn.lastNote}` : ""}
            </p>
          </div>
          <Button
            type="button"
            disabled={learnBusy}
            onClick={() => {
              setLearnBusy(true)
              setError("")
              api<typeof learn>("/api/learnings/run", { method: "POST" })
                .then(() => api<NonNullable<typeof learn>>("/api/learnings"))
                .then(setLearn)
                .catch((err: unknown) => setError(err instanceof Error ? err.message : "Learning run failed"))
                .finally(() => setLearnBusy(false))
            }}
          >
            {learnBusy ? "Running" : "Run learning now"}
          </Button>
        </div>
        <div className="mt-4 flex items-center justify-between gap-3">
          <div>
            <Label htmlFor="hook-default">Hook text</Label>
            <p className="text-xs text-muted-foreground">Default for new jobs. On unless you turn it off.</p>
          </div>
          <Switch
            id="hook-default"
            checked={learn?.hookTextDefault !== false}
            onCheckedChange={(checked) => {
              setLearn((current) => (current ? { ...current, hookTextDefault: checked } : current))
              void api("/api/settings/hook", { method: "POST", body: JSON.stringify({ enabled: checked }) })
            }}
          />
        </div>
        {(learn?.hints || []).map((hint) => (
          <p key={hint} className="mt-3 text-sm text-amber-700 dark:text-amber-300">
            {hint}
          </p>
        ))}
        <pre className="mt-4 max-h-80 overflow-auto whitespace-pre-wrap rounded-xl bg-secondary p-3 font-mono text-xs">
          {learn?.hot?.trim() || "No HOT.md yet. The Monday run writes one after enough posts have soaked for a week."}
        </pre>
      </section>
    </main>
  )
}
