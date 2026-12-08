import { Download, Link2, Upload } from "lucide-react"
import { useEffect, useState, type FormEvent } from "react"

import { DiskBanner } from "../components/Shell"
import { Button, Input, Label, Progress, Select, SelectContent, SelectItem, SelectTrigger, SelectValue, Switch, Tabs, TabsContent, TabsList, TabsTrigger, Textarea } from "../components/ui"
import { api, downloadFile, downloadName, uploadFile } from "../lib/api"
import type { Health, HomeItem, ShortFile } from "../types"

const STAGE_LABEL: Record<string, string> = {
  ingest: "Source",
  probe: "Picture",
  shorts: "Shorts",
  done: "Ready",
}

export function Home({ health }: { health: Health }) {
  const [mode, setMode] = useState("file")
  const [file, setFile] = useState<File | null>(null)
  const [url, setUrl] = useState("")
  const [captions, setCaptions] = useState(false)
  const [hookText, setHookText] = useState(true)
  const [resolution, setResolution] = useState(health.defaultResolution || "720p")
  const [maxShorts, setMaxShorts] = useState("6")
  const [autoPost, setAutoPost] = useState(false)
  const [postTarget, setPostTarget] = useState<{ id: string; index: number | "all" } | null>(null)
  const [busy, setBusy] = useState("")
  const [uploadProgress, setUploadProgress] = useState(0)
  const [error, setError] = useState("")
  const [items, setItems] = useState<HomeItem[] | null>(null)

  useEffect(() => {
    api<{ hookTextDefault?: boolean }>("/api/learnings")
      .then((payload) => setHookText(payload.hookTextDefault !== false))
      .catch(() => setHookText(true))
  }, [])

  useEffect(() => {
    let stop = false
    async function refresh() {
      try {
        const payload = await api<{ items: HomeItem[] }>("/api/home")
        if (!stop) setItems(payload.items)
      } catch (err) {
        if (!stop) setError(err instanceof Error ? err.message : "Could not load the list")
      }
    }
    void refresh()
    const timer = window.setInterval(() => void refresh(), 3000)
    return () => {
      stop = true
      window.clearInterval(timer)
    }
  }, [])

  async function onSubmit(event: FormEvent) {
    event.preventDefault()
    setError("")
    const shared = {
      captions,
      hookText,
      resolution,
      maxShorts: Number(maxShorts),
      autoPost,
    }
    try {
      if (mode === "file") {
        if (!file) {
          setError("Choose an MP4 first.")
          return
        }
        setBusy("upload")
        setUploadProgress(0)
        const uploadId = await uploadFile(file, setUploadProgress)
        setBusy("queue")
        await api("/api/jobs", {
          method: "POST",
          body: JSON.stringify({ ...shared, uploadId, title: file.name }),
        })
        setFile(null)
      } else {
        setBusy("queue")
        await api("/api/jobs", {
          method: "POST",
          body: JSON.stringify({ ...shared, youtubeUrl: url.trim() }),
        })
        setUrl("")
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start")
    } finally {
      setBusy("")
    }
  }

  async function startFresh() {
    if (!window.confirm("Delete every project, job, upload, and short on this server? Connected social accounts are kept.")) return
    setError("")
    setBusy("reset")
    try {
      await api("/api/reset", { method: "POST" })
      setItems([])
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not reset")
    } finally {
      setBusy("")
    }
  }

  async function cancelJob(id: string) {
    try {
      await api(`/api/jobs/${id}/cancel`, { method: "POST" })
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not cancel")
    }
  }

  async function deleteItem(item: HomeItem) {
    const label = item.kind === "job" ? "this job" : "these shorts"
    if (!window.confirm(`Delete ${label}? This removes the files and the row.`)) return
    setError("")
    try {
      await api(item.kind === "job" ? `/api/jobs/${item.id}` : `/api/projects/${item.id}`, { method: "DELETE" })
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not delete")
    }
  }

  async function retryJob(id: string) {
    setError("")
    try {
      await api(`/api/jobs/${id}/retry`, { method: "POST" })
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not retry")
    }
  }

  return (
    <div>
      <DiskBanner show={health.ephemeralDisk} />
      <main className="mx-auto grid w-full max-w-6xl gap-8 px-4 pb-10 sm:px-6 lg:grid-cols-[1.1fr_0.9fr]">
        <section>
          <div className="flex items-center justify-between gap-3">
            <p className="text-xs uppercase tracking-[0.22em] text-primary">For videos you have the rights to</p>
            <Button type="button" variant="outline" size="sm" disabled={Boolean(busy)} onClick={() => void startFresh()}>
              {busy === "reset" ? "Clearing…" : "Start fresh"}
            </Button>
          </div>
          <h1 className="mt-3 font-display text-4xl leading-[1.05] tracking-tight sm:text-6xl">
            Turn long videos into vertical shorts.
          </h1>
          <p className="mt-4 max-w-xl text-base text-muted-foreground sm:text-lg">
            Upload an MP4 or paste a finished YouTube or Twitch link. OpenShorts picks the moments, reframes them
            vertically, and leaves playable shorts here to download. They are deleted after 48 hours.
          </p>
          {!health.gemini && (
            <p className="mt-4 max-w-xl text-sm text-accent">
              No Gemini key is set. OpenShorts needs GEMINI_API_KEY to choose clips, so this server will use the local
              cutter and say so on the job.
            </p>
          )}
        </section>

        <form onSubmit={onSubmit} className="rounded-2xl border border-border bg-card p-4 shadow-2xl sm:p-5">
          <Tabs value={mode} onValueChange={setMode}>
            <TabsList className="grid w-full grid-cols-2">
              <TabsTrigger value="file">
                <Upload className="mr-1.5 h-4 w-4" /> MP4
              </TabsTrigger>
              <TabsTrigger value="youtube">
                <Link2 className="mr-1.5 h-4 w-4" /> YouTube or Twitch
              </TabsTrigger>
            </TabsList>
            <TabsContent value="file" className="mt-4">
              <label className="flex cursor-pointer flex-col items-center justify-center rounded-xl border border-dashed border-border bg-background/60 px-4 py-8 text-center hover:border-primary/60">
                <Upload className="mb-2 h-6 w-6 text-primary" />
                <span className="text-sm">{file ? file.name : "Drop an MP4, or click to choose one"}</span>
                <span className="mt-1 text-xs text-muted-foreground">Large files upload in 8 MB pieces.</span>
                <input
                  type="file"
                  accept="video/mp4,video/quicktime,video/webm,video/x-matroska,.mp4,.mov,.mkv,.webm"
                  className="sr-only"
                  onChange={(event) => setFile(event.target.files?.[0] || null)}
                />
              </label>
              {busy === "upload" && (
                <div className="mt-3 space-y-2">
                  <Progress value={uploadProgress * 100} />
                  <p className="text-xs text-muted-foreground">Uploading {Math.round(uploadProgress * 100)}%</p>
                </div>
              )}
            </TabsContent>
            <TabsContent value="youtube" className="mt-4 space-y-2">
              <Label htmlFor="yt">YouTube or Twitch URL</Label>
              <Input
                id="yt"
                placeholder="https://www.youtube.com/watch?v=… or a Twitch VOD"
                value={url}
                onChange={(event) => setUrl(event.target.value)}
              />
              <p className="text-xs text-muted-foreground">
                A finished video you filmed or have a license for. Downloads are capped at {health.ytMaxHeight}p. Live
                streams are not supported.
              </p>
            </TabsContent>
          </Tabs>

          <div className="mt-5 grid gap-4 sm:grid-cols-2">
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <Label htmlFor="hook">Hook text</Label>
                <Switch id="hook" checked={hookText} onCheckedChange={setHookText} aria-label="Burn hook text" />
              </div>
              <p className="text-xs text-muted-foreground">
                {hookText
                  ? "On. A short line sits on the first three seconds."
                  : "Off. The short goes out without a hook overlay."}
              </p>
            </div>
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <Label htmlFor="captions">Captions</Label>
                <Switch id="captions" checked={captions} onCheckedChange={setCaptions} aria-label="Burn captions" />
              </div>
              <p className="text-xs text-muted-foreground">
                {captions ? "OpenShorts burns word captions." : "Off. The shorts go out without burned-in captions."}
              </p>
            </div>
            <Field
              label="Export size"
              value={resolution}
              onChange={setResolution}
              options={[
                ["720p", "720p · fast"],
                ["1080p", "1080p"],
                ["4k", "4K if the source allows"],
              ]}
            />
            <div className="space-y-2 sm:col-span-2">
              <div className="flex items-center justify-between">
                <Label htmlFor="autopost">Auto-post when done</Label>
                <Switch id="autopost" checked={autoPost} onCheckedChange={setAutoPost} aria-label="Auto-post when done" />
              </div>
              <p className="text-xs text-muted-foreground">
                Off. When on, each finished short is queued to every connected account except a normal YouTube video.
              </p>
            </div>
            <Field
              label="Max number of shorts"
              value={maxShorts}
              onChange={setMaxShorts}
              options={[
                ["6", "6"],
                ["1", "1"],
                ["2", "2"],
                ["3", "3"],
                ["4", "4"],
                ["8", "8"],
                ["12", "12"],
              ]}
            />
          </div>

          {error && <p className="mt-4 text-sm text-destructive">{error}</p>}
          <Button type="submit" className="mt-5 w-full" size="lg" disabled={Boolean(busy)}>
            {busy === "queue" ? "Starting…" : busy === "upload" ? "Uploading…" : "Make shorts"}
          </Button>
        </form>
      </main>

      <section className="mx-auto w-full max-w-6xl px-4 pb-16 sm:px-6">
        <div className="mb-3">
          <h2 className="font-display text-2xl tracking-tight">Shorts</h2>
          <p className="text-sm text-muted-foreground">Queued, processing, and finished. This list refreshes on its own.</p>
        </div>
        {items === null && <p className="text-sm text-muted-foreground">Loading…</p>}
        {items?.length === 0 && (
          <div className="rounded-2xl border border-dashed border-border bg-card/40 px-5 py-10 text-sm text-muted-foreground">
            Nothing here yet. Upload a video you have the rights to use, or paste a finished YouTube or Twitch link.
          </div>
        )}
        <ul className="space-y-3">
          {items?.map((item) => (
            <li key={`${item.kind}-${item.id}`} className="rounded-2xl border border-border bg-card px-4 py-4">
              <div className="flex items-start justify-between gap-4">
                <div className="min-w-0">
                  <p className="truncate font-medium">{item.title}</p>
                  <p className="mt-1 text-xs text-muted-foreground">{statusLine(item)}</p>
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  {item.state === "failed" && item.kind === "job" && (
                    <Button type="button" variant="outline" size="sm" onClick={() => void retryJob(item.id)}>
                      Retry
                    </Button>
                  )}
                  <Button type="button" variant="outline" size="sm" onClick={() => void deleteItem(item)}>
                    Delete
                  </Button>
                  {(item.state === "processing" || item.state === "queued") && item.kind === "job" && (
                    <Button type="button" variant="outline" size="sm" onClick={() => void cancelJob(item.id)}>
                      Cancel
                    </Button>
                  )}
                  <StatusPill state={item.state} progress={item.progress} />
                </div>
              </div>
              {item.state === "processing" && <Progress className="mt-3" value={Math.max(4, item.progress * 100)} />}
              {item.state === "failed" && (item.error || item.message) && (
                <p className="mt-3 text-sm text-destructive">{item.error || item.message}</p>
              )}
              {item.notes.map((note) => (
                <p key={note} className="mt-2 text-sm text-accent">
                  {note}
                </p>
              ))}
              {item.shorts.length > 0 && (
                <div className="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
                  {item.shorts.map((short) => {
                    const filename = downloadName(item.title, short.index + 1)
                    const href = `/api/projects/${item.id}/renders/shorts/${short.index}`
                    const downloadHref = `${href}?download=1`
                    return (
                      <div key={short.index} className="overflow-hidden rounded-xl border border-border bg-background">
                        <video src={href} controls playsInline className="aspect-[9/16] max-h-[420px] w-full bg-black object-contain" />
                        <div className="space-y-2 px-3 py-2">
                          {typeof short.score === "number" && (
                            <p className="text-xs text-muted-foreground">Score {short.score}</p>
                          )}
                          {short.hook && <p className="text-sm">{short.hook}</p>}
                          <p className="truncate text-xs text-muted-foreground">{short.text || filename}</p>
                          <div className="flex flex-wrap gap-2">
                            <Button type="button" size="sm" variant="secondary" onClick={() => downloadFile(downloadHref, filename)}>
                              <Download className="h-3.5 w-3.5" />
                              Download
                            </Button>
                            <Button
                              type="button"
                              size="sm"
                              variant="outline"
                              onClick={() => setPostTarget({ id: item.id, index: short.index })}
                            >
                              Post
                            </Button>
                          </div>
                          {(short.posts || []).map((post) => (
                            <p key={`${post.platform}-${post.jobId}`} className="text-xs text-muted-foreground">
                              {post.platform}: {post.error || post.state || "queued"}
                              {post.url ? ` · ${post.url}` : ""}
                            </p>
                          ))}
                        </div>
                      </div>
                    )
                  })}
                </div>
              )}
              {item.shorts.length > 0 && postTarget?.id === item.id && (
                <PostPanel
                  item={item}
                  index={postTarget.index}
                  onClose={() => setPostTarget(null)}
                  onError={setError}
                />
              )}
              {item.shorts.length > 1 && (
                <div className="mt-3">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => downloadFile(`/api/projects/${item.id}/renders/shorts.zip`, `${item.title} - shorts.zip`)}
                  >
                    <Download className="h-3.5 w-3.5" />
                    Download all
                  </Button>
                  <Button type="button" variant="outline" size="sm" onClick={() => setPostTarget({ id: item.id, index: "all" })}>
                    Post all
                  </Button>
                </div>
              )}
            </li>
          ))}
        </ul>
      </section>
    </div>
  )
}

