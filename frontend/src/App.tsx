import { useEffect, useState } from "react"
import { Navigate, Route, Routes } from "react-router-dom"

import { Mark } from "./components/Shell"
import { api } from "./lib/api"
import { Home } from "./pages/Home"
import { Login } from "./pages/Login"
import { PostGallery } from "./pages/Post"
import { Repost } from "./pages/Repost"
import { Settings } from "./pages/Settings"
import type { Health } from "./types"

export function App() {
  const [health, setHealth] = useState<Health | null>(null)
  const [authed, setAuthed] = useState(false)
  const [bootError, setBootError] = useState("")

  useEffect(() => {
    api<Health>("/api/health")
      .then(async (next) => {
        setHealth(next)
        if (!next.passwordRequired) {
          setAuthed(true)
          return
        }
        try {
          await api("/api/session")
          setAuthed(true)
        } catch {
          setAuthed(false)
        }
      })
      .catch((err: Error) => setBootError(err.message))
  }, [])

  if (bootError) {
    return <p className="p-8 text-destructive">{bootError}</p>
  }
  if (!health) {
    return <p className="p-8 text-muted-foreground">Opening Storycut…</p>
  }

  const locked = health.passwordRequired && !authed

  return (
    <div className="min-h-screen">
      <Mark health={health} />
      <Routes>
        <Route path="/login" element={<Login onSuccess={() => setAuthed(true)} />} />
        <Route path="/" element={locked ? <Navigate to="/login" replace /> : <Home health={health} />} />
        <Route path="/post" element={locked ? <Navigate to="/login" replace /> : <PostGallery />} />
        <Route path="/repost" element={locked ? <Navigate to="/login" replace /> : <Repost />} />
        <Route path="/settings" element={locked ? <Navigate to="/login" replace /> : <Settings />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </div>
  )
}
