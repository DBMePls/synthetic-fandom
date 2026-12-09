import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Lock } from "lucide-react";
import {
  ApiError,
  consolidateAftermath,
  createBurner,
  createDraftsBulk,
  createProject,
  deleteDraft,
  deleteHumanNode,
  deleteLatestChapter,
  deleteProject,
  engageNode,
  fetchAuthStatus,
  fetchFeed,
  fetchPlatforms,
  fetchProjectDetail,
  fetchProjectStatus,
  fetchProjects,
  fetchRelationships,
  fetchUsers,
  loginWithPassword,
  postIntervention,
  previewSplitManuscript,
  publishChapterSilent,
  publishDraft,
  publishPostCanon,
  reorderDrafts,
  resumeTick,
  triggerTimeSkip,
  updateChapter,
  updateDraft,
  updateProject,
  uploadChapter,
  type ActiveSimulationStatus,
  type ChapterDropInput,
  type ContentNodeMetrics,
  type CreateBurnerInput,
  type CreateProjectInput,
  type DraftSplitPreviewItem,
  type EngageAction,
  type FeedNode,
  type HumanInterventionInput,
  type PlatformDescriptor,
  type PostCanonInput,
  type Project,
  type ProjectDetailResponse,
  type PublishDraftInput,
  type SilentChapterInput,
  type UpdateChapterInput,
  type UpdateProjectInput,
  type User,
  type UserRelationship,
} from "./api/client";
import { ChapterDrawer } from "./components/ChapterDrawer";
import { SettingsModal } from "./components/SettingsModal";
import { SimulationProgressBar } from "./components/SimulationProgressBar";
import { WorldClockHeader } from "./components/WorldClockHeader";
import { ZeitgeistInspector } from "./components/ZeitgeistInspector";
import { getPlatformView } from "./platforms";
import {
  formatRouteHash,
  parseRouteHash,
  type AppRoute,
} from "./utils/router";

