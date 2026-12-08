import { useId } from "react";
import type { AccountRole } from "../api/client";

interface ColorPalette {
  bg1: string;
  bg2: string;
  accent: string;
  accentSoft: string;
  ink: string;
}

const NATURAL_PALETTES: readonly ColorPalette[] = [
  // Monochrome B&W
  { bg1: "#27272A", bg2: "#09090B", accent: "#F4F4F5", accentSoft: "#A1A1AA", ink: "#18181B" },
  // Charcoal Slate
  { bg1: "#334155", bg2: "#0F172A", accent: "#E2E8F0", accentSoft: "#94A3B8", ink: "#0F172A" },
  // Warm Sunset Amber / Crimson
  { bg1: "#EA580C", bg2: "#881337", accent: "#FEF3C7", accentSoft: "#FDBA74", ink: "#431407" },
  // Deep Forest Pine
  { bg1: "#166534", bg2: "#052E16", accent: "#DCFCE7", accentSoft: "#4ADE80", ink: "#052E16" },
  // Muted Olive / Sage
  { bg1: "#4D7C0F", bg2: "#1A2E05", accent: "#ECFCCB", accentSoft: "#A3E635", ink: "#1A2E05" },
  // Terracotta / Clay
  { bg1: "#C2410C", bg2: "#7C2D12", accent: "#FFEDD5", accentSoft: "#FB923C", ink: "#431407" },
  // Dusty Rose / Mauve
  { bg1: "#9D174D", bg2: "#4C0519", accent: "#FCE7F3", accentSoft: "#F472B6", ink: "#4C0519" },
  // Midnight Indigo
  { bg1: "#312E81", bg2: "#0F172A", accent: "#E0E7FF", accentSoft: "#818CF8", ink: "#1E1B4B" },
  // Warm Cream / Paper Pastel
  { bg1: "#F5F0E6", bg2: "#DDD3C0", accent: "#44403C", accentSoft: "#A8A29E", ink: "#292524" },
  // Dusk Violet
  { bg1: "#6B21A8", bg2: "#1E1B4B", accent: "#F3E8FF", accentSoft: "#C084FC", ink: "#3B0764" },
  // Ocean Teal
  { bg1: "#0F766E", bg2: "#0F172A", accent: "#CCFBF1", accentSoft: "#2DD4BF", ink: "#134E4A" },
  // Synth Neon
  { bg1: "#1E1B4B", bg2: "#09090B", accent: "#F43F5E", accentSoft: "#22D3EE", ink: "#09090B" },
  // Espresso Coffee
  { bg1: "#57331D", bg2: "#1C1008", accent: "#FEF3C7", accentSoft: "#D97706", ink: "#1C1008" },
  // Sky Horizon
  { bg1: "#0369A1", bg2: "#0C4A6E", accent: "#E0F2FE", accentSoft: "#38BDF8", ink: "#082F49" },
];

const DEFAULT_LETTER_BG: readonly string[] = [
  "#334155", // slate
  "#1E40AF", // classic blue
  "#0F766E", // teal
  "#9A3412", // terracotta
  "#3F6212", // olive
  "#6B21A8", // plum
  "#9F1239", // crimson
  "#374151", // charcoal
];

