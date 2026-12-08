import { useEffect, useState, type ChangeEvent, type DragEvent, type FormEvent } from "react";
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  BookOpen,
  Bookmark,
  Eye,
  FileUp,
  Heart,
  Layers,
  Loader2,
  Merge,
  Pencil,
  Play,
  Plus,
  RotateCcw,
  Save,
  Sparkles,
  Trash2,
  Upload,
  UserMinus,
  VolumeX,
  X,
} from "lucide-react";
import type {
  Chapter,
  ChapterDraft,
  ChapterDropInput,
  CreateProjectInput,
  DraftSplitPreviewItem,
  PostCanonInput,
  Project,
  PublishDraftInput,
  ScalePreset,
  SilentChapterInput,
  SimulationTick,
  UpdateChapterInput,
  UpdateProjectInput,
  WorkType,
} from "../api/client";

type StudioTab = "queue" | "write" | "manage";

interface ChapterDrawerProps {
  open: boolean;
  initialShowNewProject?: boolean;
  projects: Project[];
  selectedProject: Project | null;
  chapters: Chapter[];
  drafts: ChapterDraft[];
  failedTick: { tickId: string; stage?: string; message?: string } | null;
  latestFailedTick: SimulationTick | null;
  busy: boolean;
  onClose: () => void;
  onSelectProject: (projectId: string) => void;
  onCreateProject: (input: CreateProjectInput) => Promise<void>;
  onUpdateProject: (input: UpdateProjectInput) => Promise<void>;
  onDeleteProject: () => Promise<void>;
  onUploadChapter: (input: ChapterDropInput) => Promise<void>;
  onPublishChapterSilent: (input: SilentChapterInput) => Promise<void>;
  onUpdateChapter: (chapterNum: number, input: UpdateChapterInput) => Promise<void>;
  onDeleteLatestChapter: () => Promise<void>;
  onPreviewSplit: (rawText: string, delimiterRegex?: string) => Promise<DraftSplitPreviewItem[]>;
  onCreateDraftsBulk: (items: DraftSplitPreviewItem[]) => Promise<void>;
  onUpdateDraft: (draftId: string, input: UpdateChapterInput) => Promise<void>;
  onDeleteDraft: (draftId: string) => Promise<void>;
  onReorderDrafts: (draftIds: string[]) => Promise<void>;
  onPublishDraft: (draftId: string, input: PublishDraftInput) => Promise<void>;
  onPublishPostCanon: (input: PostCanonInput) => Promise<void>;
  onResumeTick: (tickId: string) => Promise<void>;
}

