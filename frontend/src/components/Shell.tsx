import { NavLink } from "react-router-dom"

import type { Health } from "../types"

export function Mark({ health }: { health: Health | null }) {
  return (
    <header className="mx-auto flex w-full max-w-6xl items-center justify-between px-4 py-5 sm:px-6">
      <NavLink to="/" className="flex items-center gap-3">
        <span className="grid h-9 w-9 place-items-center rounded-lg bg-primary text-sm font-semibold text-white">S</span>
        <span>
          <span className="block font-display text-xl leading-none tracking-tight">Storycut</span>
          <span className="text-xs text-muted-foreground">Vertical shorts from a long video</span>
        </span>
      </NavLink>
      <div className="flex items-center gap-4">
        <NavLink
          to="/post"
          className={({ isActive }) => `text-sm ${isActive ? "text-primary" : "text-muted-foreground hover:text-foreground"}`}
        >
          Post
        </NavLink>
        <NavLink
          to="/repost"
          className={({ isActive }) => `text-sm ${isActive ? "text-primary" : "text-muted-foreground hover:text-foreground"}`}
        >
          Repost
        </NavLink>
        <NavLink
          to="/settings"
          className={({ isActive }) => `text-sm ${isActive ? "text-primary" : "text-muted-foreground hover:text-foreground"}`}
        >
          Settings
        </NavLink>
        {health && <p className="hidden text-right text-xs text-muted-foreground sm:block">{health.encoder}</p>}
      </div>
    </header>
  )
}

export function DiskBanner({ show }: { show: boolean }) {
  if (!show) return null
  return (
    <div className="mx-auto mb-4 w-full max-w-6xl px-4 sm:px-6">
      <p className="rounded-lg border border-accent/40 bg-accent/15 px-4 py-3 text-sm text-accent">
        This disk is ephemeral. Download the shorts before the Space sleeps or restarts. They are deleted after 48 hours.
      </p>
    </div>
  )
}
