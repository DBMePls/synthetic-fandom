import { useId } from "react";
import type { AccountRole } from "../api/client";

interface ColorPalette {
  bg1: string;
  bg2: string;
  accent: string;
  accentSoft: string;
  ink: string;
}

const AVATAR_PALETTES: readonly ColorPalette[] = [
  { bg1: "#0EA5E9", bg2: "#1D4ED8", accent: "#E0F2FE", accentSoft: "#38BDF8", ink: "#0C4A6E" },
  { bg1: "#8B5CF6", bg2: "#4F46E5", accent: "#EDE9FE", accentSoft: "#A78BFA", ink: "#312E81" },
  { bg1: "#10B981", bg2: "#0F766E", accent: "#D1FAE5", accentSoft: "#34D399", ink: "#064E3B" },
  { bg1: "#F43F5E", bg2: "#BE185D", accent: "#FFE4E6", accentSoft: "#FB7185", ink: "#881337" },
  { bg1: "#F59E0B", bg2: "#EA580C", accent: "#FEF3C7", accentSoft: "#FBBF24", ink: "#78350F" },
  { bg1: "#D946EF", bg2: "#7E22CE", accent: "#FAE8FF", accentSoft: "#E879F9", ink: "#581C87" },
  { bg1: "#06B6D4", bg2: "#0369A1", accent: "#CFFAFE", accentSoft: "#22D3EE", ink: "#164E63" },
  { bg1: "#84CC16", bg2: "#15803D", accent: "#ECFCCB", accentSoft: "#A3E635", ink: "#14532D" },
  { bg1: "#FB7185", bg2: "#E11D48", accent: "#FFF1F2", accentSoft: "#FDA4AF", ink: "#4C0519" },
  { bg1: "#6366F1", bg2: "#3730A3", accent: "#E0E7FF", accentSoft: "#818CF8", ink: "#1E1B4B" },
  { bg1: "#14B8A6", bg2: "#0E7490", accent: "#CCFBF1", accentSoft: "#2DD4BF", ink: "#134E4A" },
  { bg1: "#EC4899", bg2: "#9333EA", accent: "#FCE7F3", accentSoft: "#F472B6", ink: "#500724" },
];

export function hashSeed(raw: string): number {
  let h = 2166136261;
  for (let i = 0; i < raw.length; i += 1) {
    h ^= raw.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return Math.abs(h);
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
  role,
  size = "md",
  className = "",
}: AvatarProps) {
  const uid = useId().replace(/:/g, "");
  const sizeCls = SIZE_CLASSES[size];
  const cleanHandle = handle.replace(/^@+/, "").toLowerCase() || "user";
  const h1 = hashSeed(cleanHandle);
  const h2 = hashSeed(`${cleanHandle}#2`);
  const h3 = hashSeed(`${cleanHandle}#3`);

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
          {/* Stylized Quill / Star Crest */}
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

  // human_burner renders identically to normal sim users (zero incognito leak)
  const pal = AVATAR_PALETTES[h1 % AVATAR_PALETTES.length];
  const styleIdx = h2 % 4;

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

        {styleIdx === 0 && (
          /* Style 0: Geometric Portrait Silhouette */
          <>
            <circle cx={h3 % 2 === 0 ? 48 : 16} cy="16" r="18" fill={pal.accentSoft} fillOpacity="0.28" />
            <path d="M12 64 C14 48, 22 44, 32 44 C42 44, 50 48, 52 64 Z" fill={pal.ink} fillOpacity="0.72" />
            <circle cx="32" cy="28" r="12" fill={pal.accent} />
            {h3 % 3 === 0 ? (
              <path d="M19 26 C21 15, 43 15, 45 26 C41 21, 23 21, 19 26 Z" fill={pal.ink} />
            ) : h3 % 3 === 1 ? (
              <rect x="20" y="25" width="24" height="5" rx="2.5" fill={pal.ink} fillOpacity="0.85" />
            ) : (
              <path d="M21 21 Q32 10 43 21" stroke={pal.ink} strokeWidth="5" fill="none" strokeLinecap="round" />
            )}
            <circle cx="27.5" cy="29" r="1.8" fill={pal.ink} />
            <circle cx="36.5" cy="29" r="1.8" fill={pal.ink} />
          </>
        )}

        {styleIdx === 1 && (
          /* Style 1: Cute Abstract Mascot / Creature Badge */
          <>
            <circle cx="32" cy="34" r="24" fill={pal.accentSoft} fillOpacity="0.22" />
            {h3 % 2 === 0 ? (
              <>
                <polygon points="16,28 21,12 30,22" fill={pal.accent} />
                <polygon points="48,28 43,12 34,22" fill={pal.accent} />
              </>
            ) : (
              <>
                <circle cx="20" cy="20" r="8" fill={pal.accent} />
                <circle cx="44" cy="20" r="8" fill={pal.accent} />
              </>
            )}
            <circle cx="32" cy="35" r="16" fill={pal.accent} />
            <circle cx="26" cy="34" r="2.6" fill={pal.ink} />
            <circle cx="38" cy="34" r="2.6" fill={pal.ink} />
            <path d="M28 40 Q32 43.5 36 40" stroke={pal.ink} strokeWidth="2.2" fill="none" strokeLinecap="round" />
          </>
        )}

        {styleIdx === 2 && (
          /* Style 2: Bauhaus / Abstract Graphic Art */
          <>
            <polygon
              points={h3 % 2 === 0 ? "0,0 64,0 0,64" : "64,0 64,64 0,64"}
              fill={pal.ink}
              fillOpacity="0.32"
            />
            <circle cx="24" cy="26" r="14" fill={pal.accent} fillOpacity="0.92" />
            <circle cx="42" cy="40" r="12" fill={pal.accentSoft} fillOpacity="0.85" />
            <rect
              x="16"
              y="16"
              width="32"
              height="32"
              rx={h3 % 2 === 0 ? "16" : "4"}
              fill="none"
              stroke={pal.accent}
              strokeWidth="2.5"
              strokeOpacity="0.7"
            />
          </>
        )}

        {styleIdx === 3 && (
          /* Style 3: Symmetric Constellation / Pixel Emblem */
          <>
            <circle cx="32" cy="32" r="22" fill="none" stroke={pal.accent} strokeOpacity="0.28" strokeWidth="1.5" />
            {[0, 1, 2].map((row) =>
              [0, 1, 2].map((col) => {
                const bit = (h1 >> (row * 3 + col)) & 1;
                if (!bit) return null;
                const xL = 16 + col * 8;
                const xR = 40 - col * 8;
                const y = 18 + row * 9;
                return (
                  <g key={`${row}-${col}`}>
                    <rect x={xL} y={y} width="7" height="7" rx="2" fill={pal.accent} />
                    {xR !== xL && (
                      <rect x={xR} y={y} width="7" height="7" rx="2" fill={pal.accent} />
                    )}
                  </g>
                );
              })
            )}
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
      : AVATAR_PALETTES[h1 % AVATAR_PALETTES.length];

  const waveY = 95 + (h2 % 35);
  const cx1 = 110 + (h1 % 160);
  const cx2 = 410 + (h2 % 140);

  return (
    <div className={`relative w-full overflow-hidden ${className}`} aria-hidden="true">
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
    : AVATAR_PALETTES[h % AVATAR_PALETTES.length];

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