export function hashSeed(raw: string): number {
  let h = 2166136261;
  for (let i = 0; i < raw.length; i += 1) {
    h ^= raw.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return Math.abs(h);
}

function getInitial(handle: string, displayName?: string): string {
  const source = (displayName || handle).replace(/^@+/, "").trim();
  return source ? source[0].toUpperCase() : "?";
}

const SIZE_CLASSES: Record<"xs" | "sm" | "md" | "lg" | "xl", string> = {
  xs: "h-6 w-6",
  sm: "h-8 w-8",
  md: "h-10 w-10",
  lg: "h-14 w-14",
  xl: "h-24 w-24",
};

interface AvatarProps {
  handle: string;
  displayName?: string;
  role?: AccountRole;
  size?: "xs" | "sm" | "md" | "lg" | "xl";
  className?: string;
}

export function Avatar({
  handle,
  displayName,
  role,
  size = "md",
  className = "",
}: AvatarProps) {
  const uid = useId().replace(/:/g, "");
  const sizeCls = SIZE_CLASSES[size];
  const cleanHandle = handle.replace(/^@+/, "").toLowerCase() || "user";
  const h1 = hashSeed(cleanHandle);
  const h2 = hashSeed(`${cleanHandle}#arch`);
  const h3 = hashSeed(`${cleanHandle}#var`);

  if (role === "system") {
    return (
      <div
        className={`inline-flex shrink-0 select-none overflow-hidden rounded-full ring-1 ring-zinc-600/80 ${sizeCls} ${className}`}
        aria-hidden="true"
      >
        <svg viewBox="0 0 64 64" className="h-full w-full">
          <defs>
            <linearGradient id={`sys-${uid}`} x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor="#27272A" />
              <stop offset="100%" stopColor="#09090B" />
            </linearGradient>
          </defs>
          <rect width="64" height="64" fill={`url(#sys-${uid})`} />
          <line x1="32" y1="10" x2="32" y2="18" stroke="#34D399" strokeWidth="3" strokeLinecap="round" />
          <circle cx="32" cy="9" r="3" fill="#34D399" />
          <rect x="15" y="18" width="34" height="28" rx="8" fill="#3F3F46" stroke="#71717A" strokeWidth="2" />
          <rect x="20" y="25" width="24" height="10" rx="5" fill="#09090B" />
          <circle cx="26" cy="30" r="3" fill="#34D399" />
          <circle cx="38" cy="30" r="3" fill="#34D399" />
          <rect x="24" y="40" width="16" height="3" rx="1.5" fill="#A1A1AA" />
        </svg>
      </div>
    );
  }

  if (role === "human_author") {
    return (
      <div
        className={`inline-flex shrink-0 select-none overflow-hidden rounded-full ring-2 ring-amber-400/90 ${sizeCls} ${className}`}
        aria-hidden="true"
      >
        <svg viewBox="0 0 64 64" className="h-full w-full">
          <defs>
            <linearGradient id={`auth-${uid}`} x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor="#FBBF24" />
              <stop offset="55%" stopColor="#EA580C" />
              <stop offset="100%" stopColor="#9A3412" />
            </linearGradient>
          </defs>
          <rect width="64" height="64" fill={`url(#auth-${uid})`} />
          <circle cx="32" cy="32" r="26" fill="none" stroke="#FEF3C7" strokeOpacity="0.35" strokeWidth="1.5" />
          <path
            d="M44 16 C35 19, 25 29, 21 43 L18 48 L24 45 C36 41, 45 31, 44 16 Z"
            fill="#FFFBEB"
          />
          <path d="M21 43 L38 24" stroke="#EA580C" strokeWidth="2.2" strokeLinecap="round" />
          <circle cx="46" cy="44" r="3" fill="#FEF3C7" fillOpacity="0.9" />
        </svg>
      </div>
    );
  }

  // human_burner draws from the exact same human archetype pool as sim users (zero incognito leak)
  const pal = NATURAL_PALETTES[h1 % NATURAL_PALETTES.length];
  const archetype = h2 % 16; // 0..12 graphic archetypes, 13..15 (~18.75%) plain single-letter default

  if (archetype >= 13) {
    const bg = DEFAULT_LETTER_BG[h1 % DEFAULT_LETTER_BG.length];
    return (
      <div
        className={`inline-flex shrink-0 select-none overflow-hidden rounded-full ${sizeCls} ${className}`}
        aria-hidden="true"
      >
        <svg viewBox="0 0 64 64" className="h-full w-full">
          <rect width="64" height="64" fill={bg} />
          <text
            x="32"
            y="42"
            textAnchor="middle"
            fill="#F8FAFC"
            fontSize="29"
            fontWeight="700"
            fontFamily="ui-sans-serif, system-ui, sans-serif"
          >
            {getInitial(handle, displayName)}
          </text>
        </svg>
      </div>
    );
  }

  return (
    <div
      className={`inline-flex shrink-0 select-none overflow-hidden rounded-full ${sizeCls} ${className}`}
      aria-hidden="true"
    >
      <svg viewBox="0 0 64 64" className="h-full w-full">
        <defs>
          <linearGradient id={`av-${uid}`} x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor={pal.bg1} />
            <stop offset="100%" stopColor={pal.bg2} />
          </linearGradient>
        </defs>
        <rect width="64" height="64" fill={`url(#av-${uid})`} />

        {archetype === 0 && (
          /* 0: Moon & Mountains Landscape */
          <>
            <circle cx={h3 % 2 === 0 ? 44 : 20} cy="18" r="8" fill={pal.accent} />
            {h3 % 2 === 0 && <circle cx="47" cy="16" r="7" fill={pal.bg1} />}
            <circle cx="14" cy="14" r="1.2" fill={pal.accent} fillOpacity="0.8" />
            <circle cx="30" cy="11" r="1" fill={pal.accent} fillOpacity="0.6" />
            <polygon points="-4,64 20,30 42,64" fill={pal.ink} fillOpacity="0.85" />
            <polygon points="24,64 46,26 68,64" fill={pal.ink} />
          </>
        )}

        {archetype === 1 && (
          /* 1: Sunset Horizon over Water */
          <>
            <circle cx="32" cy="34" r="13" fill={pal.accent} />
            <rect x="0" y="38" width="64" height="26" fill={pal.ink} fillOpacity="0.82" />
            <rect x="20" y="42" width="24" height="2.2" rx="1" fill={pal.accent} fillOpacity="0.85" />
            <rect x="24" y="47" width="16" height="2" rx="1" fill={pal.accentSoft} fillOpacity="0.7" />
            <rect x="27" y="52" width="10" height="1.8" rx="1" fill={pal.accent} fillOpacity="0.55" />
          </>
        )}

        {archetype === 2 && (
          /* 2: Night City Skyline */
          <>
            <circle cx="48" cy="15" r="5" fill={pal.accent} fillOpacity="0.9" />
            <rect x="6" y="34" width="12" height="30" fill={pal.ink} />
            <rect x="17" y="24" width="14" height="40" fill={pal.ink} />
            <rect x="30" y="30" width="13" height="34" fill={pal.ink} />
            <rect x="42" y="20" width="15" height="44" fill={pal.ink} />
            <rect x="20" y="29" width="3" height="3" fill={pal.accent} />
            <rect x="25" y="36" width="3" height="3" fill={pal.accentSoft} />
            <rect x="46" y="26" width="3" height="3" fill={pal.accent} />
            <rect x="51" y="33" width="3" height="3" fill={pal.accent} />
            <rect x="10" y="41" width="3" height="3" fill={pal.accentSoft} />
          </>
        )}

        {archetype === 3 && (
          /* 3: Hooded / Profile Silhouette Portrait */
          <>
            <circle cx="32" cy="28" r="21" fill={pal.accentSoft} fillOpacity="0.22" />
            <path
              d="M11 64 C13 47, 20 42, 32 42 C44 42, 51 47, 53 64 Z"
              fill={pal.ink}
            />
            <path
              d="M20 44 C19 25, 24 14, 32 14 C40 14, 45 25, 44 44 Z"
              fill={pal.ink}
            />
            <path
              d="M25 27 C27 21, 37 21, 39 27 C39 34, 36 39, 32 39 C28 39, 25 34, 25 27 Z"
              fill={pal.accent}
              fillOpacity="0.88"
            />
          </>
        )}

        {archetype === 4 && (
          /* 4: Minimalist Cat Silhouette */
          <>
            <circle cx="32" cy="30" r="20" fill={pal.accent} fillOpacity="0.9" />
            <polygon points="21,28 24,17 30,24" fill={pal.ink} />
            <polygon points="43,28 40,17 34,24" fill={pal.ink} />
            <circle cx="32" cy="30" r="10" fill={pal.ink} />
            <path d="M21 64 C22 44, 25 37, 32 37 C39 37, 42 44, 43 64 Z" fill={pal.ink} />
            <path
              d="M42 54 Q52 50 49 41"
              stroke={pal.ink}
              strokeWidth="4"
              fill="none"
              strokeLinecap="round"
            />
            <circle cx="28.5" cy="29.5" r="1.5" fill={pal.accent} />
            <circle cx="35.5" cy="29.5" r="1.5" fill={pal.accent} />
          </>
        )}

        {archetype === 5 && (
          /* 5: Soaring Bird Silhouette */
          <>
            <circle cx="32" cy="34" r="18" fill={pal.accentSoft} fillOpacity="0.3" />
            <path
              d="M10 34 Q22 18 32 31 Q42 18 54 34 Q42 29 32 39 Q22 29 10 34 Z"
              fill={pal.accent}
            />
            <path
              d="M18 46 Q25 40 32 45 Q39 40 46 46"
              stroke={pal.ink}
              strokeWidth="2.2"
              fill="none"
              strokeLinecap="round"
            />
          </>
        )}

        {archetype === 6 && (
          /* 6: Bauhaus Minimalist Geometric */
          <>
            <rect x="0" y="0" width="32" height="32" fill={pal.ink} fillOpacity="0.45" />
            <path d="M32 32 L64 32 A32 32 0 0 1 32 64 Z" fill={pal.accentSoft} fillOpacity="0.85" />
            <circle cx="22" cy="42" r="11" fill={pal.accent} />
            <rect x="38" y="12" width="14" height="14" fill={pal.accent} fillOpacity="0.9" />
          </>
        )}

        {archetype === 7 && (
          /* 7: Vaporwave Sunset Grid */
          <>
            <circle cx="32" cy="26" r="14" fill={pal.accent} />
            <rect x="16" y="25" width="32" height="2" fill={pal.bg2} />
            <rect x="16" y="30" width="32" height="2.4" fill={pal.bg2} />
            <rect x="0" y="38" width="64" height="26" fill={pal.ink} />
            <line x1="0" y1="43" x2="64" y2="43" stroke={pal.accentSoft} strokeWidth="1.2" />
            <line x1="0" y1="50" x2="64" y2="50" stroke={pal.accentSoft} strokeWidth="1.2" />
            <line x1="0" y1="58" x2="64" y2="58" stroke={pal.accentSoft} strokeWidth="1.2" />
            <line x1="32" y1="38" x2="32" y2="64" stroke={pal.accentSoft} strokeWidth="1.2" />
            <line x1="22" y1="38" x2="8" y2="64" stroke={pal.accentSoft} strokeWidth="1.2" />
            <line x1="42" y1="38" x2="56" y2="64" stroke={pal.accentSoft} strokeWidth="1.2" />
          </>
        )}

        {archetype === 8 && (
          /* 8: Halftone Comic / Pop-Art Burst */
          <>
            <polygon
              points="32,8 38,22 54,18 44,31 56,42 40,42 36,56 28,43 12,48 21,34 10,22 25,23"
              fill={pal.accent}
            />
            <circle cx="32" cy="32" r="7" fill={pal.ink} />
            <circle cx="14" cy="14" r="2.5" fill={pal.accentSoft} />
            <circle cx="52" cy="52" r="3" fill={pal.accentSoft} />
          </>
        )}

        {archetype === 9 && (
          /* 9: Retro 8-Bit Pixel Avatar */
          <>
            {[0, 1, 2, 3, 4].map((row) =>
              [0, 1, 2].map((col) => {
                const bit = (h1 >> (row * 3 + col)) & 1;
                if (!bit) return null;
                const xL = 12 + col * 8;
                const xR = 44 - col * 8;
                const y = 12 + row * 8;
                return (
                  <g key={`${row}-${col}`}>
                    <rect x={xL} y={y} width="8" height="8" fill={pal.accent} />
                    {xR !== xL && (
                      <rect x={xR} y={y} width="8" height="8" fill={pal.accent} />
                    )}
                  </g>
                );
              })
            )}
          </>
        )}

        {archetype === 10 && (
          /* 10: Vinyl Record */
          <>
            <circle cx="32" cy="32" r="24" fill="#09090B" />
            <circle cx="32" cy="32" r="19" fill="none" stroke="#27272A" strokeWidth="1.4" />
            <circle cx="32" cy="32" r="14" fill="none" stroke="#27272A" strokeWidth="1.4" />
            <circle cx="32" cy="32" r="9.5" fill={pal.accent} />
            <circle cx="32" cy="32" r="2.6" fill="#09090B" />
          </>
        )}

        {archetype === 11 && (
          /* 11: Steaming Coffee Cup */
          <>
            <path d="M24 22 Q22 17 25 13" stroke={pal.accent} strokeWidth="2" fill="none" strokeLinecap="round" />
            <path d="M32 20 Q30 15 33 11" stroke={pal.accent} strokeWidth="2" fill="none" strokeLinecap="round" />
            <path d="M40 22 Q38 17 41 13" stroke={pal.accent} strokeWidth="2" fill="none" strokeLinecap="round" />
            <path d="M18 28 H44 V42 C44 48, 39 52, 31 52 C23 52, 18 48, 18 42 Z" fill={pal.accent} />
            <path d="M44 31 H48 C51 31, 52 34, 52 37 C52 40, 50 42, 47 42 H44" stroke={pal.accent} strokeWidth="3.2" fill="none" />
            <rect x="14" y="53" width="36" height="3" rx="1.5" fill={pal.ink} fillOpacity="0.6" />
          </>
        )}

        {archetype === 12 && (
          /* 12: Star-Blade / Celestial Emblem */
          <>
            <circle cx="32" cy="32" r="20" fill="none" stroke={pal.accentSoft} strokeWidth="1.6" strokeOpacity="0.65" />
            <polygon
              points="32,10 36,28 54,32 36,36 32,54 28,36 10,32 28,28"
              fill={pal.accent}
            />
            <circle cx="32" cy="32" r="3.5" fill={pal.ink} />
          </>
        )}
      </svg>
    </div>
  );
}

interface CoverBannerProps {
  seed: string;
  role?: AccountRole;
  className?: string;
}

export function CoverBanner({ seed, role, className = "" }: CoverBannerProps) {
  const uid = useId().replace(/:/g, "");
  const h1 = hashSeed(seed.toLowerCase() || "banner");
  const h2 = hashSeed(`${seed}#wave`);
  const pal =
    role === "human_author"
      ? { bg1: "#78350F", bg2: "#1C1917", accent: "#FBBF24", accentSoft: "#F59E0B", ink: "#451A03" }
      : NATURAL_PALETTES[h1 % NATURAL_PALETTES.length];

  const waveY = 95 + (h2 % 35);
  const cx1 = 110 + (h1 % 160);
  const cx2 = 410 + (h2 % 140);

  return (
    <div
      className={`relative z-0 w-full overflow-hidden ${className}`}
      aria-hidden="true"
    >
      <svg
        viewBox="0 0 600 180"
        preserveAspectRatio="xMidYMid slice"
        className="h-full w-full"
      >
        <defs>
          <linearGradient id={`cb-${uid}`} x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor={pal.bg1} />
            <stop offset="100%" stopColor={pal.bg2} />
          </linearGradient>
        </defs>
        <rect width="600" height="180" fill={`url(#cb-${uid})`} />
        <circle cx={cx1} cy="40" r="110" fill={pal.accentSoft} fillOpacity="0.22" />
        <circle cx={cx2} cy="150" r="130" fill={pal.ink} fillOpacity="0.35" />
        <path
          d={`M0 ${waveY} Q150 ${waveY - 45}, 300 ${waveY} T600 ${waveY - 12} L600 180 L0 180 Z`}
          fill={pal.ink}
          fillOpacity="0.35"
        />
        <path
          d={`M0 ${waveY + 26} Q180 ${waveY - 15}, 360 ${waveY + 20} T600 ${waveY + 8} L600 180 L0 180 Z`}
          fill={pal.accent}
          fillOpacity="0.14"
        />
        <circle cx={cx1 + 70} cy="62" r="4" fill={pal.accent} fillOpacity="0.55" />
        <circle cx={cx2 - 60} cy="46" r="3" fill={pal.accent} fillOpacity="0.45" />
        <circle cx="300" cy="34" r="2.5" fill={pal.accent} fillOpacity="0.5" />
      </svg>
    </div>
  );
}

interface CommunityIconProps {
  spaceId: string;
  isDefault?: boolean;
  size?: "xs" | "sm" | "md" | "lg";
  className?: string;
}

const COMM_SIZE: Record<"xs" | "sm" | "md" | "lg", string> = {
  xs: "h-5 w-5",
  sm: "h-7 w-7",
  md: "h-10 w-10",
  lg: "h-14 w-14",
};

export function CommunityIcon({
  spaceId,
  isDefault = false,
  size = "sm",
  className = "",
}: CommunityIconProps) {
  const uid = useId().replace(/:/g, "");
  const h = hashSeed(spaceId.toLowerCase());
  const pal = isDefault
    ? { bg1: "#FF4500", bg2: "#C2410C", accent: "#FFFFFF", accentSoft: "#FED7AA", ink: "#7C2D12" }
    : NATURAL_PALETTES[h % NATURAL_PALETTES.length];

  return (
    <div
      className={`inline-flex shrink-0 select-none overflow-hidden rounded-full ${COMM_SIZE[size]} ${className}`}
      aria-hidden="true"
    >
      <svg viewBox="0 0 48 48" className="h-full w-full">
        <defs>
          <linearGradient id={`ci-${uid}`} x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor={pal.bg1} />
            <stop offset="100%" stopColor={pal.bg2} />
          </linearGradient>
        </defs>
        <rect width="48" height="48" fill={`url(#ci-${uid})`} />
        <circle cx="24" cy="24" r="19" fill="none" stroke={pal.accent} strokeOpacity="0.3" strokeWidth="1.5" />
        <text
          x="24"
          y="30"
          textAnchor="middle"
          fill={pal.accent}
          fontSize="18"
          fontWeight="900"
          fontFamily="ui-sans-serif, system-ui, sans-serif"
        >
          v/
        </text>
      </svg>
    </div>
  );
}
