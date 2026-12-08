import { useCallback, useEffect, useState } from "react";

export interface NodeEngagementState {
  liked?: boolean;
  disliked?: boolean;
  reposted?: boolean;
}

function storageKey(projectId: string, actorId: string, nodeId: string): string {
  return `fandom_sim_eng:${projectId}:${actorId}:${nodeId}`;
}

export function getNodeEngagement(
  projectId: string,
  actorId: string,
  nodeId: string
): NodeEngagementState {
  if (!projectId || !actorId || !nodeId) return {};
  try {
    const raw = window.localStorage.getItem(storageKey(projectId, actorId, nodeId));
    if (!raw) return {};
    const parsed = JSON.parse(raw) as NodeEngagementState;
    return {
      liked: Boolean(parsed.liked),
      disliked: Boolean(parsed.disliked),
      reposted: Boolean(parsed.reposted),
    };
  } catch {
    return {};
  }
}

export function setNodeEngagement(
  projectId: string,
  actorId: string,
  nodeId: string,
  next: NodeEngagementState
): void {
  if (!projectId || !actorId || !nodeId) return;
  const key = storageKey(projectId, actorId, nodeId);
  try {
    if (!next.liked && !next.disliked && !next.reposted) {
      window.localStorage.removeItem(key);
    } else {
      window.localStorage.setItem(
        key,
        JSON.stringify({
          liked: Boolean(next.liked),
          disliked: Boolean(next.disliked),
          reposted: Boolean(next.reposted),
        })
      );
    }
  } catch {
    // Ignore storage quota / privacy mode errors
  }
}

export function useEngagementStore(projectId: string, actorId: string) {
  const [cache, setCache] = useState<Record<string, NodeEngagementState>>({});

  useEffect(() => {
    setCache({});
  }, [projectId, actorId]);

  const getState = useCallback(
    (nodeId: string): NodeEngagementState => {
      if (!projectId || !actorId) return {};
      if (nodeId in cache) return cache[nodeId];
      return getNodeEngagement(projectId, actorId, nodeId);
    },
    [projectId, actorId, cache]
  );

  const setState = useCallback(
    (nodeId: string, next: NodeEngagementState) => {
      if (!projectId || !actorId) return;
      setNodeEngagement(projectId, actorId, nodeId, next);
      setCache((prev) => ({ ...prev, [nodeId]: next }));
    },
    [projectId, actorId]
  );

  return { getState, setState };
}
