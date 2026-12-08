import { Check, Copy, Download, Play } from "lucide-react"
import { useEffect, useState } from "react"
import { Link } from "react-router-dom"

import { Button, Input } from "../components/ui"
import { api, downloadFile, downloadName } from "../lib/api"

type PostResult = {
  platform: string
  jobId?: string
  state?: string
  url?: string
  error?: string
}

type ScheduleInfo = {
  runAt: string
  timezone: string
  platforms: string[]
  status: string
  label: string
}

type GalleryShort = {
  projectId: string
  index: number
  title: string
  hook: string
  caption: string
  duration: number
  sourceName: string
  updatedAt: string
  status: "NEW" | "POSTED" | "FAILED" | "SCHEDULED" | string
  posts: PostResult[]
  schedule?: ScheduleInfo | null
}

type PlatformState = { configured: boolean; connected: boolean }

const PICK = [
  ["youtube", "YouTube"],
  ["instagram", "Instagram"],
  ["x", "X"],
  ["tiktok", "TikTok"],
  ["facebook", "Facebook"],
] as const

const FILTERS = [
  ["all", "All"],
  ["new", "Not posted"],
  ["scheduled", "Scheduled"],
  ["posted", "Posted"],
] as const

function nextBerlinHour() {
  const fmt = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Europe/Berlin",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  })
  const parts = Object.fromEntries(fmt.formatToParts(new Date()).map((part) => [part.type, part.value]))
  let hour = Number(parts.hour) + 1
  let year = Number(parts.year)
  let month = Number(parts.month)
  let day = Number(parts.day)
  if (hour >= 24) {
    hour -= 24
    const rolled = new Date(Date.UTC(year, month - 1, day + 1))
    year = rolled.getUTCFullYear()
    month = rolled.getUTCMonth() + 1
    day = rolled.getUTCDate()
  }
  return {
    date: `${year}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`,
    time: `${String(hour).padStart(2, "0")}:00`,
  }
}

function berlinFields(iso: string) {
  const fmt = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Europe/Berlin",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  })
  const parts = Object.fromEntries(fmt.formatToParts(new Date(iso)).map((part) => [part.type, part.value]))
  return { date: `${parts.year}-${parts.month}-${parts.day}`, time: `${parts.hour}:${parts.minute}` }
}

