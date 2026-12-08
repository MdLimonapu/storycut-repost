import { useState, type FormEvent } from "react"
import { useNavigate } from "react-router-dom"

import { Button, Input, Label } from "../components/ui"
import { api } from "../lib/api"

export function Login({ onSuccess }: { onSuccess: () => void }) {
  const navigate = useNavigate()
  const [password, setPassword] = useState("")
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)

  async function submit(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError("")
    try {
      await api("/api/login", { method: "POST", body: JSON.stringify({ password }) })
      onSuccess()
      navigate("/")
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not sign in")
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="mx-auto flex min-h-[70vh] w-full max-w-md flex-col justify-center px-4">
      <p className="font-display text-4xl tracking-tight">Storycut is locked.</p>
      <p className="mt-3 text-sm text-muted-foreground">
        This server has a password set. It only keeps people off the upload form. It is not an account system.
      </p>
      <form onSubmit={submit} className="mt-8 space-y-4 rounded-xl border border-border bg-card p-5">
        <div className="space-y-2">
          <Label htmlFor="password">Password</Label>
          <Input
            id="password"
            type="password"
            autoFocus
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        </div>
        {error && <p className="text-sm text-destructive">{error}</p>}
        <Button type="submit" disabled={busy} className="w-full">
          {busy ? "Checking…" : "Unlock"}
        </Button>
      </form>
    </main>
  )
}
