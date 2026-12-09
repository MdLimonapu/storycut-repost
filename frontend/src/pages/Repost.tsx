import { useEffect, useState } from "react"

import { Button, Input, Label } from "../components/ui"
import { api } from "../lib/api"

type Slot = {
  platform: string
  state: string
  url?: string
  error?: string
}

type RepostJob = {
  id: string
  url: string
  createdAt: string
  phase: string
  error: string
  warning: string
  step?: string
  caption: string
  title: string
  platforms: Slot[]
}

const CHOICES = [
  ["youtube", "YouTube"],
  ["instagram", "Instagram"],
] as const

const STORAGE_KEY = "storycut-repost-platforms"

function loadPlatforms() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    const parsed = raw ? (JSON.parse(raw) as unknown) : null
    if (Array.isArray(parsed)) {
      const names = parsed.filter((name) => name === "youtube" || name === "instagram")
      if (names.length) return names
    }
  } catch {
    /* keep the default */
  }
  return ["youtube", "instagram"]
}

function label(state: string) {
  if (state === "downloading") return "Downloading"
  if (state === "uploading") return "Uploading"
  if (state === "done") return "Done"
  if (state === "skipped") return "Skipped"
  if (state === "error" || state === "failed") return "Failed"
  if (state === "queued") return "Queued"
  return state
}

export function Repost() {
  const [url, setUrl] = useState("")
  const [platforms, setPlatforms] = useState<string[]>(loadPlatforms)
  const [jobs, setJobs] = useState<RepostJob[] | null>(null)
  const [busy, setBusy] = useState("")
  const [error, setError] = useState("")

  useEffect(() => {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(platforms))
  }, [platforms])

  useEffect(() => {
    let stop = false
    async function refresh() {
      try {
        const payload = await api<{ jobs: RepostJob[] }>("/api/repost")
        if (!stop) setJobs(payload.jobs)
      } catch (err) {
        if (!stop) setError(err instanceof Error ? err.message : "Could not load reposts")
      }
    }
    void refresh()
    const timer = window.setInterval(() => void refresh(), 3000)
    return () => {
      stop = true
      window.clearInterval(timer)
    }
  }, [])

  function toggle(name: string) {
    setPlatforms((current) => (current.includes(name) ? current.filter((item) => item !== name) : [...current, name]))
  }

  async function go() {
    setError("")
    if (!platforms.length) {
      setError("Turn on YouTube or Instagram.")
      return
    }
    setBusy("go")
    try {
      await api("/api/repost", { method: "POST", body: JSON.stringify({ url: url.trim(), platforms }) })
      setUrl("")
      const payload = await api<{ jobs: RepostJob[] }>("/api/repost")
      setJobs(payload.jobs)
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start that repost")
    } finally {
      setBusy("")
    }
  }

  async function retry(job: RepostJob, platform?: string) {
    setError("")
    setBusy(job.id + (platform || ""))
    try {
      await api(`/api/repost/${job.id}/retry`, { method: "POST", body: JSON.stringify({ platform: platform || null }) })
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not retry")
    } finally {
      setBusy("")
    }
  }

  return (
    <main className="mx-auto w-full max-w-3xl px-4 pb-16 sm:px-6">
      <p className="font-mono text-[11px] uppercase tracking-[0.22em] text-muted-foreground">06 · Repost</p>
      <h1 className="mt-2 font-display text-5xl lowercase tracking-tight sm:text-6xl">repost</h1>
      <p className="mt-2 text-sm text-muted-foreground">
        Paste an Instagram reel or an X video. Storycut downloads it and posts it to the accounts you already connected.
      </p>

      <form
        className="mt-6 space-y-4 rounded-2xl border border-border bg-card p-4"
        onSubmit={(event) => {
          event.preventDefault()
          void go()
        }}
      >
        <div className="space-y-2">
          <Label htmlFor="repost-url">Instagram or X link</Label>
          <Input
            id="repost-url"
            value={url}
            placeholder="https://www.instagram.com/reel/… or https://x.com/…/status/…"
            onChange={(event) => setUrl(event.target.value)}
          />
        </div>
        <div className="flex flex-wrap gap-4">
          {CHOICES.map(([id, name]) => (
            <label key={id} className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={platforms.includes(id)} onChange={() => toggle(id)} />
              {name}
            </label>
          ))}
        </div>
        <Button type="submit" disabled={busy === "go" || !url.trim()}>
          {busy === "go" ? "Starting…" : "Go"}
        </Button>
      </form>

      {error && <p className="mt-4 text-sm text-destructive">{error}</p>}

      <section className="mt-8 space-y-3">
        <h2 className="font-display text-2xl">Recent</h2>
        {jobs === null && <p className="text-sm text-muted-foreground">Loading…</p>}
        {jobs && jobs.length === 0 && <p className="text-sm text-muted-foreground">No reposts yet.</p>}
        {jobs?.map((job) => (
          <article key={job.id} className="rounded-2xl border border-border bg-card p-4">
            <p className="break-all text-sm">{job.url}</p>
            <p className="mt-1 font-mono text-[11px] uppercase tracking-wider text-muted-foreground">
              {label(job.phase)}
              {job.step && !["done", "failed"].includes(job.phase) ? ` · ${job.step}` : ""}
              {job.title ? ` · ${job.title}` : ""}
            </p>
            {job.warning && <p className="mt-2 text-xs text-amber-700 dark:text-amber-300">{job.warning}</p>}
            {job.error && <p className="mt-2 text-sm text-destructive">{job.error}</p>}
            <ul className="mt-3 space-y-2">
              {job.platforms.map((slot) => (
                <li key={slot.platform} className="flex flex-wrap items-center gap-2 text-sm">
                  <span className="w-24 font-medium">{slot.platform === "youtube" ? "YouTube" : "Instagram"}</span>
                  <span className="text-muted-foreground">{label(slot.state)}</span>
                  {slot.state === "done" && slot.url && (
                    <a className="text-primary" href={slot.url} target="_blank" rel="noreferrer">
                      Open post
                    </a>
                  )}
                  {slot.error && <span className="text-destructive">{slot.error}</span>}
                  {slot.state === "error" && (
                    <Button type="button" size="sm" variant="outline" disabled={busy.startsWith(job.id)} onClick={() => void retry(job, slot.platform)}>
                      Retry
                    </Button>
                  )}
                </li>
              ))}
            </ul>
            {job.phase === "failed" && job.error && (
              <Button type="button" size="sm" className="mt-3" variant="outline" disabled={busy.startsWith(job.id)} onClick={() => void retry(job)}>
                Retry
              </Button>
            )}
          </article>
        ))}
      </section>
    </main>
  )
}
