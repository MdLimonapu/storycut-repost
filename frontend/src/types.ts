export type Health = {
  ok: boolean
  passwordRequired: boolean
  defaultResolution: string
  ephemeralDisk: boolean
  encoder: string
  ytMaxHeight: number
  openshorts: boolean
  gemini: boolean
}

export type ShortPost = {
  platform: string
  jobId?: string
  state?: string
  url?: string
  error?: string
}

export type ShortFile = {
  index: number
  score?: number | null
  hook?: string
  text?: string
  titles?: { youtube?: string; tiktok?: string; instagram?: string }
  posts?: ShortPost[]
}

export type HomeItem = {
  kind: "job" | "project"
  id: string
  title: string
  state: "processing" | "queued" | "ready" | "failed" | "cancelled"
  stage: string
  progress: number
  queueAhead: number | null
  message: string
  error: string | null
  notes: string[]
  shorts: ShortFile[]
  deletesInHours?: number | null
}
