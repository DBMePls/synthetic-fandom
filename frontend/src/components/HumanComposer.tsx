import { useEffect, useMemo, useState } from "react";
import { Megaphone, Plus, Quote, Reply, Send, UserPlus, X } from "lucide-react";
import type {
  CreateBurnerInput,
  FeedNode,
  HumanInterventionInput,
  NodeType,
  PlatformDescriptor,
  Space,
  User,
} from "../api/client";

interface HumanComposerProps {
  platform: PlatformDescriptor;
  targetSpace: Space | null;
  humanAccounts: User[];
  busy: boolean;
  selectedAuthorId?: string;
  onSelectAuthorId?: (id: string) => void;
  replyTarget: FeedNode | null;
  quoteTarget: FeedNode | null;
  onClearTarget: () => void;
  onPostIntervention: (input: HumanInterventionInput) => Promise<void>;
  onCreateBurner: (input: CreateBurnerInput) => Promise<User | null>;
}

export function HumanComposer({
  platform,
  targetSpace,
  humanAccounts,
  busy,
  selectedAuthorId: controlledAuthorId,
  onSelectAuthorId,
  replyTarget,
  quoteTarget,
  onClearTarget,
  onPostIntervention,
  onCreateBurner,
}: HumanComposerProps) {
  const standaloneTypes = useMemo<NodeType[]>(() => {
    const filtered = platform.allowed_node_types.filter(
      (nt) => nt !== "reply" && nt !== "quote"
    );
    return filtered.length > 0 ? filtered : [platform.allowed_node_types[0] ?? "post"];
  }, [platform.allowed_node_types]);

  const [internalAuthorId, setInternalAuthorId] = useState<string>(
    humanAccounts[0]?.id ?? ""
  );
  const selectedAuthorId = controlledAuthorId ?? internalAuthorId;
  const setSelectedAuthorId = (id: string) => {
    setInternalAuthorId(id);
    onSelectAuthorId?.(id);
  };
  const [standaloneType, setStandaloneType] = useState<NodeType>(standaloneTypes[0]);
  const [isAuthorPost, setIsAuthorPost] = useState(false);
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [forceAftermath, setForceAftermath] = useState(false);

  const [showNewBurner, setShowNewBurner] = useState(false);
  const [burnerHandle, setBurnerHandle] = useState("");
  const [burnerDisplay, setBurnerDisplay] = useState("");

  useEffect(() => {
    if (
      humanAccounts.length > 0 &&
      !humanAccounts.some((u) => u.id === selectedAuthorId)
    ) {
      setSelectedAuthorId(humanAccounts[0].id);
    }
  }, [humanAccounts, selectedAuthorId]);

  useEffect(() => {
    if (!standaloneTypes.includes(standaloneType)) {
      setStandaloneType(standaloneTypes[0]);
    }
  }, [standaloneTypes, standaloneType]);

  const selectedAccount =
    humanAccounts.find((u) => u.id === selectedAuthorId) ?? humanAccounts[0] ?? null;
  const isOfficialAuthor = selectedAccount?.account_role === "human_author";

  useEffect(() => {
    if (!isOfficialAuthor && isAuthorPost) {
      setIsAuthorPost(false);
    }
  }, [isOfficialAuthor, isAuthorPost]);

  const effectiveNodeType: NodeType = replyTarget
    ? "reply"
    : quoteTarget
      ? "quote"
      : isAuthorPost && isOfficialAuthor
        ? "author_post"
        : standaloneType;

  const needsTitle =
    effectiveNodeType === "author_post"
      ? platform.titled_node_types.length > 0
      : platform.titled_node_types.includes(effectiveNodeType);

  const effectiveSpaceId = replyTarget?.space_id ?? targetSpace?.space_id ?? "";

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!selectedAccount || !effectiveSpaceId || !body.trim()) return;
    if (needsTitle && !title.trim()) return;

    await onPostIntervention({
      author_id: selectedAccount.id,
      platform_id: platform.platform_id,
      space_id: effectiveSpaceId,
      node_type: effectiveNodeType,
      body: body.trim(),
      title: needsTitle ? title.trim() : null,
      parent_id: replyTarget ? replyTarget.id : null,
      quoted_node_id: quoteTarget ? quoteTarget.id : null,
      force_aftermath: forceAftermath,
    });
    setTitle("");
    setBody("");
    setIsAuthorPost(false);
    onClearTarget();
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
    }
  }

  if (humanAccounts.length === 0 || !targetSpace) {
    return null;
  }

  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3.5 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
            Post as
          </span>
          <select
            value={selectedAuthorId}
            onChange={(e) => setSelectedAuthorId(e.target.value)}
            disabled={busy}
            className="rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-100"
          >
            {humanAccounts.map((acc) => (
              <option key={acc.id} value={acc.id}>
                {acc.account_role === "human_author"
                  ? `Official Author (@${acc.handle})`
                  : `Burner (@${acc.handle})`}
              </option>
            ))}
          </select>

          <button
            type="button"
            disabled={busy}
            onClick={() => setShowNewBurner((prev) => !prev)}
            className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-950 px-2 py-1 text-[11px] text-slate-300 hover:bg-slate-800 hover:text-white"
          >
            <UserPlus className="h-3 w-3" />
            New Burner
          </button>
        </div>

        <span className="text-[11px] text-slate-500">
          Target: <span className="text-slate-300">{targetSpace.display_name}</span>
        </span>
      </div>

      {showNewBurner && (
        <form
          onSubmit={handleAddBurner}
          className="mt-2.5 flex flex-wrap items-center gap-2 rounded-lg border border-slate-800 bg-slate-950/80 p-2.5"
        >
          <input
            type="text"
            value={burnerHandle}
            onChange={(e) => setBurnerHandle(e.target.value)}
            placeholder="burner_handle"
            required
            className="min-w-[140px] flex-1 rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-slate-100"
          />
          <input
            type="text"
            value={burnerDisplay}
            onChange={(e) => setBurnerDisplay(e.target.value)}
            placeholder="Display Name (optional)"
            className="min-w-[140px] flex-1 rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-slate-100"
          />
          <button
            type="submit"
            disabled={busy || !burnerHandle.trim()}
            className="inline-flex items-center gap-1 rounded bg-indigo-600 px-2.5 py-1 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-40"
          >
            <Plus className="h-3 w-3" />
            Create
          </button>
          <button
            type="button"
            onClick={() => setShowNewBurner(false)}
            className="rounded px-2 py-1 text-slate-400 hover:text-slate-200"
          >
            Cancel
          </button>
        </form>
      )}

      {(replyTarget || quoteTarget) && (
        <div className="mt-2.5 flex items-center justify-between gap-2 rounded-lg border border-indigo-500/30 bg-indigo-950/30 px-3 py-1.5 text-[11px] text-indigo-200">
          <div className="flex min-w-0 items-center gap-1.5">
            {replyTarget ? (
              <Reply className="h-3.5 w-3.5 shrink-0 text-indigo-400" />
            ) : (
              <Quote className="h-3.5 w-3.5 shrink-0 text-indigo-400" />
            )}
            <span className="truncate">
              {replyTarget ? "Replying to" : "Quoting"}{" "}
              <strong>@{(replyTarget ?? quoteTarget)!.author_handle}</strong>:{" "}
              {(replyTarget ?? quoteTarget)!.payload.body.slice(0, 90)}
            </span>
          </div>
          <button
            type="button"
            onClick={onClearTarget}
            className="shrink-0 rounded p-0.5 text-indigo-300 hover:bg-indigo-900/60 hover:text-white"
            aria-label="Clear target"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      <form onSubmit={handleSubmit} className="mt-2.5 space-y-2">
        {!replyTarget && !quoteTarget && (
          <div className="flex flex-wrap items-center gap-3">
            {standaloneTypes.length > 1 && !isAuthorPost && (
              <select
                value={standaloneType}
                onChange={(e) => setStandaloneType(e.target.value as NodeType)}
                disabled={busy}
                className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-[11px] text-slate-200"
              >
                {standaloneTypes.map((nt) => (
                  <option key={nt} value={nt}>
                    {nt}
                  </option>
                ))}
              </select>
            )}

            {isOfficialAuthor && (
              <label className="inline-flex cursor-pointer items-center gap-1.5 text-[11px] text-indigo-300">
                <input
                  type="checkbox"
                  checked={isAuthorPost}
                  onChange={(e) => setIsAuthorPost(e.target.checked)}
                  disabled={busy}
                  className="rounded border-slate-600 bg-slate-950"
                />
                <Megaphone className="h-3 w-3" />
                Official Announcement (author_post)
              </label>
            )}
          </div>
        )}

        {needsTitle && (
          <input
            type="text"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            disabled={busy}
            required
            placeholder="Title…"
            className="w-full rounded-md border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-slate-100 placeholder-slate-500"
          />
        )}

        <textarea
          value={body}
          onChange={(e) => setBody(e.target.value)}
          disabled={busy}
          required
          rows={2}
          placeholder={
            replyTarget
              ? `Reply to @${replyTarget.author_handle}…`
              : quoteTarget
                ? `Add your take on @${quoteTarget.author_handle}'s post…`
                : `Write a ${effectiveNodeType} in ${targetSpace.display_name}…`
          }
          className="w-full resize-y rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 placeholder-slate-500"
        />

        <div className="flex flex-wrap items-center justify-between gap-2">
          <label className="inline-flex cursor-pointer items-center gap-1.5 text-[11px] text-slate-400">
            <input
              type="checkbox"
              checked={forceAftermath}
              onChange={(e) => setForceAftermath(e.target.checked)}
              disabled={busy}
              className="rounded border-slate-600 bg-slate-950"
            />
            Consolidate Aftermath immediately
          </label>

          <button
            type="submit"
            disabled={busy || !body.trim() || (needsTitle && !title.trim())}
            className="inline-flex items-center gap-1.5 rounded-md bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-40"
          >
            <Send className="h-3.5 w-3.5" />
            {busy ? "Posting…" : replyTarget ? "Reply" : quoteTarget ? "Quote" : "Post"}
          </button>
        </div>
      </form>
    </div>
  );
}
