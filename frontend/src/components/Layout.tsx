import { NavLink, Outlet } from 'react-router-dom'
import { api } from '../api'

// Set VITE_REPO_URL to show a source link in the header; omitted, no link is
// rendered rather than one pointing somewhere unhelpful.
const REPO_URL = import.meta.env.VITE_REPO_URL

const LINKS = [
  { to: '/', label: 'Dashboard', end: true },
  { to: '/runs', label: 'Decision log' },
  { to: '/profile', label: 'Risk profile' },
  { to: '/evals', label: 'Evals' },
  { to: '/about', label: 'How it works' },
]

export function Layout() {
  return (
    <div className="flex min-h-full flex-col">
      <header className="sticky top-0 z-20 border-b border-slate-800 bg-slate-950/85 backdrop-blur">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3">
          <NavLink to="/" className="flex items-center gap-2">
            <span className="grid size-7 place-items-center rounded-md bg-sky-500 text-sm font-bold text-slate-950">
              P
            </span>
            <span className="font-semibold tracking-tight">PaperPilot</span>
          </NavLink>
          <nav className="flex flex-wrap items-center gap-1 text-sm">
            {LINKS.map((link) => (
              <NavLink
                key={link.to}
                to={link.to}
                end={link.end}
                className={({ isActive }) =>
                  `rounded-lg px-3 py-1.5 transition-colors ${
                    isActive ? 'bg-slate-800 text-slate-100' : 'text-slate-400 hover:text-slate-200'
                  }`
                }
              >
                {link.label}
              </NavLink>
            ))}
          </nav>
          <div className="ml-auto flex items-center gap-3 text-xs">
            {api.mode === 'demo' && (
              <span className="pill bg-amber-500/15 text-amber-300">Read-only demo</span>
            )}
            {REPO_URL && (
              <a
                href={REPO_URL}
                className="text-slate-500 transition-colors hover:text-slate-300"
                rel="noreferrer"
                target="_blank"
              >
                Source
              </a>
            )}
          </div>
        </div>
      </header>

      <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-6">
        <Outlet />
      </main>

      <footer className="border-t border-slate-800 px-4 py-5 text-center text-xs text-slate-600">
        Simulated money only. No orders reach a real market, and nothing here is advice.
      </footer>
    </div>
  )
}
