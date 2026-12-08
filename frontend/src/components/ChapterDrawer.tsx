import { useEffect, useState, type FormEvent } from "react";
import {
  AlertTriangle,
  BookOpen,
  Bookmark,
  Eye,
  Heart,
  Loader2,
  Plus,
  RotateCcw,
  Upload,
  UserMinus,
  X,
} from "lucide-react";
import type {
  Chapter,
  ChapterDropInput,
  CreateProjectInput,
  Project,
  ScalePreset,
  SimulationTick,
  WorkType,
} from "../api/client";

interface ChapterDrawerProps {
  open: boolean;
  initialShowNewProject?: boolean;
  projects: Project[];
  selectedProject: Project | null;
  chapters: Chapter[];
  failedTick: { tickId: string; stage?: string; message?: string } | null;
  latestFailedTick: SimulationTick | null;
  busy: boolean;
  onClose: () => void;
  onSelectProject: (projectId: string) => void;
  onCreateProject: (input: CreateProjectInput) => Promise<void>;
  onUploadChapter: (input: ChapterDropInput) => Promise<void>;
  onResumeTick: (tickId: string) => Promise<void>;
}

export function ChapterDrawer({
  open,
  initialShowNewProject = false,
  projects,
  selectedProject,
  chapters,
  failedTick,
  latestFailedTick,
  busy,
  onClose,
  onSelectProject,
  onCreateProject,
  onUploadChapter,
  onResumeTick,
}: ChapterDrawerProps) {
  const [showNewForm, setShowNewForm] = useState(initialShowNewProject);
  const [projTitle, setProjTitle] = useState("");
  const [workType, setWorkType] = useState<WorkType>("original");
  const [fandomContext, setFandomContext] = useState("");
  const [scalePreset, setScalePreset] = useState<ScalePreset>("niche");

  const [chTitle, setChTitle] = useState("");
  const [rawText, setRawText] = useState("");
  const [authorNote, setAuthorNote] = useState("");
  const [daysOverride, setDaysOverride] = useState("");
  const [advanceClock, setAdvanceClock] = useState(true);

  useEffect(() => {
    if (open) {
      setShowNewForm(initialShowNewProject || !selectedProject);
    }
  }, [open, initialShowNewProject, selectedProject]);

  useEffect(() => {
    if (!open) return;
    function handleKey(e: KeyboardEvent) {
      if (e.key === "Escape") onClose();
    }
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [open, onClose]);

  if (!open) return null;

  const wordCount = rawText.trim() ? rawText.trim().split(/\s+/).length : 0;
  const activeFailedTickId = failedTick?.tickId ?? latestFailedTick?.id ?? null;
  const activeFailedStage =
    failedTick?.stage ?? latestFailedTick?.last_completed_stage ?? "";

  async function handleCreateSubmit(e: FormEvent) {
    e.preventDefault();
    if (!projTitle.trim()) return;
    await onCreateProject({
      title: projTitle.trim(),
      work_type: workType,
      scale_preset: scalePreset,
      fandom_context: workType === "fanfiction" ? fandomContext.trim() : "",
    });
    setProjTitle("");
    setFandomContext("");
    setShowNewForm(false);
  }

  async function handleChapterSubmit(e: FormEvent) {
    e.preventDefault();
    if (!chTitle.trim() || !rawText.trim()) return;
    const parsedOverride =
      daysOverride.trim() !== "" ? Number.parseInt(daysOverride, 10) : null;
    await onUploadChapter({
      title: chTitle.trim(),
      raw_text: rawText,
      author_note: authorNote.trim(),
      days_since_last_chapter_override:
        parsedOverride !== null && !Number.isNaN(parsedOverride)
          ? parsedOverride
          : null,
      advance_clock: advanceClock,
    });
    setChTitle("");
    setRawText("");
    setAuthorNote("");
    setDaysOverride("");
    onClose();
  }

  return (
    <div className="fixed inset-0 z-50 flex">
      {/* Dimmed backdrop */}
      <div
        className="fixed inset-0 bg-black/65 backdrop-blur-[2px]"
        onClick={onClose}
        aria-hidden="true"
      />

      <aside className="relative z-10 flex h-full w-[420px] max-w-[92vw] flex-col border-r border-zinc-800 bg-zinc-950 text-zinc-100 shadow-2xl">
        <div className="flex h-12 shrink-0 items-center justify-between border-b border-zinc-800 px-4">
          <div className="flex items-center gap-2 text-sm font-semibold">
            <BookOpen className="h-4 w-4 text-emerald-400" />
            <span>Story &amp; Chapters</span>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-md p-1 text-zinc-400 hover:bg-zinc-800 hover:text-white"
            aria-label="Close drawer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto">
          {/* Project Switcher & New Project */}
          <div className="border-b border-zinc-800 p-4">
            <div className="mb-2 flex items-center justify-between">
              <span className="text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
                Project
              </span>
              <button
                type="button"
                onClick={() => setShowNewForm((prev) => !prev)}
                className="inline-flex items-center gap-1 rounded-md bg-indigo-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-indigo-500"
              >
                {showNewForm ? <X className="h-3.5 w-3.5" /> : <Plus className="h-3.5 w-3.5" />}
                {showNewForm ? "Cancel" : "New Project"}
              </button>
            </div>

            {projects.length > 0 ? (
              <select
                value={selectedProject?.id ?? ""}
                onChange={(e) => onSelectProject(e.target.value)}
                className="w-full rounded-md border border-zinc-700 bg-zinc-900 px-2.5 py-1.5 text-sm text-zinc-100 focus:border-indigo-500 focus:outline-none"
              >
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.title} ({p.scale_preset})
                  </option>
                ))}
              </select>
            ) : (
              <p className="text-xs text-zinc-400">Create a project to begin simulating.</p>
            )}

            {showNewForm && (
              <form
                onSubmit={handleCreateSubmit}
                className="mt-3 space-y-2.5 rounded-lg border border-zinc-800 bg-zinc-900/70 p-3"
              >
                <div>
                  <label className="mb-1 block text-xs text-zinc-300">Title</label>
                  <input
                    type="text"
                    required
                    value={projTitle}
                    onChange={(e) => setProjTitle(e.target.value)}
                    placeholder="Story title"
                    className="w-full rounded border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-xs text-zinc-100 focus:border-indigo-500 focus:outline-none"
                  />
                </div>

                <div className="grid grid-cols-2 gap-2">
                  <div>
                    <label className="mb-1 block text-xs text-zinc-300">Work Type</label>
                    <select
                      value={workType}
                      onChange={(e) => setWorkType(e.target.value as WorkType)}
                      className="w-full rounded border border-zinc-700 bg-zinc-950 px-2 py-1.5 text-xs text-zinc-100"
                    >
                      <option value="original">Original</option>
                      <option value="fanfiction">Fanfiction</option>
                    </select>
                  </div>
                  <div>
                    <label className="mb-1 block text-xs text-zinc-300">Scale Prior</label>
                    <select
                      value={scalePreset}
                      onChange={(e) => setScalePreset(e.target.value as ScalePreset)}
                      className="w-full rounded border border-zinc-700 bg-zinc-950 px-2 py-1.5 text-xs text-zinc-100"
                    >
                      <option value="obscure">Obscure</option>
                      <option value="niche">Niche</option>
                      <option value="mid">Mid</option>
                      <option value="breakout">Breakout</option>
                    </select>
                  </div>
                </div>

                {workType === "fanfiction" && (
                  <div>
                    <label className="mb-1 block text-xs text-zinc-300">
                      Existing Canon Context
                    </label>
                    <textarea
                      rows={3}
                      value={fandomContext}
                      onChange={(e) => setFandomContext(e.target.value)}
                      placeholder="Optional canon context injected verbatim..."
                      className="w-full rounded border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-xs text-zinc-100 focus:border-indigo-500 focus:outline-none"
                    />
                  </div>
                )}

                <button
                  type="submit"
                  disabled={busy}
                  className="w-full rounded-md bg-indigo-600 py-1.5 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-50"
                >
                  {busy ? "Creating..." : "Create Project"}
                </button>
              </form>
            )}
          </div>

          {/* Failed Tick Resume Banner */}
          {selectedProject && activeFailedTickId && (
            <div className="mx-4 mt-3 rounded-lg border border-amber-500/40 bg-amber-950/40 p-3 text-xs">
              <div className="flex items-center gap-1.5 font-semibold text-amber-300">
                <AlertTriangle className="h-4 w-4 shrink-0" />
                <span>Incomplete Tick Detected</span>
              </div>
              <p className="mt-1 text-amber-200/80">
                Tick <code className="text-amber-100">{activeFailedTickId.slice(0, 8)}</code>
                {activeFailedStage ? ` stopped at "${activeFailedStage}"` : " failed"}.
              </p>
              {failedTick?.message && (
                <p className="mt-1 line-clamp-2 text-[11px] text-amber-200/70">
                  {failedTick.message}
                </p>
              )}
              <button
                type="button"
                disabled={busy}
                onClick={() => onResumeTick(activeFailedTickId)}
                className="mt-2 inline-flex w-full items-center justify-center gap-1.5 rounded bg-amber-500 px-2.5 py-1.5 text-xs font-semibold text-zinc-950 hover:bg-amber-400 disabled:opacity-50"
              >
                {busy ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <RotateCcw className="h-3.5 w-3.5" />
                )}
                Resume Tick
              </button>
            </div>
          )}

          {/* Chapter Uploader */}
          {selectedProject && (
            <div className="border-b border-zinc-800 p-4">
              <div className="mb-2 flex items-center justify-between">
                <span className="text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
                  Release Chapter {selectedProject.last_chapter_num + 1}
                </span>
                <span className="text-[11px] text-zinc-500">{wordCount} words</span>
              </div>

              <form onSubmit={handleChapterSubmit} className="space-y-2.5">
                <input
                  type="text"
                  required
                  value={chTitle}
                  onChange={(e) => setChTitle(e.target.value)}
                  placeholder="Chapter title"
                  className="w-full rounded border border-zinc-700 bg-zinc-900 px-2.5 py-1.5 text-xs text-zinc-100 focus:border-emerald-500 focus:outline-none"
                />

                <textarea
                  required
                  rows={7}
                  value={rawText}
                  onChange={(e) => setRawText(e.target.value)}
                  placeholder="Paste verbatim chapter prose (never summarized)..."
                  className="w-full rounded border border-zinc-700 bg-zinc-900 px-2.5 py-1.5 text-xs text-zinc-100 focus:border-emerald-500 focus:outline-none"
                />

                <textarea
                  rows={2}
                  value={authorNote}
                  onChange={(e) => setAuthorNote(e.target.value)}
                  placeholder="Optional Author's Note..."
                  className="w-full rounded border border-zinc-700 bg-zinc-900 px-2.5 py-1.5 text-xs text-zinc-100 focus:border-emerald-500 focus:outline-none"
                />

                <div className="flex items-center justify-between gap-2">
                  <div className="flex-1">
                    <label className="mb-0.5 block text-[11px] text-zinc-400">
                      Days Since Last Ch
                    </label>
                    <input
                      type="number"
                      min={0}
                      disabled={selectedProject.last_chapter_num === 0}
                      value={daysOverride}
                      onChange={(e) => setDaysOverride(e.target.value)}
                      placeholder="Auto"
                      className="w-full rounded border border-zinc-700 bg-zinc-900 px-2 py-1 text-xs text-zinc-100 disabled:opacity-40"
                    />
                  </div>

                  <label className="mt-4 flex cursor-pointer items-center gap-1.5 text-xs text-zinc-300">
                    <input
                      type="checkbox"
                      checked={advanceClock}
                      onChange={(e) => setAdvanceClock(e.target.checked)}
                      className="rounded border-zinc-600 bg-zinc-900 text-emerald-500"
                    />
                    Advance +1d
                  </label>
                </div>

                <button
                  type="submit"
                  disabled={busy}
                  className="inline-flex w-full items-center justify-center gap-1.5 rounded-md bg-emerald-600 py-2 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
                >
                  {busy ? (
                    <>
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      Simulating Waves...
                    </>
                  ) : (
                    <>
                      <Upload className="h-3.5 w-3.5" />
                      Publish &amp; Simulate
                    </>
                  )}
                </button>
              </form>
            </div>
          )}

          {/* Chapter History */}
          <div className="p-4">
            <div className="mb-2 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
              <BookOpen className="h-3.5 w-3.5" />
              <span>Chapter History ({chapters.length})</span>
            </div>

            {chapters.length === 0 ? (
              <p className="text-xs text-zinc-500">No chapters published yet.</p>
            ) : (
              <div className="space-y-2">
                {[...chapters].reverse().map((ch) => (
                  <div
                    key={ch.id}
                    className="rounded-lg border border-zinc-800 bg-zinc-900/60 p-2.5 text-xs"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <span className="font-medium text-zinc-100">
                        Ch {ch.chapter_num}: {ch.title}
                      </span>
                      <span className="shrink-0 text-[11px] text-zinc-500">
                        Day {ch.published_sim_day}
                      </span>
                    </div>
                    <div className="mt-1 text-[11px] text-zinc-400">
                      {ch.word_count.toLocaleString()} words · drift{" "}
                      {(ch.signals.drift_score * 100).toFixed(0)}%
                    </div>
                    <div className="mt-1.5 flex flex-wrap items-center gap-3 text-[11px] text-zinc-400">
                      <span className="inline-flex items-center gap-1" title="Views">
                        <Eye className="h-3 w-3 text-sky-400" />
                        {ch.metrics.views.toLocaleString()}
                      </span>
                      <span className="inline-flex items-center gap-1" title="Likes">
                        <Heart className="h-3 w-3 text-rose-400" />
                        {ch.metrics.likes.toLocaleString()}
                      </span>
                      <span className="inline-flex items-center gap-1" title="Bookmarks">
                        <Bookmark className="h-3 w-3 text-amber-400" />
                        {ch.metrics.bookmarks.toLocaleString()}
                      </span>
                      <span className="inline-flex items-center gap-1" title="Drop-offs">
                        <UserMinus className="h-3 w-3 text-zinc-500" />
                        {ch.metrics.drop_offs.toLocaleString()}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </aside>
    </div>
  );
}
