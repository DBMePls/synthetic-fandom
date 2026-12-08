import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ArrowBigDown,
  ArrowBigUp,
  ArrowLeft,
  BadgeCheck,
  Ban,
  Cake,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Clock,
  ExternalLink,
  Flame,
  Globe,
  Home,
  Image,
  Lock,
  MessageSquare,
  Pin,
  Plus,
  Reply,
  Search,
  Shield,
  ShieldAlert,
  Sparkles,
  Trash2,
  TrendingUp,
  User as UserIcon,
  UserPlus,
  X,
} from "lucide-react";
import {
  fetchUserProfile,
  type FeedNode,
  type User,
  type UserProfileResponse,
} from "../api/client";
import { Avatar, CommunityIcon, CoverBanner } from "../components/Avatar";
import { HumanComposer } from "../components/HumanComposer";
import { useEngagementStore } from "../utils/engagement";
import type { PlatformViewProps } from "./types";

type VedditSort = "hot" | "new" | "top" | "controversial";
type CommentSort = "best" | "top" | "new" | "controversial";

type VedditRoute =
  | { kind: "feed" }
  | { kind: "thread"; threadId: string; highlightNodeId?: string }
  | { kind: "profile"; userId: string };

function netScore(node: FeedNode): number {
  return node.metrics.likes - (node.metrics.dislikes ?? 0);
}

function voteColor(score: number, liked: boolean, disliked: boolean): string {
  if (liked) return "text-[#FF4500]";
  if (disliked) return "text-[#7193FF]";
  if (score > 0) return "text-[#D7DADC]";
  if (score < 0) return "text-[#7193FF]";
  return "text-[#D7DADC]";
}

function sortCommentList(list: FeedNode[], mode: CommentSort): FeedNode[] {
  const copy = [...list];
  if (mode === "new") {
    return copy.reverse();
  }
  if (mode === "top") {
    return copy.sort((a, b) => netScore(b) - netScore(a));
  }
  if (mode === "controversial") {
    const scoreC = (n: FeedNode) => {
      const up = n.metrics.likes;
      const down = n.metrics.dislikes ?? 0;
      return Math.min(up, down) * 2 + down;
    };
    return copy.sort((a, b) => scoreC(b) - scoreC(a));
  }
  // best: approval ratio weighted by log volume
  const scoreB = (n: FeedNode) => {
    const up = n.metrics.likes;
    const down = n.metrics.dislikes ?? 0;
    const total = up + down;
    return ((up + 1) / (total + 2)) * Math.log2(total + 2) + n.metrics.replies_count * 0.15;
  };
  return copy.sort((a, b) => scoreB(b) - scoreB(a));
}

const FLAIR_COLORS: readonly string[] = [
  "bg-sky-500/15 text-sky-300 border-sky-500/30",
  "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  "bg-violet-500/15 text-violet-300 border-violet-500/30",
  "bg-amber-500/15 text-amber-300 border-amber-500/30",
  "bg-rose-500/15 text-rose-300 border-rose-500/30",
];

function flairClass(tag: string): string {
  let h = 0;
  for (let i = 0; i < tag.length; i += 1) {
    h = (h * 31 + tag.charCodeAt(i)) % FLAIR_COLORS.length;
  }
  return FLAIR_COLORS[Math.abs(h) % FLAIR_COLORS.length];
}