const POST_TARGETS = [
  ["youtube", "YouTube Shorts"],
  ["youtube_video", "YouTube video"],
  ["instagram", "Instagram"],
  ["tiktok", "TikTok"],
  ["facebook", "Facebook"],
  ["x", "X"],
] as const

function prefill(short: ShortFile, platform: string) {
  const titles = short.titles || {}
  const title = titles.youtube || short.text || "Short"
  if (platform === "instagram") return { title, caption: titles.instagram || short.hook || "" }
  if (platform === "tiktok") return { title, caption: titles.tiktok || short.hook || "" }
  if (platform === "x") return { title, caption: short.hook || titles.tiktok || "" }
  return { title, caption: short.hook || "" }
}

function PostPanel({
  item,
  index,
  onClose,
  onError,
}: {
  item: HomeItem
  index: number | "all"
  onClose: () => void
  onError: (message: string) => void
}) {
  const sample = item.shorts[index === "all" ? 0 : index] || item.shorts[0]
  const [picked, setPicked] = useState<string[]>(["youtube"])
  const [copies, setCopies] = useState<Record<string, { title: string; caption: string }>>(() => {
    const next: Record<string, { title: string; caption: string }> = {}
    for (const [platform] of POST_TARGETS) next[platform] = prefill(sample, platform)
    return next
  })
  const [visibility, setVisibility] = useState("public")
  const [runAt, setRunAt] = useState("")
  const [busy, setBusy] = useState(false)

  async function submit(event: FormEvent) {
    event.preventDefault()
    const body = {
      visibility,
      runAt: runAt || null,
      copies: picked.map((platform) => ({ platform, ...copies[platform] })),
    }
    try {
      setBusy(true)
      const path =
        index === "all"
          ? `/api/projects/${item.id}/post`
          : `/api/projects/${item.id}/shorts/${index}/post`
      await api(path, { method: "POST", body: JSON.stringify(body) })
      onClose()
    } catch (err) {
      onError(err instanceof Error ? err.message : "Could not post")
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} className="mt-4 space-y-3 rounded-xl border border-border bg-background p-3">
      <div className="flex items-center justify-between">
        <p className="text-sm font-medium">{index === "all" ? "Post every short" : `Post short ${Number(index) + 1}`}</p>
        <Button type="button" variant="ghost" size="sm" onClick={onClose}>
          Close
        </Button>
      </div>
      <div className="grid gap-2 sm:grid-cols-2">
        {POST_TARGETS.map(([platform, label]) => (
          <label key={platform} className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={picked.includes(platform)}
              onChange={(event) =>
                setPicked(event.target.checked ? [...picked, platform] : picked.filter((item) => item !== platform))
              }
            />
            {label}
          </label>
        ))}
      </div>
      {picked.map((platform) => (
        <div key={platform} className="space-y-2">
          <Label>{POST_TARGETS.find(([id]) => id === platform)?.[1]} title</Label>
          <Input
            value={copies[platform]?.title || ""}
            onChange={(event) => setCopies({ ...copies, [platform]: { ...copies[platform], title: event.target.value } })}
          />
          <Label>Caption</Label>
          <Textarea
            value={copies[platform]?.caption || ""}
            onChange={(event) =>
              setCopies({ ...copies, [platform]: { ...copies[platform], caption: event.target.value } })
            }
          />
        </div>
      ))}
      <Field
        label="YouTube visibility"
        value={visibility}
        onChange={setVisibility}
        options={[
          ["public", "Public"],
          ["unlisted", "Unlisted"],
          ["private", "Private"],
        ]}
      />
      <div className="space-y-1">
        <Label htmlFor="when">Schedule (optional, your local time)</Label>
        <Input id="when" type="datetime-local" value={runAt} onChange={(event) => setRunAt(event.target.value)} />
      </div>
      <Button type="submit" disabled={busy || picked.length === 0}>
        {busy ? "Queuing…" : runAt ? "Schedule" : "Post"}
      </Button>
    </form>
  )
}

