import { useEffect, useMemo, useState } from "react";
import {
  ArrowBigDown,
  ArrowBigUp,
  BadgeCheck,
  Ban,
  ChevronDown,
  ChevronRight,
  ExternalLink,
  Image,
  Lock,
  MessageSquare,
  Pin,
  Reply,
  ShieldAlert,
} from "lucide-react";
import type { FeedNode } from "../api/client";
import { HumanComposer } from "../components/HumanComposer";
import type { PlatformViewProps } from "./types";

function OfficialAuthorBadge({ node }: { node: FeedNode }) {
  if (node.author_role !== "human_author" && node.node_type !== "author_post") {
    return null;
  }
  return (
    <span className="inline-flex items-center gap-1 rounded bg-indigo-950/90 px-1.5 py-0.5 text-[10px] font-semibold text-indigo-300 ring-1 ring-indigo-500/40">
      <BadgeCheck className="h-3 w-3" />
      Official Author
    </span>
  );
}

function netScore(node: FeedNode): number {
  return node.metrics.likes - (node.metrics.dislikes ?? 0);
}

function scoreColor(score: number): string {
  if (score > 0) return "text-emerald-400";
  if (score < 0) return "text-rose-400";
  return "text-slate-400";
}

function StatusBadge({ status }: { status: FeedNode["status"] }) {
  if (status === "active") return null;
  if (status === "locked") {
    return (
      <span className="inline-flex items-center gap-1 rounded bg-amber-950/80 px-1.5 py-0.5 text-[10px] font-medium text-amber-300">
        <Lock className="h-2.5 w-2.5" />
        locked
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 rounded bg-rose-950/80 px-1.5 py-0.5 text-[10px] font-medium text-rose-300">
      <Ban className="h-2.5 w-2.5" />
      removed
    </span>
  );
}

function CommentBranch({
  node,
  childrenByParent,
  depth,
  rootLocked,
  onReply,
}: {
  node: FeedNode;
  childrenByParent: Map<string, FeedNode[]>;
  depth: number;
  rootLocked: boolean;
  onReply: (target: FeedNode) => void;
}) {
  const [collapsed, setCollapsed] = useState(false);
  const children = childrenByParent.get(node.id) ?? [];
  const score = netScore(node);
  const isModNotice = node.node_type === "mod_notice";

  return (
    <div className={depth > 0 ? "mt-2 border-l-2 border-slate-800 pl-3" : "mt-2"}>
      <div
        className={`rounded-lg p-2.5 text-xs ${
          isModNotice
            ? "border border-amber-500/40 bg-amber-950/25"
            : "bg-slate-950/70"
        }`}
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => setCollapsed((prev) => !prev)}
              className="text-slate-500 hover:text-slate-300"
              aria-label={collapsed ? "Expand branch" : "Collapse branch"}
            >
              {collapsed ? (
                <ChevronRight className="h-3.5 w-3.5" />
              ) : (
                <ChevronDown className="h-3.5 w-3.5" />
              )}
            </button>
            {isModNotice && (
              <span className="inline-flex items-center gap-1 rounded bg-amber-900/60 px-1.5 py-0.5 text-[10px] font-semibold text-amber-200">
                <ShieldAlert className="h-3 w-3" />
                Mod Notice
              </span>
            )}
            <span className="font-semibold text-slate-200">@{node.author_handle}</span>
            <OfficialAuthorBadge node={node} />
            <span className="text-[11px] text-slate-500">{node.sim_timestamp}</span>
            <span
              className={`font-semibold ${scoreColor(score)}`}
              title={`+${node.metrics.likes} / -${node.metrics.dislikes ?? 0}`}
            >
              {score >= 0 ? `+${score}` : score}
            </span>
          </div>
          <div className="flex items-center gap-2">
            <StatusBadge status={node.status} />
            {!rootLocked && node.status === "active" && !isModNotice && (
              <button
                type="button"
                onClick={() => onReply(node)}
                className="inline-flex items-center gap-1 text-[11px] text-slate-400 hover:text-indigo-300"
              >
                <Reply className="h-3 w-3" />
                Reply
              </button>
            )}
          </div>
        </div>

        {!collapsed && (
          <>
            <p
              className={`mt-1.5 whitespace-pre-wrap leading-relaxed ${
                node.status === "removed"
                  ? "italic text-slate-500"
                  : isModNotice
                    ? "text-amber-100/90"
                    : "text-slate-300"
              }`}
            >
              {node.payload.body}
            </p>
            {children.map((child) => (
              <CommentBranch
                key={child.id}
                node={child}
                childrenByParent={childrenByParent}
                depth={depth + 1}
                rootLocked={rootLocked}
                onReply={onReply}
              />
            ))}
          </>
        )}
      </div>
    </div>
  );
}

