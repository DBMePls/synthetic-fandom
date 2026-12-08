export type AppRoute =
  | { platformId: string; view: "feed"; spaceId?: string }
  | { platformId: string; view: "explore" }
  | { platformId: string; view: "post"; nodeId: string; showQuotes?: boolean }
  | { platformId: string; view: "thread"; threadId: string; highlightNodeId?: string }
  | { platformId: string; view: "profile"; userId: string };

export function formatRouteHash(route: AppRoute): string {
  const pid = encodeURIComponent(route.platformId);
  if (route.view === "feed") {
    if (route.spaceId) {
      return `#/${pid}?space=${encodeURIComponent(route.spaceId)}`;
    }
    return `#/${pid}`;
  }
  if (route.view === "explore") {
    return `#/${pid}/explore`;
  }
  if (route.view === "post") {
    const base = `#/${pid}/post/${encodeURIComponent(route.nodeId)}`;
    return route.showQuotes ? `${base}?quotes=1` : base;
  }
  if (route.view === "thread") {
    const base = `#/${pid}/thread/${encodeURIComponent(route.threadId)}`;
    return route.highlightNodeId
      ? `${base}?highlight=${encodeURIComponent(route.highlightNodeId)}`
      : base;
  }
  return `#/${pid}/profile/${encodeURIComponent(route.userId)}`;
}

export function parseRouteHash(
  rawHash: string,
  validPlatformIds?: Set<string>
): AppRoute | null {
  const trimmed = rawHash.replace(/^#\/?/, "").trim();
  if (!trimmed) return null;

  const [pathPart, queryPart = ""] = trimmed.split("?");
  const segments = pathPart
    .split("/")
    .filter(Boolean)
    .map((s) => decodeURIComponent(s));

  if (segments.length === 0) return null;
  const platformId = segments[0];
  if (validPlatformIds && validPlatformIds.size > 0 && !validPlatformIds.has(platformId)) {
    return null;
  }

  const params = new URLSearchParams(queryPart);

  if (segments.length === 1) {
    const spaceId = params.get("space") || undefined;
    return { platformId, view: "feed", spaceId };
  }

  const section = segments[1];
  if (section === "explore") {
    return { platformId, view: "explore" };
  }
  if (section === "post" && segments[2]) {
    return {
      platformId,
      view: "post",
      nodeId: segments[2],
      showQuotes: params.get("quotes") === "1",
    };
  }
  if (section === "thread" && segments[2]) {
    return {
      platformId,
      view: "thread",
      threadId: segments[2],
      highlightNodeId: params.get("highlight") || undefined,
    };
  }
  if (section === "profile" && segments[2]) {
    return {
      platformId,
      view: "profile",
      userId: segments[2],
    };
  }

  return { platformId, view: "feed" };
}
