import type {
  ContentNodeMetrics,
  CreateBurnerInput,
  EngageAction,
  FeedNode,
  HumanInterventionInput,
  PlatformDescriptor,
  Project,
  SimulationTick,
  Space,
  User,
  ZeitgeistRecord,
} from "../api/client";

export interface PlatformViewProps {
  project: Project;
  platform: PlatformDescriptor;
  spaces: Space[];
  nodes: FeedNode[];
  ticks: SimulationTick[];
  zeitgeist: ZeitgeistRecord | null;
  users: User[];
  selectedTickId: string;
  onSelectTick: (tickId: string) => void;
  humanAccounts: User[];
  busy: boolean;
  focusedNodeId: string | null;
  onClearFocusedNode: () => void;
  onNavigateToNode: (platformId: string, nodeId: string) => void;
  onEngageNode: (
    nodeId: string,
    actorId: string,
    action: EngageAction
  ) => Promise<ContentNodeMetrics | null>;
  onPostIntervention: (input: HumanInterventionInput) => Promise<void>;
  onCreateBurner: (input: CreateBurnerInput) => Promise<User | null>;
}
