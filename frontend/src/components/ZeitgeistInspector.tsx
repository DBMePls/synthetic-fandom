import { useEffect, useMemo, useState } from "react";
import {
  Activity,
  AlertCircle,
  Award,
  BookOpen,
  Cpu,
  Flame,
  Globe,
  Link2,
  Shield,
  Sparkles,
  Users,
  X,
} from "lucide-react";
import type {
  FandomEra,
  Project,
  SimulationTick,
  Space,
  User,
  UserRelationship,
  ZeitgeistRecord,
} from "../api/client";

interface ZeitgeistInspectorProps {
  open: boolean;
  onClose: () => void;
  project: Project;
  latestTick: SimulationTick | null;
  zeitgeist: ZeitgeistRecord | null;
  spaces: Space[];
  users: User[];
  eras: FandomEra[];
  relationships: UserRelationship[];
  humanAccounts: User[];
}

export function ZeitgeistInspector({
  open,
  onClose,
  project,
  latestTick,
  zeitgeist,
  spaces,
  users,
  eras,
  relationships,
  humanAccounts,
}: ZeitgeistInspectorProps) {
  const [tab, setTab] = useState<"zeitgeist" | "eras" | "ties" | "cast">("zeitgeist");
  const state = zeitgeist?.state;

  useEffect(() => {
    if (!open) return;
    function handleKey(e: KeyboardEvent) {
      if (e.key === "Escape") onClose();
    }
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [open, onClose]);

  const handleById = useMemo(() => {
    const map = new Map<string, string>();
    for (const u of [...users, ...humanAccounts]) {
      map.set(u.id, u.handle.replace(/^@+/, ""));
    }
    return map;
  }, [users, humanAccounts]);

  const spaceDisplayById = useMemo(() => {
    const map = new Map<string, string>();
    for (const sp of spaces) {
      map.set(sp.space_id, sp.display_name);
    }
    return map;
  }, [spaces]);

  if (!open) return null;

  const usage = latestTick?.metadata.token_usage ?? {};
  const promptTokens = usage.prompt_tokens ?? 0;
  const cachedTokens = usage.cached_tokens ?? 0;
  const completionTokens = usage.completion_tokens ?? 0;
  const cachedCalls = usage.cached_calls_used ?? 0;
  const warnings = latestTick?.metadata.warnings ?? [];

  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      <div
        className="fixed inset-0 bg-black/65 backdrop-blur-[2px]"
        onClick={onClose}
        aria-hidden="true"
      />
      <aside className="relative z-10 flex h-full w-[380px] max-w-[92vw] flex-col border-l border-zinc-800 bg-zinc-950 text-zinc-100 shadow-2xl">
        <div className="flex h-12 shrink-0 items-center justify-between border-b border-zinc-800 px-4">
          <div className="flex items-center gap-2 text-sm font-semibold">
            <Sparkles className="h-4 w-4 text-indigo-400" />
            <span>World Inspector</span>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-md p-1 text-zinc-400 hover:bg-zinc-800 hover:text-white"
            aria-label="Close inspector"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Compact Telemetry & Soft Dynamics Strip */}
        <div className="border-b border-zinc-800 bg-zinc-900/60 px-4 py-2.5 text-[11px] text-zinc-300">
          <div className="flex flex-wrap items-center gap-3">
            <span className="inline-flex items-center gap-1" title="Soft Visibility">
              <Activity className="h-3 w-3 text-emerald-400" />
              Vis {(project.dynamics.visibility * 100).toFixed(0)}%
            </span>
            <span>Stick {(project.dynamics.stickiness * 100).toFixed(0)}%</span>
            <span>Vol {(project.dynamics.volatility * 100).toFixed(0)}%</span>
            <span className="inline-flex items-center gap-1">
              <Users className="h-3 w-3 text-sky-400" />
              {project.dynamics.active_reader_est.toLocaleString()}
            </span>
          </div>
          {latestTick && (
            <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[10px] text-zinc-400">
              <span className="inline-flex items-center gap-1">
                <Cpu className="h-3 w-3 text-zinc-500" />
                {latestTick.tick_type} ({latestTick.status})
              </span>
              <span>
                · {promptTokens.toLocaleString()} in / {cachedTokens.toLocaleString()} cached /{" "}
                {completionTokens.toLocaleString()} out ({cachedCalls} cached)
              </span>
              {warnings.length > 0 && (
                <span
                  className="inline-flex items-center gap-0.5 text-amber-400"
                  title={warnings.join("\n")}
                >
                  <AlertCircle className="h-3 w-3" />
                  {warnings.length} warn
                </span>
              )}
            </div>
          )}
        </div>

        <div className="grid grid-cols-4 border-b border-zinc-800 text-[11px]">
        <button
          type="button"
          onClick={() => setTab("zeitgeist")}
          className={`flex items-center justify-center gap-1 py-2.5 font-semibold ${
            tab === "zeitgeist"
              ? "border-b-2 border-indigo-500 text-indigo-300"
              : "text-slate-400 hover:text-slate-200"
          }`}
        >
          <Sparkles className="h-3 w-3" />
          Vibe
        </button>
        <button
          type="button"
          onClick={() => setTab("eras")}
          className={`flex items-center justify-center gap-1 py-2.5 font-semibold ${
            tab === "eras"
              ? "border-b-2 border-indigo-500 text-indigo-300"
              : "text-slate-400 hover:text-slate-200"
          }`}
        >
          <BookOpen className="h-3 w-3" />
          Eras ({eras.length})
        </button>
        <button
          type="button"
          onClick={() => setTab("ties")}
          className={`flex items-center justify-center gap-1 py-2.5 font-semibold ${
            tab === "ties"
              ? "border-b-2 border-indigo-500 text-indigo-300"
              : "text-slate-400 hover:text-slate-200"
          }`}
        >
          <Link2 className="h-3 w-3" />
          Ties ({relationships.length})
        </button>
        <button
          type="button"
          onClick={() => setTab("cast")}
          className={`flex items-center justify-center gap-1 py-2.5 font-semibold ${
            tab === "cast"
              ? "border-b-2 border-indigo-500 text-indigo-300"
              : "text-slate-400 hover:text-slate-200"
          }`}
        >
          <Users className="h-3 w-3" />
          Cast ({users.length})
        </button>
      </div>

      <div className="flex-1 overflow-y-auto p-4 text-xs">
        {tab === "zeitgeist" ? (
          <div className="space-y-4">
            <section>
              <h3 className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                Dominant Vibe
              </h3>
              <p className="text-slate-200">
                {state?.dominant_vibe || "No cultural state consolidated yet."}
              </p>
            </section>

            {state?.author_perception && (
              <section>
                <h3 className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                  Author Perception
                </h3>
                <p className="text-slate-300">{state.author_perception}</p>
              </section>
            )}

            {state && state.known_figures.length > 0 && (
              <section>
                <h3 className="mb-1.5 flex items-center gap-1 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                  <Award className="h-3 w-3 text-indigo-400" />
                  Known Figures ({state.known_figures.length})
                </h3>
                <div className="space-y-1.5">
                  {state.known_figures.map((kf) => (
                    <div
                      key={kf.user_id}
                      className="rounded border border-slate-800 bg-slate-950 px-2.5 py-1.5"
                    >
                      <div className="font-semibold text-indigo-300">
                        @{kf.handle.replace(/^@+/, "")}
                      </div>
                      {kf.note && <p className="mt-0.5 text-slate-400">{kf.note}</p>}
                    </div>
                  ))}
                </div>
              </section>
            )}

            {state && Object.keys(state.platform_splits).length > 0 && (
              <section>
                <h3 className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                  Platform Splits
                </h3>
                <div className="space-y-1.5">
                  {Object.entries(state.platform_splits).map(([pid, summary]) => (
                    <div
                      key={pid}
                      className="rounded border border-slate-800 bg-slate-950 p-2"
                    >
                      <div className="font-semibold uppercase text-sky-300">{pid}</div>
                      <p className="mt-0.5 text-slate-300">{summary}</p>
                    </div>
                  ))}
                </div>
              </section>
            )}

            <section>
              <h3 className="mb-1.5 flex items-center gap-1 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                <Flame className="h-3 w-3 text-amber-400" />
                Active Memes ({state?.active_memes_with_age.length ?? 0})
              </h3>
              {state && state.active_memes_with_age.length > 0 ? (
                <div className="space-y-1.5">
                  {state.active_memes_with_age.map((m) => (
                    <div
                      key={m.id}
                      className="flex items-center justify-between gap-2 rounded border border-slate-800 bg-slate-950 px-2.5 py-1.5"
                    >
                      <span className="text-slate-200">&ldquo;{m.phrase}&rdquo;</span>
                      <span className="shrink-0 text-[10px] text-slate-400">
                        Ch {m.origin_chapter} · age {m.age_ticks}
                      </span>
                    </div>
                  ))}
                </div>
              ) : (
                <p className="text-slate-500">None emerged yet.</p>
              )}
            </section>

            {state && state.fault_lines.length > 0 && (
              <section>
                <h3 className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                  Fault Lines
                </h3>
                <ul className="list-disc space-y-1 pl-4 text-slate-300">
                  {state.fault_lines.map((f, idx) => (
                    <li key={idx}>{f}</li>
                  ))}
                </ul>
              </section>
            )}

            {state && state.fanon_myths.length > 0 && (
              <section>
                <h3 className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                  Fanon Myths
                </h3>
                <ul className="list-disc space-y-1 pl-4 text-slate-300">
                  {state.fanon_myths.map((m, idx) => (
                    <li key={idx}>{m}</li>
                  ))}
                </ul>
              </section>
            )}

            {state && state.iconic_moments.length > 0 && (
              <section>
                <h3 className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                  Iconic Moments
                </h3>
                <div className="space-y-1.5">
                  {state.iconic_moments.map((ref) => (
                    <div
                      key={ref.node_id}
                      className="rounded border border-slate-800 bg-slate-950 p-2"
                    >
                      <div className="font-medium text-indigo-300">
                        @{ref.author_handle.replace(/^@+/, "")} · Ch {ref.chapter_num}
                      </div>
                      <p className="mt-0.5 text-slate-300">{ref.note}</p>
                    </div>
                  ))}
                </div>
              </section>
            )}

            {state && state.active_predictions.length > 0 && (
              <section>
                <h3 className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                  Active Predictions
                </h3>
                <div className="space-y-1.5">
                  {state.active_predictions.map((ref) => (
                    <div
                      key={ref.node_id}
                      className="rounded border border-slate-800 bg-slate-950 p-2"
                    >
                      <div className="font-medium text-emerald-300">
                        @{ref.author_handle.replace(/^@+/, "")} · Ch {ref.chapter_num}
                      </div>
                      <p className="mt-0.5 text-slate-300">{ref.note}</p>
                    </div>
                  ))}
                </div>
              </section>
            )}

            <section>
              <h3 className="mb-1.5 flex items-center gap-1 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                <Globe className="h-3 w-3 text-sky-400" />
                Space Cultures
              </h3>
              <div className="space-y-2">
                {spaces.map((sp) => (
                  <div
                    key={sp.space_id}
                    className="rounded border border-slate-800 bg-slate-950 p-2.5"
                  >
                    <div className="font-medium text-slate-200">{sp.display_name}</div>
                    <p className="mt-1 text-slate-400">
                      {sp.local_culture_note || "No local culture note yet."}
                    </p>
                  </div>
                ))}
              </div>
            </section>
          </div>
        ) : tab === "eras" ? (
          <div className="space-y-2.5">
            {eras.length === 0 ? (
              <p className="text-slate-500">
                No fandom eras closed yet. Eras archive automatically after major phase
                transitions.
              </p>
            ) : (
              eras.map((era) => (
                <div
                  key={era.id}
                  className="rounded-lg border border-slate-800 bg-slate-950 p-3"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-semibold text-indigo-300">
                      Era {era.era_index}: {era.title}
                    </span>
                  </div>
                  <div className="mt-1 text-[10px] text-slate-400">
                    {era.chapter_range} · {era.sim_day_range}
                  </div>
                  <p className="mt-1.5 leading-relaxed text-slate-300">{era.summary}</p>
                </div>
              ))
            )}
          </div>
        ) : tab === "ties" ? (
          <div className="space-y-2">
            {relationships.length === 0 ? (
              <p className="text-slate-500">
                No recurring interpersonal ties recorded yet.
              </p>
            ) : (
              relationships.map((rel) => {
                const aHandle = handleById.get(rel.user_a_id) ?? rel.user_a_id.slice(0, 8);
                const bHandle = handleById.get(rel.user_b_id) ?? rel.user_b_id.slice(0, 8);
                const pos = rel.affinity >= 0;
                return (
                  <div
                    key={`${rel.user_a_id}-${rel.user_b_id}`}
                    className="rounded-lg border border-slate-800 bg-slate-950 p-2.5"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-semibold text-slate-200">
                        @{aHandle} → @{bHandle}
                      </span>
                      <span
                        className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                          pos
                            ? "bg-emerald-950/80 text-emerald-300"
                            : "bg-rose-950/80 text-rose-300"
                        }`}
                      >
                        {rel.affinity >= 0 ? `+${rel.affinity.toFixed(2)}` : rel.affinity.toFixed(2)}
                      </span>
                    </div>
                    <div className="mt-1 text-[10px] text-slate-500">
                      {rel.interaction_count} interaction
                      {rel.interaction_count === 1 ? "" : "s"} · Day {rel.last_sim_day}
                    </div>
                    {rel.memory_note && (
                      <p className="mt-1 text-slate-300">{rel.memory_note}</p>
                    )}
                  </div>
                );
              })
            )}
          </div>
        ) : (
          <div className="space-y-2.5">
            {users.length === 0 ? (
              <p className="text-slate-500">No active simulated readers yet.</p>
            ) : (
              users.map((u) => (
                <div
                  key={u.id}
                  className="rounded-lg border border-slate-800 bg-slate-950 p-2.5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-semibold text-slate-200">@{u.handle}</span>
                    <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">
                      {u.reading_state
                        ? `${u.reading_state.status} (Ch ${u.reading_state.last_chapter_read})`
                        : u.account_role}
                    </span>
                  </div>
                  <div className="mt-1 text-[11px] text-slate-400">
                    Rep {u.reputation_score.toFixed(1)} ·{" "}
                    {u.active_platforms.join(", ") || "none"}
                  </div>
                  {u.is_mod_spaces.length > 0 && (
                    <div className="mt-1.5 flex flex-wrap gap-1">
                      {u.is_mod_spaces.map((sid) => (
                        <span
                          key={sid}
                          className="inline-flex items-center gap-1 rounded bg-amber-950/70 px-1.5 py-0.5 text-[10px] font-medium text-amber-300"
                        >
                          <Shield className="h-2.5 w-2.5" />
                          Mod: {spaceDisplayById.get(sid) ?? sid}
                        </span>
                      ))}
                    </div>
                  )}
                  {u.current_lenses.length > 0 && (
                    <div className="mt-1.5 flex flex-wrap gap-1">
                      {u.current_lenses.map((lens, idx) => (
                        <span
                          key={idx}
                          className="rounded bg-indigo-950/70 px-1.5 py-0.5 text-[10px] text-indigo-300"
                        >
                          {lens}
                        </span>
                      ))}
                    </div>
                  )}
                  {u.personal_history.length > 0 && (
                    <ul className="mt-1.5 list-disc space-y-0.5 pl-4 text-[11px] text-slate-400">
                      {u.personal_history.map((h, idx) => (
                        <li key={idx}>{h}</li>
                      ))}
                    </ul>
                  )}
                </div>
              ))
            )}
          </div>
        )}
      </div>
    </aside>
    </div>
  );
}
