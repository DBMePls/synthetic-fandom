import { useCallback, useEffect, useState } from "react";

export interface NodeEngagementState {
  liked?: boolean;
  disliked?: boolean;
  reposted?: boolean;
}

function keyPrefix(projectId: string, actorId: string): string {
  return `fandom_sim_eng:${projectId}:${actorId}:`;
}

function storageKey(projectId: string, actorId: string, nodeId: string): string {
  return `${keyPrefix(projectId, actorId)}${nodeId}`;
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

export function listActorEngagements(
  projectId: string,
  actorId: string
): Record<string, NodeEngagementState> {
  if (!projectId || !actorId) return {};
  const prefix = keyPrefix(projectId, actorId);
  const result: Record<string, NodeEngagementState> = {};
  try {
    for (let i = 0; i < window.localStorage.length; i += 1) {
      const key = window.localStorage.key(i);
      if (!key || !key.startsWith(prefix)) continue;
      const nodeId = key.slice(prefix.length);
      const raw = window.localStorage.getItem(key);
      if (!raw || !nodeId) continue;
      const parsed = JSON.parse(raw) as NodeEngagementState;
      if (parsed.liked || parsed.disliked || parsed.reposted) {
        result[nodeId] = {
          liked: Boolean(parsed.liked),
          disliked: Boolean(parsed.disliked),
          reposted: Boolean(parsed.reposted),
        };
      }
    }
  } catch {
    // Ignore storage access errors
  }
  return result;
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
  const [allStates, setAllStates] = useState<Record<string, NodeEngagementState>>(
    () => listActorEngagements(projectId, actorId)
  );

  useEffect(() => {
    setAllStates(listActorEngagements(projectId, actorId));
  }, [projectId, actorId]);

  const getState = useCallback(
    (nodeId: string): NodeEngagementState => {
      if (!projectId || !actorId) return {};
      return allStates[nodeId] ?? {};
    },
    [projectId, actorId, allStates]
  );

  const setState = useCallback(
    (nodeId: string, next: NodeEngagementState) => {
      if (!projectId || !actorId) return;
      setNodeEngagement(projectId, actorId, nodeId, next);
      setAllStates((prev) => {
        const copy = { ...prev };
        if (!next.liked && !next.disliked && !next.reposted) {
          delete copy[nodeId];
        } else {
          copy[nodeId] = {
            liked: Boolean(next.liked),
            disliked: Boolean(next.disliked),
            reposted: Boolean(next.reposted),
          };
        }
        return copy;
      });
    },
    [projectId, actorId]
  );

  return { allStates, getState, setState };
}
