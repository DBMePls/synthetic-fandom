import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowLeft,
  BadgeCheck,
  Ban,
  BarChart2,
  Calendar,
  ChevronDown,
  Compass,
  ExternalLink,
  Flame,
  Heart,
  Home,
  Image,
  Lock,
  Megaphone,
  MessageCircle,
  MoreHorizontal,
  Plus,
  Quote,
  Repeat2,
  Search,
  ShieldAlert,
  Trash2,
  User as UserIcon,
  UserPlus,
  X,
} from "lucide-react";
import {
  fetchUserProfile,
  type FeedNode,
  type NodeType,
  type User,
  type UserProfileResponse,
} from "../api/client";
import { Avatar, CoverBanner, hashSeed } from "../components/Avatar";
import { useEngagementStore } from "../utils/engagement";
import type { PlatformViewProps } from "./types";

type PwitterRoute =
  | { kind: "feed" }
  | { kind: "explore" }
  | { kind: "post"; nodeId: string; showQuotes?: boolean }
  | { kind: "profile"; userId: string };

type ActiveFilter = { type: "tag" | "meme"; value: string } | null;

function StatusPill({ status }: { status: FeedNode["status"] }) {
  if (status === "active") return null;
  if (status === "locked") {
    return (
      <span className="inline-flex items-center gap-1 rounded-full bg-amber-950/80 px-2 py-0.5 text-[10px] font-medium text-amber-300">
        <Lock className="h-2.5 w-2.5" />
        locked
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 rounded-full bg-rose-950/80 px-2 py-0.5 text-[10px] font-medium text-rose-300">
      <Ban className="h-2.5 w-2.5" />
      removed
    </span>
  );
}

function AuthorBadges({
  role,
  nodeType,
  userId,
  knownFigureIds,
}: {
  role?: FeedNode["author_role"];
  nodeType?: FeedNode["node_type"];
  userId: string;
  knownFigureIds: Set<string>;
}) {
  const isOfficial = role === "human_author" || nodeType === "author_post";
  const isKnown = knownFigureIds.has(userId);

  return (
    <>
      {isOfficial && (
        <span className="inline-flex items-center gap-0.5 rounded-full bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-amber-300 ring-1 ring-amber-400/40">
          <BadgeCheck className="h-3 w-3 text-amber-400" />
          Author
        </span>
      )}
      {!isOfficial && isKnown && (
        <BadgeCheck
          className="h-4 w-4 shrink-0 text-[#1D9BF0]"
          aria-label="Verified"
        />
      )}
    </>
  );
}

function deriveFollowerCounts(
  user: User,
  totalLikes: number
): { followers: number; following: number } {
  const h = hashSeed(user.handle.toLowerCase());
  if (user.account_role === "human_author") {
    return {
      followers: 420 + totalLikes * 12 + (h % 180),
      following: 28 + (h % 45),
    };
  }
  const repBoost = Math.max(0, Math.round(user.reputation_score * 35));
  const followers = 35 + (h % 260) + repBoost + totalLikes * 4;
  const following = 40 + (h % 310) + Math.round(user.activity_drive * 80);
  return { followers, following };
}

function getVisiblePwitterTags(node: FeedNode): string[] {
  if (
    node.node_type === "reply" ||
    node.node_type === "author_post" ||
    node.node_type === "mod_notice"
  ) {
    return [];
  }
  const tags = node.payload.tags;
  if (!tags || tags.length === 0) return [];
  if (node.node_type === "fanwork") {
    return tags.slice(0, 2);
  }
  let h = 0;
  for (let i = 0; i < node.id.length; i += 1) {
    h = (h * 31 + node.id.charCodeAt(i)) % 997;
  }
  return h % 10 < 4 ? tags.slice(0, 1) : [];
}

interface PwitterPostCardProps {
  node: FeedNode;
  currentPlatformId: string;
  supportsQuotes: boolean;
  knownFigureIds: Set<string>;
  liked: boolean;
  reposted: boolean;
  canDelete?: boolean;
  showConnectorBelow?: boolean;
  compact?: boolean;
  onOpenPost: (nodeId: string) => void;
  onOpenProfile: (userId: string) => void;
  onToggleLike: (node: FeedNode) => void;
  onToggleRepost: (node: FeedNode) => void;
  onOpenQuote: (node: FeedNode) => void;
  onDelete?: (nodeId: string) => void;
  onClickTag: (tag: string) => void;
  onClickQuoted: (quoted: NonNullable<FeedNode["quoted_node"]>) => void;
}

function PwitterPostCard({
  node,
  currentPlatformId,
  supportsQuotes,
  knownFigureIds,
  liked,
  reposted,
  canDelete = false,
  showConnectorBelow = false,
  compact = false,
  onOpenPost,
  onOpenProfile,
  onToggleLike,
  onToggleRepost,
  onOpenQuote,
  onDelete,
  onClickTag,
  onClickQuoted,
}: PwitterPostCardProps) {
  const [confirmDel, setConfirmDel] = useState(false);
  const quotesCount = node.metrics.quotes_count ?? 0;
  const repostsCount = node.metrics.reposts ?? 0;
  const isRatioed =
    quotesCount + node.metrics.replies_count > node.metrics.likes &&
    quotesCount + node.metrics.replies_count >= 2;
  const canQuote = supportsQuotes && node.status !== "removed";
  const isModNotice = node.node_type === "mod_notice";

  return (
    <article
      onClick={() => onOpenPost(node.id)}
      className={`cursor-pointer border-b border-[#2F3336] px-4 ${
        compact ? "py-2.5" : "py-3"
      } transition ${
        isModNotice ? "bg-amber-950/15" : "hover:bg-white/[0.03]"
      }`}
    >
      <div className="flex gap-3">
        <div className="flex flex-col items-center">
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              onOpenProfile(node.author_id);
            }}
            className="rounded-full transition hover:opacity-85"
            aria-label={`View @${node.author_handle} profile`}
          >
            <Avatar
              handle={node.author_handle}
              displayName={node.author_display_name}
              role={node.author_role}
              size={compact ? "sm" : "md"}
            />
          </button>
          {showConnectorBelow && (
            <div className="mt-1.5 w-0.5 flex-1 rounded-full bg-[#333639]" />
          )}
        </div>

        <div className="min-w-0 flex-1">
          <div className="flex items-center justify-between gap-2">
            <div className="flex min-w-0 flex-wrap items-center gap-1.5 text-[14px]">
              {isModNotice && (
                <ShieldAlert className="h-3.5 w-3.5 shrink-0 text-amber-400" />
              )}
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  onOpenProfile(node.author_id);
                }}
                className="truncate font-bold text-[#E7E9EA] hover:underline"
              >
                {node.author_display_name}
              </button>
              <AuthorBadges
                role={node.author_role}
                nodeType={node.node_type}
                userId={node.author_id}
                knownFigureIds={knownFigureIds}
              />
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  onOpenProfile(node.author_id);
                }}
                className="truncate text-[#71767B] hover:underline"
              >
                @{node.author_handle}
              </button>
              <span className="text-[#71767B]">·</span>
              <span className="shrink-0 text-[13px] text-[#71767B]">
                {node.sim_timestamp}
              </span>
            </div>
            <StatusPill status={node.status} />
          </div>

          <p
            className={`mt-1 whitespace-pre-wrap ${
              compact ? "text-[14px]" : "text-[15px]"
            } leading-[1.45] ${
              node.status === "removed" ? "italic text-[#71767B]" : "text-[#E7E9EA]"
            }`}
          >
            {node.payload.body}
          </p>

          {node.payload.media_desc &&
            (node.node_type === "fanwork" ? (
              <div className="mt-2.5 overflow-hidden rounded-2xl border border-[#2F3336] bg-[#16181C]">
                <div className="flex items-center gap-2 bg-gradient-to-r from-fuchsia-600/25 via-indigo-600/20 to-sky-600/20 px-3.5 py-2 text-xs font-semibold text-fuchsia-200">
                  <Image className="h-4 w-4 text-fuchsia-300" />
                  <span>Fanwork Attachment</span>
                </div>
                <p className="px-3.5 py-2.5 text-[13px] leading-relaxed text-[#D7DADC]">
                  {node.payload.media_desc}
                </p>
              </div>
            ) : (
              <div className="mt-2 overflow-hidden rounded-2xl border border-[#2F3336] bg-[#16181C]/90 px-3.5 py-2.5">
                <div className="mb-1 flex items-center gap-1.5 text-[11px] font-medium text-[#71767B]">
                  <Image className="h-3.5 w-3.5" />
                  <span>Attached Media</span>
                </div>
                <p className="text-[13px] leading-relaxed text-[#B8BEC2]">
                  {node.payload.media_desc}
                </p>
              </div>
            ))}

          {node.quoted_node && (
            <div
              onClick={(e) => {
                e.stopPropagation();
                onClickQuoted(node.quoted_node!);
              }}
              className="mt-2.5 cursor-pointer rounded-2xl border border-[#2F3336] p-3 text-[13px] transition hover:border-[#4B5056] hover:bg-white/[0.03]"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex min-w-0 items-center gap-1.5">
                  <Avatar
                    handle={node.quoted_node.author_handle}
                    displayName={node.quoted_node.author_display_name}
                    size="xs"
                  />
                  <span className="truncate font-bold text-[#E7E9EA]">
                    {node.quoted_node.author_display_name}
                  </span>
                  <span className="truncate text-[#71767B]">
                    @{node.quoted_node.author_handle}
                  </span>
                </div>
                <div className="flex items-center gap-1.5">
                  {node.quoted_node.platform_id !== currentPlatformId && (
                    <span className="inline-flex items-center gap-1 rounded-full bg-[#1D9BF0]/15 px-2 py-0.5 text-[10px] font-semibold text-[#1D9BF0]">
                      <ExternalLink className="h-2.5 w-2.5" />
                      from {node.quoted_node.platform_id}
                    </span>
                  )}
                  <StatusPill status={node.quoted_node.status} />
                </div>
              </div>
              {node.quoted_node.title && (
                <div className="mt-1.5 font-semibold text-[#E7E9EA]">
                  {node.quoted_node.title}
                </div>
              )}
              <p
                className={`mt-1 whitespace-pre-wrap leading-snug ${
                  node.quoted_node.status === "removed"
                    ? "italic text-[#71767B]"
                    : "text-[#D7DADC]"
                }`}
              >
                {node.quoted_node.body}
              </p>
            </div>
          )}

          {(() => {
            const visibleTags = getVisiblePwitterTags(node);
            if (visibleTags.length === 0) return null;
            return (
              <div className="mt-1.5 flex flex-wrap gap-2">
                {visibleTags.map((tag) => (
                  <button
                    key={tag}
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      onClickTag(tag);
                    }}
                    className="text-[13px] text-[#71767B] hover:text-[#1D9BF0] hover:underline"
                  >
                    #{tag}
                  </button>
                ))}
              </div>
            );
          })()}

          <div className="mt-2.5 flex max-w-[460px] items-center justify-between text-[13px] text-[#71767B]">
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onOpenPost(node.id);
              }}
              className="group inline-flex items-center gap-1.5 transition hover:text-[#1D9BF0]"
              title="Reply / View thread"
            >
              <span className="rounded-full p-1.5 group-hover:bg-[#1D9BF0]/10">
                <MessageCircle className="h-4 w-4" />
              </span>
              <span>{node.metrics.replies_count}</span>
            </button>

            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onToggleRepost(node);
              }}
              className={`group inline-flex items-center gap-1.5 transition ${
                reposted ? "text-emerald-400" : "hover:text-emerald-400"
              }`}
              title={reposted ? "Undo repost" : "Repost"}
            >
              <span className="rounded-full p-1.5 group-hover:bg-emerald-500/10">
                <Repeat2 className="h-4 w-4" />
              </span>
              <span>{repostsCount}</span>
            </button>

            <button
              type="button"
              disabled={!canQuote}
              onClick={(e) => {
                e.stopPropagation();
                if (canQuote) onOpenQuote(node);
              }}
              className="group inline-flex items-center gap-1.5 transition hover:text-[#1D9BF0] disabled:cursor-default disabled:opacity-40"
              title="Quote post"
            >
              <span className="rounded-full p-1.5 group-hover:bg-[#1D9BF0]/10">
                <Quote className="h-4 w-4" />
              </span>
              <span>{quotesCount}</span>
            </button>

            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onToggleLike(node);
              }}
              className={`group inline-flex items-center gap-1.5 transition ${
                liked
                  ? "text-pink-500"
                  : isRatioed
                    ? "text-amber-400 hover:text-pink-500"
                    : "hover:text-pink-500"
              }`}
              title={liked ? "Unlike" : "Like"}
            >
              <span className="rounded-full p-1.5 group-hover:bg-pink-500/10">
                <Heart className={`h-4 w-4 ${liked ? "fill-pink-500" : ""}`} />
              </span>
              <span>{node.metrics.likes}</span>
            </button>

            <span className="inline-flex items-center gap-1 text-[12px]" title="Views">
              <BarChart2 className="h-4 w-4" />
              <span>{node.metrics.views.toLocaleString()}</span>
            </span>

            {isRatioed && (
              <span className="inline-flex items-center gap-0.5 rounded-full bg-rose-500/15 px-2 py-0.5 text-[10px] font-semibold text-rose-400">
                <Flame className="h-3 w-3" />
                Ratio
              </span>
            )}

            {canDelete && onDelete && (
              confirmDel ? (
                <span
                  onClick={(e) => e.stopPropagation()}
                  className="inline-flex items-center gap-1 text-[11px]"
                >
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      onDelete(node.id);
                      setConfirmDel(false);
                    }}
                    className="rounded-full bg-rose-600 px-2 py-0.5 font-semibold text-white hover:bg-rose-500"
                  >
                    Delete
                  </button>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      setConfirmDel(false);
                    }}
                    className="text-[#71767B] hover:text-white"
                  >
                    Cancel
                  </button>
                </span>
              ) : (
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    setConfirmDel(true);
                  }}
                  className="rounded-full p-1.5 text-[#71767B] transition hover:bg-rose-500/10 hover:text-rose-400"
                  title="Delete post"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              )
            )}
          </div>
        </div>
      </div>
    </article>
  );
}

