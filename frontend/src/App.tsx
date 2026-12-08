import { useCallback, useEffect, useState } from "react";
import {
  ApiError,
  createProject,
  fetchFeed,
  fetchPlatforms,
  fetchProjectDetail,
  fetchProjects,
  fetchUsers,
  resumeTick,
  uploadChapter,
  type ChapterDropInput,
  type CreateProjectInput,
  type FeedNode,
  type PlatformDescriptor,
  type Project,
  type ProjectDetailResponse,
  type User,
} from "./api/client";
import { ProjectSidebar } from "./components/ProjectSidebar";
import { WorldClockHeader } from "./components/WorldClockHeader";
import { ZeitgeistInspector } from "./components/ZeitgeistInspector";
import { getPlatformView } from "./platforms";

export function App() {
  const [platforms, setPlatforms] = useState<PlatformDescriptor[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<string>("");
  const [activePlatformId, setActivePlatformId] = useState<string>("");
  const [selectedTickId, setSelectedTickId] = useState<string>("");

  const [detail, setDetail] = useState<ProjectDetailResponse | null>(null);
  const [feedNodes, setFeedNodes] = useState<FeedNode[]>([]);
  const [users, setUsers] = useState<User[]>([]);

  const [inspectorOpen, setInspectorOpen] = useState(true);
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
        return;
      }
      try {
        const [projDetail, nodes, simUsers] = await Promise.all([
          fetchProjectDetail(projectId),
          fetchFeed(projectId, {
            platform_id: platformId || undefined,
            tick_id: tickId || undefined,
          }),
          fetchUsers(projectId, { role: "sim", active_only: true }),
        ]);
        setDetail(projDetail);
        setFeedNodes(nodes);
        setUsers(simUsers);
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

  const ticks = detail?.ticks ?? [];
  const latestTick = ticks.length > 0 ? ticks[ticks.length - 1] : null;
  const latestFailedTick =
    latestTick && latestTick.status === "failed" ? latestTick : null;
  const activePlatform =
    platforms.find((p) => p.platform_id === activePlatformId) ?? null;
  const platformSpaces = (detail?.spaces ?? []).filter(
    (s) => s.platform_id === activePlatformId
  );
  const ActivePlatformView = activePlatform
    ? getPlatformView(activePlatform.platform_id)
    : null;

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-slate-950 text-slate-100">
      <ProjectSidebar
        projects={projects}
        selectedProject={detail?.project ?? null}
        chapters={detail?.chapters ?? []}
        failedTick={failedTick}
        latestFailedTick={latestFailedTick}
        busy={busy}
        onSelectProject={(id) => {
          setSelectedProjectId(id);
          setSelectedTickId("");
          setFailedTick(null);
        }}
        onCreateProject={handleCreateProject}
        onUploadChapter={handleUploadChapter}
        onResumeTick={handleResumeTick}
      />

      <div className="flex min-w-0 flex-1 flex-col">
        <WorldClockHeader
          project={detail?.project ?? null}
          latestTick={latestTick}
          inspectorOpen={inspectorOpen}
          onToggleInspector={() => setInspectorOpen((prev) => !prev)}
        />

        {errorBanner && (
          <div className="flex items-center justify-between border-b border-rose-500/40 bg-rose-950/50 px-5 py-2 text-xs text-rose-200">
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

        {/* Dynamic Platform Tabs */}
        <nav className="flex items-center gap-1 border-b border-slate-800 bg-slate-900/40 px-5 pt-2">
          {platforms.map((plat) => {
            const active = plat.platform_id === activePlatformId;
            return (
              <button
                key={plat.platform_id}
                type="button"
                onClick={() => setActivePlatformId(plat.platform_id)}
                className={`rounded-t-lg px-4 py-2 text-xs font-semibold transition ${
                  active
                    ? "border-x border-t border-slate-700 bg-slate-950 text-indigo-300"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                {plat.display_name}
              </button>
            );
          })}
        </nav>

        <div className="flex min-h-0 flex-1 overflow-hidden">
          <main className="flex-1 overflow-y-auto p-5">
            {!detail ? (
              <div className="mx-auto mt-16 max-w-md rounded-xl border border-slate-800 bg-slate-900/50 p-8 text-center">
                <h2 className="text-base font-semibold text-slate-200">
                  Create or Select a Story Project
                </h2>
                <p className="mt-2 text-xs text-slate-400">
                  Use the sidebar to create a project and publish Chapter 1 to observe
                  emergent cross-platform reactions.
                </p>
              </div>
            ) : activePlatform && ActivePlatformView ? (
              <ActivePlatformView
                platform={activePlatform}
                spaces={platformSpaces}
                nodes={feedNodes}
                ticks={ticks}
                selectedTickId={selectedTickId}
                onSelectTick={setSelectedTickId}
              />
            ) : null}
          </main>

          {inspectorOpen && detail && (
            <ZeitgeistInspector
              zeitgeist={detail.zeitgeist}
              spaces={detail.spaces}
              users={users}
            />
          )}
        </div>
      </div>
    </div>
  );
}

export default App;
