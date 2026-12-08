export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  if (init.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json")
  }
  const response = await fetch(path, { ...init, headers, credentials: "include" })
  if (!response.ok) {
    let detail = response.statusText
    try {
      const payload = await response.json()
      if (typeof payload.detail === "string") detail = payload.detail
    } catch {
      /* response was not JSON */
    }
    throw new ApiError(response.status, detail)
  }
  const type = response.headers.get("content-type") || ""
  if (type.includes("application/json")) return response.json() as Promise<T>
  return undefined as T
}

export async function uploadFile(file: File, onProgress: (fraction: number) => void) {
  const chunkSize = 8 * 1024 * 1024
  const totalChunks = Math.max(1, Math.ceil(file.size / chunkSize))
  const created = await api<{ id: string }>("/api/uploads", {
    method: "POST",
    body: JSON.stringify({ filename: file.name, size: file.size, totalChunks }),
  })
  for (let index = 0; index < totalChunks; index += 1) {
    const blob = file.slice(index * chunkSize, Math.min(file.size, (index + 1) * chunkSize))
    const response = await fetch(`/api/uploads/${created.id}/chunks/${index}`, {
      method: "PUT",
      body: blob,
      credentials: "include",
    })
    if (!response.ok) throw new ApiError(response.status, "A chunk failed to upload. Try that file again.")
    onProgress((index + 1) / totalChunks)
  }
  await api(`/api/uploads/${created.id}/complete`, { method: "POST" })
  return created.id
}

export function downloadFile(path: string, filename: string) {
  const link = document.createElement("a")
  link.href = path
  link.download = filename
  link.rel = "noopener"
  document.body.appendChild(link)
  link.click()
  link.remove()
}

export function downloadName(title: string, index = 1) {
  const cleaned = (title || "")
    .replace(/[<>:"/\\|?*\u0000-\u001f]/g, " ")
    .replace(/\s+/g, " ")
    .trim()
    .replace(/^[. ]+|[. ]+$/g, "")
    .slice(0, 100)
    .replace(/[. ]+$/g, "")
  const base = cleaned || "storycut"
  return `${base} - short ${index}.mp4`
}
