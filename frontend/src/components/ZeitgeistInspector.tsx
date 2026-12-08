import { useState } from "react";
import { Flame, Globe, Sparkles, Users } from "lucide-react";
import type { Space, User, ZeitgeistRecord } from "../api/client";

interface ZeitgeistInspectorProps {
  zeitgeist: ZeitgeistRecord | null;
  spaces: Space[];
  users: User[];
}

export function ZeitgeistInspector({
  zeitgeist,
  spaces,
  users,
}: ZeitgeistInspectorProps) {
  const [tab, setTab] = useState<"zeitgeist" | "cast">("zeitgeist");
  const state = zeitgeist?.state;

  return (
    <aside className="flex h-full w-80 shrink-0 flex-col border-l border-slate-800 bg-slate-900/60">
      <div className="flex border-b border-slate-800">
        <button
          type="button"
          onClick={() => setTab("zeitgeist")}
          className={`flex flex-1 items-center justify-center gap-1.5 py-2.5 text-xs font-semibold ${
            tab === "zeitgeist"
              ? "border-b-2 border-indigo-500 text-indigo-300"
              : "text-slate-400 hover:text-slate-200"
          }`}
        >
          <Sparkles className="h-3.5 w-3.5" />
          Zeitgeist
        </button>
        <button
          type="button"
          onClick={() => setTab("cast")}
          className={`flex flex-1 items-center justify-center gap-1.5 py-2.5 text-xs font-semibold ${
            tab === "cast"
              ? "border-b-2 border-indigo-500 text-indigo-300"
              : "text-slate-400 hover:text-slate-200"
          }`}
        >
          <Users className="h-3.5 w-3.5" />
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
  );
}