function formatDuration(seconds: number) {
  const whole = Math.max(0, Math.round(seconds))
  if (whole < 60) return `${whole}s`
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`
}

export function PostGallery() {
  const [shorts, setShorts] = useState<GalleryShort[] | null>(null)
  const [platforms, setPlatforms] = useState<Record<string, PlatformState>>({})
  const [filter, setFilter] = useState<(typeof FILTERS)[number][0]>("all")
  const [playing, setPlaying] = useState("")
  const [open, setOpen] = useState("")
  const [scheduling, setScheduling] = useState("")
  const [when, setWhen] = useState(nextBerlinHour)
  const [picked, setPicked] = useState<string[]>(["youtube"])
  const [busy, setBusy] = useState("")
  const [copied, setCopied] = useState("")
  const [error, setError] = useState("")
  const [hookDraft, setHookDraft] = useState<Record<string, string>>({})

  useEffect(() => {
    let stop = false
    async function refresh() {
      try {
        const [gallery, status] = await Promise.all([
          api<{ shorts: GalleryShort[] }>("/api/gallery"),
          api<{ platforms: Record<string, PlatformState> }>("/api/social/status"),
        ])
        if (stop) return
        setShorts(gallery.shorts)
        setPlatforms(status.platforms)
      } catch (err) {
        if (!stop) setError(err instanceof Error ? err.message : "Could not load the gallery")
      }
    }
    void refresh()
    const timer = window.setInterval(() => void refresh(), 4000)
    return () => {
      stop = true
      window.clearInterval(timer)
    }
  }, [])

  const visible = (shorts || []).filter((item) => {
    if (filter === "posted") return item.status === "POSTED"
    if (filter === "scheduled") return item.status === "SCHEDULED"
    if (filter === "new") return item.status === "NEW" || item.status === "FAILED"
    return true
  })

  async function rerenderHook(item: GalleryShort) {
    const key = `${item.projectId}-${item.index}`
    const text = (hookDraft[key] ?? item.hook ?? "").trim()
    if (!text) {
      setError("Write a hook first.")
      return
    }
    setBusy(key + "-hook")
    setError("")
    try {
      await api(`/api/projects/${item.projectId}/shorts/${item.index}/hook`, {
        method: "POST",
        body: JSON.stringify({ text }),
      })
      setShorts((current) =>
        (current || []).map((row) =>
          row.projectId === item.projectId && row.index === item.index ? { ...row, hook: text, caption: text } : row,
        ),
      )
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not re-render the hook")
    } finally {
      setBusy("")
    }
  }

  async function copyCaption(id: string, caption: string) {
    try {
      await navigator.clipboard.writeText(caption)
      setCopied(id)
      window.setTimeout(() => setCopied((current) => (current === id ? "" : current)), 1200)
    } catch {
      setError("Could not copy that caption.")
    }
  }

  async function post(item: GalleryShort) {
    const chosen = picked.filter((name) => platforms[name]?.connected)
    if (!chosen.length) {
      setError("Connect an account in Settings before posting.")
      return
    }
    setBusy(`${item.projectId}-${item.index}`)
    setError("")
    try {
      await api(`/api/projects/${item.projectId}/shorts/${item.index}/post`, {
        method: "POST",
        body: JSON.stringify({
          visibility: "public",
          copies: chosen.map((platform) => ({ platform, title: item.title, caption: item.caption })),
        }),
      })
      setOpen("")
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not post")
    } finally {
      setBusy("")
    }
  }

  function openSchedule(item: GalleryShort) {
    const key = `${item.projectId}-${item.index}`
    if (item.schedule?.runAt) setWhen(berlinFields(item.schedule.runAt))
    else setWhen(nextBerlinHour())
    if (item.schedule?.platforms?.length) setPicked(item.schedule.platforms)
    setScheduling(scheduling === key ? "" : key)
    setOpen("")
  }

  async function saveSchedule(item: GalleryShort) {
    const chosen = picked.filter((name) => platforms[name]?.connected)
    if (!chosen.length) {
      setError("Connect an account in Settings before scheduling.")
      return
    }
    setBusy(`schedule-${item.projectId}-${item.index}`)
    setError("")
    try {
      await api(`/api/projects/${item.projectId}/shorts/${item.index}/schedule`, {
        method: "PUT",
        body: JSON.stringify({ runAt: `${when.date}T${when.time}`, platforms: chosen }),
      })
      setScheduling("")
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not schedule")
    } finally {
      setBusy("")
    }
  }

  async function cancelSchedule(item: GalleryShort) {
    setError("")
    try {
      await api(`/api/projects/${item.projectId}/shorts/${item.index}/schedule`, { method: "DELETE" })
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not cancel the schedule")
    }
  }

  return (
    <main className="mx-auto w-full max-w-[1400px] px-4 pb-16 sm:px-6">
      <p className="font-mono text-[11px] uppercase tracking-[0.22em] text-muted-foreground">05 · Post gallery</p>
      <h1 className="mt-2 font-display text-5xl lowercase tracking-tight sm:text-6xl">post gallery</h1>
      <p className="mt-2 font-mono text-xs uppercase tracking-[0.16em] text-muted-foreground">
        {shorts === null ? "…" : `${shorts.length} videos`}
      </p>

      <div className="mt-6 flex flex-wrap gap-2">
        {FILTERS.map(([id, label]) => (
          <button
            key={id}
            type="button"
            onClick={() => setFilter(id)}
            className={`rounded-full border px-4 py-2 text-sm ${
              filter === id
                ? "border-primary bg-primary/15 text-primary"
                : "border-white/10 bg-white/[0.03] text-muted-foreground"
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      {error && <p className="mt-4 text-sm text-destructive">{error}</p>}
      {shorts?.length === 0 && (
        <p className="mt-10 text-sm text-muted-foreground">No finished shorts yet. They show up here for 48 hours.</p>
      )}

      <ul className="mt-6 grid grid-cols-2 gap-3 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6">
        {visible.map((item) => {
          const key = `${item.projectId}-${item.index}`
          const poster = `/api/projects/${item.projectId}/renders/shorts/${item.index}/poster`
          const video = `/api/projects/${item.projectId}/renders/shorts/${item.index}`
          const filename = downloadName(item.title, item.index + 1)
          const live = item.posts.some((post) => post.state === "queued" || post.state === "running")
          return (
            <li key={key} className="overflow-hidden rounded-2xl border border-white/10 bg-[#111113]">
              <div className="relative aspect-[9/16] bg-black">
                {playing === key ? (
                  <video src={video} poster={poster} controls autoPlay playsInline className="h-full w-full object-cover" />
                ) : (
                  <button type="button" className="group relative block h-full w-full" onClick={() => setPlaying(key)}>
                    <img src={poster} alt="" className="h-full w-full object-cover" />
                    <span className="absolute inset-0 grid place-items-center">
                      <span className="grid h-10 w-10 place-items-center rounded-full bg-black/55 text-white ring-1 ring-white/30">
                        <Play className="h-4 w-4 fill-current" />
                      </span>
                    </span>
                  </button>
                )}
                <span
                  className={`absolute right-2 top-2 rounded-full px-2 py-0.5 font-mono text-[10px] uppercase tracking-wider ${
                    item.status === "POSTED"
                      ? "bg-emerald-500/20 text-emerald-300"
                      : item.status === "FAILED"
                        ? "bg-destructive/20 text-destructive"
                        : item.status === "SCHEDULED"
                          ? "bg-primary/20 text-primary"
                          : "bg-black/60 text-emerald-200/90 ring-1 ring-emerald-400/30"
                  }`}
                >
                  {item.status === "POSTED"
                    ? "Posted"
                    : item.status === "FAILED"
                      ? "Failed"
                      : item.status === "SCHEDULED"
                        ? "Scheduled"
                        : "New"}
                </span>
              </div>
              <div className="space-y-2 p-3">
                <h2 className="line-clamp-2 text-sm font-medium leading-snug">{item.title}</h2>
                <p className="truncate font-mono text-[11px] text-muted-foreground">
                  {formatDuration(item.duration)} · {item.sourceName}
                </p>
                <div className="flex items-start gap-1">
                  <p className="line-clamp-2 min-h-[2.4em] flex-1 text-xs leading-snug text-muted-foreground">
                    {item.hook || item.caption}
                  </p>
                  <button
                    type="button"
                    aria-label="Copy caption"
                    className="mt-0.5 text-muted-foreground hover:text-foreground"
                    onClick={() => void copyCaption(key, item.caption)}
                  >
                    {copied === key ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                  </button>
                </div>
                <div className="flex gap-1">
                  <Input
                    aria-label="Hook text"
                    value={hookDraft[key] ?? item.hook ?? ""}
                    onChange={(event) => setHookDraft({ ...hookDraft, [key]: event.target.value })}
                    className="h-8 text-xs"
                  />
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={busy === key + "-hook"}
                    onClick={() => void rerenderHook(item)}
                  >
                    Re-render hook
                  </Button>
                </div>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="w-full"
                  onClick={() => downloadFile(`${video}?download=1`, filename)}
                >
                  <Download className="h-3.5 w-3.5" />
                  download
                </Button>
                <Button type="button" size="sm" className="w-full" onClick={() => { setOpen(open === key ? "" : key); setScheduling("") }}>
                  Post
                </Button>
                <Button type="button" size="sm" variant="outline" className="w-full" onClick={() => openSchedule(item)}>
                  Schedule
                </Button>
                {item.schedule && item.status === "SCHEDULED" && (
                  <div className="space-y-1 text-[11px] leading-snug text-muted-foreground">
                    <p>
                      Scheduled: {item.schedule.label} to{" "}
                      {item.schedule.platforms
                        .map((name) => PICK.find(([id]) => id === name)?.[1] || name)
                        .join(", ")}
                    </p>
                    <div className="flex gap-2">
                      <button type="button" className="text-primary" onClick={() => openSchedule(item)}>
                        Edit
                      </button>
                      <button type="button" className="text-muted-foreground hover:text-foreground" onClick={() => void cancelSchedule(item)}>
                        Cancel
                      </button>
                    </div>
                  </div>
                )}
                {scheduling === key && (
                  <div className="space-y-2 rounded-xl border border-white/10 bg-black/40 p-2">
                    <p className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">Europe/Berlin</p>
                    <input
                      type="date"
                      value={when.date}
                      onChange={(event) => setWhen({ ...when, date: event.target.value })}
                      className="w-full rounded-md border border-white/10 bg-black/40 px-2 py-1 text-xs"
                    />
                    <input
                      type="time"
                      value={when.time}
                      onChange={(event) => setWhen({ ...when, time: event.target.value })}
                      className="w-full rounded-md border border-white/10 bg-black/40 px-2 py-1 text-xs"
                    />
                    {PICK.map(([id, label]) => {
                      const connected = Boolean(platforms[id]?.connected)
                      return (
                        <label key={id} className={`flex items-center gap-2 text-xs ${connected ? "" : "text-muted-foreground"}`}>
                          <input
                            type="checkbox"
                            disabled={!connected}
                            checked={connected && picked.includes(id)}
                            onChange={(event) =>
                              setPicked(event.target.checked ? [...picked, id] : picked.filter((name) => name !== id))
                            }
                          />
                          <span>{label}</span>
                          {!connected && <span className="ml-auto text-[10px]">Connect in Settings</span>}
                        </label>
                      )
                    })}
                    <Button
                      type="button"
                      size="sm"
                      className="w-full"
                      disabled={busy === `schedule-${key}`}
                      onClick={() => void saveSchedule(item)}
                    >
                      {busy === `schedule-${key}` ? "Saving…" : "Confirm"}
                    </Button>
                  </div>
                )}
                {open === key && (
                  <div className="space-y-2 rounded-xl border border-white/10 bg-black/40 p-2">
                    {PICK.map(([id, label]) => {
                      const connected = Boolean(platforms[id]?.connected)
                      return (
                        <label
                          key={id}
                          className={`flex items-center gap-2 text-xs ${connected ? "" : "text-muted-foreground"}`}
                          title={connected ? label : "Connect this account in Settings"}
                        >
                          <input
                            type="checkbox"
                            disabled={!connected}
                            checked={connected && picked.includes(id)}
                            onChange={(event) =>
                              setPicked(event.target.checked ? [...picked, id] : picked.filter((name) => name !== id))
                            }
                          />
                          <span>{label}</span>
                          {!connected && (
                            <Link to="/settings" className="ml-auto text-[10px] text-primary">
                              Connect
                            </Link>
                          )}
                        </label>
                      )
                    })}
                    <Button type="button" size="sm" className="w-full" disabled={busy === key} onClick={() => void post(item)}>
                      {busy === key ? "Posting…" : "Post now"}
                    </Button>
                  </div>
                )}
                {item.posts.length > 0 && (
                  <ul className="space-y-1">
                    {item.posts.map((post) => (
                      <li key={`${post.platform}-${post.jobId || post.state}`} className="text-[11px] leading-snug text-muted-foreground">
                        <span className="font-mono uppercase">{post.platform}</span>
                        {post.state === "running" || post.state === "queued" || live ? ` · ${post.state || "queued"}` : ""}
                        {post.url && (
                          <>
                            {" · "}
                            <a href={post.url} target="_blank" rel="noreferrer" className="text-primary">
                              link
                            </a>
                          </>
                        )}
                        {post.error && <span className="text-destructive"> · {post.error}</span>}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </li>
          )
        })}
      </ul>
    </main>
  )
}