export function ChapterDrawer({
  open,
  initialShowNewProject = false,
  projects,
  selectedProject,
  chapters,
  drafts,
  failedTick,
  latestFailedTick,
  busy,
  onClose,
  onSelectProject,
  onCreateProject,
  onUpdateProject,
  onDeleteProject,
  onUploadChapter,
  onPublishChapterSilent,
  onUpdateChapter,
  onDeleteLatestChapter,
  onPreviewSplit,
  onCreateDraftsBulk,
  onUpdateDraft,
  onDeleteDraft,
  onReorderDrafts,
  onPublishDraft,
  onPublishPostCanon,
  onResumeTick,
}: ChapterDrawerProps) {
  const [activeTab, setActiveTab] = useState<StudioTab>("queue");
  const [showNewForm, setShowNewForm] = useState(initialShowNewProject);
  const [projTitle, setProjTitle] = useState("");
  const [workType, setWorkType] = useState<WorkType>("original");
  const [fandomContext, setFandomContext] = useState("");
  const [scalePreset, setScalePreset] = useState<ScalePreset>("niche");

  // Write Tab
  const [chTitle, setChTitle] = useState("");
  const [rawText, setRawText] = useState("");
  const [authorNote, setAuthorNote] = useState("");
  const [daysOverride, setDaysOverride] = useState("");
  const [advanceClock, setAdvanceClock] = useState(true);

  // Queue & Import Tab
  const [manuscriptText, setManuscriptText] = useState("");
  const [delimiterRegex, setDelimiterRegex] = useState("");
  const [splitPreview, setSplitPreview] = useState<DraftSplitPreviewItem[] | null>(null);
  const [postCanonDays, setPostCanonDays] = useState("3");
  const [dragOver, setDragOver] = useState(false);

  // Manage Tab (Edit Project, Delete Project, Undo Latest Chapter)
  const [editProjTitle, setEditProjTitle] = useState("");
  const [editProjScale, setEditProjScale] = useState<ScalePreset>("niche");
  const [editProjContext, setEditProjContext] = useState("");
  const [confirmDeleteProject, setConfirmDeleteProject] = useState(false);
  const [confirmUndoLatest, setConfirmUndoLatest] = useState(false);

  // Clean Full-Size Editor Modal (shared for editing a Draft OR a Published Chapter)
  const [editorTarget, setEditorTarget] = useState<
    | { kind: "draft"; draft: ChapterDraft }
    | { kind: "chapter"; chapter: Chapter }
    | null
  >(null);
  const [editorTitle, setEditorTitle] = useState("");
  const [editorBody, setEditorBody] = useState("");
  const [editorNote, setEditorNote] = useState("");

  useEffect(() => {
    if (open) {
      setShowNewForm(initialShowNewProject || !selectedProject);
      setConfirmDeleteProject(false);
      setConfirmUndoLatest(false);
    }
  }, [open, initialShowNewProject, selectedProject]);

  useEffect(() => {
    if (selectedProject) {
      setEditProjTitle(selectedProject.title);
      setEditProjScale(selectedProject.scale_preset);
      setEditProjContext(selectedProject.fandom_context);
    }
  }, [selectedProject]);

  useEffect(() => {
    if (!open) return;
    function handleKey(e: KeyboardEvent) {
      if (e.key === "Escape") {
        if (editorTarget) setEditorTarget(null);
        else onClose();
      }
    }
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [open, editorTarget, onClose]);

  if (!open) return null;

  const wordCount = rawText.trim() ? rawText.trim().split(/\s+/).length : 0;
  const activeFailedTickId = failedTick?.tickId ?? latestFailedTick?.id ?? null;
  const activeFailedStage =
    failedTick?.stage ?? latestFailedTick?.last_completed_stage ?? "";
  const highestChapterNum =
    chapters.length > 0 ? Math.max(...chapters.map((c) => c.chapter_num)) : 0;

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

  async function handleWriteSubmit(simulate: boolean) {
    if (!chTitle.trim() || !rawText.trim()) return;
    const parsedOverride =
      daysOverride.trim() !== "" ? Number.parseInt(daysOverride, 10) : null;
    const validOverride =
      parsedOverride !== null && !Number.isNaN(parsedOverride) ? parsedOverride : null;

    if (simulate) {
      await onUploadChapter({
        title: chTitle.trim(),
        raw_text: rawText,
        author_note: authorNote.trim(),
        days_since_last_chapter_override: validOverride,
        advance_clock: advanceClock,
      });
    } else {
      await onPublishChapterSilent({
        title: chTitle.trim(),
        raw_text: rawText,
        author_note: authorNote.trim(),
        days_since_last_chapter_override: validOverride,
      });
    }
    setChTitle("");
    setRawText("");
    setAuthorNote("");
    setDaysOverride("");
    if (simulate) onClose();
  }

  async function handleFileRead(file: File) {
    const text = await file.text();
    setManuscriptText(text);
    const items = await onPreviewSplit(text, delimiterRegex.trim() || undefined);
    setSplitPreview(items);
  }

  function handleFileChange(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (file) void handleFileRead(file);
    e.target.value = "";
  }

  function handleDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    setDragOver(false);
    const file = e.dataTransfer.files?.[0];
    if (file) void handleFileRead(file);
  }

  async function handlePreviewSplitClick() {
    if (!manuscriptText.trim()) return;
    const items = await onPreviewSplit(manuscriptText, delimiterRegex.trim() || undefined);
    setSplitPreview(items);
  }

  function handleMergePreviewUp(index: number) {
    if (!splitPreview || index <= 0) return;
    const next = [...splitPreview];
    const prev = next[index - 1];
    const curr = next[index];
    const combinedText = `${prev.raw_text}\n\n${curr.raw_text}`.trim();
    next[index - 1] = {
      ...prev,
      raw_text: combinedText,
      word_count: combinedText.split(/\s+/).length,
    };
    next.splice(index, 1);
    setSplitPreview(next);
  }

  async function handleQueuePreview() {
    if (!splitPreview || splitPreview.length === 0) return;
    await onCreateDraftsBulk(splitPreview);
    setSplitPreview(null);
    setManuscriptText("");
    setDelimiterRegex("");
  }

  async function handleMoveDraft(index: number, delta: -1 | 1) {
    const targetIdx = index + delta;
    if (targetIdx < 0 || targetIdx >= drafts.length) return;
    const ids = drafts.map((d) => d.id);
    const [moved] = ids.splice(index, 1);
    ids.splice(targetIdx, 0, moved);
    await onReorderDrafts(ids);
  }

  function openDraftEditor(draft: ChapterDraft) {
    setEditorTarget({ kind: "draft", draft });
    setEditorTitle(draft.title);
    setEditorBody(draft.raw_text);
    setEditorNote(draft.author_note);
  }

  function openChapterEditor(chapter: Chapter) {
    setEditorTarget({ kind: "chapter", chapter });
    setEditorTitle(chapter.title);
    setEditorBody(chapter.raw_text);
    setEditorNote(chapter.author_note);
  }

  async function handleSaveEditor(e: FormEvent) {
    e.preventDefault();
    if (!editorTarget || !editorTitle.trim() || !editorBody.trim()) return;
    if (editorTarget.kind === "draft") {
      await onUpdateDraft(editorTarget.draft.id, {
        title: editorTitle.trim(),
        raw_text: editorBody,
        author_note: editorNote.trim(),
      });
    } else {
      await onUpdateChapter(editorTarget.chapter.chapter_num, {
        title: editorTitle.trim(),
        raw_text: editorBody,
        author_note: editorNote.trim(),
      });
    }
    setEditorTarget(null);
  }

  async function handleSaveProject(e: FormEvent) {
    e.preventDefault();
    if (!editProjTitle.trim()) return;
    await onUpdateProject({
      title: editProjTitle.trim(),
      scale_preset: editProjScale,
      fandom_context: editProjContext.trim(),
    });
  }

  return (
    <div className="fixed inset-0 z-50 flex">
      {/* Dimmed backdrop */}
      <div
        className="fixed inset-0 bg-black/65 backdrop-blur-[2px]"
        onClick={onClose}
        aria-hidden="true"
      />

      <aside className="relative z-10 flex h-full w-[520px] max-w-[95vw] flex-col border-r border-zinc-800 bg-zinc-950 text-zinc-100 shadow-2xl">
        {/* Drawer Header */}
        <div className="flex h-12 shrink-0 items-center justify-between border-b border-zinc-800 px-4">
          <div className="flex items-center gap-2 text-sm font-semibold">
            <BookOpen className="h-4 w-4 text-emerald-400" />
            <span>Author Studio</span>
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

        {/* Project Selector + New Project */}
        <div className="shrink-0 border-b border-zinc-800 px-4 py-3">
          <div className="flex items-center gap-2">
            {projects.length > 0 ? (
              <select
                value={selectedProject?.id ?? ""}
                onChange={(e) => onSelectProject(e.target.value)}
                className="min-w-0 flex-1 rounded-md border border-zinc-700 bg-zinc-900 px-2.5 py-1.5 text-sm text-zinc-100 focus:border-indigo-500 focus:outline-none"
              >
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.title} ({p.scale_preset})
                  </option>
                ))}
              </select>
            ) : (
              <span className="flex-1 text-xs text-zinc-400">
                Create a story project to begin.
              </span>
            )}
            <button
              type="button"
              onClick={() => setShowNewForm((prev) => !prev)}
              className="inline-flex shrink-0 items-center gap-1 rounded-md bg-indigo-600 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-indigo-500"
            >
              {showNewForm ? <X className="h-3.5 w-3.5" /> : <Plus className="h-3.5 w-3.5" />}
              {showNewForm ? "Cancel" : "New"}
            </button>
          </div>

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
          <div className="mx-4 mt-3 shrink-0 rounded-lg border border-amber-500/40 bg-amber-950/40 p-3 text-xs">
            <div className="flex items-center gap-1.5 font-semibold text-amber-300">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              <span>Incomplete Tick Detected</span>
            </div>
            <p className="mt-1 text-amber-200/80">
              Tick <code className="text-amber-100">{activeFailedTickId.slice(0, 8)}</code>
              {activeFailedStage ? ` stopped at "${activeFailedStage}"` : " failed"}.
            </p>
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

        {/* 3-Tab Navigation */}
        {selectedProject && (
          <div className="grid shrink-0 grid-cols-3 border-b border-zinc-800 text-xs font-semibold">
            {(
              [
                { id: "queue", label: `Queue & Import (${drafts.length})` },
                { id: "write", label: "Write" },
                { id: "manage", label: `Chapters (${chapters.length})` },
              ] as const
            ).map((tab) => (
              <button
                key={tab.id}
                type="button"
                onClick={() => setActiveTab(tab.id)}
                className={`relative py-2.5 text-center transition ${
                  activeTab === tab.id
                    ? "text-white"
                    : "text-zinc-400 hover:bg-zinc-900 hover:text-zinc-200"
                }`}
              >
                {tab.label}
                {activeTab === tab.id && (
                  <span className="absolute bottom-0 left-3 right-3 h-0.5 rounded-full bg-emerald-500" />
                )}
              </button>
            ))}
          </div>
        )}

        {/* Tab Body */}
        {selectedProject && (
          <div className="flex-1 overflow-y-auto p-4">
            {/* ================= TAB 1: QUEUE & IMPORT ================= */}
            {activeTab === "queue" && (
              <div className="space-y-4">
                {/* Import / Dropzone Card */}
                <div className="rounded-lg border border-zinc-800 bg-zinc-900/50 p-3">
                  <div className="mb-2 flex items-center justify-between">
                    <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
                      <FileUp className="h-3.5 w-3.5 text-emerald-400" />
                      Bulk Story Import
                    </span>
                    <label className="cursor-pointer rounded bg-zinc-800 px-2 py-1 text-[11px] font-medium text-zinc-200 hover:bg-zinc-700">
                      Upload .txt / .md
                      <input
                        type="file"
                        accept=".txt,.md,.markdown"
                        onChange={handleFileChange}
                        className="hidden"
                      />
                    </label>
                  </div>

                  <div
                    onDragOver={(e) => {
                      e.preventDefault();
                      setDragOver(true);
                    }}
                    onDragLeave={() => setDragOver(false)}
                    onDrop={handleDrop}
                    className={`rounded-md border border-dashed p-2 transition ${
                      dragOver
                        ? "border-emerald-400 bg-emerald-950/30"
                        : "border-zinc-700 bg-zinc-950/60"
                    }`}
                  >
                    <textarea
                      rows={4}
                      value={manuscriptText}
                      onChange={(e) => setManuscriptText(e.target.value)}
                      placeholder="Drag & drop a .txt/.md file here, or paste a full multi-chapter story..."
                      className="w-full resize-y bg-transparent text-xs text-zinc-100 placeholder-zinc-500 focus:outline-none"
                    />
                  </div>

                  <div className="mt-2 flex items-center gap-2">
                    <input
                      type="text"
                      value={delimiterRegex}
                      onChange={(e) => setDelimiterRegex(e.target.value)}
                      placeholder="Optional custom regex (e.g. ^===+$)"
                      className="min-w-0 flex-1 rounded border border-zinc-700 bg-zinc-950 px-2 py-1 text-[11px] text-zinc-200 placeholder-zinc-500 focus:border-emerald-500 focus:outline-none"
                    />
                    <button
                      type="button"
                      disabled={busy || !manuscriptText.trim()}
                      onClick={handlePreviewSplitClick}
                      className="shrink-0 rounded bg-emerald-600 px-3 py-1 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-40"
                    >
                      Preview Split
                    </button>
                  </div>
                </div>

                {/* Split Preview Review Panel */}
                {splitPreview && (
                  <div className="rounded-lg border border-emerald-500/40 bg-emerald-950/15 p-3">
                    <div className="mb-2 flex items-center justify-between">
                      <span className="text-xs font-semibold text-emerald-300">
                        Split Preview ({splitPreview.length} chapter
                        {splitPreview.length === 1 ? "" : "s"})
                      </span>
                      <button
                        type="button"
                        onClick={() => setSplitPreview(null)}
                        className="text-[11px] text-zinc-400 hover:text-white"
                      >
                        Discard
                      </button>
                    </div>
                    <div className="max-h-56 space-y-2 overflow-y-auto pr-1">
                      {splitPreview.map((item, idx) => (
                        <div
                          key={idx}
                          className="rounded border border-zinc-800 bg-zinc-950/80 p-2 text-xs"
                        >
                          <div className="flex items-center gap-1.5">
                            <input
                              type="text"
                              value={item.title}
                              onChange={(e) => {
                                const next = [...splitPreview];
                                next[idx] = { ...item, title: e.target.value };
                                setSplitPreview(next);
                              }}
                              className="min-w-0 flex-1 rounded border border-zinc-700 bg-zinc-900 px-2 py-1 text-xs font-medium text-zinc-100"
                            />
                            <span className="shrink-0 text-[10px] text-zinc-500">
                              {item.word_count}w
                            </span>
                            {idx > 0 && (
                              <button
                                type="button"
                                onClick={() => handleMergePreviewUp(idx)}
                                title="Merge into previous chapter"
                                className="rounded p-1 text-zinc-400 hover:bg-zinc-800 hover:text-white"
                              >
                                <Merge className="h-3.5 w-3.5" />
                              </button>
                            )}
                            <button
                              type="button"
                              onClick={() =>
                                setSplitPreview(splitPreview.filter((_, i) => i !== idx))
                              }
                              title="Remove"
                              className="rounded p-1 text-zinc-400 hover:bg-rose-950 hover:text-rose-300"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </div>
                          <p className="mt-1 line-clamp-2 text-[11px] text-zinc-400">
                            {item.raw_text}
                          </p>
                        </div>
                      ))}
                    </div>
                    <button
                      type="button"
                      disabled={busy || splitPreview.length === 0}
                      onClick={handleQueuePreview}
                      className="mt-2.5 w-full rounded-md bg-emerald-600 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-40"
                    >
                      Add {splitPreview.length} Chapter{splitPreview.length === 1 ? "" : "s"} to Queue
                    </button>
                  </div>
                )}

                {/* Queued Drafts List */}
                <div>
                  <div className="mb-2 flex items-center justify-between">
                    <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
                      <Layers className="h-3.5 w-3.5" />
                      Queued Chapters ({drafts.length})
                    </span>
                  </div>

                  {drafts.length === 0 ? (
                    <p className="rounded-lg border border-dashed border-zinc-800 p-6 text-center text-xs text-zinc-500">
                      No queued drafts. Import a manuscript above or write directly in the Write tab.
                    </p>
                  ) : (
                    <div className="space-y-2">
                      {drafts.map((d, idx) => (
                        <div
                          key={d.id}
                          className="rounded-lg border border-zinc-800 bg-zinc-900/60 p-2.5 text-xs"
                        >
                          <div className="flex items-start justify-between gap-2">
                            <div className="min-w-0">
                              <div className="truncate font-semibold text-zinc-100">
                                #{idx + 1} · {d.title}
                              </div>
                              <div className="mt-0.5 text-[11px] text-zinc-500">
                                {d.word_count.toLocaleString()} words
                              </div>
                            </div>
                            <div className="flex shrink-0 items-center gap-0.5">
                              <button
                                type="button"
                                disabled={busy || idx === 0}
                                onClick={() => handleMoveDraft(idx, -1)}
                                className="rounded p-1 text-zinc-400 hover:bg-zinc-800 hover:text-white disabled:opacity-30"
                                title="Move up"
                              >
                                <ArrowUp className="h-3.5 w-3.5" />
                              </button>
                              <button
                                type="button"
                                disabled={busy || idx === drafts.length - 1}
                                onClick={() => handleMoveDraft(idx, 1)}
                                className="rounded p-1 text-zinc-400 hover:bg-zinc-800 hover:text-white disabled:opacity-30"
                                title="Move down"
                              >
                                <ArrowDown className="h-3.5 w-3.5" />
                              </button>
                            </div>
                          </div>

                          <div className="mt-2 flex flex-wrap items-center gap-1.5">
                            <button
                              type="button"
                              disabled={busy}
                              onClick={async () => {
                                await onPublishDraft(d.id, { simulate: true, advance_clock: true });
                                onClose();
                              }}
                              className="inline-flex items-center gap-1 rounded bg-emerald-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-emerald-500 disabled:opacity-40"
                            >
                              <Play className="h-3 w-3" />
                              Simulate
                            </button>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => onPublishDraft(d.id, { simulate: false })}
                              className="inline-flex items-center gap-1 rounded border border-zinc-700 bg-zinc-800 px-2.5 py-1 text-[11px] font-medium text-zinc-200 hover:bg-zinc-700 disabled:opacity-40"
                            >
                              <VolumeX className="h-3 w-3" />
                              Silent
                            </button>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => openDraftEditor(d)}
                              className="inline-flex items-center gap-1 rounded px-2 py-1 text-[11px] text-zinc-300 hover:bg-zinc-800"
                            >
                              <Pencil className="h-3 w-3" />
                              Edit
                            </button>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => onDeleteDraft(d.id)}
                              className="ml-auto inline-flex items-center gap-1 rounded px-2 py-1 text-[11px] text-zinc-400 hover:bg-rose-950/60 hover:text-rose-300"
                            >
                              <Trash2 className="h-3 w-3" />
                            </button>
                          </div>
                        </div>
                      ))}

                      {/* Post-Canon 1-Click Batch Publish */}
                      <div className="mt-3 rounded-lg border border-indigo-500/35 bg-indigo-950/25 p-3">
                        <div className="flex items-center justify-between gap-2">
                          <div>
                            <div className="flex items-center gap-1.5 text-xs font-semibold text-indigo-200">
                              <Sparkles className="h-3.5 w-3.5 text-indigo-400" />
                              Post-Canon Mode
                            </div>
                            <p className="mt-0.5 text-[11px] text-indigo-200/70">
                              Silently commits Ch 1..N-1 (0 LLM cost), then spawns a full fandom on the final chapter.
                            </p>
                          </div>
                        </div>
                        <div className="mt-2.5 flex items-center gap-2">
                          <label className="text-[11px] text-zinc-300">Days/ch:</label>
                          <input
                            type="number"
                            min={0}
                            max={365}
                            value={postCanonDays}
                            onChange={(e) => setPostCanonDays(e.target.value)}
                            className="w-16 rounded border border-zinc-700 bg-zinc-950 px-2 py-1 text-xs text-zinc-100"
                          />
                          <button
                            type="button"
                            disabled={busy}
                            onClick={async () => {
                              const parsed = Number.parseInt(postCanonDays, 10);
                              await onPublishPostCanon({
                                days_between_chapters: Number.isNaN(parsed) ? 3 : Math.max(0, parsed),
                              });
                              onClose();
                            }}
                            className="flex-1 rounded-md bg-indigo-600 py-1.5 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-40"
                          >
                            {busy ? "Publishing Post-Canon..." : `Publish All (${drafts.length}) Post-Canon`}
                          </button>
                        </div>
                      </div>
                    </div>
                  )}
                </div>
              </div>
            )}

            {/* ================= TAB 2: WRITE ================= */}
            {activeTab === "write" && (
              <div className="space-y-3">
                <div className="flex items-center justify-between">
                  <span className="text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
                    Chapter {selectedProject.last_chapter_num + 1}
                  </span>
                  <span className="text-[11px] text-zinc-500">{wordCount} words</span>
                </div>

                <input
                  type="text"
                  value={chTitle}
                  onChange={(e) => setChTitle(e.target.value)}
                  placeholder="Chapter title"
                  className="w-full rounded border border-zinc-700 bg-zinc-900 px-2.5 py-1.5 text-xs text-zinc-100 focus:border-emerald-500 focus:outline-none"
                />

                <textarea
                  rows={10}
                  value={rawText}
                  onChange={(e) => setRawText(e.target.value)}
                  placeholder="Write or paste verbatim chapter prose (never summarized)..."
                  className="w-full rounded border border-zinc-700 bg-zinc-900 px-2.5 py-2 text-xs leading-relaxed text-zinc-100 focus:border-emerald-500 focus:outline-none"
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

                <div className="grid grid-cols-2 gap-2 pt-1">
                  <button
                    type="button"
                    disabled={busy || !chTitle.trim() || !rawText.trim()}
                    onClick={() => void handleWriteSubmit(true)}
                    className="inline-flex items-center justify-center gap-1.5 rounded-md bg-emerald-600 py-2 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
                  >
                    {busy ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Upload className="h-3.5 w-3.5" />
                    )}
                    Publish &amp; Simulate
                  </button>
                  <button
                    type="button"
                    disabled={busy || !chTitle.trim() || !rawText.trim()}
                    onClick={() => void handleWriteSubmit(false)}
                    className="inline-flex items-center justify-center gap-1.5 rounded-md border border-zinc-700 bg-zinc-900 py-2 text-xs font-semibold text-zinc-200 hover:bg-zinc-800 disabled:opacity-50"
                  >
                    <VolumeX className="h-3.5 w-3.5" />
                    Publish Silently
                  </button>
                </div>
              </div>
            )}

            {/* ================= TAB 3: CHAPTERS & PROJECT ================= */}
            {activeTab === "manage" && (
              <div className="space-y-5">
                {/* Published Chapters */}
                <div>
                  <div className="mb-2 flex items-center justify-between">
                    <span className="text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
                      Published Chapters ({chapters.length})
                    </span>
                  </div>

                  {chapters.length === 0 ? (
                    <p className="text-xs text-zinc-500">No chapters published yet.</p>
                  ) : (
                    <div className="space-y-2">
                      {[...chapters].reverse().map((ch) => {
                        const isLatest = ch.chapter_num === highestChapterNum;
                        return (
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
                              <span className="inline-flex items-center gap-1">
                                <Eye className="h-3 w-3 text-sky-400" />
                                {ch.metrics.views.toLocaleString()}
                              </span>
                              <span className="inline-flex items-center gap-1">
                                <Heart className="h-3 w-3 text-rose-400" />
                                {ch.metrics.likes.toLocaleString()}
                              </span>
                              <span className="inline-flex items-center gap-1">
                                <Bookmark className="h-3 w-3 text-amber-400" />
                                {ch.metrics.bookmarks.toLocaleString()}
                              </span>
                              <span className="inline-flex items-center gap-1">
                                <UserMinus className="h-3 w-3 text-zinc-500" />
                                {ch.metrics.drop_offs.toLocaleString()}
                              </span>
                            </div>

                            <div className="mt-2 flex flex-wrap items-center gap-2 border-t border-zinc-800 pt-2">
                              <button
                                type="button"
                                disabled={busy}
                                onClick={() => openChapterEditor(ch)}
                                className="inline-flex items-center gap-1 rounded bg-zinc-800 px-2 py-1 text-[11px] text-zinc-200 hover:bg-zinc-700"
                              >
                                <Pencil className="h-3 w-3" />
                                Edit Prose
                              </button>

                              {isLatest && !confirmUndoLatest && (
                                <button
                                  type="button"
                                  disabled={busy}
                                  onClick={() => setConfirmUndoLatest(true)}
                                  className="ml-auto inline-flex items-center gap-1 rounded px-2 py-1 text-[11px] text-amber-300 hover:bg-amber-950/60"
                                >
                                  <RotateCcw className="h-3 w-3" />
                                  Undo Latest Chapter
                                </button>
                              )}

                              {isLatest && confirmUndoLatest && (
                                <div className="ml-auto flex items-center gap-1.5">
                                  <button
                                    type="button"
                                    disabled={busy}
                                    onClick={async () => {
                                      await onDeleteLatestChapter();
                                      setConfirmUndoLatest(false);
                                    }}
                                    className="rounded bg-amber-600 px-2 py-1 text-[11px] font-semibold text-white hover:bg-amber-500"
                                  >
                                    Confirm Undo Ch {ch.chapter_num}
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => setConfirmUndoLatest(false)}
                                    className="px-1.5 py-1 text-[11px] text-zinc-400 hover:text-white"
                                  >
                                    Cancel
                                  </button>
                                </div>
                              )}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>

                {/* Project Settings & Danger Zone */}
                <form
                  onSubmit={handleSaveProject}
                  className="space-y-2.5 rounded-lg border border-zinc-800 bg-zinc-900/50 p-3 text-xs"
                >
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
                    Project Settings
                  </div>
                  <div>
                    <label className="mb-1 block text-zinc-300">Title</label>
                    <input
                      type="text"
                      required
                      value={editProjTitle}
                      onChange={(e) => setEditProjTitle(e.target.value)}
                      className="w-full rounded border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-xs text-zinc-100"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-zinc-300">Scale Preset</label>
                    <select
                      value={editProjScale}
                      onChange={(e) => setEditProjScale(e.target.value as ScalePreset)}
                      className="w-full rounded border border-zinc-700 bg-zinc-950 px-2 py-1.5 text-xs text-zinc-100"
                    >
                      <option value="obscure">Obscure</option>
                      <option value="niche">Niche</option>
                      <option value="mid">Mid</option>
                      <option value="breakout">Breakout</option>
                    </select>
                  </div>
                  <div>
                    <label className="mb-1 block text-zinc-300">Fandom / Canon Context</label>
                    <textarea
                      rows={2}
                      value={editProjContext}
                      onChange={(e) => setEditProjContext(e.target.value)}
                      className="w-full rounded border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-xs text-zinc-100"
                    />
                  </div>
                  <button
                    type="submit"
                    disabled={busy}
                    className="inline-flex w-full items-center justify-center gap-1.5 rounded-md bg-indigo-600 py-1.5 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-50"
                  >
                    <Save className="h-3.5 w-3.5" />
                    Save Project
                  </button>
                </form>

                {/* Delete Project Danger Zone */}
                <div className="rounded-lg border border-rose-500/30 bg-rose-950/20 p-3 text-xs">
                  <div className="font-semibold text-rose-300">Danger Zone</div>
                  <p className="mt-1 text-[11px] text-rose-200/70">
                    Permanently delete &ldquo;{selectedProject.title}&rdquo; and all chapters, drafts, posts, and sim users.
                  </p>
                  {!confirmDeleteProject ? (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => setConfirmDeleteProject(true)}
                      className="mt-2 inline-flex items-center gap-1.5 rounded bg-rose-600/80 px-3 py-1.5 text-xs font-semibold text-white hover:bg-rose-600"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      Delete Project
                    </button>
                  ) : (
                    <div className="mt-2 flex items-center gap-2">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={async () => {
                          await onDeleteProject();
                          setConfirmDeleteProject(false);
                        }}
                        className="rounded bg-rose-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-rose-500"
                      >
                        Confirm Permanent Delete
                      </button>
                      <button
                        type="button"
                        onClick={() => setConfirmDeleteProject(false)}
                        className="px-2 py-1.5 text-xs text-zinc-400 hover:text-white"
                      >
                        Cancel
                      </button>
                    </div>
                  )}
                </div>
              </div>
            )}
          </div>
        )}
      </aside>

      {/* Clean Full-Size Prose Editor Modal */}
      {editorTarget && (
        <div
          className="fixed inset-0 z-[60] flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
          onClick={() => setEditorTarget(null)}
        >
          <form
            onSubmit={handleSaveEditor}
            onClick={(e) => e.stopPropagation()}
            className="flex max-h-[90vh] w-full max-w-2xl flex-col rounded-xl border border-zinc-700 bg-zinc-950 p-5 text-zinc-100 shadow-2xl"
          >
            <div className="mb-3 flex items-center justify-between">
              <h2 className="text-sm font-semibold">
                {editorTarget.kind === "draft"
                  ? "Edit Queued Draft"
                  : `Edit Chapter ${editorTarget.chapter.chapter_num}`}
              </h2>
              <button
                type="button"
                onClick={() => setEditorTarget(null)}
                className="rounded p-1 text-zinc-400 hover:bg-zinc-800 hover:text-white"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <input
              type="text"
              required
              value={editorTitle}
              onChange={(e) => setEditorTitle(e.target.value)}
              className="mb-2.5 w-full rounded border border-zinc-700 bg-zinc-900 px-3 py-2 text-sm font-medium text-zinc-100 focus:border-emerald-500 focus:outline-none"
            />
            <textarea
              required
              rows={14}
              value={editorBody}
              onChange={(e) => setEditorBody(e.target.value)}
              className="min-h-[240px] flex-1 rounded border border-zinc-700 bg-zinc-900 px-3 py-2 text-xs leading-relaxed text-zinc-100 focus:border-emerald-500 focus:outline-none"
            />
            <textarea
              rows={2}
              value={editorNote}
              onChange={(e) => setEditorNote(e.target.value)}
              placeholder="Optional Author's Note..."
              className="mt-2.5 w-full rounded border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-xs text-zinc-100 focus:border-emerald-500 focus:outline-none"
            />
            <div className="mt-3 flex items-center justify-end gap-2">
              <button
                type="button"
                onClick={() => setEditorTarget(null)}
                className="rounded-md px-3 py-1.5 text-xs text-zinc-400 hover:text-white"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={busy || !editorTitle.trim() || !editorBody.trim()}
                className="inline-flex items-center gap-1.5 rounded-md bg-emerald-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-40"
              >
                <Save className="h-3.5 w-3.5" />
                Save Changes
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
