import { useMemo, useState } from "react";
import {
  BadgeCheck,
  Ban,
  ChevronDown,
  ChevronRight,
  ExternalLink,
  Eye,
  Flame,
  Heart,
  Image,
  Lock,
  MessageCircle,
  Quote,
  Repeat2,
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

function PwitterCard({
  node,
  replies,
  currentPlatformId,
  supportsQuotes,
  onReply,
  onQuote,
}: {
  node: FeedNode;
  replies: FeedNode[];
  currentPlatformId: string;
  supportsQuotes: boolean;
  onReply: (target: FeedNode) => void;
  onQuote: (target: FeedNode) => void;
}) {
  const [showReplies, setShowReplies] = useState(false);
  const quotesCount = node.metrics.quotes_count ?? 0;
  const repostsCount = node.metrics.reposts ?? 0;
  const isRatioed =
    quotesCount + node.metrics.replies_count > node.metrics.likes &&
    quotesCount + node.metrics.replies_count >= 2;
  const canReply = node.status === "active";
  const canQuote = supportsQuotes && node.status !== "removed";
  const isModNotice = node.node_type === "mod_notice";

  return (
    <article
      className={`rounded-xl border p-4 transition ${
        isModNotice
          ? "border-amber-500/40 bg-amber-950/20"
          : "border-slate-800 bg-slate-900/70 hover:border-slate-700"
      }`}
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          {isModNotice && <ShieldAlert className="h-3.5 w-3.5 text-amber-400" />}
          <span className="text-sm font-semibold text-slate-100">
            {node.author_display_name}
          </span>
          <span className="text-xs text-slate-400">@{node.author_handle}</span>
          <OfficialAuthorBadge node={node} />
          <span className="text-[11px] text-slate-500">· {node.sim_timestamp}</span>
        </div>
        <div className="flex items-center gap-1.5">
          <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] uppercase text-slate-400">
            {node.node_type}
          </span>
          <StatusBadge status={node.status} />
        </div>
      </div>

      <p
        className={`mt-2 whitespace-pre-wrap text-sm leading-relaxed ${
          node.status === "removed" ? "italic text-slate-500" : "text-slate-200"
        }`}
      >
        {node.payload.body}
      </p>

      {/* Fanwork media_desc card */}
      {node.node_type === "fanwork" && node.payload.media_desc && (
        <div className="mt-2.5 rounded-lg border border-fuchsia-500/30 bg-fuchsia-950/20 p-3 text-xs text-fuchsia-200">
          <div className="mb-1 flex items-center gap-1.5 font-semibold text-fuchsia-300">
            <Image className="h-3.5 w-3.5" />
            Fanwork Concept
          </div>
          <p className="text-fuchsia-100/90">{node.payload.media_desc}</p>
        </div>
      )}

      {/* Embedded Quoted Post */}
      {node.quoted_node && (
        <div className="mt-2.5 rounded-lg border border-slate-700/80 bg-slate-950/80 p-3 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-medium text-slate-300">
              {node.quoted_node.author_display_name}{" "}
              <span className="text-slate-500">@{node.quoted_node.author_handle}</span>
            </span>
            <div className="flex items-center gap-1.5">
              {node.quoted_node.platform_id !== currentPlatformId && (
                <span className="inline-flex items-center gap-1 rounded bg-sky-950/80 px-1.5 py-0.5 text-[10px] font-medium text-sky-300">
                  <ExternalLink className="h-2.5 w-2.5" />
                  from {node.quoted_node.platform_id}
                </span>
              )}
              <StatusBadge status={node.quoted_node.status} />
            </div>
          </div>
          {node.quoted_node.title && (
            <div className="mt-1 font-semibold text-slate-200">
              {node.quoted_node.title}
            </div>
          )}
          <p
            className={`mt-1 whitespace-pre-wrap ${
              node.quoted_node.status === "removed"
                ? "italic text-slate-500"
                : "text-slate-300"
            }`}
          >
            {node.quoted_node.body}
          </p>
        </div>
      )}

      {/* Emergent tags */}
      {node.payload.tags.length > 0 && (
        <div className="mt-2.5 flex flex-wrap gap-1.5">
          {node.payload.tags.map((tag) => (
            <span key={tag} className="text-[11px] text-sky-400">
              #{tag}
            </span>
          ))}
        </div>
      )}

      {/* Engagement metrics */}
      <div className="mt-3 flex flex-wrap items-center gap-4 border-t border-slate-800/80 pt-2.5 text-xs text-slate-400">
        <button
          type="button"
          onClick={() => replies.length > 0 && setShowReplies((prev) => !prev)}
          className={`inline-flex items-center gap-1 ${
            replies.length > 0 ? "hover:text-sky-300" : "cursor-default"
          }`}
        >
          <MessageCircle className="h-3.5 w-3.5" />
          {node.metrics.replies_count}
          {replies.length > 0 &&
            (showReplies ? (
              <ChevronDown className="h-3 w-3" />
            ) : (
              <ChevronRight className="h-3 w-3" />
            ))}
        </button>

        <span className="inline-flex items-center gap-1" title="Reposts">
          <Repeat2 className="h-3.5 w-3.5" />
          {repostsCount}
        </span>

        <span
          className={`inline-flex items-center gap-1 ${
            isRatioed ? "font-semibold text-amber-400" : ""
          }`}
          title="Quotes"
        >
          <Quote className="h-3.5 w-3.5" />
          {quotesCount}
        </span>

        <span className="inline-flex items-center gap-1" title="Likes">
          <Heart className="h-3.5 w-3.5" />
          {node.metrics.likes}
        </span>

        <span className="inline-flex items-center gap-1" title="Views">
          <Eye className="h-3.5 w-3.5" />
          {node.metrics.views.toLocaleString()}
        </span>

        {isRatioed && (
          <span className="inline-flex items-center gap-1 rounded-full bg-rose-950/80 px-2 py-0.5 text-[10px] font-semibold text-rose-300">
            <Flame className="h-3 w-3" />
            Ratio
          </span>
        )}

        <div className="ml-auto flex items-center gap-2">
          {canReply && (
            <button
              type="button"
              onClick={() => onReply(node)}
              className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] text-slate-400 hover:bg-slate-800 hover:text-indigo-300"
            >
              <Reply className="h-3 w-3" />
              Reply
            </button>
          )}
          {canQuote && (
            <button
              type="button"
              onClick={() => onQuote(node)}
              className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] text-slate-400 hover:bg-slate-800 hover:text-sky-300"
            >
              <Quote className="h-3 w-3" />
              Quote
            </button>
          )}
        </div>
      </div>

      {/* Inline expandable replies */}
      {showReplies && replies.length > 0 && (
        <div className="mt-3 space-y-2 border-l-2 border-slate-800 pl-3">
          {replies.map((reply) => (
            <div
              key={reply.id}
              className={`rounded-lg p-2.5 text-xs ${
                reply.node_type === "mod_notice"
                  ? "border border-amber-500/40 bg-amber-950/25"
                  : "bg-slate-950/70"
              }`}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="inline-flex flex-wrap items-center gap-1.5 font-medium text-slate-300">
                  {reply.node_type === "mod_notice" && (
                    <ShieldAlert className="h-3 w-3 text-amber-400" />
                  )}
                  @{reply.author_handle}
                  <OfficialAuthorBadge node={reply} />
                  <span className="text-slate-500">· {reply.sim_timestamp}</span>
                </span>
                <StatusBadge status={reply.status} />
              </div>
              <p
                className={`mt-1 whitespace-pre-wrap ${
                  reply.status === "removed" ? "italic text-slate-500" : "text-slate-300"
                }`}
              >
                {reply.payload.body}
              </p>
              <div className="mt-1.5 flex items-center gap-3 text-[11px] text-slate-500">
                <span>{reply.metrics.likes} likes</span>
                <span>{reply.metrics.replies_count} replies</span>
                {canReply && reply.status === "active" && (
                  <button
                    type="button"
                    onClick={() => onReply(reply)}
                    className="ml-auto inline-flex items-center gap-1 text-slate-400 hover:text-indigo-300"
                  >
                    <Reply className="h-3 w-3" />
                    Reply
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </article>
  );
}

export function PwitterView({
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
  const [sortMode, setSortMode] = useState<"top" | "latest">("top");
  const [replyTarget, setReplyTarget] = useState<FeedNode | null>(null);
  const [quoteTarget, setQuoteTarget] = useState<FeedNode | null>(null);
  const primarySpace = spaces[0] ?? null;
  const supportsQuotes = Boolean(platform.metric_capabilities.supports_quotes);

  const { topLevel, repliesByRoot } = useMemo(() => {
    const byRoot = new Map<string, FeedNode[]>();
    const roots: FeedNode[] = [];
    const rootIds = new Set<string>();

    for (const n of nodes) {
      if (n.parent_id === null) {
        roots.push(n);
        rootIds.add(n.id);
      }
    }
    for (const n of nodes) {
      if (n.parent_id !== null) {
        if (rootIds.has(n.root_id)) {
          const list = byRoot.get(n.root_id) ?? [];
          list.push(n);
          byRoot.set(n.root_id, list);
        } else {
          roots.push(n);
        }
      }
    }
    roots.reverse();
    if (sortMode === "top") {
      const activityScore = (n: FeedNode): number =>
        n.metrics.replies_count * 3 +
        (n.metrics.quotes_count ?? 0) * 3 +
        n.metrics.likes +
        (n.metrics.reposts ?? 0) * 2 +
        (n.quoted_node ? 4 : 0);
      roots.sort((a, b) => activityScore(b) - activityScore(a));
    }
    return { topLevel: roots, repliesByRoot: byRoot };
  }, [nodes, sortMode]);

  return (
    <div className="mx-auto max-w-2xl space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-800 bg-slate-900/60 px-4 py-3">
        <div>
          <h2 className="text-sm font-semibold text-slate-100">
            {platform.display_name} Timeline
          </h2>
          <p className="text-xs text-slate-400">
            {nodes.length} node{nodes.length === 1 ? "" : "s"} across feed
          </p>
        </div>

        <div className="flex items-center gap-2">
          <div className="inline-flex rounded-md border border-slate-700 bg-slate-950 p-0.5 text-[11px]">
            <button
              type="button"
              onClick={() => setSortMode("top")}
              className={`rounded px-2 py-0.5 font-medium transition ${
                sortMode === "top"
                  ? "bg-indigo-600 text-white"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              Top / Active
            </button>
            <button
              type="button"
              onClick={() => setSortMode("latest")}
              className={`rounded px-2 py-0.5 font-medium transition ${
                sortMode === "latest"
                  ? "bg-indigo-600 text-white"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              Latest
            </button>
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
      </div>

      <HumanComposer
        platform={platform}
        targetSpace={primarySpace}
        humanAccounts={humanAccounts}
        busy={busy}
        replyTarget={replyTarget}
        quoteTarget={quoteTarget}
        onClearTarget={() => {
          setReplyTarget(null);
          setQuoteTarget(null);
        }}
        onPostIntervention={onPostIntervention}
        onCreateBurner={onCreateBurner}
      />

      {topLevel.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-800 p-10 text-center text-sm text-slate-500">
          No posts on {platform.display_name} yet. Publish a chapter to start the simulation.
        </div>
      ) : (
        <div className="space-y-3">
          {topLevel.map((node) => (
            <PwitterCard
              key={node.id}
              node={node}
              replies={repliesByRoot.get(node.id) ?? []}
              currentPlatformId={platform.platform_id}
              supportsQuotes={supportsQuotes}
              onReply={(target) => {
                setQuoteTarget(null);
                setReplyTarget(target);
              }}
              onQuote={(target) => {
                setReplyTarget(null);
                setQuoteTarget(target);
              }}
            />
          ))}
        </div>
      )}
    </div>
  );
}