export function PwitterView({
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
  const currentRoute: PwitterRoute = useMemo(() => {
    if (route.platformId !== platform.platform_id) return { kind: "feed" };
    if (route.view === "explore") return { kind: "explore" };
    if (route.view === "post") {
      return { kind: "post", nodeId: route.nodeId, showQuotes: route.showQuotes };
    }
    if (route.view === "profile") {
      return { kind: "profile", userId: route.userId };
    }
    return { kind: "feed" };
  }, [route, platform.platform_id]);

  const [sortMode, setSortMode] = useState<"top" | "latest">("top");
  const [searchQuery, setSearchQuery] = useState("");
  const [activeFilter, setActiveFilter] = useState<ActiveFilter>(null);

  const [selectedAuthorId, setSelectedAuthorId] = useState<string>(
    humanAccounts[0]?.id ?? ""
  );
  const [inlineBody, setInlineBody] = useState("");
  const [isAuthorPost, setIsAuthorPost] = useState(false);
  const [forceAftermath, setForceAftermath] = useState(false);

  // Post Detail inline reply composer
  const [replyBody, setReplyBody] = useState("");
  const [replyForceAftermath, setReplyForceAftermath] = useState(false);
  const replyInputRef = useRef<HTMLTextAreaElement | null>(null);

  // Real X Modals (Compose Modal & Quote-Post Modal)
  const [composeModalOpen, setComposeModalOpen] = useState(false);
  const [quoteModalTarget, setQuoteModalTarget] = useState<FeedNode | null>(null);
  const [modalBody, setModalBody] = useState("");
  const [modalIsAuthorPost, setModalIsAuthorPost] = useState(false);
  const [modalForceAftermath, setModalForceAftermath] = useState(false);

  // Account switcher
  const [accountMenuOpen, setAccountMenuOpen] = useState(false);
  const [showNewBurner, setShowNewBurner] = useState(false);
  const [burnerHandle, setBurnerHandle] = useState("");
  const [burnerDisplay, setBurnerDisplay] = useState("");

  // Profile View state
  const [profileTab, setProfileTab] = useState<"posts" | "replies" | "media" | "likes">(
    "posts"
  );
  const [profileData, setProfileData] = useState<UserProfileResponse | null>(null);
  const [profileLoading, setProfileLoading] = useState(false);

  const primarySpace = spaces[0] ?? null;
  const supportsQuotes = Boolean(platform.metric_capabilities.supports_quotes);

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
  const isOfficialAuthor = selectedAccount?.account_role === "human_author";

  useEffect(() => {
    if (!isOfficialAuthor) {
      if (isAuthorPost) setIsAuthorPost(false);
      if (modalIsAuthorPost) setModalIsAuthorPost(false);
    }
  }, [isOfficialAuthor, isAuthorPost, modalIsAuthorPost]);

  const engagement = useEngagementStore(project.id, selectedAccount?.id ?? "");

  const navigateTo = useCallback(
    (next: PwitterRoute) => {
      if (next.kind === "feed") {
        onNavigate({ platformId: platform.platform_id, view: "feed" });
      } else if (next.kind === "explore") {
        onNavigate({ platformId: platform.platform_id, view: "explore" });
      } else if (next.kind === "post") {
        onNavigate({
          platformId: platform.platform_id,
          view: "post",
          nodeId: next.nodeId,
          showQuotes: next.showQuotes,
        });
      } else {
        onNavigate({
          platformId: platform.platform_id,
          view: "profile",
          userId: next.userId,
        });
      }
    },
    [onNavigate, platform.platform_id]
  );

  const goBack = useCallback(() => {
    onGoBack();
  }, [onGoBack]);

  const resetToFeed = useCallback(() => {
    onNavigate({ platformId: platform.platform_id, view: "feed" });
    setSearchQuery("");
    setActiveFilter(null);
  }, [onNavigate, platform.platform_id]);

  // Escape closes modals
  useEffect(() => {
    if (!composeModalOpen && !quoteModalTarget) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setComposeModalOpen(false);
        setQuoteModalTarget(null);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [composeModalOpen, quoteModalTarget]);

  // Load user profile when on profile route
  useEffect(() => {
    if (currentRoute.kind !== "profile") return;
    let cancelled = false;
    setProfileLoading(true);
    setProfileTab("posts");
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

  const knownFigureIds = useMemo(() => {
    return new Set((zeitgeist?.state.known_figures ?? []).map((kf) => kf.user_id));
  }, [zeitgeist]);

  const knownFigureNoteById = useMemo(() => {
    const m = new Map<string, string>();
    for (const kf of zeitgeist?.state.known_figures ?? []) {
      m.set(kf.user_id, kf.note);
    }
    return m;
  }, [zeitgeist]);

  const nodesById = useMemo(() => {
    const map = new Map<string, FeedNode>();
    for (const n of nodes) map.set(n.id, n);
    return map;
  }, [nodes]);

  const childrenByParent = useMemo(() => {
    const map = new Map<string, FeedNode[]>();
    for (const n of nodes) {
      if (n.parent_id) {
        const list = map.get(n.parent_id) ?? [];
        list.push(n);
        map.set(n.parent_id, list);
      }
    }
    return map;
  }, [nodes]);

  const quotesByTargetId = useMemo(() => {
    const map = new Map<string, FeedNode[]>();
    for (const n of nodes) {
      const qid = n.payload.quoted_node_id;
      if (qid) {
        const list = map.get(qid) ?? [];
        list.push(n);
        map.set(qid, list);
      }
    }
    return map;
  }, [nodes]);

  const topLevelFeed = useMemo(() => {
    const roots: FeedNode[] = [];
    const rootIds = new Set<string>();
    for (const n of nodes) {
      if (n.parent_id === null) {
        roots.push(n);
        rootIds.add(n.id);
      }
    }
    for (const n of nodes) {
      if (n.parent_id !== null && !rootIds.has(n.root_id)) {
        roots.push(n);
      }
    }

    const q = searchQuery.trim().toLowerCase();
    const filtered = roots.filter((n) => {
      if (activeFilter?.type === "tag") {
        const tag = activeFilter.value.toLowerCase();
        const hasTag = n.payload.tags.some((t) => t.toLowerCase() === tag);
        const inBody = n.payload.body.toLowerCase().includes(`#${tag}`);
        if (!hasTag && !inBody) return false;
      } else if (activeFilter?.type === "meme") {
        const phrase = activeFilter.value.toLowerCase();
        const words = phrase.split(/\s+/).filter((w) => w.length >= 3);
        const hay = `${n.payload.body} ${n.payload.tags.join(" ")}`.toLowerCase();
        if (!hay.includes(phrase) && !words.some((w) => hay.includes(w))) {
          return false;
        }
      }
      if (q) {
        const hay = `${n.payload.body} ${n.author_handle} ${n.author_display_name} ${n.payload.tags.join(" ")}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    filtered.reverse();
    if (sortMode === "top") {
      const score = (n: FeedNode) =>
        n.metrics.replies_count * 3 +
        (n.metrics.quotes_count ?? 0) * 3 +
        n.metrics.likes +
        (n.metrics.reposts ?? 0) * 2 +
        (n.quoted_node ? 4 : 0);
      filtered.sort((a, b) => score(b) - score(a));
    }
    return filtered;
  }, [nodes, sortMode, searchQuery, activeFilter]);

  const topViralPosts = useMemo(() => {
    return [...nodes]
      .filter((n) => n.parent_id === null && n.status === "active")
      .sort(
        (a, b) =>
          b.metrics.likes +
          (b.metrics.reposts ?? 0) * 2 +
          (b.metrics.quotes_count ?? 0) * 3 -
          (a.metrics.likes +
            (a.metrics.reposts ?? 0) * 2 +
            (a.metrics.quotes_count ?? 0) * 3)
      )
      .slice(0, 8);
  }, [nodes]);

  const whoToFollow = useMemo(() => {
    const kfs = zeitgeist?.state.known_figures ?? [];
    if (kfs.length > 0) {
      return kfs.slice(0, 5).map((kf) => ({
        id: kf.user_id,
        handle: kf.handle.replace(/^@+/, ""),
        displayName: kf.handle.replace(/^@+/, ""),
        note: kf.note,
        verified: true,
      }));
    }
    return [...users]
      .sort((a, b) => b.reputation_score - a.reputation_score)
      .slice(0, 4)
      .map((u) => ({
        id: u.id,
        handle: u.handle,
        displayName: u.display_name,
        note: "",
        verified: false,
      }));
  }, [zeitgeist, users]);

  async function handleToggleLike(node: FeedNode) {
    if (!selectedAccount) return;
    const prev = engagement.getState(node.id);
    const nextLiked = !prev.liked;
    engagement.setState(node.id, { ...prev, liked: nextLiked });
    const updated = await onEngageNode(
      node.id,
      selectedAccount.id,
      nextLiked ? "like" : "unlike"
    );
    if (!updated) {
      engagement.setState(node.id, prev);
    } else if (profileData) {
      setProfileData((pd) =>
        pd
          ? {
              ...pd,
              nodes: pd.nodes.map((n) =>
                n.id === node.id ? { ...n, metrics: updated } : n
              ),
            }
          : pd
      );
    }
  }

  async function handleToggleRepost(node: FeedNode) {
    if (!selectedAccount) return;
    const prev = engagement.getState(node.id);
    const nextReposted = !prev.reposted;
    engagement.setState(node.id, { ...prev, reposted: nextReposted });
    const updated = await onEngageNode(
      node.id,
      selectedAccount.id,
      nextReposted ? "repost" : "unrepost"
    );
    if (!updated) {
      engagement.setState(node.id, prev);
    } else if (profileData) {
      setProfileData((pd) =>
        pd
          ? {
              ...pd,
              nodes: pd.nodes.map((n) =>
                n.id === node.id ? { ...n, metrics: updated } : n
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
      navigateTo({ kind: "post", nodeId: quoted.id });
    }
  }

  function handleClickTag(tag: string) {
    setActiveFilter({ type: "tag", value: tag });
    navigateTo({ kind: "feed" });
  }

  function handleClickMeme(phrase: string) {
    setActiveFilter({ type: "meme", value: phrase });
    navigateTo({ kind: "feed" });
  }

  async function handleInlineFeedPost(e: React.FormEvent) {
    e.preventDefault();
    if (!selectedAccount || !primarySpace || !inlineBody.trim()) return;
    const effectiveNodeType: NodeType =
      isAuthorPost && isOfficialAuthor ? "author_post" : "post";
    await onPostIntervention({
      author_id: selectedAccount.id,
      platform_id: platform.platform_id,
      space_id: primarySpace.space_id,
      node_type: effectiveNodeType,
      body: inlineBody.trim(),
      title: null,
      parent_id: null,
      quoted_node_id: null,
      force_aftermath: forceAftermath,
    });
    setInlineBody("");
    setIsAuthorPost(false);
  }

  async function handlePostDetailReply(e: React.FormEvent, focal: FeedNode) {
    e.preventDefault();
    if (!selectedAccount || !replyBody.trim()) return;
    await onPostIntervention({
      author_id: selectedAccount.id,
      platform_id: platform.platform_id,
      space_id: focal.space_id,
      node_type: "reply",
      body: replyBody.trim(),
      title: null,
      parent_id: focal.id,
      quoted_node_id: null,
      force_aftermath: replyForceAftermath,
    });
    setReplyBody("");
  }

  async function handleModalSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!selectedAccount || !primarySpace || !modalBody.trim()) return;
    const effectiveNodeType: NodeType = quoteModalTarget
      ? "quote"
      : modalIsAuthorPost && isOfficialAuthor
        ? "author_post"
        : "post";
    await onPostIntervention({
      author_id: selectedAccount.id,
      platform_id: platform.platform_id,
      space_id: primarySpace.space_id,
      node_type: effectiveNodeType,
      body: modalBody.trim(),
      title: null,
      parent_id: null,
      quoted_node_id: quoteModalTarget ? quoteModalTarget.id : null,
      force_aftermath: modalForceAftermath,
    });
    setModalBody("");
    setModalIsAuthorPost(false);
    setComposeModalOpen(false);
    setQuoteModalTarget(null);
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

  // Build ancestor chain for Post Detail View
  const focalNode =
    currentRoute.kind === "post" ? nodesById.get(currentRoute.nodeId) ?? null : null;
  const ancestors = useMemo(() => {
    if (!focalNode) return [];
    const chain: FeedNode[] = [];
    const seen = new Set<string>([focalNode.id]);
    let pid = focalNode.parent_id;
    while (pid && !seen.has(pid)) {
      seen.add(pid);
      const parent = nodesById.get(pid);
      if (!parent) break;
      chain.unshift(parent);
      pid = parent.parent_id;
    }
    return chain;
  }, [focalNode, nodesById]);

  const focalReplies = focalNode ? childrenByParent.get(focalNode.id) ?? [] : [];
  const focalQuotes = focalNode ? quotesByTargetId.get(focalNode.id) ?? [] : [];

  const memes = zeitgeist?.state.active_memes_with_age ?? [];
  const faultLines = zeitgeist?.state.fault_lines ?? [];

  const isOwnProfile = Boolean(
    selectedAccount && profileData && profileData.user.id === selectedAccount.id
  );

  const profileFilteredNodes = useMemo(() => {
    if (profileTab === "likes") {
      return [...nodes]
        .reverse()
        .filter((n) => Boolean(engagement.allStates[n.id]?.liked));
    }
    if (!profileData) return [];
    const list = [...profileData.nodes].reverse();
    if (profileTab === "replies") return list.filter((n) => n.parent_id !== null);
    if (profileTab === "media") return list.filter((n) => n.node_type === "fanwork");
    return list.filter((n) => n.parent_id === null && n.node_type !== "fanwork");
  }, [profileData, profileTab, nodes, engagement.allStates]);

  return (
    <div className="min-h-full w-full bg-black text-[#E7E9EA]">
      <div className="mx-auto flex max-w-[1260px] justify-center">
        {/* Left Pwitter Navigation Rail */}
        <aside className="sticky top-0 hidden h-[calc(100vh-44px)] w-[68px] shrink-0 flex-col justify-between px-2 py-3 md:flex xl:w-[230px] xl:px-4">
          <div className="space-y-1.5">
            <button
              type="button"
              onClick={resetToFeed}
              className="flex h-11 w-11 items-center justify-center rounded-full hover:bg-white/10"
              title="Pwitter Home"
            >
              <svg viewBox="0 0 24 24" className="h-7 w-7" aria-hidden="true">
                <path
                  d="M5.5 3.5h7.2c3.55 0 6.05 2.15 6.05 5.45 0 3.35-2.5 5.55-6.05 5.55H9.1v6h-3.6V3.5zm3.6 3.1v4.8h3.35c1.65 0 2.65-.9 2.65-2.4s-1-2.4-2.65-2.4H9.1z"
                  fill="#E7E9EA"
                />
                <path
                  d="M19.5 14.5l.85 2.15 2.15.85-2.15.85-.85 2.15-.85-2.15-2.15-.85 2.15-.85.85-2.15z"
                  fill="#1D9BF0"
                />
              </svg>
            </button>

            <button
              type="button"
              onClick={() => {
                onSelectTick("");
                resetToFeed();
              }}
              className={`flex w-full items-center gap-4 rounded-full p-2.5 text-[18px] transition hover:bg-white/10 ${
                currentRoute.kind === "feed" ? "font-bold text-white" : "font-normal text-[#E7E9EA]"
              }`}
            >
              <Home className="h-6 w-6 shrink-0" />
              <span className="hidden xl:inline">Home</span>
            </button>

            <button
              type="button"
              onClick={() => navigateTo({ kind: "explore" })}
              className={`flex w-full items-center gap-4 rounded-full p-2.5 text-[18px] transition hover:bg-white/10 ${
                currentRoute.kind === "explore" ? "font-bold text-white" : "font-normal text-[#E7E9EA]"
              }`}
            >
              <Compass className="h-6 w-6 shrink-0" />
              <span className="hidden xl:inline">Explore</span>
            </button>

            {selectedAccount && (
              <button
                type="button"
                onClick={() =>
                  navigateTo({ kind: "profile", userId: selectedAccount.id })
                }
                className={`flex w-full items-center gap-4 rounded-full p-2.5 text-[18px] transition hover:bg-white/10 ${
                  currentRoute.kind === "profile" &&
                  currentRoute.userId === selectedAccount.id
                    ? "font-bold text-white"
                    : "font-normal text-[#E7E9EA]"
                }`}
              >
                <UserIcon className="h-6 w-6 shrink-0" />
                <span className="hidden xl:inline">Profile</span>
              </button>
            )}

            {/* Compact Cycle Filter */}
            <div className="hidden px-2 pt-2 xl:block">
              <label className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-[#71767B]">
                Cycle Filter
              </label>
              <select
                value={selectedTickId}
                onChange={(e) => onSelectTick(e.target.value)}
                className="w-full rounded-full border border-[#2F3336] bg-[#16181C] px-3 py-1.5 text-xs text-[#E7E9EA] focus:border-[#1D9BF0] focus:outline-none"
              >
                <option value="">All Cycles</option>
                {ticks.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.chapter_num ? `Ch ${t.chapter_num}` : t.tick_type} (Day {t.start_sim_day})
                  </option>
                ))}
              </select>
            </div>

            {/* Big X Post CTA -> Compose Modal */}
            <button
              type="button"
              onClick={() => {
                setQuoteModalTarget(null);
                setModalBody("");
                setComposeModalOpen(true);
              }}
              className="mt-3 flex w-full items-center justify-center rounded-full bg-[#1D9BF0] py-2.5 text-[15px] font-bold text-white shadow-lg transition hover:bg-[#1A8CD8]"
            >
              <Plus className="h-5 w-5 xl:hidden" />
              <span className="hidden xl:inline">Post</span>
            </button>
          </div>

          {/* Bottom-Left Account Switcher Pill */}
          {selectedAccount && (
            <div className="relative">
              {accountMenuOpen && (
                <div className="absolute bottom-14 left-0 z-30 w-64 rounded-2xl border border-[#2F3336] bg-black p-2 shadow-2xl">
                  <div className="px-2.5 py-1.5 text-[11px] font-semibold uppercase tracking-wider text-[#71767B]">
                    Switch Account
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
                        className={`flex w-full items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-xs transition hover:bg-white/10 ${
                          acc.id === selectedAccount.id ? "bg-white/5" : ""
                        }`}
                      >
                        <Avatar
                          handle={acc.handle}
                          displayName={acc.display_name}
                          role={acc.account_role}
                          size="sm"
                        />
                        <div className="min-w-0 flex-1">
                          <div className="truncate font-bold text-[#E7E9EA]">
                            {acc.display_name}
                          </div>
                          <div className="truncate text-[#71767B]">
                            @{acc.handle} ·{" "}
                            {acc.account_role === "human_author" ? "Official" : "Burner"}
                          </div>
                        </div>
                      </button>
                    ))}
                  </div>

                  <div className="mt-2 border-t border-[#2F3336] pt-2">
                    {!showNewBurner ? (
                      <button
                        type="button"
                        onClick={() => setShowNewBurner(true)}
                        className="flex w-full items-center gap-2 rounded-xl px-2.5 py-2 text-xs font-semibold text-[#1D9BF0] hover:bg-white/10"
                      >
                        <UserPlus className="h-4 w-4" />
                        Add Secret Burner
                      </button>
                    ) : (
                      <form onSubmit={handleAddBurner} className="space-y-1.5 p-1">
                        <input
                          type="text"
                          required
                          value={burnerHandle}
                          onChange={(e) => setBurnerHandle(e.target.value)}
                          placeholder="burner_handle"
                          className="w-full rounded-lg border border-[#2F3336] bg-[#16181C] px-2.5 py-1.5 text-xs text-[#E7E9EA]"
                        />
                        <input
                          type="text"
                          value={burnerDisplay}
                          onChange={(e) => setBurnerDisplay(e.target.value)}
                          placeholder="Display name (optional)"
                          className="w-full rounded-lg border border-[#2F3336] bg-[#16181C] px-2.5 py-1.5 text-xs text-[#E7E9EA]"
                        />
                        <div className="flex gap-1.5">
                          <button
                            type="submit"
                            disabled={busy}
                            className="flex-1 rounded-full bg-[#1D9BF0] py-1 text-xs font-bold text-white"
                          >
                            Create
                          </button>
                          <button
                            type="button"
                            onClick={() => setShowNewBurner(false)}
                            className="rounded-full px-2.5 py-1 text-xs text-[#71767B] hover:text-white"
                          >
                            Cancel
                          </button>
                        </div>
                      </form>
                    )}
                  </div>
                </div>
              )}

              <button
                type="button"
                onClick={() => setAccountMenuOpen((prev) => !prev)}
                className="flex w-full items-center justify-between gap-2 rounded-full p-2 transition hover:bg-white/10"
              >
                <div className="flex min-w-0 items-center gap-2.5">
                  <Avatar
                    handle={selectedAccount.handle}
                    displayName={selectedAccount.display_name}
                    role={selectedAccount.account_role}
                    size="sm"
                  />
                  <div className="hidden min-w-0 text-left xl:block">
                    <div className="truncate text-[13px] font-bold text-[#E7E9EA]">
                      {selectedAccount.display_name}
                    </div>
                    <div className="truncate text-[12px] text-[#71767B]">
                      @{selectedAccount.handle}
                    </div>
                  </div>
                </div>
                <MoreHorizontal className="hidden h-4 w-4 shrink-0 text-[#71767B] xl:block" />
              </button>
            </div>
          )}
        </aside>

        {/* Center X Column */}
        <main className="min-h-[calc(100vh-44px)] w-full max-w-[600px] border-x border-[#2F3336]">
          {/* ================= FEED VIEW ================= */}
          {currentRoute.kind === "feed" && (
            <>
              <div className="sticky top-0 z-10 grid grid-cols-2 border-b border-[#2F3336] bg-black/75 backdrop-blur-md">
                {(
                  [
                    { id: "top", label: "For you / Top" },
                    { id: "latest", label: "Latest" },
                  ] as const
                ).map((tab) => {
                  const active = sortMode === tab.id;
                  return (
                    <button
                      key={tab.id}
                      type="button"
                      onClick={() => setSortMode(tab.id)}
                      className="relative flex h-12 items-center justify-center text-[14px] font-semibold transition hover:bg-white/5"
                    >
                      <span className={active ? "text-[#E7E9EA]" : "text-[#71767B]"}>
                        {tab.label}
                      </span>
                      {active && (
                        <span className="absolute bottom-0 h-1 w-16 rounded-full bg-[#1D9BF0]" />
                      )}
                    </button>
                  );
                })}
              </div>

              {(activeFilter || searchQuery.trim()) && (
                <div className="flex items-center justify-between gap-2 border-b border-[#2F3336] bg-[#16181C]/80 px-4 py-2 text-xs">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-[#71767B]">Filtered by:</span>
                    {activeFilter && (
                      <span className="inline-flex items-center gap-1 rounded-full bg-[#1D9BF0]/15 px-2.5 py-0.5 font-semibold text-[#1D9BF0]">
                        {activeFilter.type === "tag"
                          ? `#${activeFilter.value}`
                          : activeFilter.value}
                        <button
                          type="button"
                          onClick={() => setActiveFilter(null)}
                          className="ml-0.5 hover:text-white"
                          aria-label="Clear filter"
                        >
                          <X className="h-3 w-3" />
                        </button>
                      </span>
                    )}
                    {searchQuery.trim() && (
                      <span className="inline-flex items-center gap-1 rounded-full bg-white/10 px-2.5 py-0.5 font-medium text-[#E7E9EA]">
                        &ldquo;{searchQuery.trim()}&rdquo;
                        <button
                          type="button"
                          onClick={() => setSearchQuery("")}
                          className="ml-0.5 text-[#71767B] hover:text-white"
                          aria-label="Clear search"
                        >
                          <X className="h-3 w-3" />
                        </button>
                      </span>
                    )}
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      setActiveFilter(null);
                      setSearchQuery("");
                    }}
                    className="text-[#1D9BF0] hover:underline"
                  >
                    Clear all
                  </button>
                </div>
              )}

              {/* Inline X-Style Composer */}
              {selectedAccount && primarySpace && (
                <form
                  onSubmit={handleInlineFeedPost}
                  className="border-b border-[#2F3336] px-4 py-3"
                >
                  <div className="mb-2 flex items-center justify-between gap-2 md:hidden">
                    <div className="inline-flex items-center gap-1 text-xs text-[#71767B]">
                      <select
                        value={selectedAuthorId}
                        onChange={(e) => setSelectedAuthorId(e.target.value)}
                        className="rounded-full border border-[#2F3336] bg-[#16181C] px-2.5 py-1 text-xs text-[#E7E9EA]"
                      >
                        {humanAccounts.map((acc) => (
                          <option key={acc.id} value={acc.id}>
                            @{acc.handle} (
                            {acc.account_role === "human_author" ? "Author" : "Burner"})
                          </option>
                        ))}
                      </select>
                      <ChevronDown className="h-3 w-3" />
                    </div>
                  </div>

                  <div className="flex gap-3">
                    <Avatar
                      handle={selectedAccount.handle}
                      displayName={selectedAccount.display_name}
                      role={selectedAccount.account_role}
                      size="md"
                    />
                    <div className="min-w-0 flex-1">
                      <textarea
                        value={inlineBody}
                        onChange={(e) => setInlineBody(e.target.value)}
                        disabled={busy}
                        rows={2}
                        placeholder="What is happening?!"
                        className="w-full resize-none bg-transparent text-[17px] text-[#E7E9EA] placeholder-[#71767B] focus:outline-none"
                      />
                      <div className="mt-2 flex flex-wrap items-center justify-between gap-2 border-t border-[#2F3336] pt-2.5">
                        <div className="flex flex-wrap items-center gap-3 text-xs text-[#71767B]">
                          {isOfficialAuthor && (
                            <label className="inline-flex cursor-pointer items-center gap-1.5 text-amber-300">
                              <input
                                type="checkbox"
                                checked={isAuthorPost}
                                onChange={(e) => setIsAuthorPost(e.target.checked)}
                                disabled={busy}
                                className="rounded border-[#2F3336] bg-black"
                              />
                              <Megaphone className="h-3.5 w-3.5" />
                              Official
                            </label>
                          )}
                          <label className="inline-flex cursor-pointer items-center gap-1.5">
                            <input
                              type="checkbox"
                              checked={forceAftermath}
                              onChange={(e) => setForceAftermath(e.target.checked)}
                              disabled={busy}
                              className="rounded border-[#2F3336] bg-black"
                            />
                            Consolidate now
                          </label>
                        </div>

                        <button
                          type="submit"
                          disabled={busy || !inlineBody.trim()}
                          className="rounded-full bg-[#1D9BF0] px-4 py-1.5 text-[14px] font-bold text-white transition hover:bg-[#1A8CD8] disabled:opacity-40"
                        >
                          {busy ? "Posting…" : "Post"}
                        </button>
                      </div>
                    </div>
                  </div>
                </form>
              )}

              {topLevelFeed.length === 0 ? (
                <div className="px-6 py-16 text-center text-sm text-[#71767B]">
                  {activeFilter || searchQuery.trim()
                    ? "No posts match this filter."
                    : "No posts on Pwitter yet. Release a chapter to watch the timeline erupt."}
                </div>
              ) : (
                <div>
                  {topLevelFeed.map((node) => {
                    const eng = engagement.getState(node.id);
                    return (
                      <PwitterPostCard
                        key={node.id}
                        node={node}
                        currentPlatformId={platform.platform_id}
                        supportsQuotes={supportsQuotes}
                        knownFigureIds={knownFigureIds}
                        liked={Boolean(eng.liked)}
                        reposted={Boolean(eng.reposted)}
                        canDelete={Boolean(
                          selectedAccount &&
                            node.author_id === selectedAccount.id &&
                            node.status !== "removed"
                        )}
                        onDelete={(nid) =>
                          selectedAccount && void onDeleteNode(nid, selectedAccount.id)
                        }
                        onOpenPost={(id) => navigateTo({ kind: "post", nodeId: id })}
                        onOpenProfile={(uid) =>
                          navigateTo({ kind: "profile", userId: uid })
                        }
                        onToggleLike={handleToggleLike}
                        onToggleRepost={handleToggleRepost}
                        onOpenQuote={(target) => {
                          setQuoteModalTarget(target);
                          setModalBody("");
                          setComposeModalOpen(true);
                        }}
                        onClickTag={handleClickTag}
                        onClickQuoted={handleClickQuoted}
                      />
                    );
                  })}
                </div>
              )}
            </>
          )}

          {/* ================= EXPLORE VIEW ================= */}
          {currentRoute.kind === "explore" && (
            <div>
              <div className="sticky top-0 z-10 flex items-center gap-3 border-b border-[#2F3336] bg-black/80 px-4 py-3 backdrop-blur-md">
                <button
                  type="button"
                  onClick={goBack}
                  className="rounded-full p-1.5 text-[#E7E9EA] hover:bg-white/10"
                  aria-label="Back"
                >
                  <ArrowLeft className="h-5 w-5" />
                </button>
                <h1 className="text-[19px] font-extrabold text-[#E7E9EA]">Explore</h1>
              </div>

              {/* Trending Memes */}
              <section className="border-b border-[#2F3336] px-4 py-3">
                <h2 className="mb-2 text-[15px] font-extrabold text-[#E7E9EA]">
                  Trending Now
                </h2>
                {memes.length === 0 ? (
                  <p className="text-xs text-[#71767B]">
                    No trending memes yet. Release more chapters to spark trends.
                  </p>
                ) : (
                  <div className="divide-y divide-[#2F3336]">
                    {memes.map((m, idx) => (
                      <button
                        key={m.id}
                        type="button"
                        onClick={() => handleClickMeme(m.phrase)}
                        className="flex w-full items-center justify-between py-2.5 text-left transition hover:bg-white/[0.03]"
                      >
                        <div>
                          <div className="text-[11px] text-[#71767B]">
                            {idx + 1} · Trending in Fandom · Ch {m.origin_chapter}
                          </div>
                          <div className="text-[15px] font-bold text-[#E7E9EA]">
                            {m.phrase}
                          </div>
                        </div>
                        <span className="text-xs text-[#1D9BF0]">View posts →</span>
                      </button>
                    ))}
                  </div>
                )}
              </section>

              {/* Active Fault Lines */}
              {faultLines.length > 0 && (
                <section className="border-b border-[#2F3336] px-4 py-3">
                  <h2 className="mb-2 text-[15px] font-extrabold text-[#E7E9EA]">
                    Active Discourse
                  </h2>
                  <div className="space-y-2">
                    {faultLines.map((fl, i) => (
                      <button
                        key={i}
                        type="button"
                        onClick={() => handleClickMeme(fl.split(/\s+/).slice(0, 3).join(" "))}
                        className="block w-full rounded-xl border border-[#2F3336] bg-[#16181C]/60 px-3 py-2 text-left text-[13px] text-[#D7DADC] transition hover:border-[#1D9BF0]/50"
                      >
                        {fl}
                      </button>
                    ))}
                  </div>
                </section>
              )}

              {/* Top Viral Posts */}
              <section>
                <h2 className="border-b border-[#2F3336] px-4 py-3 text-[15px] font-extrabold text-[#E7E9EA]">
                  Top Viral Posts
                </h2>
                {topViralPosts.map((node) => {
                  const eng = engagement.getState(node.id);
                  return (
                    <PwitterPostCard
                      key={node.id}
                      node={node}
                      currentPlatformId={platform.platform_id}
                      supportsQuotes={supportsQuotes}
                      knownFigureIds={knownFigureIds}
                      liked={Boolean(eng.liked)}
                      reposted={Boolean(eng.reposted)}
                      onOpenPost={(id) => navigateTo({ kind: "post", nodeId: id })}
                      onOpenProfile={(uid) =>
                        navigateTo({ kind: "profile", userId: uid })
                      }
                      onToggleLike={handleToggleLike}
                      onToggleRepost={handleToggleRepost}
                      onOpenQuote={(target) => {
                        setQuoteModalTarget(target);
                        setModalBody("");
                        setComposeModalOpen(true);
                      }}
                      onClickTag={handleClickTag}
                      onClickQuoted={handleClickQuoted}
                    />
                  );
                })}
              </section>
            </div>
          )}

          {/* ================= POST / THREAD DETAIL VIEW ================= */}
          {currentRoute.kind === "post" && (
            <div>
              <div className="sticky top-0 z-10 flex items-center gap-4 border-b border-[#2F3336] bg-black/80 px-4 py-3 backdrop-blur-md">
                <button
                  type="button"
                  onClick={goBack}
                  className="rounded-full p-1.5 text-[#E7E9EA] hover:bg-white/10"
                  aria-label="Back"
                >
                  <ArrowLeft className="h-5 w-5" />
                </button>
                <h1 className="text-[19px] font-extrabold text-[#E7E9EA]">
                  {currentRoute.showQuotes ? "Quotes" : "Post"}
                </h1>
              </div>

              {!focalNode ? (
                <div className="px-6 py-16 text-center text-sm text-[#71767B]">
                  Post not found in current view.
                </div>
              ) : currentRoute.showQuotes ? (
                <div>
                  {focalQuotes.length === 0 ? (
                    <div className="px-6 py-16 text-center text-sm text-[#71767B]">
                      No quote-posts for this post yet.
                    </div>
                  ) : (
                    focalQuotes.map((qnode) => {
                      const eng = engagement.getState(qnode.id);
                      return (
                        <PwitterPostCard
                          key={qnode.id}
                          node={qnode}
                          currentPlatformId={platform.platform_id}
                          supportsQuotes={supportsQuotes}
                          knownFigureIds={knownFigureIds}
                          liked={Boolean(eng.liked)}
                          reposted={Boolean(eng.reposted)}
                          onOpenPost={(id) => navigateTo({ kind: "post", nodeId: id })}
                          onOpenProfile={(uid) =>
                            navigateTo({ kind: "profile", userId: uid })
                          }
                          onToggleLike={handleToggleLike}
                          onToggleRepost={handleToggleRepost}
                          onOpenQuote={(target) => {
                            setQuoteModalTarget(target);
                            setModalBody("");
                            setComposeModalOpen(true);
                          }}
                          onClickTag={handleClickTag}
                          onClickQuoted={handleClickQuoted}
                        />
                      );
                    })
                  )}
                </div>
              ) : (
                <>
                  {/* Ancestor Chain with Continuous Vertical Spine */}
                  {ancestors.map((anc) => {
                    const eng = engagement.getState(anc.id);
                    return (
                      <PwitterPostCard
                        key={anc.id}
                        node={anc}
                        currentPlatformId={platform.platform_id}
                        supportsQuotes={supportsQuotes}
                        knownFigureIds={knownFigureIds}
                        liked={Boolean(eng.liked)}
                        reposted={Boolean(eng.reposted)}
                        showConnectorBelow
                        compact
                        onOpenPost={(id) => navigateTo({ kind: "post", nodeId: id })}
                        onOpenProfile={(uid) =>
                          navigateTo({ kind: "profile", userId: uid })
                        }
                        onToggleLike={handleToggleLike}
                        onToggleRepost={handleToggleRepost}
                        onOpenQuote={(target) => {
                          setQuoteModalTarget(target);
                          setModalBody("");
                          setComposeModalOpen(true);
                        }}
                        onClickTag={handleClickTag}
                        onClickQuoted={handleClickQuoted}
                      />
                    );
                  })}

                  {/* Focal Post (Expanded Detail View) */}
                  {(() => {
                    const focalEng = engagement.getState(focalNode.id);
                    const canQuote = supportsQuotes && focalNode.status !== "removed";
                    const quotesTotal = Math.max(
                      focalNode.metrics.quotes_count ?? 0,
                      focalQuotes.length
                    );
                    return (
                      <article className="border-b border-[#2F3336] px-4 py-4">
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex items-center gap-3">
                            <button
                              type="button"
                              onClick={() =>
                                navigateTo({ kind: "profile", userId: focalNode.author_id })
                              }
                            >
                              <Avatar
                                handle={focalNode.author_handle}
                                displayName={focalNode.author_display_name}
                                role={focalNode.author_role}
                                size="md"
                              />
                            </button>
                            <div>
                              <div className="flex items-center gap-1.5">
                                <button
                                  type="button"
                                  onClick={() =>
                                    navigateTo({
                                      kind: "profile",
                                      userId: focalNode.author_id,
                                    })
                                  }
                                  className="text-[15px] font-bold text-[#E7E9EA] hover:underline"
                                >
                                  {focalNode.author_display_name}
                                </button>
                                <AuthorBadges
                                  role={focalNode.author_role}
                                  nodeType={focalNode.node_type}
                                  userId={focalNode.author_id}
                                  knownFigureIds={knownFigureIds}
                                />
                              </div>
                              <button
                                type="button"
                                onClick={() =>
                                  navigateTo({
                                    kind: "profile",
                                    userId: focalNode.author_id,
                                  })
                                }
                                className="text-[14px] text-[#71767B] hover:underline"
                              >
                                @{focalNode.author_handle}
                              </button>
                            </div>
                          </div>
                          <StatusPill status={focalNode.status} />
                        </div>

                        <p
                          className={`mt-3 whitespace-pre-wrap text-[18px] leading-[1.45] ${
                            focalNode.status === "removed"
                              ? "italic text-[#71767B]"
                              : "text-[#E7E9EA]"
                          }`}
                        >
                          {focalNode.payload.body}
                        </p>

                        {focalNode.payload.media_desc &&
                          (focalNode.node_type === "fanwork" ? (
                            <div className="mt-3 overflow-hidden rounded-2xl border border-[#2F3336] bg-[#16181C]">
                              <div className="flex items-center gap-2 bg-gradient-to-r from-fuchsia-600/25 via-indigo-600/20 to-sky-600/20 px-3.5 py-2 text-xs font-semibold text-fuchsia-200">
                                <Image className="h-4 w-4 text-fuchsia-300" />
                                <span>Fanwork Attachment</span>
                              </div>
                              <p className="px-3.5 py-2.5 text-[14px] leading-relaxed text-[#D7DADC]">
                                {focalNode.payload.media_desc}
                              </p>
                            </div>
                          ) : (
                            <div className="mt-3 overflow-hidden rounded-2xl border border-[#2F3336] bg-[#16181C]/90 px-3.5 py-2.5">
                              <div className="mb-1 flex items-center gap-1.5 text-[11px] font-medium text-[#71767B]">
                                <Image className="h-3.5 w-3.5" />
                                <span>Attached Media</span>
                              </div>
                              <p className="text-[14px] leading-relaxed text-[#B8BEC2]">
                                {focalNode.payload.media_desc}
                              </p>
                            </div>
                          ))}

                        {focalNode.quoted_node && (
                          <div
                            onClick={() => handleClickQuoted(focalNode.quoted_node!)}
                            className="mt-3 cursor-pointer rounded-2xl border border-[#2F3336] p-3.5 text-[14px] transition hover:border-[#4B5056] hover:bg-white/[0.03]"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div className="flex items-center gap-1.5">
                                <Avatar
                                  handle={focalNode.quoted_node.author_handle}
                                  displayName={focalNode.quoted_node.author_display_name}
                                  size="xs"
                                />
                                <span className="font-bold text-[#E7E9EA]">
                                  {focalNode.quoted_node.author_display_name}
                                </span>
                                <span className="text-[#71767B]">
                                  @{focalNode.quoted_node.author_handle}
                                </span>
                              </div>
                              {focalNode.quoted_node.platform_id !== platform.platform_id && (
                                <span className="inline-flex items-center gap-1 rounded-full bg-[#1D9BF0]/15 px-2 py-0.5 text-[11px] font-semibold text-[#1D9BF0]">
                                  <ExternalLink className="h-3 w-3" />
                                  from {focalNode.quoted_node.platform_id}
                                </span>
                              )}
                            </div>
                            {focalNode.quoted_node.title && (
                              <div className="mt-1.5 font-semibold text-[#E7E9EA]">
                                {focalNode.quoted_node.title}
                              </div>
                            )}
                            <p className="mt-1 whitespace-pre-wrap text-[#D7DADC]">
                              {focalNode.quoted_node.body}
                            </p>
                          </div>
                        )}

                        {(() => {
                          const visibleTags = getVisiblePwitterTags(focalNode);
                          if (visibleTags.length === 0) return null;
                          return (
                            <div className="mt-2.5 flex flex-wrap gap-2">
                              {visibleTags.map((tag) => (
                                <button
                                  key={tag}
                                  type="button"
                                  onClick={() => handleClickTag(tag)}
                                  className="text-[13px] text-[#71767B] hover:text-[#1D9BF0] hover:underline"
                                >
                                  #{tag}
                                </button>
                              ))}
                            </div>
                          );
                        })()}

                        <div className="mt-3 text-[14px] text-[#71767B]">
                          {focalNode.sim_timestamp} ·{" "}
                          <span className="font-semibold text-[#E7E9EA]">
                            {focalNode.metrics.views.toLocaleString()}
                          </span>{" "}
                          Views
                        </div>

                        {/* Explicit Clickable Stats Row */}
                        <div className="mt-3 flex flex-wrap items-center gap-5 border-y border-[#2F3336] py-3 text-[14px] text-[#71767B]">
                          <span>
                            <strong className="text-[#E7E9EA]">
                              {focalNode.metrics.reposts ?? 0}
                            </strong>{" "}
                            Reposts
                          </span>
                          <button
                            type="button"
                            onClick={() =>
                              navigateTo({
                                kind: "post",
                                nodeId: focalNode.id,
                                showQuotes: true,
                              })
                            }
                            className="hover:underline"
                          >
                            <strong className="text-[#E7E9EA]">{quotesTotal}</strong> Quotes
                          </button>
                          <span>
                            <strong className="text-[#E7E9EA]">
                              {focalNode.metrics.likes}
                            </strong>{" "}
                            Likes
                          </span>
                          <span>
                            <strong className="text-[#E7E9EA]">
                              {focalNode.metrics.replies_count}
                            </strong>{" "}
                            Replies
                          </span>
                        </div>

                        {/* Focal Action Bar */}
                        <div className="mt-2 flex items-center justify-around py-1 text-[#71767B]">
                          <button
                            type="button"
                            onClick={() => replyInputRef.current?.focus()}
                            className="rounded-full p-2 transition hover:bg-[#1D9BF0]/10 hover:text-[#1D9BF0]"
                            title="Reply"
                          >
                            <MessageCircle className="h-5 w-5" />
                          </button>
                          <button
                            type="button"
                            onClick={() => handleToggleRepost(focalNode)}
                            className={`rounded-full p-2 transition hover:bg-emerald-500/10 ${
                              focalEng.reposted
                                ? "text-emerald-400"
                                : "hover:text-emerald-400"
                            }`}
                            title="Repost"
                          >
                            <Repeat2 className="h-5 w-5" />
                          </button>
                          <button
                            type="button"
                            disabled={!canQuote}
                            onClick={() => {
                              setQuoteModalTarget(focalNode);
                              setModalBody("");
                              setComposeModalOpen(true);
                            }}
                            className="rounded-full p-2 transition hover:bg-[#1D9BF0]/10 hover:text-[#1D9BF0] disabled:opacity-40"
                            title="Quote"
                          >
                            <Quote className="h-5 w-5" />
                          </button>
                          <button
                            type="button"
                            onClick={() => handleToggleLike(focalNode)}
                            className={`rounded-full p-2 transition hover:bg-pink-500/10 ${
                              focalEng.liked ? "text-pink-500" : "hover:text-pink-500"
                            }`}
                            title="Like"
                          >
                            <Heart
                              className={`h-5 w-5 ${focalEng.liked ? "fill-pink-500" : ""}`}
                            />
                          </button>
                        </div>
                      </article>
                    );
                  })()}

                  {/* Inline "Post your reply" Composer */}
                  {selectedAccount && focalNode.status === "active" && (
                    <form
                      onSubmit={(e) => handlePostDetailReply(e, focalNode)}
                      className="border-b border-[#2F3336] px-4 py-3"
                    >
                      <div className="mb-1.5 text-xs text-[#71767B]">
                        Replying to{" "}
                        <span className="text-[#1D9BF0]">@{focalNode.author_handle}</span>{" "}
                        as <strong className="text-[#E7E9EA]">@{selectedAccount.handle}</strong>
                      </div>
                      <div className="flex gap-3">
                        <Avatar
                          handle={selectedAccount.handle}
                          displayName={selectedAccount.display_name}
                          role={selectedAccount.account_role}
                          size="md"
                        />
                        <div className="min-w-0 flex-1">
                          <textarea
                            ref={replyInputRef}
                            value={replyBody}
                            onChange={(e) => setReplyBody(e.target.value)}
                            disabled={busy}
                            rows={2}
                            placeholder="Post your reply"
                            className="w-full resize-none bg-transparent text-[16px] text-[#E7E9EA] placeholder-[#71767B] focus:outline-none"
                          />
                          <div className="mt-2 flex items-center justify-between">
                            <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs text-[#71767B]">
                              <input
                                type="checkbox"
                                checked={replyForceAftermath}
                                onChange={(e) => setReplyForceAftermath(e.target.checked)}
                                disabled={busy}
                                className="rounded border-[#2F3336] bg-black"
                              />
                              Consolidate now
                            </label>
                            <button
                              type="submit"
                              disabled={busy || !replyBody.trim()}
                              className="rounded-full bg-[#1D9BF0] px-4 py-1.5 text-[14px] font-bold text-white hover:bg-[#1A8CD8] disabled:opacity-40"
                            >
                              {busy ? "Replying…" : "Reply"}
                            </button>
                          </div>
                        </div>
                      </div>
                    </form>
                  )}

                  {/* Replies List with Vertical Connectors for Sub-Replies */}
                  {focalReplies.length === 0 ? (
                    <div className="px-6 py-10 text-center text-sm text-[#71767B]">
                      No replies yet. Start the conversation above.
                    </div>
                  ) : (
                    <div>
                      {focalReplies.map((reply) => {
                        const eng = engagement.getState(reply.id);
                        const subReplies = childrenByParent.get(reply.id) ?? [];
                        const firstSub = subReplies[0] ?? null;
                        const firstSubEng = firstSub
                          ? engagement.getState(firstSub.id)
                          : {};
                        return (
                          <div key={reply.id}>
                            <PwitterPostCard
                              node={reply}
                              currentPlatformId={platform.platform_id}
                              supportsQuotes={supportsQuotes}
                              knownFigureIds={knownFigureIds}
                              liked={Boolean(eng.liked)}
                              reposted={Boolean(eng.reposted)}
                              showConnectorBelow={Boolean(firstSub)}
                              onOpenPost={(id) => navigateTo({ kind: "post", nodeId: id })}
                              onOpenProfile={(uid) =>
                                navigateTo({ kind: "profile", userId: uid })
                              }
                              onToggleLike={handleToggleLike}
                              onToggleRepost={handleToggleRepost}
                              onOpenQuote={(target) => {
                                setQuoteModalTarget(target);
                                setModalBody("");
                                setComposeModalOpen(true);
                              }}
                              onClickTag={handleClickTag}
                              onClickQuoted={handleClickQuoted}
                            />
                            {firstSub && (
                              <div className="bg-white/[0.015]">
                                <PwitterPostCard
                                  node={firstSub}
                                  currentPlatformId={platform.platform_id}
                                  supportsQuotes={supportsQuotes}
                                  knownFigureIds={knownFigureIds}
                                  liked={Boolean(firstSubEng.liked)}
                                  reposted={Boolean(firstSubEng.reposted)}
                                  compact
                                  onOpenPost={(id) =>
                                    navigateTo({ kind: "post", nodeId: id })
                                  }
                                  onOpenProfile={(uid) =>
                                    navigateTo({ kind: "profile", userId: uid })
                                  }
                                  onToggleLike={handleToggleLike}
                                  onToggleRepost={handleToggleRepost}
                                  onOpenQuote={(target) => {
                                    setQuoteModalTarget(target);
                                    setModalBody("");
                                    setComposeModalOpen(true);
                                  }}
                                  onClickTag={handleClickTag}
                                  onClickQuoted={handleClickQuoted}
                                />
                                {subReplies.length > 1 && (
                                  <button
                                    type="button"
                                    onClick={() =>
                                      navigateTo({ kind: "post", nodeId: reply.id })
                                    }
                                    className="w-full border-b border-[#2F3336] px-16 py-2 text-left text-xs font-medium text-[#1D9BF0] hover:bg-white/[0.03]"
                                  >
                                    Show {subReplies.length - 1} more repl
                                    {subReplies.length - 1 === 1 ? "y" : "ies"}
                                  </button>
                                )}
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  )}
                </>
              )}
            </div>
          )}

          {/* ================= 100% IN-UNIVERSE X PROFILE PAGE ================= */}
          {currentRoute.kind === "profile" && (
            <div>
              <div className="sticky top-0 z-10 flex items-center gap-4 border-b border-[#2F3336] bg-black/80 px-4 py-2.5 backdrop-blur-md">
                <button
                  type="button"
                  onClick={goBack}
                  className="rounded-full p-1.5 text-[#E7E9EA] hover:bg-white/10"
                  aria-label="Back"
                >
                  <ArrowLeft className="h-5 w-5" />
                </button>
                <div className="min-w-0">
                  <div className="flex items-center gap-1.5">
                    <h1 className="truncate text-[18px] font-extrabold text-[#E7E9EA]">
                      {profileData?.user.display_name ?? "Profile"}
                    </h1>
                    {profileData && (
                      <AuthorBadges
                        role={profileData.user.account_role}
                        userId={profileData.user.id}
                        knownFigureIds={knownFigureIds}
                      />
                    )}
                  </div>
                  <div className="text-xs text-[#71767B]">
                    {profileData ? `${profileData.nodes.length} posts` : "Loading…"}
                  </div>
                </div>
              </div>

              {profileLoading && !profileData ? (
                <div className="px-6 py-16 text-center text-sm text-[#71767B]">
                  Loading profile…
                </div>
              ) : !profileData ? (
                <div className="px-6 py-16 text-center text-sm text-[#71767B]">
                  Account not found.
                </div>
              ) : (
                (() => {
                  const u = profileData.user;
                  const counts = deriveFollowerCounts(
                    u,
                    profileData.stats.total_likes_received
                  );
                  const kfNote = knownFigureNoteById.get(u.id);
                  return (
                    <>
                      <CoverBanner
                        seed={u.handle}
                        role={u.account_role}
                        className="h-36 sm:h-44"
                      />
                      <div className="px-4 pb-3">
                        <div className="relative z-10 -mt-12 flex items-end justify-between">
                          <Avatar
                            handle={u.handle}
                            displayName={u.display_name}
                            role={u.account_role}
                            size="xl"
                            className="relative z-10 bg-black ring-4 ring-black"
                          />
                        </div>

                        <div className="mt-3">
                          <div className="flex items-center gap-1.5">
                            <h2 className="text-[20px] font-extrabold text-[#E7E9EA]">
                              {u.display_name}
                            </h2>
                            <AuthorBadges
                              role={u.account_role}
                              userId={u.id}
                              knownFigureIds={knownFigureIds}
                            />
                          </div>
                          <div className="text-[14px] text-[#71767B]">@{u.handle}</div>
                        </div>

                        {u.account_role === "human_author" ? (
                          <p className="mt-2.5 text-[14px] text-[#E7E9EA]">
                            Official creator of {project.title}.
                          </p>
                        ) : kfNote ? (
                          <p className="mt-2.5 text-[14px] text-[#D7DADC]">{kfNote}</p>
                        ) : null}

                        <div className="mt-2.5 flex flex-wrap items-center gap-4 text-[13px] text-[#71767B]">
                          <span className="inline-flex items-center gap-1">
                            <Calendar className="h-3.5 w-3.5" />
                            Joined Day {u.joined_sim_day}
                          </span>
                        </div>

                        <div className="mt-2.5 flex items-center gap-5 text-[14px]">
                          <span>
                            <strong className="text-[#E7E9EA]">
                              {counts.following.toLocaleString()}
                            </strong>{" "}
                            <span className="text-[#71767B]">Following</span>
                          </span>
                          <span>
                            <strong className="text-[#E7E9EA]">
                              {counts.followers.toLocaleString()}
                            </strong>{" "}
                            <span className="text-[#71767B]">Followers</span>
                          </span>
                        </div>
                      </div>

                      {/* Profile Tabs: Posts | Replies | Media (+ Likes for own profile) */}
                      <div
                        className={`grid border-b border-[#2F3336] ${
                          isOwnProfile ? "grid-cols-4" : "grid-cols-3"
                        }`}
                      >
                        {(
                          [
                            { id: "posts", label: "Posts" },
                            { id: "replies", label: "Replies" },
                            { id: "media", label: "Media" },
                            ...(isOwnProfile
                              ? ([{ id: "likes", label: "Likes" }] as const)
                              : []),
                          ] as const
                        ).map((tab) => {
                          const active = profileTab === tab.id;
                          return (
                            <button
                              key={tab.id}
                              type="button"
                              onClick={() => setProfileTab(tab.id)}
                              className="relative flex h-12 items-center justify-center text-[14px] font-semibold transition hover:bg-white/5"
                            >
                              <span
                                className={active ? "text-[#E7E9EA]" : "text-[#71767B]"}
                              >
                                {tab.label}
                              </span>
                              {active && (
                                <span className="absolute bottom-0 h-1 w-14 rounded-full bg-[#1D9BF0]" />
                              )}
                            </button>
                          );
                        })}
                      </div>

                      {profileFilteredNodes.length === 0 ? (
                        <div className="px-6 py-12 text-center text-sm text-[#71767B]">
                          No {profileTab} yet.
                        </div>
                      ) : (
                        profileFilteredNodes.map((node) => {
                          const eng = engagement.getState(node.id);
                          return (
                            <PwitterPostCard
                              key={node.id}
                              node={node}
                              currentPlatformId={platform.platform_id}
                              supportsQuotes={supportsQuotes}
                              knownFigureIds={knownFigureIds}
                              liked={Boolean(eng.liked)}
                              reposted={Boolean(eng.reposted)}
                              onOpenPost={(id) =>
                                navigateTo({ kind: "post", nodeId: id })
                              }
                              onOpenProfile={(uid) =>
                                navigateTo({ kind: "profile", userId: uid })
                              }
                              onToggleLike={handleToggleLike}
                              onToggleRepost={handleToggleRepost}
                              onOpenQuote={(target) => {
                                setQuoteModalTarget(target);
                                setModalBody("");
                                setComposeModalOpen(true);
                              }}
                              onClickTag={handleClickTag}
                              onClickQuoted={handleClickQuoted}
                            />
                          );
                        })
                      )}
                    </>
                  );
                })()
              )}
            </div>
          )}
        </main>

        {/* Right X Sidebar: Search, "What's happening" & "Who to follow" */}
        <aside className="sticky top-0 hidden h-[calc(100vh-44px)] w-[330px] shrink-0 space-y-4 overflow-y-auto px-5 py-3 lg:block">
          {/* Real Search Pwitter Input */}
          <div className="relative">
            <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-[#71767B]" />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => {
                setSearchQuery(e.target.value);
                if (currentRoute.kind !== "feed") {
                  navigateTo({ kind: "feed" });
                }
              }}
              placeholder="Search Pwitter"
              className="w-full rounded-full border border-transparent bg-[#202327] py-2.5 pl-10 pr-8 text-[14px] text-[#E7E9EA] placeholder-[#71767B] focus:border-[#1D9BF0] focus:bg-black focus:outline-none"
            />
            {searchQuery && (
              <button
                type="button"
                onClick={() => setSearchQuery("")}
                className="absolute right-3 top-1/2 -translate-y-1/2 rounded-full bg-[#1D9BF0] p-0.5 text-black"
                aria-label="Clear search"
              >
                <X className="h-3 w-3" />
              </button>
            )}
          </div>

          <section className="rounded-2xl border border-[#2F3336] bg-[#16181C] p-4">
            <h2 className="text-[17px] font-extrabold text-[#E7E9EA]">
              What&apos;s happening
            </h2>
            {memes.length === 0 && faultLines.length === 0 ? (
              <p className="mt-2 text-xs text-[#71767B]">
                Trends will emerge after the first chapter drops.
              </p>
            ) : (
              <div className="mt-3 space-y-3">
                {memes.slice(0, 4).map((m) => (
                  <button
                    key={m.id}
                    type="button"
                    onClick={() => handleClickMeme(m.phrase)}
                    className="block w-full text-left transition hover:opacity-80"
                  >
                    <div className="text-[11px] text-[#71767B]">
                      Trending in Fandom · Ch {m.origin_chapter}
                    </div>
                    <div className="text-[14px] font-bold text-[#E7E9EA]">
                      {m.phrase}
                    </div>
                  </button>
                ))}
                {faultLines.slice(0, 2).map((fl, i) => (
                  <button
                    key={i}
                    type="button"
                    onClick={() =>
                      handleClickMeme(fl.split(/\s+/).slice(0, 3).join(" "))
                    }
                    className="block w-full text-left transition hover:opacity-80"
                  >
                    <div className="text-[11px] text-[#71767B]">Active Discourse</div>
                    <div className="text-[13px] font-semibold text-[#D7DADC]">{fl}</div>
                  </button>
                ))}
              </div>
            )}
          </section>

          <section className="rounded-2xl border border-[#2F3336] bg-[#16181C] p-4">
            <h2 className="text-[17px] font-extrabold text-[#E7E9EA]">Who to follow</h2>
            {whoToFollow.length === 0 ? (
              <p className="mt-2 text-xs text-[#71767B]">
                Notable community voices will appear here.
              </p>
            ) : (
              <div className="mt-3 space-y-3">
                {whoToFollow.map((acc) => (
                  <button
                    key={acc.id}
                    type="button"
                    onClick={() => navigateTo({ kind: "profile", userId: acc.id })}
                    className="flex w-full items-center gap-2.5 text-left transition hover:opacity-85"
                  >
                    <Avatar
                      handle={acc.handle}
                      displayName={acc.displayName}
                      size="sm"
                    />
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1">
                        <span className="truncate text-[13px] font-bold text-[#E7E9EA] hover:underline">
                          {acc.displayName}
                        </span>
                        {acc.verified && (
                          <BadgeCheck className="h-3.5 w-3.5 shrink-0 text-[#1D9BF0]" />
                        )}
                      </div>
                      <div className="truncate text-[12px] text-[#71767B]">
                        @{acc.handle}
                      </div>
                      {acc.note && (
                        <div className="truncate text-[11px] text-[#71767B]">
                          {acc.note}
                        </div>
                      )}
                    </div>
                  </button>
                ))}
              </div>
            )}
          </section>
        </aside>
      </div>

      {/* Real X Compose Modal / Quote-Post Modal */}
      {composeModalOpen && selectedAccount && primarySpace && (
        <div
          className="fixed inset-0 z-50 flex items-start justify-center bg-sky-950/35 px-4 pt-16 backdrop-blur-sm"
          onClick={() => {
            setComposeModalOpen(false);
            setQuoteModalTarget(null);
          }}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-[560px] rounded-2xl border border-[#2F3336] bg-black p-4 shadow-2xl"
          >
            <div className="mb-3 flex items-center justify-between">
              <button
                type="button"
                onClick={() => {
                  setComposeModalOpen(false);
                  setQuoteModalTarget(null);
                }}
                className="rounded-full p-1.5 text-[#E7E9EA] hover:bg-white/10"
                aria-label="Close compose modal"
              >
                <X className="h-5 w-5" />
              </button>
              <span className="text-xs font-semibold text-[#71767B]">
                Posting as <strong className="text-[#E7E9EA]">@{selectedAccount.handle}</strong>
              </span>
            </div>

            <form onSubmit={handleModalSubmit}>
              <div className="flex gap-3">
                <Avatar
                  handle={selectedAccount.handle}
                  displayName={selectedAccount.display_name}
                  role={selectedAccount.account_role}
                  size="md"
                />
                <div className="min-w-0 flex-1">
                  <textarea
                    autoFocus
                    value={modalBody}
                    onChange={(e) => setModalBody(e.target.value)}
                    disabled={busy}
                    rows={3}
                    placeholder={
                      quoteModalTarget ? "Add a comment…" : "What is happening?!"
                    }
                    className="w-full resize-none bg-transparent text-[17px] text-[#E7E9EA] placeholder-[#71767B] focus:outline-none"
                  />

                  {quoteModalTarget && (
                    <div className="mt-2 rounded-2xl border border-[#2F3336] p-3 text-[13px]">
                      <div className="flex items-center gap-1.5">
                        <Avatar
                          handle={quoteModalTarget.author_handle}
                          displayName={quoteModalTarget.author_display_name}
                          role={quoteModalTarget.author_role}
                          size="xs"
                        />
                        <span className="font-bold text-[#E7E9EA]">
                          {quoteModalTarget.author_display_name}
                        </span>
                        <span className="text-[#71767B]">
                          @{quoteModalTarget.author_handle}
                        </span>
                      </div>
                      <p className="mt-1 whitespace-pre-wrap text-[#D7DADC]">
                        {quoteModalTarget.payload.body}
                      </p>
                    </div>
                  )}

                  <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-[#2F3336] pt-3">
                    <div className="flex flex-wrap items-center gap-3 text-xs text-[#71767B]">
                      {isOfficialAuthor && !quoteModalTarget && (
                        <label className="inline-flex cursor-pointer items-center gap-1.5 text-amber-300">
                          <input
                            type="checkbox"
                            checked={modalIsAuthorPost}
                            onChange={(e) => setModalIsAuthorPost(e.target.checked)}
                            disabled={busy}
                            className="rounded border-[#2F3336] bg-black"
                          />
                          <Megaphone className="h-3.5 w-3.5" />
                          Official
                        </label>
                      )}
                      <label className="inline-flex cursor-pointer items-center gap-1.5">
                        <input
                          type="checkbox"
                          checked={modalForceAftermath}
                          onChange={(e) => setModalForceAftermath(e.target.checked)}
                          disabled={busy}
                          className="rounded border-[#2F3336] bg-black"
                        />
                        Consolidate now
                      </label>
                    </div>

                    <button
                      type="submit"
                      disabled={busy || !modalBody.trim()}
                      className="rounded-full bg-[#1D9BF0] px-5 py-1.5 text-[14px] font-bold text-white hover:bg-[#1A8CD8] disabled:opacity-40"
                    >
                      {busy ? "Posting…" : quoteModalTarget ? "Quote" : "Post"}
                    </button>
                  </div>
                </div>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