function withExpiry(line: string, item: HomeItem) {
  if (item.deletesInHours == null || item.state === "processing" || item.state === "queued") return line
  return `${line} · Deletes in ${item.deletesInHours}h`
}

function statusLine(item: HomeItem) {
  if (item.state === "processing") {
    const stage = STAGE_LABEL[item.stage] || item.stage || "Working"
    const detail = item.message && !item.message.startsWith(stage) ? ` · ${item.message}` : ""
    return `${stage} · ${Math.round(item.progress * 100)}%${detail}`
  }
  if (item.state === "queued") {
    const ahead = item.queueAhead ?? 0
    return ahead === 0 ? "Waiting, next up" : `Waiting, ${ahead} ahead`
  }
  if (item.state === "failed") return withExpiry("Failed", item)
  if (item.state === "cancelled") return withExpiry("Cancelled", item)
  const count = item.shorts.length
  const ready = count ? `${count} short${count === 1 ? "" : "s"}` : "Ready"
  return withExpiry(ready, item)
}

function StatusPill({ state, progress }: { state: HomeItem["state"]; progress: number }) {
  const label =
    state === "processing"
      ? `${Math.round(progress * 100)}%`
      : state === "queued"
        ? "Queued"
        : state === "failed"
          ? "Failed"
          : state === "cancelled"
            ? "Cancelled"
            : "Ready"
  const tone =
    state === "processing"
      ? "bg-primary/15 text-primary"
      : state === "queued"
        ? "bg-accent/15 text-accent"
        : state === "failed"
          ? "bg-destructive/15 text-destructive"
          : "bg-secondary text-muted-foreground"
  return <span className={`shrink-0 rounded-full px-2.5 py-1 text-xs font-medium ${tone}`}>{label}</span>
}

function Field({
  label,
  value,
  onChange,
  options,
}: {
  label: string
  value: string
  onChange: (value: string) => void
  options: string[][]
}) {
  return (
    <div className="space-y-2">
      <Label>{label}</Label>
      <Select value={value} onValueChange={onChange}>
        <SelectTrigger>
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {options.map(([itemValue, itemLabel]) => (
            <SelectItem key={itemValue} value={itemValue}>
              {itemLabel}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  )
}