function StatusPill({ status }: { status: FeedNode["status"] }) {
  if (status === "active") return null;
  if (status === "locked") {
    return (
      <span className="inline-flex items-center gap-1 rounded-full bg-amber-500/15 px-2 py-0.5 text-[10px] font-semibold text-amber-300">
        <Lock className="h-2.5 w-2.5" />
        Locked
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 rounded-full bg-rose-500/15 px-2 py-0.5 text-[10px] font-semibold text-rose-300">
      <Ban className="h-2.5 w-2.5" />
      Removed
    </span>
  );
}

interface CommentBranchProps {
  node: FeedNode;
  rootAuthorId: string;
  childrenByParent: Map<string, FeedNode[]>;
  commentSort: CommentSort;
  depth: number;
  rootLocked: boolean;
  modIdsForSpace: Set<string>;
  highlightNodeId?: string;
  activeInlineReplyId: string | null;
  inlineReplyBody: string;
  selectedAccount: User | null;
  busy: boolean;
  getEngagement: (nodeId: string) => { liked?: boolean; disliked?: boolean };
  onVote: (nodeId: string, dir: "up" | "down") => void;
  onDeleteNode: (nodeId: string) => void;
  onOpenProfile: (userId: string) => void;
  onStartInlineReply: (nodeId: string) => void;
  onCancelInlineReply: () => void;
  onChangeInlineReplyBody: (val: string) => void;
  onSubmitInlineReply: (parentNode: FeedNode) => Promise<void>;
}

function countDescendants(
  nodeId: string,
  childrenByParent: Map<string, FeedNode[]>
): number {
  const kids = childrenByParent.get(nodeId) ?? [];
  let total = kids.length;
  for (const child of kids) {
    total += countDescendants(child.id, childrenByParent);
  }
  return total;
}

function CommentBranch({
  node,
  rootAuthorId,
  childrenByParent,
  commentSort,
  depth,
  rootLocked,
  modIdsForSpace,
  highlightNodeId,
  activeInlineReplyId,
  inlineReplyBody,
  selectedAccount,
  busy,
  getEngagement,
  onVote,
  onDeleteNode,
  onOpenProfile,
  onStartInlineReply,
  onCancelInlineReply,
  onChangeInlineReplyBody,
  onSubmitInlineReply,
}: CommentBranchProps) {
  const score = netScore(node);
  const isModNotice = node.node_type === "mod_notice";
  const belowThreshold = score <= -3 && !isModNotice;
  const [collapsed, setCollapsed] = useState<boolean>(belowThreshold);
  const rawChildren = childrenByParent.get(node.id) ?? [];
  const children = useMemo(
    () => sortCommentList(rawChildren, commentSort),
    [rawChildren, commentSort]
  );
  const descendantCount = useMemo(
    () => countDescendants(node.id, childrenByParent),
    [node.id, childrenByParent]
  );

  const eng = getEngagement(node.id);
  const isOP = node.author_id === rootAuthorId && !isModNotice;
  const isOfficialAuthor =
    node.author_role === "human_author" || node.node_type === "author_post";
  const isMod = modIdsForSpace.has(node.author_id) || isModNotice;
  const isHighlighted = highlightNodeId === node.id;
  const isReplyingHere = activeInlineReplyId === node.id;
  const [confirmDel, setConfirmDel] = useState(false);
  const canDelete = Boolean(
    selectedAccount && node.author_id === selectedAccount.id && node.status !== "removed"
  );

  if (collapsed) {
    return (
      <div
        className={`${depth > 0 ? "mt-2" : "mt-2.5"} ${
          isHighlighted ? "rounded-lg bg-[#FF4500]/10 ring-1 ring-[#FF4500]/40" : ""
        }`}
      >
        <div
          role="button"
          tabIndex={0}
          onClick={() => setCollapsed(false)}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              setCollapsed(false);
            }
          }}
          className="flex cursor-pointer flex-wrap items-center gap-2 rounded-md px-1.5 py-1 text-[12px] text-[#818384] transition hover:bg-[#272729]/70 hover:text-[#D7DADC]"
          title="Click to expand comment thread"
        >
          <span className="font-mono text-[11px] font-bold text-[#D7DADC]">[+]</span>
          <Avatar
            handle={node.author_handle}
            displayName={node.author_display_name}
            role={node.author_role}
            size="xs"
          />
          <span className="font-semibold text-[#D7DADC]">u/{node.author_handle}</span>
          <span>· {node.sim_timestamp}</span>
          {belowThreshold && (
            <span className="italic text-[#818384]">
              · comment score below threshold ({score})
            </span>
          )}
          <span className="text-[11px] text-[#818384]">
            ({descendantCount} {descendantCount === 1 ? "child" : "children"})
          </span>
        </div>
      </div>
    );
  }

  return (
    <div
      className={`${depth > 0 ? "mt-2.5" : "mt-3"} ${
        isHighlighted ? "rounded-lg bg-[#FF4500]/10 p-2 ring-1 ring-[#FF4500]/40" : ""
      }`}
    >
      <div className="flex items-stretch gap-2.5">
        {/* Avatar + Full-Height Wide Clickable Thread-Guide Rail */}
        <div className="flex flex-col items-center">
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              onOpenProfile(node.author_id);
            }}
            className="rounded-full transition hover:opacity-85"
          >
            <Avatar
              handle={node.author_handle}
              displayName={node.author_display_name}
              role={node.author_role}
              size="xs"
            />
          </button>
          <div
            role="button"
            tabIndex={0}
            onClick={() => setCollapsed(true)}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                setCollapsed(true);
              }
            }}
            title="Collapse comment thread"
            aria-label="Collapse comment thread"
            className="group mt-1.5 flex min-h-[16px] w-4 flex-1 cursor-pointer items-stretch justify-center self-stretch"
          >
            <span className="w-[2px] rounded-full bg-[#343536] transition group-hover:w-[2.5px] group-hover:bg-[#FF4500]" />
          </div>
        </div>

        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5 text-[12px]">
            <button
              type="button"
              onClick={() => setCollapsed(true)}
              title="Collapse comment thread"
              aria-label="Collapse comment thread"
              className="cursor-pointer rounded px-1 font-mono text-[11px] font-bold text-[#818384] transition hover:bg-[#272729] hover:text-white"
            >
              [–]
            </button>
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onOpenProfile(node.author_id);
              }}
              className="font-semibold text-[#D7DADC] hover:underline"
            >
              u/{node.author_handle}
            </button>
            {isOP && (
              <span className="rounded bg-[#0079D3]/20 px-1.5 py-0.5 text-[10px] font-bold text-[#4FBCFF]">
                OP
              </span>
            )}
            {isOfficialAuthor && (
              <span className="inline-flex items-center gap-0.5 rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-bold text-amber-300 ring-1 ring-amber-400/40">
                <BadgeCheck className="h-3 w-3 text-amber-400" />
                AUTHOR
              </span>
            )}
            {isMod && (
              <span className="inline-flex items-center gap-0.5 rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-bold text-emerald-400">
                <Shield className="h-2.5 w-2.5" />
                MOD
              </span>
            )}
            <span className="text-[#818384]">· {node.sim_timestamp}</span>
            <StatusPill status={node.status} />
          </div>

          <>
            <div
              className={`mt-1 whitespace-pre-wrap text-[14px] leading-[1.5] ${
                isModNotice
                  ? "rounded-md border border-emerald-500/40 bg-emerald-950/25 px-3 py-2 text-emerald-100"
                  : node.status === "removed"
                    ? "italic text-[#818384]"
                    : "text-[#D7DADC]"
              }`}
            >
              {isModNotice && (
                <div className="mb-1 flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wider text-emerald-400">
                  <ShieldAlert className="h-3.5 w-3.5" />
                  Moderator Notice
                </div>
              )}
              {node.payload.body}
            </div>

            {node.payload.media_desc && (
              <div className="mt-1.5 overflow-hidden rounded-lg border border-[#343536] bg-[#131F23]/90 px-3 py-2">
                <div className="mb-0.5 flex items-center gap-1.5 text-[11px] font-medium text-[#818384]">
                  <Image className="h-3.5 w-3.5" />
                  <span>{node.node_type === "fanwork" ? "Fanwork Attachment" : "Attached Media"}</span>
                </div>
                <p className="text-xs leading-relaxed text-[#C2C8CB]">
                  {node.payload.media_desc}
                </p>
              </div>
            )}

            <div className="mt-1.5 flex items-center gap-2 text-[12px] text-[#818384]">
              <div
                onClick={(e) => e.stopPropagation()}
                className="inline-flex items-center gap-0.5"
              >
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    onVote(node.id, "up");
                  }}
                  className={`rounded p-0.5 transition hover:bg-[#272729] ${
                    eng.liked ? "text-[#FF4500]" : "hover:text-[#FF4500]"
                  }`}
                  title="Upvote"
                >
                  <ArrowBigUp
                    className={`h-4 w-4 ${eng.liked ? "fill-[#FF4500]" : ""}`}
                  />
                </button>
                <span
                  className={`min-w-[16px] text-center font-bold ${voteColor(
                    score,
                    Boolean(eng.liked),
                    Boolean(eng.disliked)
                  )}`}
                >
                  {score}
                </span>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    onVote(node.id, "down");
                  }}
                  className={`rounded p-0.5 transition hover:bg-[#272729] ${
                    eng.disliked ? "text-[#7193FF]" : "hover:text-[#7193FF]"
                  }`}
                  title="Downvote"
                >
                  <ArrowBigDown
                    className={`h-4 w-4 ${eng.disliked ? "fill-[#7193FF]" : ""}`}
                  />
                </button>
              </div>

                {!rootLocked && node.status === "active" && !isModNotice && selectedAccount && (
                  <button
                    type="button"
                    onClick={() =>
                      isReplyingHere
                        ? onCancelInlineReply()
                        : onStartInlineReply(node.id)
                    }
                    className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 font-semibold hover:bg-[#272729] hover:text-[#D7DADC]"
                  >
                    <Reply className="h-3.5 w-3.5" />
                    Reply
                  </button>
                )}

                {canDelete && (
                  confirmDel ? (
                    <span className="inline-flex items-center gap-1.5 text-[11px]">
                      <button
                        type="button"
                        onClick={() => {
                          onDeleteNode(node.id);
                          setConfirmDel(false);
                        }}
                        className="rounded-full bg-rose-600 px-2 py-0.5 font-semibold text-white hover:bg-rose-500"
                      >
                        Confirm Delete
                      </button>
                      <button
                        type="button"
                        onClick={() => setConfirmDel(false)}
                        className="text-[#818384] hover:text-white"
                      >
                        Cancel
                      </button>
                    </span>
                  ) : (
                    <button
                      type="button"
                      onClick={() => setConfirmDel(true)}
                      className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 font-semibold text-[#818384] hover:bg-rose-950/60 hover:text-rose-300"
                      title="Delete comment"
                    >
                      <Trash2 className="h-3 w-3" />
                      Delete
                    </button>
                  )
                )}
              </div>

              {/* Inline Veddit Reply Editor directly beneath this exact comment */}
              {isReplyingHere && selectedAccount && (
                <form
                  onSubmit={async (e) => {
                    e.preventDefault();
                    await onSubmitInlineReply(node);
                  }}
                  className="mt-2.5 rounded-lg border border-[#343536] bg-[#0B1416] p-2.5"
                >
                  <div className="mb-1.5 text-[11px] text-[#818384]">
                    Replying to <span className="text-[#D7DADC]">u/{node.author_handle}</span>{" "}
                    as <strong className="text-[#FF4500]">u/{selectedAccount.handle}</strong>
                  </div>
                  <textarea
                    autoFocus
                    rows={3}
                    value={inlineReplyBody}
                    onChange={(e) => onChangeInlineReplyBody(e.target.value)}
                    disabled={busy}
                    placeholder="What are your thoughts?"
                    className="w-full rounded-md border border-[#343536] bg-[#1A1A1B] px-3 py-2 text-[13px] text-[#D7DADC] placeholder-[#818384] focus:border-[#FF4500] focus:outline-none"
                  />
                  <div className="mt-2 flex items-center justify-end gap-2">
                    <button
                      type="button"
                      onClick={onCancelInlineReply}
                      className="rounded-full px-3 py-1 text-xs font-semibold text-[#818384] hover:bg-[#272729] hover:text-[#D7DADC]"
                    >
                      Cancel
                    </button>
                    <button
                      type="submit"
                      disabled={busy || !inlineReplyBody.trim()}
                      className="rounded-full bg-[#FF4500] px-4 py-1 text-xs font-bold text-white hover:bg-[#E03D00] disabled:opacity-40"
                    >
                      {busy ? "Replying…" : "Comment"}
                    </button>
                  </div>
                </form>
              )}

            {children.map((child) => (
              <CommentBranch
                key={child.id}
                node={child}
                rootAuthorId={rootAuthorId}
                childrenByParent={childrenByParent}
                commentSort={commentSort}
                depth={depth + 1}
                rootLocked={rootLocked}
                modIdsForSpace={modIdsForSpace}
                highlightNodeId={highlightNodeId}
                activeInlineReplyId={activeInlineReplyId}
                inlineReplyBody={inlineReplyBody}
                selectedAccount={selectedAccount}
                busy={busy}
                getEngagement={getEngagement}
                onVote={onVote}
                onDeleteNode={onDeleteNode}
                onOpenProfile={onOpenProfile}
                onStartInlineReply={onStartInlineReply}
                onCancelInlineReply={onCancelInlineReply}
                onChangeInlineReplyBody={onChangeInlineReplyBody}
                onSubmitInlineReply={onSubmitInlineReply}
              />
            ))}
          </>
        </div>
      </div>
    </div>
  );
}

