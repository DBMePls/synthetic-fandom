import { useCallback, useEffect, useState } from "react";
import {
  ApiError,
  consolidateAftermath,
  createBurner,
  createProject,
  engageNode,
  fetchFeed,
  fetchPlatforms,
  fetchProjectDetail,
  fetchProjects,
  fetchRelationships,
  fetchUsers,
  postIntervention,
  resumeTick,
  triggerTimeSkip,
  uploadChapter,
  type ChapterDropInput,
  type ContentNodeMetrics,
  type CreateBurnerInput,
  type CreateProjectInput,
  type EngageAction,
  type FeedNode,
  type HumanInterventionInput,
  type PlatformDescriptor,
  type Project,
  type ProjectDetailResponse,
  type User,
  type UserRelationship,
} from "./api/client";
import { ChapterDrawer } from "./components/ChapterDrawer";
import { SettingsModal } from "./components/SettingsModal";
import { WorldClockHeader } from "./components/WorldClockHeader";
import { ZeitgeistInspector } from "./components/ZeitgeistInspector";
import { getPlatformView } from "./platforms";

export function App() {
  const [platforms, setPlatforms] = useState<PlatformDescriptor[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<string>("");
  const [activePlatformId, setActivePlatformId] = useState<string>("");
  const [selectedTickId, setSelectedTickId] = useState<string>("");
  const [focusedNodeId, setFocusedNodeId] = useState<string | null>(null);

  const [detail, setDetail] = useState<ProjectDetailResponse | null>(null);
  const [feedNodes, setFeedNodes] = useState<FeedNode[]>([]);
  const [users, setUsers] = useState<User[]>([]);
  const [relationships, setRelationships] = useState<UserRelationship[]>([]);

  const [chapterDrawerOpen, setChapterDrawerOpen] = useState(false);
  const [drawerInitialNew, setDrawerInitialNew] = useState(false);
  const [inspectorOpen, setInspectorOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [failedTick, setFailedTick] = useState<{
    tickId: string;
    stage?: string;
    message?: string;
  } | null>(null);

  const loadWorkspace = useCallback(
    async (projectId: string, platformId: string, tickId: string) => {
      if (!projectId) {
        setDetail(null);
        setFeedNodes([]);
        setUsers([]);
        setRelationships([]);
        return;
      }
      try {
        const [projDetail, nodes, simUsers, rels] = await Promise.all([
          fetchProjectDetail(projectId),
          fetchFeed(projectId, {
            platform_id: platformId || undefined,
            tick_id: tickId || undefined,
          }),
          fetchUsers(projectId, { role: "sim", active_only: true }),
          fetchRelationships(projectId),
        ]);
        setDetail(projDetail);
        setFeedNodes(nodes);
        setUsers(simUsers);
        setRelationships(rels);
      } catch (err) {
        setErrorBanner(err instanceof Error ? err.message : "Failed to load project");
      }
    },
    []
  );

  useEffect(() => {
    async function bootstrap() {
      try {
        const [plats, projs] = await Promise.all([fetchPlatforms(), fetchProjects()]);
        setPlatforms(plats);
        setProjects(projs);
        if (plats.length > 0) {
          setActivePlatformId(plats[0].platform_id);
        }
        if (projs.length > 0) {
          setSelectedProjectId(projs[0].id);
        } else {
          setDrawerInitialNew(true);
          setChapterDrawerOpen(true);
        }
      } catch (err) {
        setErrorBanner(
          err instanceof Error
            ? `Backend unreachable: ${err.message}`
            : "Failed to connect to backend"
        );
      }
    }
    void bootstrap();
  }, []);

  useEffect(() => {
    if (selectedProjectId && activePlatformId) {
      void loadWorkspace(selectedProjectId, activePlatformId, selectedTickId);
    }
  }, [selectedProjectId, activePlatformId, selectedTickId, loadWorkspace]);

  async function handleCreateProject(input: CreateProjectInput) {
    setBusy(true);
    setErrorBanner(null);
    setFailedTick(null);
    try {
      const created = await createProject(input);
      const updatedList = await fetchProjects();
      setProjects(updatedList);
      setSelectedProjectId(created.id);
      setSelectedTickId("");
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to create project");
    } finally {
      setBusy(false);
    }
  }

  async function handleUploadChapter(input: ChapterDropInput) {
    if (!selectedProjectId) return;
    setBusy(true);
    setErrorBanner(null);
    setFailedTick(null);
    try {
      await uploadChapter(selectedProjectId, input);
      const updatedList = await fetchProjects();
      setProjects(updatedList);
      await loadWorkspace(selectedProjectId, activePlatformId, selectedTickId);
    } catch (err) {
      if (err instanceof ApiError && err.tickId) {
        setFailedTick({
          tickId: err.tickId,
          stage: err.stage,
          message: err.message,
        });
      }
      setErrorBanner(err instanceof Error ? err.message : "Chapter drop failed");
      await loadWorkspace(selectedProjectId, activePlatformId, selectedTickId);
    } finally {
      setBusy(false);
    }
  }

  async function handleResumeTick(tickId: string) {
    if (!selectedProjectId) return;
    setBusy(true);
    setErrorBanner(null);
    try {
      await resumeTick(selectedProjectId, tickId);
      setFailedTick(null);
      const updatedList = await fetchProjects();
      setProjects(updatedList);
      await loadWorkspace(selectedProjectId, activePlatformId, selectedTickId);
    } catch (err) {
      if (err instanceof ApiError && err.tickId) {
        setFailedTick({
          tickId: err.tickId,
          stage: err.stage,
          message: err.message,
        });
      }
      setErrorBanner(err instanceof Error ? err.message : "Failed to resume tick");
    } finally {
      setBusy(false);
    }
  }

  async function handleTimeSkip(deltaDays: number) {
    if (!selectedProjectId) return;
    setBusy(true);
    setErrorBanner(null);
    setFailedTick(null);
    try {
      await triggerTimeSkip(selectedProjectId, deltaDays);
      const updatedList = await fetchProjects();
      setProjects(updatedList);
      await loadWorkspace(selectedProjectId, activePlatformId, selectedTickId);
    } catch (err) {
      if (err instanceof ApiError && err.tickId) {
        setFailedTick({
          tickId: err.tickId,
          stage: err.stage,
          message: err.message,
        });
      }
      setErrorBanner(err instanceof Error ? err.message : "Time skip failed");
      await loadWorkspace(selectedProjectId, activePlatformId, selectedTickId);
    } finally {
      setBusy(false);
    }
  }

  async function handleCreateBurner(input: CreateBurnerInput): Promise<User | null> {
    if (!selectedProjectId) return null;
    setBusy(true);
    setErrorBanner(null);
    try {
      const created = await createBurner(selectedProjectId, input);
      await loadWorkspace(selectedProjectId, activePlatformId, selectedTickId);
      return created;
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to create burner");
      return null;
    } finally {
      setBusy(false);
    }
  }

  async function handlePostIntervention(input: HumanInterventionInput) {
    if (!selectedProjectId) return;
    setBusy(true);
    setErrorBanner(null);
    setFailedTick(null);
    try {
      await postIntervention(selectedProjectId, input);
      await loadWorkspace(selectedProjectId, activePlatformId, selectedTickId);
    } catch (err) {
      if (err instanceof ApiError && err.tickId) {
        setFailedTick({
          tickId: err.tickId,
          stage: err.stage,
          message: err.message,
        });
      }
      setErrorBanner(err instanceof Error ? err.message : "Failed to post");
      await loadWorkspace(selectedProjectId, activePlatformId, selectedTickId);
    } finally {
      setBusy(false);
    }
  }

  async function handleConsolidate() {
    if (!selectedProjectId) return;
    setBusy(true);
    setErrorBanner(null);
    try {
      await consolidateAftermath(selectedProjectId);
      await loadWorkspace(selectedProjectId, activePlatformId, selectedTickId);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to consolidate");
    } finally {
      setBusy(false);
    }
  }

  const handleNavigateToNode = useCallback((platformId: string, nodeId: string) => {
    setSelectedTickId("");
    setFocusedNodeId(nodeId);
    setActivePlatformId(platformId);
  }, []);

  const handleEngageNode = useCallback(
    async (
      nodeId: string,
      actorId: string,
      action: EngageAction
    ): Promise<ContentNodeMetrics | null> => {
      if (!selectedProjectId) return null;
      let previousMetrics: ContentNodeMetrics | null = null;
      setFeedNodes((prev) =>
        prev.map((n) => {
          if (n.id !== nodeId) return n;
          previousMetrics = n.metrics;
          const m = { ...n.metrics };
          if (action === "like") m.likes += 1;
          else if (action === "unlike") m.likes = Math.max(0, m.likes - 1);
          else if (action === "dislike") m.dislikes = (m.dislikes ?? 0) + 1;
          else if (action === "undislike") m.dislikes = Math.max(0, (m.dislikes ?? 0) - 1);
          else if (action === "repost") m.reposts = (m.reposts ?? 0) + 1;
          else if (action === "unrepost") m.reposts = Math.max(0, (m.reposts ?? 0) - 1);
          return { ...n, metrics: m };
        })
      );
      try {
        const updated = await engageNode(selectedProjectId, nodeId, {
          actor_id: actorId,
          action,
        });
        setFeedNodes((prev) =>
          prev.map((n) => (n.id === nodeId ? { ...n, metrics: updated } : n))
        );
        return updated;
      } catch (err) {
        if (previousMetrics) {
          const rollback = previousMetrics;
          setFeedNodes((prev) =>
            prev.map((n) => (n.id === nodeId ? { ...n, metrics: rollback } : n))
          );
        }
        setErrorBanner(err instanceof Error ? err.message : "Engagement failed");
        return null;
      }
    },
    [selectedProjectId]
  );

  const ticks = detail?.ticks ?? [];
  const latestTick = ticks.length > 0 ? ticks[ticks.length - 1] : null;
  const latestFailedTick =
    latestTick && latestTick.status === "failed" ? latestTick : null;
  const hasFailedTick = Boolean(failedTick || latestFailedTick);
  const activePlatform =
    platforms.find((p) => p.platform_id === activePlatformId) ?? null;
  const platformSpaces = (detail?.spaces ?? []).filter(
    (s) => s.platform_id === activePlatformId
  );
  const ActivePlatformView = activePlatform
    ? getPlatformView(activePlatform.platform_id)
    : null;

  const canvasBg =
    activePlatformId === "pwitter"
      ? "bg-black"
      : activePlatformId === "veddit"
        ? "bg-[#0B1416]"
        : "bg-zinc-950";

  return (
    <div className={`flex h-screen w-screen flex-col overflow-hidden ${canvasBg} text-zinc-100`}>
      <WorldClockHeader
        projects={projects}
        project={detail?.project ?? null}
        platforms={platforms}
        activePlatformId={activePlatformId}
        pendingAftermathCount={detail?.pending_aftermath_count ?? 0}
        hasFailedTick={hasFailedTick}
        busy={busy}
        onSelectProject={(id) => {
          setSelectedProjectId(id);
          setSelectedTickId("");
          setFocusedNodeId(null);
          setFailedTick(null);
        }}
        onSelectPlatform={setActivePlatformId}
        onOpenNewProject={() => {
          setDrawerInitialNew(true);
          setChapterDrawerOpen(true);
        }}
        onOpenChapters={() => {
          setDrawerInitialNew(false);
          setChapterDrawerOpen(true);
        }}
        onToggleInspector={() => setInspectorOpen((prev) => !prev)}
        onTimeSkip={handleTimeSkip}
        onConsolidate={handleConsolidate}
        onOpenSettings={() => setSettingsOpen(true)}
      />

      {errorBanner && (
        <div className="flex shrink-0 items-center justify-between border-b border-rose-500/40 bg-rose-950/60 px-4 py-1.5 text-xs text-rose-200">
          <span>{errorBanner}</span>
          <button
            type="button"
            onClick={() => setErrorBanner(null)}
            className="text-rose-300 underline hover:text-white"
          >
            Dismiss
          </button>
        </div>
      )}

      {/* Full-Bleed Immersive Social Platform Viewport */}
      <div className="min-h-0 flex-1 overflow-y-auto">
        {!detail ? (
          <div className="mx-auto mt-20 max-w-md rounded-2xl border border-zinc-800 bg-zinc-900/70 p-8 text-center">
            <h2 className="text-base font-semibold text-zinc-100">
              Create or Select a Story Project
            </h2>
            <p className="mt-2 text-xs text-zinc-400">
              Open the Chapters drawer to create a story and publish Chapter 1 to watch
              emergent cross-platform reactions unfold.
            </p>
            <button
              type="button"
              onClick={() => {
                setDrawerInitialNew(true);
                setChapterDrawerOpen(true);
              }}
              className="mt-4 rounded-full bg-emerald-600 px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-500"
            >
              Create Project &amp; Release Chapter
            </button>
          </div>
        ) : activePlatform && ActivePlatformView ? (
          <ActivePlatformView
            project={detail.project}
            platform={activePlatform}
            spaces={platformSpaces}
            nodes={feedNodes}
            ticks={ticks}
            zeitgeist={detail.zeitgeist}
            users={users}
            selectedTickId={selectedTickId}
            onSelectTick={setSelectedTickId}
            humanAccounts={detail.human_accounts ?? []}
            busy={busy}
            focusedNodeId={focusedNodeId}
            onClearFocusedNode={() => setFocusedNodeId(null)}
            onNavigateToNode={handleNavigateToNode}
            onEngageNode={handleEngageNode}
            onPostIntervention={handlePostIntervention}
            onCreateBurner={handleCreateBurner}
          />
        ) : null}
      </div>

      {/* Left Slide-Over Drawer: Projects & Chapters */}
      <ChapterDrawer
        open={chapterDrawerOpen}
        initialShowNewProject={drawerInitialNew}
        projects={projects}
        selectedProject={detail?.project ?? null}
        chapters={detail?.chapters ?? []}
        failedTick={failedTick}
        latestFailedTick={latestFailedTick}
        busy={busy}
        onClose={() => setChapterDrawerOpen(false)}
        onSelectProject={(id) => {
          setSelectedProjectId(id);
          setSelectedTickId("");
          setFocusedNodeId(null);
          setFailedTick(null);
        }}
        onCreateProject={handleCreateProject}
        onUploadChapter={handleUploadChapter}
        onResumeTick={handleResumeTick}
      />

      {/* Right Slide-Over Drawer: Zeitgeist, Eras, Ties & Cast Inspector */}
      {detail && (
        <ZeitgeistInspector
          open={inspectorOpen}
          onClose={() => setInspectorOpen(false)}
          project={detail.project}
          latestTick={latestTick}
          zeitgeist={detail.zeitgeist}
          spaces={detail.spaces}
          users={users}
          eras={detail.eras ?? []}
          relationships={relationships}
          humanAccounts={detail.human_accounts ?? []}
        />
      )}

      <SettingsModal open={settingsOpen} onClose={() => setSettingsOpen(false)} />
    </div>
  );
}

export default App;
