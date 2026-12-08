import {
  Activity,
  AlertCircle,
  Clock,
  Cpu,
  PanelRightClose,
  PanelRightOpen,
  Users,
} from "lucide-react";
import type { Project, SimulationTick } from "../api/client";

interface WorldClockHeaderProps {
  project: Project | null;
  latestTick: SimulationTick | null;
  inspectorOpen: boolean;
  onToggleInspector: () => void;
}

export function WorldClockHeader({
  project,
  latestTick,
  inspectorOpen,
  onToggleInspector,
}: WorldClockHeaderProps) {
  if (!project) {
    return (
      <header className="flex h-14 items-center justify-between border-b border-slate-800 bg-slate-900/80 px-5">
        <span className="text-sm font-semibold tracking-tight text-slate-200">
          Fandom Sim — Phase 1
        </span>
      </header>
    );
  }

  const usage = latestTick?.metadata.token_usage ?? {};
  const promptTokens = usage.prompt_tokens ?? 0;
  const cachedTokens = usage.cached_tokens ?? 0;
  const completionTokens = usage.completion_tokens ?? 0;
  const cachedCalls = usage.cached_calls_used ?? 0;
  const warnings = latestTick?.metadata.warnings ?? [];

  return (
    <header className="border-b border-slate-800 bg-slate-900/80 px-5 py-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2.5">
          <h1 className="text-base font-semibold text-slate-100">{project.title}</h1>
          <span className="rounded bg-slate-800 px-2 py-0.5 text-[11px] font-medium uppercase text-slate-300">
            {project.work_type}
          </span>
          <span className="inline-flex items-center gap-1 rounded-full border border-indigo-500/40 bg-indigo-950/60 px-2.5 py-0.5 text-xs font-medium text-indigo-200">
            <Clock className="h-3.5 w-3.5" />
            Day {project.sim_day}
          </span>
          <span className="rounded-full bg-slate-800 px-2.5 py-0.5 text-xs text-slate-300">
            Ch {project.last_chapter_num}
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-3 text-xs text-slate-300">
          <span className="inline-flex items-center gap-1" title="Soft Visibility">
            <Activity className="h-3.5 w-3.5 text-emerald-400" />
            Vis {(project.dynamics.visibility * 100).toFixed(0)}%
          </span>
          <span title="Stickiness">
            Stick {(project.dynamics.stickiness * 100).toFixed(0)}%
          </span>
          <span title="Volatility">
            Vol {(project.dynamics.volatility * 100).toFixed(0)}%
          </span>
          <span className="inline-flex items-center gap-1" title="Estimated Active Readers">
            <Users className="h-3.5 w-3.5 text-sky-400" />
            {project.dynamics.active_reader_est.toLocaleString()}
          </span>

          <button
            type="button"
            onClick={onToggleInspector}
            className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs font-medium text-slate-200 hover:bg-slate-800"
          >
            {inspectorOpen ? (
              <PanelRightClose className="h-3.5 w-3.5" />
            ) : (
              <PanelRightOpen className="h-3.5 w-3.5" />
            )}
            Inspector
          </button>
        </div>
      </div>

      {latestTick && (
        <div className="mt-2 flex flex-wrap items-center gap-3 border-t border-slate-800/80 pt-2 text-[11px] text-slate-400">
          <span className="inline-flex items-center gap-1">
            <Cpu className="h-3 w-3 text-slate-500" />
            Latest tick:
            <strong
              className={
                latestTick.status === "completed"
                  ? "text-emerald-400"
                  : latestTick.status === "failed"
                    ? "text-rose-400"
                    : "text-amber-400"
              }
            >
              {latestTick.status}
            </strong>
            ({latestTick.last_completed_stage || "init"})
          </span>
          <span>
            Tokens: {promptTokens.toLocaleString()} in / {cachedTokens.toLocaleString()}{" "}
            cached / {completionTokens.toLocaleString()} out
          </span>
          <span>Cached calls: {cachedCalls}</span>
          {latestTick.metadata.cadence_trend && (
            <span className="truncate text-slate-500">
              {latestTick.metadata.cadence_trend}
            </span>
          )}
          {warnings.length > 0 && (
            <span
              className="inline-flex items-center gap-1 text-amber-400"
              title={warnings.join("\n")}
            >
              <AlertCircle className="h-3 w-3" />
              {warnings.length} warning{warnings.length === 1 ? "" : "s"}
            </span>
          )}
        </div>
      )}
    </header>
  );
}