export function VedditView({
  project,
  platform,
  spaces,
  nodes,
  ticks,
  zeitgeist,
  users,
  selectedTickId,
  onSelectTick,
  humanAccounts,
  busy,
  route,
  onNavigate,
  onGoBack,
  onNavigateToNode,
  onEngageNode,
  onDeleteNode,
  onPostIntervention,
  onCreateBurner,
}: PlatformViewProps) {
  const defaultSpace = spaces.find((s) => s.is_default) ?? spaces[0] ?? null;

  const currentRoute: VedditRoute = useMemo(() => {
    if (route.platformId !== platform.platform_id) return { kind: "feed" };
    if (route.view === "thread") {
      return {
        kind: "thread",
        threadId: route.threadId,
        highlightNodeId: route.highlightNodeId,
      };
    }
    if (route.view === "profile") {
      return { kind: "profile", userId: route.userId };
    }
    return { kind: "feed" };
  }, [route, platform.platform_id]);

  const selectedSpaceId = useMemo(() => {
    const requested =
      route.platformId === platform.platform_id && route.view === "feed"
        ? route.spaceId
        : undefined;
    if (requested === "all") return "all";
    if (requested && spaces.some((s) => s.space_id === requested)) {
      return requested;
    }
    return defaultSpace?.space_id ?? "all";
  }, [route, platform.platform_id, spaces, defaultSpace]);

  const [railCollapsed, setRailCollapsed] = useState(false);
  const [sortMode, setSortMode] = useState<VedditSort>("hot");
  const [commentSort, setCommentSort] = useState<CommentSort>("best");
  const [searchQuery, setSearchQuery] = useState("");
  const [activeFlair, setActiveFlair] = useState<string | null>(null);
  const [composerOpen, setComposerOpen] = useState(false);

  // Active human actor (Official Author or Burner) synced across voting, commenting & posting
  const [selectedAuthorId, setSelectedAuthorId] = useState<string>(
    humanAccounts[0]?.id ?? ""
  );
  const [accountMenuOpen, setAccountMenuOpen] = useState(false);
  const [showNewBurner, setShowNewBurner] = useState(false);
  const [burnerHandle, setBurnerHandle] = useState("");
  const [burnerDisplay, setBurnerDisplay] = useState("");

  // Thread view top-level comment box & per-comment inline reply editor
  const [threadCommentBody, setThreadCommentBody] = useState("");
  const [threadCommentForceAftermath, setThreadCommentForceAftermath] = useState(false);
  const [activeInlineReplyId, setActiveInlineReplyId] = useState<string | null>(null);
  const [inlineReplyBody, setInlineReplyBody] = useState("");

  // Profile view state
  const [profileTab, setProfileTab] = useState<
    "overview" | "posts" | "comments" | "upvoted" | "downvoted"
  >("overview");
  const [profileData, setProfileData] = useState<UserProfileResponse | null>(null);
  const [profileLoading, setProfileLoading] = useState(false);

  useEffect(() => {
    if (
      humanAccounts.length > 0 &&
      !humanAccounts.some((u) => u.id === selectedAuthorId)
    ) {
      setSelectedAuthorId(humanAccounts[0].id);
    }
  }, [humanAccounts, selectedAuthorId]);

  const selectedAccount: User | null =
    humanAccounts.find((u) => u.id === selectedAuthorId) ?? humanAccounts[0] ?? null;

  const engagement = useEngagementStore(project.id, selectedAccount?.id ?? "");

  const navigateTo = useCallback(
    (next: VedditRoute, spaceId?: string) => {
      setActiveInlineReplyId(null);
      setInlineReplyBody("");
      if (next.kind === "feed") {
        onNavigate({
          platformId: platform.platform_id,
          view: "feed",
          spaceId: spaceId ?? (selectedSpaceId !== defaultSpace?.space_id ? selectedSpaceId : undefined),
        });
      } else if (next.kind === "thread") {
        onNavigate({
          platformId: platform.platform_id,
          view: "thread",
          threadId: next.threadId,
          highlightNodeId: next.highlightNodeId,
        });
      } else {
        onNavigate({
          platformId: platform.platform_id,
          view: "profile",
          userId: next.userId,
        });
      }
    },
    [onNavigate, platform.platform_id, selectedSpaceId, defaultSpace?.space_id]
  );

  const selectSpace = useCallback(
    (spaceId: string) => {
      setActiveInlineReplyId(null);
      setInlineReplyBody("");
      onNavigate({
        platformId: platform.platform_id,
        view: "feed",
        spaceId,
      });
    },
    [onNavigate, platform.platform_id]
  );

  const goBack = useCallback(() => {
    setActiveInlineReplyId(null);
    onGoBack();
  }, [onGoBack]);

  // Load Veddit user profile when on profile route
  useEffect(() => {
    if (currentRoute.kind !== "profile") return;
    let cancelled = false;
    setProfileLoading(true);
    setProfileTab("overview");
    fetchUserProfile(project.id, currentRoute.userId, {
      platform_id: platform.platform_id,
    })
      .then((res) => {
        if (!cancelled) setProfileData(res);
      })
      .catch(() => {
        if (!cancelled) setProfileData(null);
      })
      .finally(() => {
        if (!cancelled) setProfileLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [currentRoute, project.id, platform.platform_id, nodes.length]);

  const activeSpace =
    selectedSpaceId === "all"
      ? null
      : (spaces.find((s) => s.space_id === selectedSpaceId) ?? defaultSpace);
  // Safeguard: when "All Spaces" is selected, HumanComposer targets the default canonical space_id
  const composerSpace = activeSpace ?? defaultSpace;

  const spaceDisplayById = useMemo(() => {
    const m = new Map<string, string>();
    for (const s of spaces) m.set(s.space_id, s.display_name);
    return m;
  }, [spaces]);

  const threadCountBySpace = useMemo(() => {
    const m = new Map<string, number>();
    for (const n of nodes) {
      if (n.parent_id === null) {
        m.set(n.space_id, (m.get(n.space_id) ?? 0) + 1);
      }
    }
    return m;
  }, [nodes]);

  const modIdsBySpace = useMemo(() => {
    const map = new Map<string, Set<string>>();
    for (const u of users) {
      for (const sid of u.is_mod_spaces) {
        const set = map.get(sid) ?? new Set<string>();
        set.add(u.id);
        map.set(sid, set);
      }
    }
    return map;
  }, [users]);

  const activeSpaceMods = useMemo(() => {
    const targetSid = composerSpace?.space_id;
    if (!targetSid) return [];
    return users.filter((u) => u.is_mod_spaces.includes(targetSid));
  }, [users, composerSpace]);

  const nodesById = useMemo(() => {
    const map = new Map<string, FeedNode>();
    for (const n of nodes) map.set(n.id, n);
    return map;
  }, [nodes]);

  const allChildrenByParent = useMemo(() => {
    const childMap = new Map<string, FeedNode[]>();
    for (const n of nodes) {
      if (n.parent_id !== null) {
        const list = childMap.get(n.parent_id) ?? [];
        list.push(n);
        childMap.set(n.parent_id, list);
      }
    }
    return childMap;
  }, [nodes]);

  const feedThreads = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const roots = nodes.filter((n) => {
      if (n.parent_id !== null) return false;
      if (selectedSpaceId !== "all" && activeSpace && n.space_id !== activeSpace.space_id) {
        return false;
      }
      if (activeFlair) {
        if (!n.payload.tags.some((t) => t.toLowerCase() === activeFlair.toLowerCase())) {
          return false;
        }
      }
      if (q) {
        const hay = `${n.payload.title ?? ""} ${n.payload.body} ${n.author_handle} ${n.payload.tags.join(" ")}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    roots.sort((a, b) => {
      if (a.payload.is_megathread !== b.payload.is_megathread) {
        return a.payload.is_megathread ? -1 : 1;
      }
      if (sortMode === "new") {
        return b.sim_timestamp.localeCompare(a.sim_timestamp);
      }
      if (sortMode === "top") {
        return netScore(b) - netScore(a);
      }
      if (sortMode === "controversial") {
        const cA = (a.metrics.dislikes ?? 0) * 2 + a.metrics.replies_count;
        const cB = (b.metrics.dislikes ?? 0) * 2 + b.metrics.replies_count;
        return cB - cA;
      }
      const hA = netScore(a) + a.metrics.replies_count * 3;
      const hB = netScore(b) + b.metrics.replies_count * 3;
      return hB - hA;
    });

    return roots;
  }, [nodes, selectedSpaceId, activeSpace, activeFlair, searchQuery, sortMode]);

  async function handleVote(nodeId: string, dir: "up" | "down") {
    if (!selectedAccount) return;
    const prev = engagement.getState(nodeId);
    const wasLiked = Boolean(prev.liked);
    const wasDisliked = Boolean(prev.disliked);

    let nextState = { ...prev };
    const actions: ("like" | "unlike" | "dislike" | "undislike")[] = [];

    if (dir === "up") {
      if (wasLiked) {
        nextState = { ...prev, liked: false, disliked: false };
        actions.push("unlike");
      } else if (wasDisliked) {
        nextState = { ...prev, liked: true, disliked: false };
        actions.push("undislike", "like");
      } else {
        nextState = { ...prev, liked: true, disliked: false };
        actions.push("like");
      }
    } else {
      if (wasDisliked) {
        nextState = { ...prev, liked: false, disliked: false };
        actions.push("undislike");
      } else if (wasLiked) {
        nextState = { ...prev, liked: false, disliked: true };
        actions.push("unlike", "dislike");
      } else {
        nextState = { ...prev, liked: false, disliked: true };
        actions.push("dislike");
      }
    }

    engagement.setState(nodeId, nextState);
    let lastUpdated = null;
    for (const act of actions) {
      const res = await onEngageNode(nodeId, selectedAccount.id, act);
      if (!res) {
        engagement.setState(nodeId, prev);
        return;
      }
      lastUpdated = res;
    }

    if (lastUpdated && profileData) {
      const updated = lastUpdated;
      setProfileData((pd) =>
        pd
          ? {
              ...pd,
              nodes: pd.nodes.map((n) =>
                n.id === nodeId ? { ...n, metrics: updated } : n
              ),
            }
          : pd
      );
    }
  }

  function handleClickQuoted(quoted: NonNullable<FeedNode["quoted_node"]>) {
    if (quoted.platform_id !== platform.platform_id) {
      onNavigateToNode(quoted.platform_id, quoted.id);
    } else {
      navigateTo({ kind: "thread", threadId: quoted.id });
    }
  }

  async function handleSubmitThreadComment(e: React.FormEvent, thread: FeedNode) {
    e.preventDefault();
    if (!selectedAccount || !threadCommentBody.trim()) return;
    await onPostIntervention({
      author_id: selectedAccount.id,
      platform_id: platform.platform_id,
      space_id: thread.space_id,
      node_type: "reply",
      body: threadCommentBody.trim(),
      title: null,
      parent_id: thread.id,
      quoted_node_id: null,
      force_aftermath: threadCommentForceAftermath,
    });
    setThreadCommentBody("");
  }

  async function handleSubmitInlineReply(parentNode: FeedNode) {
    if (!selectedAccount || !inlineReplyBody.trim()) return;
    await onPostIntervention({
      author_id: selectedAccount.id,
      platform_id: platform.platform_id,
      space_id: parentNode.space_id,
      node_type: "reply",
      body: inlineReplyBody.trim(),
      title: null,
      parent_id: parentNode.id,
      quoted_node_id: null,
      force_aftermath: false,
    });
    setInlineReplyBody("");
    setActiveInlineReplyId(null);
  }

  async function handleAddBurner(e: React.FormEvent) {
    e.preventDefault();
    if (!burnerHandle.trim()) return;
    const created = await onCreateBurner({
      handle: burnerHandle.trim(),
      display_name: burnerDisplay.trim() || undefined,
    });
    if (created) {
      setSelectedAuthorId(created.id);
      setBurnerHandle("");
      setBurnerDisplay("");
      setShowNewBurner(false);
      setAccountMenuOpen(false);
    }
  }

  const { activeThread, effectiveHighlightId } = useMemo(() => {
    if (currentRoute.kind !== "thread") {
      return { activeThread: null, effectiveHighlightId: undefined };
    }
    const target = nodesById.get(currentRoute.threadId) ?? null;
    if (!target) {
      return { activeThread: null, effectiveHighlightId: currentRoute.highlightNodeId };
    }
    if (target.parent_id !== null) {
      const root = nodesById.get(target.root_id) ?? target;
      return {
        activeThread: root,
        effectiveHighlightId: currentRoute.highlightNodeId ?? target.id,
      };
    }
    return {
      activeThread: target,
      effectiveHighlightId: currentRoute.highlightNodeId,
    };
  }, [currentRoute, nodesById]);
  const activeThreadDirectComments = useMemo(() => {
    if (!activeThread) return [];
    const raw = allChildrenByParent.get(activeThread.id) ?? [];
    return sortCommentList(raw, commentSort);
  }, [activeThread, allChildrenByParent, commentSort]);

  const predictions = zeitgeist?.state.active_predictions ?? [];

  const isOwnProfile = Boolean(
    selectedAccount && profileData && profileData.user.id === selectedAccount.id
  );

  const profileFilteredNodes = useMemo(() => {
    if (profileTab === "upvoted") {
      return [...nodes]
        .reverse()
        .filter((n) => Boolean(engagement.allStates[n.id]?.liked));
    }
    if (profileTab === "downvoted") {
      return [...nodes]
        .reverse()
        .filter((n) => Boolean(engagement.allStates[n.id]?.disliked));
    }
    if (!profileData) return [];
    const list = [...profileData.nodes].reverse();
    if (profileTab === "posts") return list.filter((n) => n.parent_id === null);
    if (profileTab === "comments") return list.filter((n) => n.parent_id !== null);
    return list;
  }, [profileData, profileTab, nodes, engagement.allStates]);

  return (
    <div className="min-h-full w-full bg-[#0B1416] text-[#D7DADC]">
      {/* Top Community Banner Strip */}
      <div className="border-b border-[#343536] bg-[#1A1A1B]">
        <CoverBanner
          seed={activeSpace?.space_id ?? "veddit_all"}
          className="h-14"
        />
        <div className="mx-auto max-w-[1360px] px-4 pb-3">
          <div className="relative z-10 -mt-6 flex flex-wrap items-end justify-between gap-3">
            <div className="flex items-end gap-3">
              <div className="relative z-10 rounded-full bg-[#1A1A1B] ring-4 ring-[#1A1A1B] shadow">
                <CommunityIcon
                  spaceId={activeSpace?.space_id ?? "veddit:all"}
                  isDefault={!activeSpace || activeSpace.is_default}
                  size="lg"
                />
              </div>
              <div className="pb-0.5">
                <h1 className="text-xl font-bold text-white">
                  {activeSpace
                    ? activeSpace.display_name
                    : `${platform.display_name} — All Communities`}
                </h1>
                <p className="text-xs text-[#818384]">
                  {project.dynamics.active_reader_est.toLocaleString()} members · Ch{" "}
                  {project.last_chapter_num}
                </p>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {/* Cycle Filter */}
              <select
                value={selectedTickId}
                onChange={(e) => onSelectTick(e.target.value)}
                className="rounded-full border border-[#343536] bg-[#272729] px-3 py-1.5 text-xs text-[#D7DADC] focus:border-[#FF4500] focus:outline-none"
              >
                <option value="">All Cycles</option>
                {ticks.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.chapter_num ? `Ch ${t.chapter_num}` : t.tick_type} (Day {t.start_sim_day})
                  </option>
                ))}
              </select>

              {/* Active Veddit Account Switcher Pill */}
              {selectedAccount && (
                <div className="relative">
                  <button
                    type="button"
                    onClick={() => setAccountMenuOpen((prev) => !prev)}
                    className="inline-flex items-center gap-2 rounded-full border border-[#343536] bg-[#272729] py-1 pl-1.5 pr-3 text-xs font-semibold text-[#D7DADC] hover:border-[#818384]"
                  >
                    <Avatar
                      handle={selectedAccount.handle}
                      displayName={selectedAccount.display_name}
                      role={selectedAccount.account_role}
                      size="xs"
                    />
                    <span>u/{selectedAccount.handle}</span>
                    <ChevronDown className="h-3.5 w-3.5 text-[#818384]" />
                  </button>

                  {accountMenuOpen && (
                    <div className="absolute right-0 top-10 z-30 w-64 rounded-xl border border-[#343536] bg-[#1A1A1B] p-2 shadow-2xl">
                      <div className="px-2 py-1 text-[10px] font-bold uppercase tracking-wider text-[#818384]">
                        Active Account
                      </div>
                      <div className="space-y-0.5">
                        {humanAccounts.map((acc) => (
                          <button
                            key={acc.id}
                            type="button"
                            onClick={() => {
                              setSelectedAuthorId(acc.id);
                              setAccountMenuOpen(false);
                            }}
                            className={`flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs hover:bg-[#272729] ${
                              acc.id === selectedAccount.id ? "bg-[#272729]/70" : ""
                            }`}
                          >
                            <Avatar
                              handle={acc.handle}
                              displayName={acc.display_name}
                              role={acc.account_role}
                              size="xs"
                            />
                            <div className="min-w-0 flex-1">
                              <div className="truncate font-semibold text-[#D7DADC]">
                                u/{acc.handle}
                              </div>
                              <div className="text-[10px] text-[#818384]">
                                {acc.account_role === "human_author" ? "Official Author" : "Burner"}
                              </div>
                            </div>
                          </button>
                        ))}
                      </div>

                      <div className="mt-2 border-t border-[#343536] pt-2">
                        {!showNewBurner ? (
                          <button
                            type="button"
                            onClick={() => setShowNewBurner(true)}
                            className="flex w-full items-center gap-1.5 rounded-lg px-2 py-1.5 text-xs font-semibold text-[#FF4500] hover:bg-[#272729]"
                          >
                            <UserPlus className="h-3.5 w-3.5" />
                            New Secret Burner
                          </button>
                        ) : (
                          <form onSubmit={handleAddBurner} className="space-y-1.5 p-1">
                            <input
                              type="text"
                              required
                              value={burnerHandle}
                              onChange={(e) => setBurnerHandle(e.target.value)}
                              placeholder="burner_handle"
                              className="w-full rounded border border-[#343536] bg-[#0B1416] px-2 py-1 text-xs text-[#D7DADC]"
                            />
                            <input
                              type="text"
                              value={burnerDisplay}
                              onChange={(e) => setBurnerDisplay(e.target.value)}
                              placeholder="Display name (optional)"
                              className="w-full rounded border border-[#343536] bg-[#0B1416] px-2 py-1 text-xs text-[#D7DADC]"
                            />
                            <div className="flex gap-1.5">
                              <button
                                type="submit"
                                disabled={busy}
                                className="flex-1 rounded-full bg-[#FF4500] py-1 text-xs font-bold text-white"
                              >
                                Create
                              </button>
                              <button
                                type="button"
                                onClick={() => setShowNewBurner(false)}
                                className="px-2 py-1 text-xs text-[#818384] hover:text-white"
                              >
                                Cancel
                              </button>
                            </div>
                          </form>
                        )}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>

          {activeSpace && !activeSpace.is_default && activeSpace.founding_context && (
            <div className="mt-2.5 rounded-md border border-amber-500/30 bg-amber-950/25 px-3 py-1.5 text-xs text-amber-200">
              <strong>Splinter Community:</strong> {activeSpace.founding_context}
            </div>
          )}

          {/* Responsive Community Pill Switcher (< xl) */}
          {spaces.length > 1 && (
            <div className="mt-3 flex flex-wrap items-center gap-1.5 xl:hidden">
              {spaces.map((sp) => {
                const selected = selectedSpaceId === sp.space_id;
                return (
                  <button
                    key={sp.space_id}
                    type="button"
                    onClick={() => selectSpace(sp.space_id)}
                    className={`rounded-full px-3 py-1 text-xs font-semibold transition ${
                      selected
                        ? "bg-[#FF4500] text-white"
                        : "border border-[#343536] bg-[#272729] text-[#D7DADC] hover:border-[#818384]"
                    }`}
                  >
                    {sp.display_name}
                    {!sp.is_default && (
                      <span className="ml-1 text-[10px] opacity-80">(splinter)</span>
                    )}
                  </button>
                );
              })}
              <button
                type="button"
                onClick={() => selectSpace("all")}
                className={`rounded-full px-3 py-1 text-xs font-semibold transition ${
                  selectedSpaceId === "all"
                    ? "bg-[#FF4500] text-white"
                    : "border border-[#343536] bg-[#272729] text-[#D7DADC] hover:border-[#818384]"
                }`}
              >
                All
              </button>
            </div>
          )}
        </div>
      </div>

      {/* Veddit 3-Column Body */}
      <div className="mx-auto flex max-w-[1360px] gap-5 px-4 py-4">
        {/* Left Collapsible Veddit Communities Rail (xl+) */}
        <aside
          className={`sticky top-4 hidden h-[calc(100vh-140px)] shrink-0 flex-col justify-between overflow-y-auto rounded-lg border border-[#343536] bg-[#1A1A1B] p-2.5 transition-all xl:flex ${
            railCollapsed ? "w-[58px]" : "w-[235px]"
          }`}
        >
          <div className="space-y-3">
            <div className="flex items-center justify-between px-1">
              {!railCollapsed && (
                <span className="text-[10px] font-bold uppercase tracking-wider text-[#818384]">
                  Feeds
                </span>
              )}
              <button
                type="button"
                onClick={() => setRailCollapsed((prev) => !prev)}
                className="rounded p-1 text-[#818384] hover:bg-[#272729] hover:text-[#D7DADC]"
                title={railCollapsed ? "Expand sidebar" : "Collapse sidebar"}
              >
                {railCollapsed ? (
                  <ChevronRight className="h-4 w-4" />
                ) : (
                  <ChevronLeft className="h-4 w-4" />
                )}
              </button>
            </div>

            <div className="space-y-1">
              <button
                type="button"
                onClick={() => selectSpace(defaultSpace?.space_id ?? "all")}
                className={`flex w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-xs font-semibold transition ${
                  currentRoute.kind === "feed" &&
                  selectedSpaceId === defaultSpace?.space_id
                    ? "bg-[#272729] text-white"
                    : "text-[#D7DADC] hover:bg-[#272729]/60"
                }`}
                title="Home"
              >
                <Home className="h-4 w-4 shrink-0 text-[#FF4500]" />
                {!railCollapsed && <span>Home</span>}
              </button>

              <button
                type="button"
                onClick={() => selectSpace("all")}
                className={`flex w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-xs font-semibold transition ${
                  currentRoute.kind === "feed" && selectedSpaceId === "all"
                    ? "bg-[#272729] text-white"
                    : "text-[#D7DADC] hover:bg-[#272729]/60"
                }`}
                title="All Communities"
              >
                <Globe className="h-4 w-4 shrink-0 text-[#4FBCFF]" />
                {!railCollapsed && <span>All</span>}
              </button>
            </div>

            <div className="border-t border-[#343536] pt-3">
              {!railCollapsed && (
                <div className="mb-1.5 px-2 text-[10px] font-bold uppercase tracking-wider text-[#818384]">
                  Communities
                </div>
              )}
              <div className="space-y-1">
                {spaces.map((sp) => {
                  const active =
                    currentRoute.kind === "feed" && selectedSpaceId === sp.space_id;
                  const count = threadCountBySpace.get(sp.space_id) ?? 0;
                  return (
                    <button
                      key={sp.space_id}
                      type="button"
                      onClick={() => selectSpace(sp.space_id)}
                      title={sp.display_name}
                      className={`flex w-full items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-left text-xs transition ${
                        active
                          ? "bg-[#272729] font-bold text-white"
                          : "text-[#D7DADC] hover:bg-[#272729]/60"
                      }`}
                    >
                      <div className="flex min-w-0 items-center gap-2">
                        <CommunityIcon
                          spaceId={sp.space_id}
                          isDefault={sp.is_default}
                          size="xs"
                        />
                        {!railCollapsed && (
                          <span className="truncate">{sp.display_name}</span>
                        )}
                      </div>
                      {!railCollapsed && (
                        <span className="shrink-0 rounded-full bg-[#0B1416] px-1.5 py-0.5 text-[10px] text-[#818384]">
                          {count}
                        </span>
                      )}
                    </button>
                  );
                })}
              </div>
            </div>
          </div>

          {selectedAccount && (
            <button
              type="button"
              onClick={() =>
                navigateTo({ kind: "profile", userId: selectedAccount.id })
              }
              title={`u/${selectedAccount.handle}`}
              className="mt-3 flex w-full items-center gap-2 rounded-lg border-t border-[#343536] px-2 pt-3 pb-1 text-xs font-semibold text-[#D7DADC] hover:text-white"
            >
              <UserIcon className="h-4 w-4 shrink-0 text-[#818384]" />
              {!railCollapsed && (
                <span className="truncate">u/{selectedAccount.handle}</span>
              )}
            </button>
          )}
        </aside>

        {/* Center Main Column */}
        <main className="min-w-0 flex-1 space-y-3">
          {/* ================= FEED VIEW ================= */}
          {currentRoute.kind === "feed" && (
            <>
              {/* Create Post Bar / HumanComposer */}
              {!composerOpen ? (
                <div className="flex items-center gap-2.5 rounded-lg border border-[#343536] bg-[#1A1A1B] p-2.5">
                  {selectedAccount && (
                    <Avatar
                      handle={selectedAccount.handle}
                      displayName={selectedAccount.display_name}
                      role={selectedAccount.account_role}
                      size="sm"
                    />
                  )}
                  <button
                    type="button"
                    onClick={() => setComposerOpen(true)}
                    className="flex-1 rounded-full border border-[#343536] bg-[#272729] px-4 py-2 text-left text-xs text-[#818384] transition hover:border-[#818384] hover:text-[#D7DADC]"
                  >
                    Create Post in {composerSpace?.display_name ?? platform.display_name}…
                  </button>
                  <button
                    type="button"
                    onClick={() => setComposerOpen(true)}
                    className="inline-flex items-center gap-1 rounded-full bg-[#FF4500] px-3 py-1.5 text-xs font-bold text-white hover:bg-[#E03D00]"
                  >
                    <Plus className="h-3.5 w-3.5" />
                    Post
                  </button>
                </div>
              ) : (
                <HumanComposer
                  platform={platform}
                  targetSpace={composerSpace}
                  humanAccounts={humanAccounts}
                  busy={busy}
                  selectedAuthorId={selectedAuthorId}
                  onSelectAuthorId={setSelectedAuthorId}
                  replyTarget={null}
                  quoteTarget={null}
                  onClearTarget={() => setComposerOpen(false)}
                  onPostIntervention={async (input) => {
                    await onPostIntervention(input);
                    setComposerOpen(false);
                  }}
                  onCreateBurner={onCreateBurner}
                />
              )}

              {/* Sort Bar + Community Search */}
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#343536] bg-[#1A1A1B] px-3 py-2 text-xs">
                <div className="flex flex-wrap items-center gap-1">
                  {(
                    [
                      { id: "hot", label: "Hot", icon: Flame },
                      { id: "new", label: "New", icon: Clock },
                      { id: "top", label: "Top", icon: TrendingUp },
                      { id: "controversial", label: "Controversial", icon: Sparkles },
                    ] as const
                  ).map((opt) => {
                    const Icon = opt.icon;
                    const active = sortMode === opt.id;
                    return (
                      <button
                        key={opt.id}
                        type="button"
                        onClick={() => setSortMode(opt.id)}
                        className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 font-bold transition ${
                          active
                            ? "bg-[#272729] text-white"
                            : "text-[#818384] hover:bg-[#272729]/60 hover:text-[#D7DADC]"
                        }`}
                      >
                        <Icon className={`h-3.5 w-3.5 ${active ? "text-[#FF4500]" : ""}`} />
                        {opt.label}
                      </button>
                    );
                  })}
                </div>

                <div className="relative min-w-[180px] flex-1 sm:max-w-[240px]">
                  <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#818384]" />
                  <input
                    type="text"
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    placeholder={`Search ${activeSpace?.display_name ?? "Veddit"}`}
                    className="w-full rounded-full border border-[#343536] bg-[#272729] py-1 pl-8 pr-7 text-xs text-[#D7DADC] placeholder-[#818384] focus:border-[#FF4500] focus:outline-none"
                  />
                  {searchQuery && (
                    <button
                      type="button"
                      onClick={() => setSearchQuery("")}
                      className="absolute right-2 top-1/2 -translate-y-1/2 text-[#818384] hover:text-white"
                      aria-label="Clear search"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  )}
                </div>
              </div>

              {/* Active Flair Filter Pill */}
              {activeFlair && (
                <div className="flex items-center justify-between rounded-lg border border-[#343536] bg-[#1A1A1B] px-3 py-1.5 text-xs">
                  <div className="flex items-center gap-2">
                    <span className="text-[#818384]">Flair filter:</span>
                    <span
                      className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${flairClass(
                        activeFlair
                      )}`}
                    >
                      {activeFlair}
                      <button
                        type="button"
                        onClick={() => setActiveFlair(null)}
                        className="ml-0.5 hover:text-white"
                      >
                        <X className="h-3 w-3" />
                      </button>
                    </span>
                  </div>
                  <button
                    type="button"
                    onClick={() => setActiveFlair(null)}
                    className="text-[#4FBCFF] hover:underline"
                  >
                    Clear
                  </button>
                </div>
              )}

              {/* Post Cards */}
              {feedThreads.length === 0 ? (
                <div className="rounded-lg border border-dashed border-[#343536] bg-[#1A1A1B] p-12 text-center text-sm text-[#818384]">
                  {activeFlair || searchQuery.trim()
                    ? "No threads match this filter."
                    : `No threads in ${activeSpace?.display_name ?? platform.display_name} yet.`}
                </div>
              ) : (
                <div className="space-y-3">
                  {feedThreads.map((thread) => {
                    const score = netScore(thread);
                    const eng = engagement.getState(thread.id);
                    const isOfficialAuthor =
                      thread.author_role === "human_author" ||
                      thread.node_type === "author_post";
                    const isMod = (
                      modIdsBySpace.get(thread.space_id) ?? new Set()
                    ).has(thread.author_id);

                    return (
                      <article
                        key={thread.id}
                        onClick={() =>
                          navigateTo({ kind: "thread", threadId: thread.id })
                        }
                        className={`cursor-pointer rounded-lg border p-3.5 transition ${
                          thread.payload.is_megathread
                            ? "border-emerald-500/40 bg-[#131F23] hover:border-emerald-400/70"
                            : "border-[#343536] bg-[#1A1A1B] hover:border-[#6A6C6E]"
                        }`}
                      >
                        <div className="flex flex-wrap items-center gap-1.5 text-[12px] text-[#818384]">
                          {thread.payload.is_megathread && (
                            <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/15 px-2 py-0.5 text-[10px] font-bold text-emerald-400">
                              <Pin className="h-3 w-3" />
                              Pinned
                            </span>
                          )}
                          {selectedSpaceId === "all" && (
                            <>
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  selectSpace(thread.space_id);
                                }}
                                className="font-bold text-[#D7DADC] hover:underline"
                              >
                                {spaceDisplayById.get(thread.space_id) ?? thread.space_id}
                              </button>
                              <span>·</span>
                            </>
                          )}
                          <span>
                            Posted by{" "}
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                navigateTo({ kind: "profile", userId: thread.author_id });
                              }}
                              className="hover:text-[#D7DADC] hover:underline"
                            >
                              u/{thread.author_handle}
                            </button>
                          </span>
                          {isOfficialAuthor && (
                            <span className="inline-flex items-center gap-0.5 rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-bold text-amber-300 ring-1 ring-amber-400/40">
                              <BadgeCheck className="h-3 w-3 text-amber-400" />
                              AUTHOR
                            </span>
                          )}
                          {isMod && (
                            <span className="inline-flex items-center gap-0.5 rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-bold text-emerald-400">
                              <Shield className="h-2.5 w-2.5" />
                              MOD
                            </span>
                          )}
                          <span>· {thread.sim_timestamp}</span>
                          <StatusPill status={thread.status} />
                        </div>

                        <div className="mt-1.5 flex flex-wrap items-center gap-2">
                          {thread.payload.title && (
                            <h2 className="text-[17px] font-semibold leading-snug text-[#D7DADC]">
                              {thread.payload.title}
                            </h2>
                          )}
                          {thread.payload.tags.slice(0, 1).map((tag) => (
                            <button
                              key={tag}
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                setActiveFlair(tag);
                              }}
                              className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold transition hover:brightness-125 ${flairClass(
                                tag
                              )}`}
                            >
                              {tag}
                            </button>
                          ))}
                        </div>

                        <p
                          className={`mt-2 line-clamp-4 whitespace-pre-wrap text-[14px] leading-[1.55] ${
                            thread.status === "removed"
                              ? "italic text-[#818384]"
                              : "text-[#D7DADC]"
                          }`}
                        >
                          {thread.payload.body}
                        </p>

                        {thread.payload.media_desc &&
                          (thread.node_type === "fanwork" ? (
                            <div className="mt-2.5 overflow-hidden rounded-lg border border-[#343536] bg-[#131F23]">
                              <div className="flex items-center gap-2 bg-gradient-to-r from-[#FF4500]/20 via-fuchsia-600/15 to-transparent px-3 py-1.5 text-xs font-semibold text-fuchsia-200">
                                <Image className="h-3.5 w-3.5 text-fuchsia-300" />
                                Fanwork Submission
                              </div>
                              <p className="px-3 py-2 text-xs leading-relaxed text-[#D7DADC]">
                                {thread.payload.media_desc}
                              </p>
                            </div>
                          ) : (
                            <div className="mt-2 overflow-hidden rounded-lg border border-[#343536] bg-[#131F23]/90 px-3 py-2">
                              <div className="mb-0.5 flex items-center gap-1.5 text-[11px] font-medium text-[#818384]">
                                <Image className="h-3.5 w-3.5" />
                                <span>Attached Media</span>
                              </div>
                              <p className="text-xs leading-relaxed text-[#C2C8CB]">
                                {thread.payload.media_desc}
                              </p>
                            </div>
                          ))}

                        {thread.quoted_node && (
                          <div
                            onClick={(e) => {
                              e.stopPropagation();
                              handleClickQuoted(thread.quoted_node!);
                            }}
                            className="mt-2.5 cursor-pointer rounded-lg border border-[#343536] bg-[#0B1416] p-3 text-xs transition hover:border-[#6A6C6E]"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div className="flex items-center gap-1.5">
                                <Avatar
                                  handle={thread.quoted_node.author_handle}
                                  displayName={thread.quoted_node.author_display_name}
                                  size="xs"
                                />
                                <span className="font-semibold text-[#D7DADC]">
                                  @{thread.quoted_node.author_handle}
                                </span>
                              </div>
                              {thread.quoted_node.platform_id !== platform.platform_id && (
                                <span className="inline-flex items-center gap-1 rounded-full bg-sky-500/15 px-2 py-0.5 text-[10px] font-semibold text-sky-300">
                                  <ExternalLink className="h-2.5 w-2.5" />
                                  from {thread.quoted_node.platform_id}
                                </span>
                              )}
                            </div>
                            <p className="mt-1 line-clamp-3 whitespace-pre-wrap text-[#B8BCBF]">
                              {thread.quoted_node.body}
                            </p>
                          </div>
                        )}

                        {/* Veddit Pill Action Bar */}
                        <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
                          <div
                            onClick={(e) => e.stopPropagation()}
                            className="inline-flex items-center gap-1 rounded-full bg-[#272729] px-2 py-1"
                          >
                            <button
                              type="button"
                              onClick={() => handleVote(thread.id, "up")}
                              className={`rounded-full p-0.5 transition hover:bg-[#343536] ${
                                eng.liked
                                  ? "text-[#FF4500]"
                                  : "text-[#D7DADC] hover:text-[#FF4500]"
                              }`}
                              title="Upvote"
                            >
                              <ArrowBigUp
                                className={`h-4 w-4 ${eng.liked ? "fill-[#FF4500]" : ""}`}
                              />
                            </button>
                            <span
                              className={`min-w-[18px] text-center font-bold ${voteColor(
                                score,
                                Boolean(eng.liked),
                                Boolean(eng.disliked)
                              )}`}
                            >
                              {score}
                            </span>
                            <button
                              type="button"
                              onClick={() => handleVote(thread.id, "down")}
                              className={`rounded-full p-0.5 transition hover:bg-[#343536] ${
                                eng.disliked
                                  ? "text-[#7193FF]"
                                  : "text-[#D7DADC] hover:text-[#7193FF]"
                              }`}
                              title="Downvote"
                            >
                              <ArrowBigDown
                                className={`h-4 w-4 ${eng.disliked ? "fill-[#7193FF]" : ""}`}
                              />
                            </button>
                          </div>

                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              navigateTo({ kind: "thread", threadId: thread.id });
                            }}
                            className="inline-flex items-center gap-1.5 rounded-full bg-[#272729] px-3 py-1 font-semibold text-[#D7DADC] hover:bg-[#343536]"
                          >
                            <MessageSquare className="h-3.5 w-3.5" />
                            <span>
                              {thread.metrics.replies_count} Comment
                              {thread.metrics.replies_count === 1 ? "" : "s"}
                            </span>
                          </button>

                          <span className="ml-auto text-[11px] text-[#818384]">
                            {thread.metrics.views.toLocaleString()} views
                          </span>
                        </div>
                      </article>
                    );
                  })}
                </div>
              )}
            </>
          )}

          {/* ================= DEDICATED FULL-PAGE VEDDIT THREAD VIEW ================= */}
          {currentRoute.kind === "thread" && (
            <div className="space-y-3">
              <div className="flex items-center gap-3 rounded-lg border border-[#343536] bg-[#1A1A1B] px-3 py-2">
                <button
                  type="button"
                  onClick={goBack}
                  className="inline-flex items-center gap-1.5 rounded-full bg-[#272729] px-3 py-1 text-xs font-semibold text-[#D7DADC] hover:bg-[#343536]"
                >
                  <ArrowLeft className="h-3.5 w-3.5" />
                  {activeThread
                    ? spaceDisplayById.get(activeThread.space_id) ?? activeThread.space_id
                    : "Back"}
                </button>
              </div>

              {!activeThread ? (
                <div className="rounded-lg border border-[#343536] bg-[#1A1A1B] p-10 text-center text-sm text-[#818384]">
                  Thread not found in current view.
                </div>
              ) : (
                (() => {
                  const score = netScore(activeThread);
                  const eng = engagement.getState(activeThread.id);
                  const rootLocked = activeThread.status === "locked";
                  const modSet = modIdsBySpace.get(activeThread.space_id) ?? new Set<string>();
                  const isOfficialAuthor =
                    activeThread.author_role === "human_author" ||
                    activeThread.node_type === "author_post";
                  const isMod = modSet.has(activeThread.author_id);

                  return (
                    <div className="rounded-lg border border-[#343536] bg-[#1A1A1B] p-4">
                      {/* Full Untruncated Post */}
                      <div className="flex flex-wrap items-center gap-1.5 text-[12px] text-[#818384]">
                        {activeThread.payload.is_megathread && (
                          <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/15 px-2 py-0.5 text-[10px] font-bold text-emerald-400">
                            <Pin className="h-3 w-3" />
                            Pinned
                          </span>
                        )}
                        <span className="font-bold text-[#D7DADC]">
                          {spaceDisplayById.get(activeThread.space_id) ?? activeThread.space_id}
                        </span>
                        <span>·</span>
                        <span>
                          Posted by{" "}
                          <button
                            type="button"
                            onClick={() =>
                              navigateTo({ kind: "profile", userId: activeThread.author_id })
                            }
                            className="hover:text-[#D7DADC] hover:underline"
                          >
                            u/{activeThread.author_handle}
                          </button>
                        </span>
                        {isOfficialAuthor && (
                          <span className="inline-flex items-center gap-0.5 rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-bold text-amber-300 ring-1 ring-amber-400/40">
                            <BadgeCheck className="h-3 w-3 text-amber-400" />
                            AUTHOR
                          </span>
                        )}
                        {isMod && (
                          <span className="inline-flex items-center gap-0.5 rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-bold text-emerald-400">
                            <Shield className="h-2.5 w-2.5" />
                            MOD
                          </span>
                        )}
                        <span>· {activeThread.sim_timestamp}</span>
                        <StatusPill status={activeThread.status} />
                      </div>

                      <div className="mt-2 flex flex-wrap items-center gap-2">
                        {activeThread.payload.title && (
                          <h1 className="text-[20px] font-bold leading-snug text-white">
                            {activeThread.payload.title}
                          </h1>
                        )}
                        {activeThread.payload.tags.slice(0, 1).map((tag) => (
                          <button
                            key={tag}
                            type="button"
                            onClick={() => {
                              setActiveFlair(tag);
                              navigateTo({ kind: "feed" });
                            }}
                            className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${flairClass(
                              tag
                            )}`}
                          >
                            {tag}
                          </button>
                        ))}
                      </div>

                      <p
                        className={`mt-3 whitespace-pre-wrap text-[15px] leading-[1.6] ${
                          activeThread.status === "removed"
                            ? "italic text-[#818384]"
                            : "text-[#D7DADC]"
                        }`}
                      >
                        {activeThread.payload.body}
                      </p>

                      {activeThread.payload.media_desc &&
                        (activeThread.node_type === "fanwork" ? (
                          <div className="mt-3 overflow-hidden rounded-lg border border-[#343536] bg-[#131F23]">
                            <div className="flex items-center gap-2 bg-gradient-to-r from-[#FF4500]/20 via-fuchsia-600/15 to-transparent px-3 py-1.5 text-xs font-semibold text-fuchsia-200">
                              <Image className="h-3.5 w-3.5 text-fuchsia-300" />
                              Fanwork Submission
                            </div>
                            <p className="px-3 py-2 text-xs leading-relaxed text-[#D7DADC]">
                              {activeThread.payload.media_desc}
                            </p>
                          </div>
                        ) : (
                          <div className="mt-3 overflow-hidden rounded-lg border border-[#343536] bg-[#131F23]/90 px-3 py-2">
                            <div className="mb-0.5 flex items-center gap-1.5 text-[11px] font-medium text-[#818384]">
                              <Image className="h-3.5 w-3.5" />
                              <span>Attached Media</span>
                            </div>
                            <p className="text-xs leading-relaxed text-[#C2C8CB]">
                              {activeThread.payload.media_desc}
                            </p>
                          </div>
                        ))}

                      {activeThread.quoted_node && (
                        <div
                          onClick={() => handleClickQuoted(activeThread.quoted_node!)}
                          className="mt-3 cursor-pointer rounded-lg border border-[#343536] bg-[#0B1416] p-3 text-xs transition hover:border-[#6A6C6E]"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex items-center gap-1.5">
                              <Avatar
                                handle={activeThread.quoted_node.author_handle}
                                displayName={activeThread.quoted_node.author_display_name}
                                size="xs"
                              />
                              <span className="font-semibold text-[#D7DADC]">
                                @{activeThread.quoted_node.author_handle}
                              </span>
                            </div>
                            {activeThread.quoted_node.platform_id !==
                              platform.platform_id && (
                              <span className="inline-flex items-center gap-1 rounded-full bg-sky-500/15 px-2 py-0.5 text-[10px] font-semibold text-sky-300">
                                <ExternalLink className="h-2.5 w-2.5" />
                                from {activeThread.quoted_node.platform_id}
                              </span>
                            )}
                          </div>
                          <p className="mt-1.5 whitespace-pre-wrap text-[#B8BCBF]">
                            {activeThread.quoted_node.body}
                          </p>
                        </div>
                      )}

                      {/* Thread Vote & Stats Bar */}
                      <div className="mt-4 flex flex-wrap items-center gap-3 border-b border-[#343536] pb-3 text-xs">
                        <div className="inline-flex items-center gap-1 rounded-full bg-[#272729] px-2.5 py-1">
                          <button
                            type="button"
                            onClick={() => handleVote(activeThread.id, "up")}
                            className={`rounded-full p-0.5 transition hover:bg-[#343536] ${
                              eng.liked
                                ? "text-[#FF4500]"
                                : "text-[#D7DADC] hover:text-[#FF4500]"
                            }`}
                          >
                            <ArrowBigUp
                              className={`h-4 w-4 ${eng.liked ? "fill-[#FF4500]" : ""}`}
                            />
                          </button>
                          <span
                            className={`min-w-[18px] text-center font-bold ${voteColor(
                              score,
                              Boolean(eng.liked),
                              Boolean(eng.disliked)
                            )}`}
                          >
                            {score}
                          </span>
                          <button
                            type="button"
                            onClick={() => handleVote(activeThread.id, "down")}
                            className={`rounded-full p-0.5 transition hover:bg-[#343536] ${
                              eng.disliked
                                ? "text-[#7193FF]"
                                : "text-[#D7DADC] hover:text-[#7193FF]"
                            }`}
                          >
                            <ArrowBigDown
                              className={`h-4 w-4 ${eng.disliked ? "fill-[#7193FF]" : ""}`}
                            />
                          </button>
                        </div>

                        <span className="inline-flex items-center gap-1.5 rounded-full bg-[#272729] px-3 py-1 font-semibold text-[#D7DADC]">
                          <MessageSquare className="h-3.5 w-3.5" />
                          {activeThread.metrics.replies_count} Comments
                        </span>

                        {selectedAccount &&
                          activeThread.author_id === selectedAccount.id &&
                          activeThread.status !== "removed" && (
                            <button
                              type="button"
                              onClick={async () => {
                                await onDeleteNode(activeThread.id, selectedAccount.id);
                                goBack();
                              }}
                              className="inline-flex items-center gap-1.5 rounded-full bg-[#272729] px-3 py-1 font-semibold text-[#818384] hover:bg-rose-950/60 hover:text-rose-300"
                              title="Delete post"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                              Delete
                            </button>
                          )}

                        <span className="ml-auto text-[11px] text-[#818384]">
                          {activeThread.metrics.views.toLocaleString()} views
                        </span>
                      </div>

                      {/* Dedicated "Comment as u/<handle>" Box */}
                      {activeThread.status === "active" && selectedAccount ? (
                        <form
                          onSubmit={(e) => handleSubmitThreadComment(e, activeThread)}
                          className="mt-4 rounded-lg border border-[#343536] bg-[#0B1416] p-3"
                        >
                          <div className="mb-1.5 text-xs text-[#818384]">
                            Comment as{" "}
                            <strong className="text-[#FF4500]">
                              u/{selectedAccount.handle}
                            </strong>
                          </div>
                          <textarea
                            rows={3}
                            value={threadCommentBody}
                            onChange={(e) => setThreadCommentBody(e.target.value)}
                            disabled={busy}
                            placeholder="What are your thoughts?"
                            className="w-full rounded-md border border-[#343536] bg-[#1A1A1B] px-3 py-2 text-[14px] text-[#D7DADC] placeholder-[#818384] focus:border-[#FF4500] focus:outline-none"
                          />
                          <div className="mt-2 flex items-center justify-between">
                            <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs text-[#818384]">
                              <input
                                type="checkbox"
                                checked={threadCommentForceAftermath}
                                onChange={(e) =>
                                  setThreadCommentForceAftermath(e.target.checked)
                                }
                                disabled={busy}
                                className="rounded border-[#343536] bg-[#1A1A1B]"
                              />
                              Consolidate now
                            </label>
                            <button
                              type="submit"
                              disabled={busy || !threadCommentBody.trim()}
                              className="rounded-full bg-[#FF4500] px-5 py-1.5 text-xs font-bold text-white hover:bg-[#E03D00] disabled:opacity-40"
                            >
                              {busy ? "Commenting…" : "Comment"}
                            </button>
                          </div>
                        </form>
                      ) : (
                        <div className="mt-4 rounded-lg border border-amber-500/30 bg-amber-950/20 px-3 py-2 text-xs text-amber-200">
                          This thread is {activeThread.status}. New comments cannot be posted.
                        </div>
                      )}

                      {/* Comment Sort Bar: Best | Top | New | Controversial */}
                      <div className="mt-4 flex flex-wrap items-center gap-2 border-b border-[#343536] pb-2.5 text-xs">
                        <span className="font-semibold text-[#818384]">Sort by:</span>
                        {(
                          [
                            { id: "best", label: "Best" },
                            { id: "top", label: "Top" },
                            { id: "new", label: "New" },
                            { id: "controversial", label: "Controversial" },
                          ] as const
                        ).map((opt) => (
                          <button
                            key={opt.id}
                            type="button"
                            onClick={() => setCommentSort(opt.id)}
                            className={`rounded-full px-2.5 py-1 font-bold transition ${
                              commentSort === opt.id
                                ? "bg-[#272729] text-[#FF4500]"
                                : "text-[#818384] hover:bg-[#272729]/60 hover:text-[#D7DADC]"
                            }`}
                          >
                            {opt.label}
                          </button>
                        ))}
                      </div>

                      {/* Full Recursive Nested Comment Tree */}
                      {activeThreadDirectComments.length === 0 ? (
                        <div className="py-10 text-center text-sm text-[#818384]">
                          No comments yet. Be the first to share your thoughts!
                        </div>
                      ) : (
                        <div className="mt-2">
                          {activeThreadDirectComments.map((child) => (
                            <CommentBranch
                              key={child.id}
                              node={child}
                              rootAuthorId={activeThread.author_id}
                              childrenByParent={allChildrenByParent}
                              commentSort={commentSort}
                              depth={0}
                              rootLocked={rootLocked}
                              modIdsForSpace={modSet}
                              highlightNodeId={effectiveHighlightId}
                              activeInlineReplyId={activeInlineReplyId}
                              inlineReplyBody={inlineReplyBody}
                              selectedAccount={selectedAccount}
                              busy={busy}
                              getEngagement={engagement.getState}
                              onVote={handleVote}
                              onDeleteNode={(nid) =>
                                selectedAccount && void onDeleteNode(nid, selectedAccount.id)
                              }
                              onOpenProfile={(uid) =>
                                navigateTo({ kind: "profile", userId: uid })
                              }
                              onStartInlineReply={(nid) => {
                                setActiveInlineReplyId(nid);
                                setInlineReplyBody("");
                              }}
                              onCancelInlineReply={() => {
                                setActiveInlineReplyId(null);
                                setInlineReplyBody("");
                              }}
                              onChangeInlineReplyBody={setInlineReplyBody}
                              onSubmitInlineReply={handleSubmitInlineReply}
                            />
                          ))}
                        </div>
                      )}
                    </div>
                  );
                })()
              )}
            </div>
          )}

          {/* ================= 100% IN-UNIVERSE VEDDIT USER PROFILE PAGE ================= */}
          {currentRoute.kind === "profile" && (
            <div className="space-y-3">
              <div className="flex items-center gap-3 rounded-lg border border-[#343536] bg-[#1A1A1B] px-3 py-2">
                <button
                  type="button"
                  onClick={goBack}
                  className="inline-flex items-center gap-1.5 rounded-full bg-[#272729] px-3 py-1 text-xs font-semibold text-[#D7DADC] hover:bg-[#343536]"
                >
                  <ArrowLeft className="h-3.5 w-3.5" />
                  Back
                </button>
                <span className="text-sm font-bold text-white">
                  {profileData ? `u/${profileData.user.handle}` : "User Profile"}
                </span>
              </div>

              {profileLoading && !profileData ? (
                <div className="rounded-lg border border-[#343536] bg-[#1A1A1B] p-10 text-center text-sm text-[#818384]">
                  Loading profile…
                </div>
              ) : !profileData ? (
                <div className="rounded-lg border border-[#343536] bg-[#1A1A1B] p-10 text-center text-sm text-[#818384]">
                  User not found.
                </div>
              ) : (
                (() => {
                  const u = profileData.user;
                  const repBase = Math.max(0, Math.round(u.reputation_score * 15));
                  const postKarma = profileData.stats.post_karma + repBase;
                  const commentKarma =
                    profileData.stats.comment_karma + Math.round(repBase * 0.6);

                  return (
                    <>
                      <div className="overflow-hidden rounded-lg border border-[#343536] bg-[#1A1A1B]">
                        <CoverBanner
                          seed={u.handle}
                          role={u.account_role}
                          className="h-28"
                        />
                        <div className="px-4 pb-4">
                          <div className="relative z-10 -mt-10 flex items-end gap-3">
                            <Avatar
                              handle={u.handle}
                              displayName={u.display_name}
                              role={u.account_role}
                              size="xl"
                              className="relative z-10 bg-[#1A1A1B] ring-4 ring-[#1A1A1B]"
                            />
                            <div className="pb-1">
                              <div className="flex flex-wrap items-center gap-2">
                                <h2 className="text-lg font-bold text-white">
                                  u/{u.handle}
                                </h2>
                                {u.account_role === "human_author" && (
                                  <span className="inline-flex items-center gap-0.5 rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-bold text-amber-300 ring-1 ring-amber-400/40">
                                    <BadgeCheck className="h-3 w-3 text-amber-400" />
                                    AUTHOR
                                  </span>
                                )}
                              </div>
                              <div className="text-xs text-[#818384]">
                                {u.display_name}
                              </div>
                            </div>
                          </div>

                          <div className="mt-4 grid grid-cols-3 gap-3 rounded-lg border border-[#343536] bg-[#0B1416] p-3 text-center">
                            <div>
                              <div className="text-base font-bold text-white">
                                {postKarma.toLocaleString()}
                              </div>
                              <div className="text-[11px] text-[#818384]">Post Karma</div>
                            </div>
                            <div>
                              <div className="text-base font-bold text-white">
                                {commentKarma.toLocaleString()}
                              </div>
                              <div className="text-[11px] text-[#818384]">
                                Comment Karma
                              </div>
                            </div>
                            <div>
                              <div className="inline-flex items-center justify-center gap-1 text-base font-bold text-white">
                                <Cake className="h-4 w-4 text-[#FF4500]" />
                                Day {u.joined_sim_day}
                              </div>
                              <div className="text-[11px] text-[#818384]">Cake Day</div>
                            </div>
                          </div>

                          {u.is_mod_spaces.length > 0 && (
                            <div className="mt-3 flex flex-wrap items-center gap-1.5">
                              {u.is_mod_spaces.map((sid) => (
                                <span
                                  key={sid}
                                  className="inline-flex items-center gap-1 rounded-full bg-emerald-500/15 px-2.5 py-0.5 text-[11px] font-semibold text-emerald-400"
                                >
                                  <Shield className="h-3 w-3" />
                                  Moderator of {spaceDisplayById.get(sid) ?? sid}
                                </span>
                              ))}
                            </div>
                          )}
                        </div>

                        {/* Tabs: Overview | Posts | Comments (+ Upvoted | Downvoted for own profile) */}
                        <div className="flex flex-wrap border-t border-[#343536] px-2 text-xs font-bold">
                          {(
                            [
                              { id: "overview", label: "Overview" },
                              { id: "posts", label: "Posts" },
                              { id: "comments", label: "Comments" },
                              ...(isOwnProfile
                                ? ([
                                    { id: "upvoted", label: "Upvoted" },
                                    { id: "downvoted", label: "Downvoted" },
                                  ] as const)
                                : []),
                            ] as const
                          ).map((tab) => (
                            <button
                              key={tab.id}
                              type="button"
                              onClick={() => setProfileTab(tab.id)}
                              className={`relative px-4 py-3 transition ${
                                profileTab === tab.id
                                  ? "text-white"
                                  : "text-[#818384] hover:text-[#D7DADC]"
                              }`}
                            >
                              {tab.label}
                              {profileTab === tab.id && (
                                <span className="absolute bottom-0 left-2 right-2 h-0.5 rounded-full bg-[#FF4500]" />
                              )}
                            </button>
                          ))}
                        </div>
                      </div>

                      {profileFilteredNodes.length === 0 ? (
                        <div className="rounded-lg border border-[#343536] bg-[#1A1A1B] p-10 text-center text-sm text-[#818384]">
                          No {profileTab} yet.
                        </div>
                      ) : (
                        <div className="space-y-2.5">
                          {profileFilteredNodes.map((item) => {
                            const score = netScore(item);
                            const eng = engagement.getState(item.id);
                            const isComment = item.parent_id !== null;
                            return (
                              <article
                                key={item.id}
                                onClick={() =>
                                  navigateTo({
                                    kind: "thread",
                                    threadId: item.root_id,
                                    highlightNodeId: item.id,
                                  })
                                }
                                className="cursor-pointer rounded-lg border border-[#343536] bg-[#1A1A1B] p-3.5 transition hover:border-[#6A6C6E]"
                              >
                                <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-[#818384]">
                                  <span className="font-bold text-[#D7DADC]">
                                    {spaceDisplayById.get(item.space_id) ?? item.space_id}
                                  </span>
                                  <span>·</span>
                                  <span>{isComment ? "Comment" : "Post"}</span>
                                  <span>· u/{item.author_handle}</span>
                                  <span>· {item.sim_timestamp}</span>
                                  <div
                                    onClick={(e) => e.stopPropagation()}
                                    className="ml-auto inline-flex items-center gap-1 rounded-full bg-[#272729] px-2 py-0.5"
                                  >
                                    <button
                                      type="button"
                                      onClick={(e) => {
                                        e.stopPropagation();
                                        handleVote(item.id, "up");
                                      }}
                                      className={`rounded p-0.5 ${
                                        eng.liked
                                          ? "text-[#FF4500]"
                                          : "text-[#D7DADC] hover:text-[#FF4500]"
                                      }`}
                                      title="Upvote"
                                    >
                                      <ArrowBigUp
                                        className={`h-3.5 w-3.5 ${
                                          eng.liked ? "fill-[#FF4500]" : ""
                                        }`}
                                      />
                                    </button>
                                    <span
                                      className={`font-bold ${voteColor(
                                        score,
                                        Boolean(eng.liked),
                                        Boolean(eng.disliked)
                                      )}`}
                                    >
                                      {score}
                                    </span>
                                    <button
                                      type="button"
                                      onClick={(e) => {
                                        e.stopPropagation();
                                        handleVote(item.id, "down");
                                      }}
                                      className={`rounded p-0.5 ${
                                        eng.disliked
                                          ? "text-[#7193FF]"
                                          : "text-[#D7DADC] hover:text-[#7193FF]"
                                      }`}
                                      title="Downvote"
                                    >
                                      <ArrowBigDown
                                        className={`h-3.5 w-3.5 ${
                                          eng.disliked ? "fill-[#7193FF]" : ""
                                        }`}
                                      />
                                    </button>
                                  </div>
                                </div>
                                {item.payload.title && (
                                  <div className="mt-1 text-[15px] font-semibold text-white">
                                    {item.payload.title}
                                  </div>
                                )}
                                <p className="mt-1 line-clamp-4 whitespace-pre-wrap text-[13px] text-[#D7DADC]">
                                  {item.payload.body}
                                </p>
                              </article>
                            );
                          })}
                        </div>
                      )}
                    </>
                  );
                })()
              )}
            </div>
          )}
        </main>

        {/* Right "About Community" Sidebar */}
        <aside className="hidden w-[300px] shrink-0 space-y-4 lg:block">
          <section className="overflow-hidden rounded-lg border border-[#343536] bg-[#1A1A1B]">
            <div className="h-2 bg-[#FF4500]" />
            <div className="p-4">
              <h2 className="text-xs font-bold uppercase tracking-wider text-[#818384]">
                About Community
              </h2>
              <p className="mt-2 text-[13px] leading-relaxed text-[#D7DADC]">
                {composerSpace?.local_culture_note ||
                  "Community discussion board for theories, chapter reactions, and fanworks."}
              </p>

              <div className="mt-4 grid grid-cols-2 gap-3 border-y border-[#343536] py-3">
                <div>
                  <div className="text-base font-bold text-white">
                    {project.dynamics.active_reader_est.toLocaleString()}
                  </div>
                  <div className="text-[11px] text-[#818384]">Members</div>
                </div>
                <div>
                  <div className="text-base font-bold text-white">
                    {project.last_chapter_num}
                  </div>
                  <div className="text-[11px] text-[#818384]">Chapters</div>
                </div>
              </div>

              <button
                type="button"
                onClick={() => {
                  navigateTo({ kind: "feed" });
                  setComposerOpen(true);
                }}
                className="mt-3 w-full rounded-full bg-[#FF4500] py-2 text-xs font-bold text-white transition hover:bg-[#E03D00]"
              >
                Create Post
              </button>
            </div>
          </section>

          <section className="rounded-lg border border-[#343536] bg-[#1A1A1B] p-4">
            <h2 className="flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-[#818384]">
              <Shield className="h-3.5 w-3.5 text-emerald-400" />
              Moderators
            </h2>
            <div className="mt-2.5 space-y-2 text-xs">
              {activeSpaceMods.length === 0 ? (
                <div className="text-[#818384]">u/AutoMod (system)</div>
              ) : (
                activeSpaceMods.map((mod) => (
                  <button
                    key={mod.id}
                    type="button"
                    onClick={() => navigateTo({ kind: "profile", userId: mod.id })}
                    className="flex w-full items-center justify-between gap-2 text-left hover:opacity-85"
                  >
                    <span className="truncate font-medium text-[#4FBCFF] hover:underline">
                      u/{mod.handle}
                    </span>
                    <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-bold text-emerald-400">
                      MOD
                    </span>
                  </button>
                ))
              )}
            </div>
          </section>

          {predictions.length > 0 && (
            <section className="rounded-lg border border-[#343536] bg-[#1A1A1B] p-4">
              <h2 className="text-xs font-bold uppercase tracking-wider text-[#818384]">
                Active Theories
              </h2>
              <div className="mt-2.5 space-y-2.5 text-xs">
                {predictions.slice(0, 4).map((p, i) => (
                  <div
                    key={i}
                    className="rounded-md border border-[#343536] bg-[#0B1416] p-2.5"
                  >
                    <div className="font-semibold text-[#D7DADC]">{p.note}</div>
                    <div className="mt-1 text-[11px] text-[#818384]">
                      u/{p.author_handle} · Ch {p.chapter_num}
                    </div>
                  </div>
                ))}
              </div>
            </section>
          )}
        </aside>
      </div>
    </div>
  );
}
