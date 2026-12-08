import type {
  CreateBurnerInput,
  FeedNode,
  HumanInterventionInput,
  PlatformDescriptor,
  SimulationTick,
  Space,
  User,
} from "../api/client";

export interface PlatformViewProps {
  platform: PlatformDescriptor;
  spaces: Space[];
  nodes: FeedNode[];
  ticks: SimulationTick[];
  selectedTickId: string;
  onSelectTick: (tickId: string) => void;
  humanAccounts: User[];
  busy: boolean;
  onPostIntervention: (input: HumanInterventionInput) => Promise<void>;
  onCreateBurner: (input: CreateBurnerInput) => Promise<User | null>;
}
