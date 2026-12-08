import type {
  FeedNode,
  PlatformDescriptor,
  SimulationTick,
  Space,
} from "../api/client";

export interface PlatformViewProps {
  platform: PlatformDescriptor;
  spaces: Space[];
  nodes: FeedNode[];
  ticks: SimulationTick[];
  selectedTickId: string;
  onSelectTick: (tickId: string) => void;
}
