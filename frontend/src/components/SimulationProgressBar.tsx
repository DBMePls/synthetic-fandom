import { AlertTriangle, Loader2, Play } from "lucide-react";
import type { ActiveSimulationStatus } from "../api/client";

const STAGE_LABELS: Record<string, string> = {
  signals: "Signals",
  spawn: "Cast",
  megathread: "Megathread",
  wave_1a: "Wave 1a",
  wave_1b: "Wave 1b",
  wave_2a: "Wave 2a",
  wave_2b: "Wave 2b",
  mod_action: "Moderation",
  wave_3: "Wave 3",
  reputation: "Reputation",
  aftermath: "Aftermath",
  time_skip_decay: "Hiatus Decay",
  time_skip_wave: "Hiatus Wave",
  human_post: "Post",
  reactive_wave: "Replies",
};

function formatStage(stage: string): string {
  if (!stage) return "Starting";
  return STAGE_LABELS[stage] ?? stage.replace(/_/g, " ");
}

function formatElapsed(seconds: number | null): string {
  if (seconds === null || seconds < 0) return "";
  if (seconds < 60) return `${seconds}s`;
  const mins = Math.floor(seconds / 60);
  const rem = seconds % 60;
  return `${mins}m ${rem}s`;
}

interface SimulationProgressBarProps {
  activeSimulation: ActiveSimulationStatus | null;
  busy: boolean;
  onResumeTick: (tickId: string) => void;
}

export function SimulationProgressBar({
  activeSimulation,
  busy,
  onResumeTick,
}: SimulationProgressBarProps) {
  if (!activeSimulation) return null;

  const {
    is_live,
    label,
    tick_id,
    stages,
    last_completed_stage,
    current_stage,
    completed_stages_count,
    total_stages,
    nodes_generated,
    elapsed_seconds,
  } = activeSimulation;

  if (!is_live) {
    return (
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-amber-500/40 bg-amber-950/60 px-4 py-1.5 text-xs text-amber-100">
        <div className="flex items-center gap-2">
          <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-amber-400" />
          <span className="font-medium">
            Interrupted simulation ({label}
            {last_completed_stage ? ` · stopped after ${formatStage(last_completed_stage)}` : ""})
          </span>
          {nodes_generated > 0 && (
            <span className="text-[11px] text-amber-200/80">
              {nodes_generated} posts saved
            </span>
          )}
        </div>
        {tick_id && (
          <button
            type="button"
            disabled={busy}
            onClick={() => onResumeTick(tick_id)}
            className="inline-flex items-center gap-1 rounded-full bg-amber-500 px-3 py-0.5 text-[11px] font-semibold text-zinc-950 transition hover:bg-amber-400 disabled:opacity-50"
          >
            <Play className="h-3 w-3" />
            Resume
          </button>
        )}
      </div>
    );
  }

  const elapsedStr = formatElapsed(elapsed_seconds);

  return (
    <div
      className="shrink-0 border-b border-indigo-500/30 bg-zinc-900/95 px-4 py-2 text-xs text-zinc-100"
      role="status"
      aria-live="polite"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-indigo-400" />
          <span className="truncate font-semibold text-zinc-100">{label}</span>
          <span className="rounded-full border border-indigo-500/40 bg-indigo-500/15 px-2 py-0.5 text-[11px] font-medium text-indigo-300">
            {formatStage(current_stage)}
          </span>
        </div>

        <div className="flex items-center gap-3 text-[11px] text-zinc-400">
          {total_stages > 0 && (
            <span>
              Stage {Math.min(completed_stages_count + 1, total_stages)} / {total_stages}
            </span>
          )}
          {nodes_generated > 0 && (
            <span className="text-emerald-300">{nodes_generated} posts</span>
          )}
          {elapsedStr && <span>{elapsedStr}</span>}
          <span className="hidden text-zinc-500 sm:inline">
            Safe to refresh — running in background
          </span>
        </div>
      </div>

      {stages.length > 0 && (
        <div
          className="mt-1.5 flex items-center gap-1"
          aria-label="Simulation stage progress"
        >
          {stages.map((st, idx) => {
            const done = idx < completed_stages_count;
            const active = idx === completed_stages_count;
            return (
              <div
                key={st}
                title={`${formatStage(st)}${done ? " (done)" : active ? " (running)" : ""}`}
                className={`h-1.5 flex-1 rounded-full transition-all ${
                  done
                    ? "bg-emerald-500"
                    : active
                      ? "animate-pulse bg-indigo-400"
                      : "bg-zinc-800"
                }`}
              />
            );
          })}
        </div>
      )}
    </div>
  );
}