function VedditThreadCard({
  thread,
  childrenByParent,
  currentPlatformId,
  onReply,
}: {
  thread: FeedNode;
  childrenByParent: Map<string, FeedNode[]>;
  currentPlatformId: string;
  onReply: (target: FeedNode) => void;
}) {
  const [expanded, setExpanded] = useState(thread.payload.is_megathread);
  const directChildren = childrenByParent.get(thread.id) ?? [];
  const score = netScore(thread);
  const rootLocked = thread.status === "locked";

  return (
    <article
      className={`rounded-xl border p-4 ${
        thread.payload.is_megathread
          ? "border-emerald-500/40 bg-emerald-950/15"
          : "border-slate-800 bg-slate-900/70"
      }`}
    >
      <div className="flex gap-3">
        {/* Net score vote rail */}
        <div
          className="flex w-11 shrink-0 flex-col items-center rounded-lg bg-slate-950/70 py-2 text-xs"
          title={`Upvotes: ${thread.metrics.likes}, Downvotes: ${thread.metrics.dislikes ?? 0}`}
        >
          <ArrowBigUp className="h-4 w-4 text-slate-500" />
          <span className={`font-bold ${scoreColor(score)}`}>{score}</span>
          <ArrowBigDown className="h-4 w-4 text-slate-500" />
        </div>

        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2 text-[11px] text-slate-400">
            {thread.payload.is_megathread && (
              <span className="inline-flex items-center gap-1 rounded bg-emerald-900/60 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-300">
                <Pin className="h-2.5 w-2.5" />
                Pinned Megathread
              </span>
            )}
            <span>Posted by @{thread.author_handle}</span>
            <OfficialAuthorBadge node={thread} />
            <span>· {thread.sim_timestamp}</span>
            <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] uppercase text-slate-400">
              {thread.node_type}
            </span>
            <StatusBadge status={thread.status} />
          </div>

          {thread.payload.title && (
            <h3 className="mt-1 text-base font-semibold text-slate-100">
              {thread.payload.title}
            </h3>
          )}

          <p
            className={`mt-1.5 whitespace-pre-wrap text-sm leading-relaxed ${
              thread.status === "removed" ? "italic text-slate-500" : "text-slate-300"
            }`}
          >
            {thread.payload.body}
          </p>

          {thread.node_type === "fanwork" && thread.payload.media_desc && (
            <div className="mt-2.5 rounded-lg border border-fuchsia-500/30 bg-fuchsia-950/20 p-3 text-xs text-fuchsia-200">
              <div className="mb-1 flex items-center gap-1.5 font-semibold text-fuchsia-300">
                <Image className="h-3.5 w-3.5" />
                Fanwork Concept
              </div>
              <p>{thread.payload.media_desc}</p>
            </div>
          )}

          {thread.quoted_node && (
            <div className="mt-2.5 rounded-lg border border-slate-700/80 bg-slate-950/80 p-3 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-medium text-slate-300">
                  {thread.quoted_node.author_display_name}{" "}
                  <span className="text-slate-500">
                    @{thread.quoted_node.author_handle}
                  </span>
                </span>
                <div className="flex items-center gap-1.5">
                  {thread.quoted_node.platform_id !== currentPlatformId && (
                    <span className="inline-flex items-center gap-1 rounded bg-sky-950/80 px-1.5 py-0.5 text-[10px] font-medium text-sky-300">
                      <ExternalLink className="h-2.5 w-2.5" />
                      from {thread.quoted_node.platform_id}
                    </span>
                  )}
                  <StatusBadge status={thread.quoted_node.status} />
                </div>
              </div>
              {thread.quoted_node.title && (
                <div className="mt-1 font-semibold text-slate-200">
                  {thread.quoted_node.title}
                </div>
              )}
              <p
                className={`mt-1 whitespace-pre-wrap ${
                  thread.quoted_node.status === "removed"
                    ? "italic text-slate-500"
                    : "text-slate-300"
                }`}
              >
                {thread.quoted_node.body}
              </p>
            </div>
          )}

          {thread.payload.tags.length > 0 && (
            <div className="mt-2 flex flex-wrap gap-1.5">
              {thread.payload.tags.map((tag) => (
                <span
                  key={tag}
                  className="rounded bg-slate-800 px-2 py-0.5 text-[10px] text-slate-300"
                >
                  {tag}
                </span>
              ))}
            </div>
          )}

          <div className="mt-3 flex items-center gap-4 border-t border-slate-800/80 pt-2 text-xs text-slate-400">
            <button
              type="button"
              onClick={() => setExpanded((prev) => !prev)}
              className="inline-flex items-center gap-1.5 font-medium hover:text-indigo-300"
            >
              <MessageSquare className="h-3.5 w-3.5" />
              {thread.metrics.replies_count} comment
              {thread.metrics.replies_count === 1 ? "" : "s"}
              {directChildren.length > 0 &&
                (expanded ? (
                  <ChevronDown className="h-3.5 w-3.5" />
                ) : (
                  <ChevronRight className="h-3.5 w-3.5" />
                ))}
            </button>
            <span>{thread.metrics.views.toLocaleString()} views</span>
            {!rootLocked && thread.status === "active" && (
              <button
                type="button"
                onClick={() => onReply(thread)}
                className="ml-auto inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-slate-400 hover:bg-slate-800 hover:text-indigo-300"
              >
                <Reply className="h-3.5 w-3.5" />
                Reply
              </button>
            )}
          </div>

          {expanded && directChildren.length > 0 && (
            <div className="mt-2">
              {directChildren.map((child) => (
                <CommentBranch
                  key={child.id}
                  node={child}
                  childrenByParent={childrenByParent}
                  depth={0}
                  rootLocked={rootLocked}
                  onReply={onReply}
                />
              ))}
            </div>
          )}
        </div>
      </div>
    </article>
  );
}

