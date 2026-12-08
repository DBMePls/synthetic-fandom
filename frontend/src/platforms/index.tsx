import type { ComponentType } from "react";
import { PwitterView } from "./PwitterView";
import { VedditView } from "./VedditView";
import type { PlatformViewProps } from "./types";

function FallbackPlatformView({ platform, nodes }: PlatformViewProps) {
  return (
    <div className="mx-auto max-w-2xl space-y-3">
      <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
        <h2 className="text-sm font-semibold text-slate-100">{platform.display_name}</h2>
        <p className="text-xs text-slate-400">{nodes.length} nodes</p>
      </div>
      {nodes.map((n) => (
        <div
          key={n.id}
          className="rounded-xl border border-slate-800 bg-slate-900/70 p-4 text-sm"
        >
          <div className="text-xs text-slate-400">
            @{n.author_handle} · {n.sim_timestamp}
          </div>
          {n.payload.title && (
            <div className="mt-1 font-semibold text-slate-100">{n.payload.title}</div>
          )}
          <p className="mt-1 text-slate-300">{n.payload.body}</p>
        </div>
      ))}
    </div>
  );
}

const PLATFORM_VIEWS: Record<string, ComponentType<PlatformViewProps>> = {
  pwitter: PwitterView,
  veddit: VedditView,
};

export function getPlatformView(platformId: string): ComponentType<PlatformViewProps> {
  return PLATFORM_VIEWS[platformId] ?? FallbackPlatformView;
}
