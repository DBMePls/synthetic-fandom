import {
  AlertTriangle,
  Clock,
  FastForward,
  Layers,
  Loader2,
  Plus,
  Settings,
  Sparkles,
  Upload,
} from "lucide-react";
import type { PlatformDescriptor, Project } from "../api/client";

interface WorldClockHeaderProps {
  projects: Project[];
  project: Project | null;
  platforms: PlatformDescriptor[];
  activePlatformId: string;
  pendingAftermathCount: number;
  hasFailedTick: boolean;
  busy: boolean;
  onSelectProject: (projectId: string) => void;
  onSelectPlatform: (platformId: string) => void;
  onOpenNewProject: () => void;
  onOpenChapters: () => void;
  onToggleInspector: () => void;
  onTimeSkip: (deltaDays: number) => void;
  onConsolidate: () => void;
  onOpenSettings: () => void;
}

function platformTabClasses(platformId: string, active: boolean): string {
  if (!active) {
    return "text-zinc-400 hover:bg-zinc-800/80 hover:text-zinc-100";
  }
  if (platformId === "pwitter") {
    return "bg-[#1D9BF0]/15 text-[#1D9BF0] ring-1 ring-[#1D9BF0]/40";
  }
  if (platformId === "veddit") {
    return "bg-[#FF4500]/15 text-[#FF5722] ring-1 ring-[#FF4500]/40";
  }
  return "bg-indigo-500/20 text-indigo-300 ring-1 ring-indigo-500/40";
}

export function WorldClockHeader({
  projects,
  project,
  platforms,
  activePlatformId,
  pendingAftermathCount,
  hasFailedTick,
  busy,
  onSelectProject,
  onSelectPlatform,
  onOpenNewProject,
  onOpenChapters,
  onToggleInspector,
  onTimeSkip,
  onConsolidate,
  onOpenSettings,
}: WorldClockHeaderProps) {
  return (
    <header className="z-30 flex h-11 shrink-0 items-center justify-between gap-2 border-b border-zinc-800/90 bg-zinc-950/95 px-3 text-xs backdrop-blur-md">
      {/* Left: Project Switcher + Branded Site Tabs */}
      <div className="flex min-w-0 items-center gap-2">
        <div className="flex items-center gap-1">
          {projects.length > 0 ? (
            <select
              value={project?.id ?? ""}
              onChange={(e) => onSelectProject(e.target.value)}
              className="max-w-[165px] truncate rounded-md border border-zinc-800 bg-zinc-900 px-2 py-1 text-xs font-medium text-zinc-100 focus:border-zinc-600 focus:outline-none"
              title="Switch Story Project"
            >
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.title}
                </option>
              ))}
            </select>
          ) : (
            <span className="px-1.5 font-semibold text-zinc-200">Fandom Sim</span>
          )}
          <button
            type="button"
            onClick={onOpenNewProject}
            className="inline-flex h-7 w-7 items-center justify-center rounded-md border border-zinc-800 bg-zinc-900 text-zinc-300 hover:bg-zinc-800 hover:text-white"
            title="New Project"
            aria-label="New Project"
          >
            <Plus className="h-3.5 w-3.5" />
          </button>
        </div>

        <div className="h-4 w-px bg-zinc-800" />

        {/* Platform Site Switcher */}
        <nav className="flex items-center gap-1" aria-label="Platforms">
          {platforms.map((plat) => {
            const active = plat.platform_id === activePlatformId;
            return (
              <button
                key={plat.platform_id}
                type="button"
                onClick={() => onSelectPlatform(plat.platform_id)}
                className={`rounded-full px-3 py-1 text-xs font-semibold transition ${platformTabClasses(
                  plat.platform_id,
                  active
                )}`}
              >
                {plat.display_name}
              </button>
            );
          })}
        </nav>
      </div>

      {/* Center: World Clock & Pass Time */}
      {project && (
        <div className="hidden items-center gap-2 md:flex">
          <span className="inline-flex items-center gap-1.5 rounded-full border border-zinc-800 bg-zinc-900 px-2.5 py-0.5 text-[11px] font-medium text-zinc-200">
            <Clock className="h-3 w-3 text-indigo-400" />
            Day {project.sim_day} · Ch {project.last_chapter_num}
          </span>

          <div className="inline-flex items-center rounded-full border border-zinc-800 bg-zinc-900 p-0.5 text-[11px]">
            <FastForward className="mx-1.5 h-3 w-3 text-zinc-500" />
            {[
              { label: "+1d", days: 1 },
              { label: "+1w", days: 7 },
              { label: "+1m", days: 30 },
            ].map((opt) => (
              <button
                key={opt.days}
                type="button"
                disabled={busy}
                onClick={() => onTimeSkip(opt.days)}
                className="rounded-full px-2 py-0.5 font-medium text-zinc-300 transition hover:bg-zinc-800 hover:text-white disabled:opacity-40"
                title={`Pass ${opt.days} day${opt.days === 1 ? "" : "s"}`}
              >
                {opt.label}
              </button>
            ))}
          </div>

          {pendingAftermathCount > 0 && (
            <button
              type="button"
              disabled={busy}
              onClick={onConsolidate}
              className="inline-flex items-center gap-1 rounded-full border border-amber-500/40 bg-amber-950/60 px-2.5 py-0.5 text-[11px] font-semibold text-amber-200 hover:bg-amber-900/60 disabled:opacity-40"
              title="Run coalesced Aftermath consolidation"
            >
              <Layers className="h-3 w-3" />
              Consolidate ({pendingAftermathCount})
            </button>
          )}
        </div>
      )}

      {/* Right: Release Chapter, Inspector, Settings */}
      <div className="flex items-center gap-1.5">
        {busy && (
          <span className="inline-flex items-center gap-1 px-1.5 text-[11px] text-zinc-400">
            <Loader2 className="h-3.5 w-3.5 animate-spin text-indigo-400" />
            <span className="hidden sm:inline">Simulating…</span>
          </span>
        )}

        {hasFailedTick && (
          <button
            type="button"
            onClick={onOpenChapters}
            className="inline-flex items-center gap-1 rounded-full border border-amber-500/50 bg-amber-950/60 px-2.5 py-1 text-[11px] font-semibold text-amber-300 hover:bg-amber-900/60"
          >
            <AlertTriangle className="h-3 w-3" />
            Resume
          </button>
        )}

        <button
          type="button"
          onClick={onOpenChapters}
          className="inline-flex items-center gap-1.5 rounded-full bg-emerald-600 px-3 py-1 text-xs font-semibold text-white transition hover:bg-emerald-500"
        >
          <Upload className="h-3.5 w-3.5" />
          <span className="hidden sm:inline">Release Chapter</span>
        </button>

        {project && (
          <button
            type="button"
            onClick={onToggleInspector}
            className="inline-flex items-center gap-1 rounded-full border border-zinc-800 bg-zinc-900 px-2.5 py-1 text-xs font-medium text-zinc-200 hover:bg-zinc-800 hover:text-white"
            title="Open Zeitgeist & Cast Inspector"
          >
            <Sparkles className="h-3.5 w-3.5 text-indigo-400" />
            <span className="hidden sm:inline">Inspector</span>
          </button>
        )}

        <button
          type="button"
          onClick={onOpenSettings}
          className="inline-flex h-7 w-7 items-center justify-center rounded-full border border-zinc-800 bg-zinc-900 text-zinc-300 hover:bg-zinc-800 hover:text-white"
          title="Model & BYOK Settings"
          aria-label="Settings"
        >
          <Settings className="h-3.5 w-3.5" />
        </button>
      </div>
    </header>
  );
}