export function VedditView({
  platform,
  spaces,
  nodes,
  ticks,
  selectedTickId,
  onSelectTick,
  humanAccounts,
  busy,
  onPostIntervention,
  onCreateBurner,
}: PlatformViewProps) {
  const defaultSpace = spaces.find((s) => s.is_default) ?? spaces[0] ?? null;
  const [selectedSpaceId, setSelectedSpaceId] = useState<string>(
    defaultSpace?.space_id ?? "all"
  );
  const [replyTarget, setReplyTarget] = useState<FeedNode | null>(null);

  useEffect(() => {
    if (
      selectedSpaceId !== "all" &&
      !spaces.some((s) => s.space_id === selectedSpaceId)
    ) {
      setSelectedSpaceId(defaultSpace?.space_id ?? "all");
    }
  }, [spaces, selectedSpaceId, defaultSpace]);

  const activeSpace =
    selectedSpaceId === "all"
      ? null
      : (spaces.find((s) => s.space_id === selectedSpaceId) ?? defaultSpace);
  // Safeguard: when "All Spaces" is selected, HumanComposer still targets a valid canonical space_id
  const composerSpace = activeSpace ?? defaultSpace;

  const visibleNodes = useMemo(() => {
    if (selectedSpaceId === "all" || !activeSpace) return nodes;
    return nodes.filter((n) => n.space_id === activeSpace.space_id);
  }, [nodes, selectedSpaceId, activeSpace]);

  const { threads, childrenByParent } = useMemo(() => {
    const childMap = new Map<string, FeedNode[]>();
    const roots: FeedNode[] = [];

    for (const n of visibleNodes) {
      if (n.parent_id === null) {
        roots.push(n);
      } else {
        const list = childMap.get(n.parent_id) ?? [];
        list.push(n);
        childMap.set(n.parent_id, list);
      }
    }

    roots.sort((a, b) => {
      if (a.payload.is_megathread !== b.payload.is_megathread) {
        return a.payload.is_megathread ? -1 : 1;
      }
      return netScore(b) - netScore(a);
    });

    return { threads: roots, childrenByParent: childMap };
  }, [visibleNodes]);

  return (
    <div className="mx-auto max-w-3xl space-y-4">
      <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-bold text-slate-100">
              {activeSpace
                ? activeSpace.display_name
                : `${platform.display_name} — All Spaces`}
            </h2>
            {activeSpace && !activeSpace.is_default && activeSpace.founding_context && (
              <p className="mt-0.5 text-[11px] font-medium text-amber-300/90">
                Splinter origin: {activeSpace.founding_context}
              </p>
            )}
            <p className="mt-0.5 text-xs text-slate-400">
              {activeSpace?.local_culture_note ||
                "Community forum threads ranked by net score and discussion activity."}
            </p>
          </div>

          <select
            value={selectedTickId}
            onChange={(e) => onSelectTick(e.target.value)}
            className="rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-200"
          >
            <option value="">All Cycles</option>
            {ticks.map((t) => (
              <option key={t.id} value={t.id}>
                {t.chapter_num ? `Ch ${t.chapter_num}` : t.tick_type} (Day {t.start_sim_day})
              </option>
            ))}
          </select>
        </div>

        {spaces.length > 1 && (
          <div className="mt-3 flex flex-wrap items-center gap-1.5 border-t border-slate-800/80 pt-2.5">
            {spaces.map((sp) => {
              const selected = selectedSpaceId === sp.space_id;
              return (
                <button
                  key={sp.space_id}
                  type="button"
                  onClick={() => {
                    setSelectedSpaceId(sp.space_id);
                    setReplyTarget(null);
                  }}
                  className={`rounded-full px-2.5 py-1 text-[11px] font-medium transition ${
                    selected
                      ? "bg-indigo-600 text-white"
                      : "border border-slate-700 bg-slate-950 text-slate-300 hover:border-slate-500"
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
              onClick={() => {
                setSelectedSpaceId("all");
                setReplyTarget(null);
              }}
              className={`rounded-full px-2.5 py-1 text-[11px] font-medium transition ${
                selectedSpaceId === "all"
                  ? "bg-indigo-600 text-white"
                  : "border border-slate-700 bg-slate-950 text-slate-300 hover:border-slate-500"
              }`}
            >
              All Spaces
            </button>
          </div>
        )}
      </div>

      <HumanComposer
        platform={platform}
        targetSpace={composerSpace}
        humanAccounts={humanAccounts}
        busy={busy}
        replyTarget={replyTarget}
        quoteTarget={null}
        onClearTarget={() => setReplyTarget(null)}
        onPostIntervention={onPostIntervention}
        onCreateBurner={onCreateBurner}
      />

      {threads.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-800 p-10 text-center text-sm text-slate-500">
          No threads in {activeSpace?.display_name ?? platform.display_name} yet. Publish
          a chapter to start the simulation.
        </div>
      ) : (
        <div className="space-y-3">
          {threads.map((thread) => (
            <VedditThreadCard
              key={thread.id}
              thread={thread}
              childrenByParent={childrenByParent}
              currentPlatformId={platform.platform_id}
              onReply={(target) => setReplyTarget(target)}
            />
          ))}
        </div>
      )}
    </div>
  );
}