export function App() {
  const [platforms, setPlatforms] = useState<PlatformDescriptor[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<string>("");
  const [route, setRoute] = useState<AppRoute>({ platformId: "", view: "feed" });
  const [selectedTickId, setSelectedTickId] = useState<string>("");
  const activePlatformId = route.platformId;

  const [detail, setDetail] = useState<ProjectDetailResponse | null>(null);
  const [feedNodes, setFeedNodes] = useState<FeedNode[]>([]);
  const [users, setUsers] = useState<User[]>([]);
  const [relationships, setRelationships] = useState<UserRelationship[]>([]);

  const [chapterDrawerOpen, setChapterDrawerOpen] = useState(false);
  const [drawerInitialNew, setDrawerInitialNew] = useState(false);
  const [inspectorOpen, setInspectorOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [authStatus, setAuthStatus] = useState<"checking" | "required" | "authenticated">(
    "checking"
  );
  const [loginPassword, setLoginPassword] = useState("");
  const [loginError, setLoginError] = useState<string | null>(null);
  const [loginBusy, setLoginBusy] = useState(false);
  const [activeSimulation, setActiveSimulation] = useState<ActiveSimulationStatus | null>(
    null
  );
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [failedTick, setFailedTick] = useState<{
    tickId: string;
    stage?: string;
    message?: string;
  } | null>(null);

  const prevLiveRef = useRef(false);
  const lastProgressKeyRef = useRef("");

  const selectProject = useCallback((projectId: string) => {
    setSelectedProjectId(projectId);
    try {
      if (projectId) {
        window.localStorage.setItem("fandom_sim_selected_project_id", projectId);
      } else {
        window.localStorage.removeItem("fandom_sim_selected_project_id");
      }
    } catch {
      // Ignore storage errors in restricted contexts
    }
  }, []);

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
        setActiveSimulation(projDetail.active_simulation ?? null);
        setFeedNodes(nodes);
        setUsers(simUsers);
        setRelationships(rels);
      } catch (err) {
        setErrorBanner(err instanceof Error ? err.message : "Failed to load project");
      }
    },
    []
  );

  const bootstrapApp = useCallback(async () => {
    try {
      const [plats, projs] = await Promise.all([fetchPlatforms(), fetchProjects()]);
      setPlatforms(plats);
      setProjects(projs);
      if (plats.length > 0) {
        const validSet = new Set(plats.map((p) => p.platform_id));
        const parsed = parseRouteHash(window.location.hash, validSet);
        const initialRoute: AppRoute = parsed ?? {
          platformId: plats[0].platform_id,
          view: "feed",
        };
        setRoute(initialRoute);
        const existingDepth =
          typeof window.history.state?.appDepth === "number"
            ? window.history.state.appDepth
            : 0;
        window.history.replaceState(
          { appDepth: existingDepth },
          "",
          formatRouteHash(initialRoute)
        );
      }
      if (projs.length > 0) {
        let savedId = "";
        try {
          savedId = window.localStorage.getItem("fandom_sim_selected_project_id") ?? "";
        } catch {
          savedId = "";
        }
        const matched = projs.find((p) => p.id === savedId);
        selectProject(matched ? matched.id : projs[0].id);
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
  }, [selectProject]);

  useEffect(() => {
    async function initAuthAndBootstrap() {
      try {
        const auth = await fetchAuthStatus();
        if (auth.auth_required && !auth.authenticated) {
          setAuthStatus("required");
          return;
        }
        setAuthStatus("authenticated");
        await bootstrapApp();
      } catch (err) {
        setAuthStatus("authenticated");
        setErrorBanner(
          err instanceof Error
            ? `Backend unreachable: ${err.message}`
            : "Failed to connect to backend"
        );
      }
    }
    void initAuthAndBootstrap();
  }, [bootstrapApp]);

  async function handleLoginSubmit(e: FormEvent) {
    e.preventDefault();
    if (!loginPassword.trim()) return;
    setLoginBusy(true);
    setLoginError(null);
    try {
      const res = await loginWithPassword(loginPassword);
      if (res.authenticated) {
        setLoginPassword("");
        setAuthStatus("authenticated");
        await bootstrapApp();
      } else {
        setLoginError("Invalid password.");
      }
    } catch (err) {
      setLoginError(err instanceof Error ? err.message : "Login failed");
    } finally {
      setLoginBusy(false);
    }
  }

  useEffect(() => {
    if (selectedProjectId && activePlatformId) {
      void loadWorkspace(selectedProjectId, activePlatformId, selectedTickId);
    }
  }, [selectedProjectId, activePlatformId, selectedTickId, loadWorkspace]);

  const isLiveSimulating = Boolean(activeSimulation?.is_live);
  const effectiveBusy = busy || isLiveSimulating;

  useEffect(() => {
    if (!selectedProjectId || (!busy && !isLiveSimulating)) {
      prevLiveRef.current = false;
      lastProgressKeyRef.current = "";
      return;
    }

    let cancelled = false;
    async function pollStatus() {
      try {
        const res = await fetchProjectStatus(selectedProjectId);
        if (cancelled) return;
        const sim = res.active_simulation ?? null;
        setActiveSimulation(sim);

        if (sim?.is_live) {
          prevLiveRef.current = true;
          const progressKey = `${sim.tick_id ?? ""}:${sim.last_completed_stage}:${sim.nodes_generated}`;
          if (
            progressKey !== lastProgressKeyRef.current &&
            sim.nodes_generated > 0 &&
            activePlatformId
          ) {
            lastProgressKeyRef.current = progressKey;
            try {
              const latestNodes = await fetchFeed(selectedProjectId, {
                platform_id: activePlatformId,
                tick_id: selectedTickId || undefined,
              });
              if (!cancelled) {
                setFeedNodes(latestNodes);
              }
            } catch {
              // Ignore transient feed refresh errors while polling
            }
          }
        } else if (prevLiveRef.current) {
          prevLiveRef.current = false;
          lastProgressKeyRef.current = "";
          if (res.latest_tick?.status === "failed") {
            setFailedTick({
              tickId: res.latest_tick.id,
              stage: res.latest_tick.last_completed_stage,
              message: res.latest_tick.metadata.errors?.[0] ?? "Simulation failed",
            });
            setErrorBanner(
              res.latest_tick.metadata.errors?.[0] ??
                "Simulation stopped with an error. You can resume it."
            );
          }
          const updatedList = await fetchProjects();
          if (!cancelled) {
            setProjects(updatedList);
            await loadWorkspace(selectedProjectId, activePlatformId, selectedTickId);
          }
        }
      } catch {
        // Ignore transient network errors while polling
      }
    }

    const initTimer = window.setTimeout(() => {
      void pollStatus();
    }, 300);
    const intervalId = window.setInterval(() => {
      void pollStatus();
    }, 1500);

    return () => {
      cancelled = true;
      window.clearTimeout(initTimer);
      window.clearInterval(intervalId);
    };
  }, [
    selectedProjectId,
    activePlatformId,
    selectedTickId,
    busy,
    isLiveSimulating,
    loadWorkspace,
  ]);

  useEffect(() => {
    if (platforms.length === 0) return;
    const validSet = new Set(platforms.map((p) => p.platform_id));
    const onPopState = () => {
      const parsed = parseRouteHash(window.location.hash, validSet);
      if (parsed) {
        setRoute(parsed);
      } else {
        setRoute({ platformId: platforms[0].platform_id, view: "feed" });
      }
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, [platforms]);

  async function handleCreateProject(input: CreateProjectInput) {
    setBusy(true);
    setErrorBanner(null);
    setFailedTick(null);
    try {
      const created = await createProject(input);
      const updatedList = await fetchProjects();
      setProjects(updatedList);
      selectProject(created.id);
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

  async function handleUpdateProject(input: UpdateProjectInput) {
    if (!selectedProjectId) return;
    setBusy(true);
    setErrorBanner(null);
    try {
      await updateProject(selectedProjectId, input);
      const updatedList = await fetchProjects();
      setProjects(updatedList);
      await loadWorkspace(selectedProjectId, activePlatformId, selectedTickId);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to update project");
    } finally {
      setBusy(false);
    }
  }

  async function handleDeleteProject() {
    if (!selectedProjectId) return;
    setBusy(true);
    setErrorBanner(null);
    try {
      await deleteProject(selectedProjectId);
      const updatedList = await fetchProjects();
      setProjects(updatedList);
      setSelectedTickId("");
      setFailedTick(null);
      if (updatedList.length > 0) {
        selectProject(updatedList[0].id);
      } else {
        selectProject("");
        setDetail(null);
        setFeedNodes([]);
        setUsers([]);
        setRelationships([]);
      }
      setChapterDrawerOpen(false);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to delete project");
    } finally {
      setBusy(false);
    }
  }

  async function handlePublishChapterSilent(input: SilentChapterInput) {
    if (!selectedProjectId) return;
    setBusy(true);
    setErrorBanner(null);
    try {
      await publishChapterSilent(selectedProjectId, input);
      const updatedList = await fetchProjects();
      setProjects(updatedList);
      await loadWorkspace(selectedProjectId, activePlatformId, selectedTickId);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Silent publish failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleUpdateChapter(chapterNum: number, input: UpdateChapterInput) {
    if (!selectedProjectId) return;
    setBusy(true);
    setErrorBanner(null);
    try {
      await updateChapter(selectedProjectId, chapterNum, input);
      await loadWorkspace(selectedProjectId, activePlatformId, selectedTickId);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to update chapter");
    } finally {
      setBusy(false);
    }
  }

  async function handleDeleteLatestChapter() {
    if (!selectedProjectId) return;
    setBusy(true);
    setErrorBanner(null);
    try {
      await deleteLatestChapter(selectedProjectId);
      const updatedList = await fetchProjects();
      setProjects(updatedList);
      setSelectedTickId("");
      await loadWorkspace(selectedProjectId, activePlatformId, "");
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to rewind chapter");
    } finally {
      setBusy(false);
    }
  }

  async function handlePreviewSplit(
    rawText: string,
    delimiterRegex?: string
  ): Promise<DraftSplitPreviewItem[]> {
    if (!selectedProjectId) return [];
    setErrorBanner(null);
    try {
      const res = await previewSplitManuscript(
        selectedProjectId,
        rawText,
        delimiterRegex
      );
      return res.chapters;
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to split manuscript");
      return [];
    }
  }

  async function handleCreateDraftsBulk(items: DraftSplitPreviewItem[]) {
    if (!selectedProjectId) return;
    setBusy(true);
    setErrorBanner(null);
    try {
      await createDraftsBulk(selectedProjectId, items);
      await loadWorkspace(selectedProjectId, activePlatformId, selectedTickId);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to queue drafts");
    } finally {
      setBusy(false);
    }
  }

  async function handleUpdateDraft(draftId: string, input: UpdateChapterInput) {
    if (!selectedProjectId) return;
    setBusy(true);
    setErrorBanner(null);
    try {
      await updateDraft(selectedProjectId, draftId, input);
      await loadWorkspace(selectedProjectId, activePlatformId, selectedTickId);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to update draft");
    } finally {
      setBusy(false);
    }
  }

  async function handleDeleteDraft(draftId: string) {
    if (!selectedProjectId) return;
    setBusy(true);
    setErrorBanner(null);
    try {
      await deleteDraft(selectedProjectId, draftId);
      await loadWorkspace(selectedProjectId, activePlatformId, selectedTickId);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to delete draft");
    } finally {
      setBusy(false);
    }
  }

  async function handleReorderDrafts(draftIds: string[]) {
    if (!selectedProjectId) return;
    setBusy(true);
    setErrorBanner(null);
    try {
      await reorderDrafts(selectedProjectId, draftIds);
      await loadWorkspace(selectedProjectId, activePlatformId, selectedTickId);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to reorder drafts");
    } finally {
      setBusy(false);
    }
  }

  async function handlePublishDraft(draftId: string, input: PublishDraftInput) {
    if (!selectedProjectId) return;
    setBusy(true);
    setErrorBanner(null);
    setFailedTick(null);
    try {
      await publishDraft(selectedProjectId, draftId, input);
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
      setErrorBanner(err instanceof Error ? err.message : "Failed to publish draft");
      await loadWorkspace(selectedProjectId, activePlatformId, selectedTickId);
    } finally {
      setBusy(false);
    }
  }

  async function handlePublishPostCanon(input: PostCanonInput) {
    if (!selectedProjectId) return;
    setBusy(true);
    setErrorBanner(null);
    setFailedTick(null);
    try {
      await publishPostCanon(selectedProjectId, input);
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
      setErrorBanner(err instanceof Error ? err.message : "Post-Canon publish failed");
      await loadWorkspace(selectedProjectId, activePlatformId, selectedTickId);
    } finally {
      setBusy(false);
    }
  }

  const handleDeleteNode = useCallback(
    async (nodeId: string, actorId: string) => {
      if (!selectedProjectId) return;
      setBusy(true);
      setErrorBanner(null);
      try {
        await deleteHumanNode(selectedProjectId, nodeId, actorId);
        await loadWorkspace(selectedProjectId, activePlatformId, selectedTickId);
      } catch (err) {
        setErrorBanner(err instanceof Error ? err.message : "Failed to delete post");
      } finally {
        setBusy(false);
      }
    },
    [selectedProjectId, activePlatformId, selectedTickId, loadWorkspace]
  );

  const handleNavigate = useCallback(
    (next: AppRoute, options?: { clearTickFilter?: boolean }) => {
      if (options?.clearTickFilter) {
        setSelectedTickId("");
      }
      const nextHash = formatRouteHash(next);
      if (window.location.hash !== nextHash) {
        const curDepth =
          typeof window.history.state?.appDepth === "number"
            ? window.history.state.appDepth
            : 0;
        window.history.pushState({ appDepth: curDepth + 1 }, "", nextHash);
      }
      setRoute(next);
    },
    []
  );

  const handleGoBack = useCallback(() => {
    const curDepth =
      typeof window.history.state?.appDepth === "number"
        ? window.history.state.appDepth
        : 0;
    if (curDepth > 0) {
      window.history.back();
    } else if (route.platformId) {
      handleNavigate({ platformId: route.platformId, view: "feed" });
    }
  }, [route.platformId, handleNavigate]);

  const handleNavigateToNode = useCallback(
    (platformId: string, nodeId: string) => {
      const targetPlat = platforms.find((p) => p.platform_id === platformId);
      if (targetPlat?.topology === "nested_tree") {
        handleNavigate(
          { platformId, view: "thread", threadId: nodeId },
          { clearTickFilter: true }
        );
      } else {
        handleNavigate(
          { platformId, view: "post", nodeId },
          { clearTickFilter: true }
        );
      }
    },
    [platforms, handleNavigate]
  );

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

  if (authStatus === "required") {
    return (
      <div className="flex h-screen w-screen items-center justify-center bg-zinc-950 p-4 text-zinc-100">
        <form
          onSubmit={handleLoginSubmit}
          className="w-full max-w-xs space-y-4 rounded-2xl border border-zinc-800 bg-zinc-900/90 p-6 shadow-2xl"
        >
          <div className="flex items-center gap-2 text-sm font-semibold text-zinc-100">
            <Lock className="h-4 w-4 text-indigo-400" />
            <span>Access Password Required</span>
          </div>
          {loginError && (
            <div className="rounded-lg border border-rose-500/40 bg-rose-950/60 px-3 py-2 text-xs text-rose-200">
              {loginError}
            </div>
          )}
          <input
            type="password"
            value={loginPassword}
            onChange={(e) => setLoginPassword(e.target.value)}
            placeholder="Enter password"
            autoFocus
            autoComplete="current-password"
            className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-xs text-zinc-100 focus:border-indigo-500 focus:outline-none"
          />
          <button
            type="submit"
            disabled={loginBusy || !loginPassword.trim()}
            className="w-full rounded-lg bg-indigo-600 py-2 text-xs font-semibold text-white transition hover:bg-indigo-500 disabled:opacity-50"
          >
            {loginBusy ? "Signing in…" : "Sign In"}
          </button>
        </form>
      </div>
    );
  }

  return (
    <div className={`flex h-screen w-screen flex-col overflow-hidden ${canvasBg} text-zinc-100`}>
      <WorldClockHeader
        projects={projects}
        project={detail?.project ?? null}
        platforms={platforms}
        activePlatformId={activePlatformId}
        pendingAftermathCount={detail?.pending_aftermath_count ?? 0}
        hasFailedTick={hasFailedTick}
        busy={effectiveBusy}
        onSelectProject={(id) => {
          selectProject(id);
          setSelectedTickId("");
          setFailedTick(null);
          if (route.platformId) {
            handleNavigate({ platformId: route.platformId, view: "feed" });
          }
        }}
        onSelectPlatform={(pid) =>
          handleNavigate({ platformId: pid, view: "feed" })
        }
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

      <SimulationProgressBar
        activeSimulation={activeSimulation}
        busy={effectiveBusy}
        onResumeTick={handleResumeTick}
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
            busy={effectiveBusy}
            route={route}
            onNavigate={handleNavigate}
            onGoBack={handleGoBack}
            onNavigateToNode={handleNavigateToNode}
            onEngageNode={handleEngageNode}
            onDeleteNode={handleDeleteNode}
            onPostIntervention={handlePostIntervention}
            onCreateBurner={handleCreateBurner}
          />
        ) : null}
      </div>

      {/* Left Slide-Over Drawer: Author Studio */}
      <ChapterDrawer
        open={chapterDrawerOpen}
        initialShowNewProject={drawerInitialNew}
        projects={projects}
        selectedProject={detail?.project ?? null}
        chapters={detail?.chapters ?? []}
        drafts={detail?.drafts ?? []}
        failedTick={failedTick}
        latestFailedTick={latestFailedTick}
        busy={effectiveBusy}
        onClose={() => setChapterDrawerOpen(false)}
        onSelectProject={(id) => {
          selectProject(id);
          setSelectedTickId("");
          setFailedTick(null);
          if (route.platformId) {
            handleNavigate({ platformId: route.platformId, view: "feed" });
          }
        }}
        onCreateProject={handleCreateProject}
        onUpdateProject={handleUpdateProject}
        onDeleteProject={handleDeleteProject}
        onUploadChapter={handleUploadChapter}
        onPublishChapterSilent={handlePublishChapterSilent}
        onUpdateChapter={handleUpdateChapter}
        onDeleteLatestChapter={handleDeleteLatestChapter}
        onPreviewSplit={handlePreviewSplit}
        onCreateDraftsBulk={handleCreateDraftsBulk}
        onUpdateDraft={handleUpdateDraft}
        onDeleteDraft={handleDeleteDraft}
        onReorderDrafts={handleReorderDrafts}
        onPublishDraft={handlePublishDraft}
        onPublishPostCanon={handlePublishPostCanon}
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
