import { useEffect, useState } from "react";
import { Check, KeyRound, Settings, X } from "lucide-react";
import {
  fetchSettings,
  updateSettings,
  type CrowdDensity,
  type SettingsResponse,
  type ThinkingLevel,
  type UpdateSettingsInput,
} from "../api/client";

interface SettingsModalProps {
  open: boolean;
  onClose: () => void;
}

export function SettingsModal({ open, onClose }: SettingsModalProps) {
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [savedBanner, setSavedBanner] = useState(false);

  const [cacheStoryModel, setCacheStoryModel] = useState("");
  const [discourseModel, setDiscourseModel] = useState("");
  const [structuredJsonModel, setStructuredJsonModel] = useState("");
  const [maxCachedCalls, setMaxCachedCalls] = useState("40");
  const [cacheTtlMinutes, setCacheTtlMinutes] = useState("20");
  const [discourseThinking, setDiscourseThinking] = useState("0");
  const [structuredThinking, setStructuredThinking] = useState("");
  const [thinkingLevel, setThinkingLevel] = useState<string>("");
  const [crowdDensity, setCrowdDensity] = useState<CrowdDensity>("standard");
  const [openaiBaseUrl, setOpenaiBaseUrl] = useState("");
  const [hasGeminiKey, setHasGeminiKey] = useState(false);
  const [hasOpenaiKey, setHasOpenaiKey] = useState(false);
  const [hasAnthropicKey, setHasAnthropicKey] = useState(false);
  const [geminiApiKey, setGeminiApiKey] = useState("");
  const [openaiApiKey, setOpenaiApiKey] = useState("");
  const [anthropicApiKey, setAnthropicApiKey] = useState("");

  function hydrate(s: SettingsResponse) {
    setCacheStoryModel(s.cache_story_model);
    setDiscourseModel(s.discourse_model);
    setStructuredJsonModel(s.structured_json_model);
    setMaxCachedCalls(String(s.max_cached_calls_per_tick));
    setCacheTtlMinutes(String(s.story_cache_ttl_minutes));
    setDiscourseThinking(
      s.gemini_discourse_thinking_budget !== null
        ? String(s.gemini_discourse_thinking_budget)
        : ""
    );
    setStructuredThinking(
      s.gemini_structured_thinking_budget !== null
        ? String(s.gemini_structured_thinking_budget)
        : ""
    );
    setThinkingLevel(s.gemini_thinking_level ?? "");
    setCrowdDensity(s.crowd_density ?? "standard");
    setOpenaiBaseUrl(s.openai_base_url);
    setHasGeminiKey(s.has_gemini_key);
    setHasOpenaiKey(s.has_openai_key);
    setHasAnthropicKey(s.has_anthropic_key);
    setGeminiApiKey("");
    setOpenaiApiKey("");
    setAnthropicApiKey("");
  }

  useEffect(() => {
    if (!open) return;
    let active = true;
    setLoading(true);
    setError(null);
    setSavedBanner(false);
    fetchSettings()
      .then((res) => {
        if (active) hydrate(res);
      })
      .catch((err) => {
        if (active) {
          setError(err instanceof Error ? err.message : "Failed to load settings");
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [open]);

  if (!open) return null;

  async function handleSave(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    setError(null);
    setSavedBanner(false);
    try {
      const payload: UpdateSettingsInput = {
        cache_story_model: cacheStoryModel.trim(),
        discourse_model: discourseModel.trim(),
        structured_json_model: structuredJsonModel.trim(),
        max_cached_calls_per_tick: Math.max(0, Number(maxCachedCalls) || 0),
        story_cache_ttl_minutes: Math.max(1, Number(cacheTtlMinutes) || 20),
        gemini_discourse_thinking_budget:
          discourseThinking.trim() === "" ? null : Math.max(0, Number(discourseThinking)),
        gemini_structured_thinking_budget:
          structuredThinking.trim() === "" ? null : Math.max(0, Number(structuredThinking)),
        gemini_thinking_level:
          thinkingLevel.trim() === "" ? null : (thinkingLevel.trim() as ThinkingLevel),
        crowd_density: crowdDensity,
        openai_base_url: openaiBaseUrl.trim(),
      };
      if (geminiApiKey.trim()) {
        payload.gemini_api_key = geminiApiKey.trim();
      }
      if (openaiApiKey.trim()) {
        payload.openai_api_key = openaiApiKey.trim();
      }
      if (anthropicApiKey.trim()) {
        payload.anthropic_api_key = anthropicApiKey.trim();
      }
      const updated = await updateSettings(payload);
      hydrate(updated);
      setSavedBanner(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save settings");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-sm">
      <div className="w-full max-w-lg rounded-xl border border-slate-700 bg-slate-900 shadow-2xl">
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-3.5">
          <div className="flex items-center gap-2 text-sm font-semibold text-slate-100">
            <Settings className="h-4 w-4 text-indigo-400" />
            Runtime Model &amp; BYOK Settings
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
            aria-label="Close settings"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <form onSubmit={handleSave} className="max-h-[80vh] space-y-4 overflow-y-auto p-5 text-xs">
          {loading ? (
            <p className="py-6 text-center text-slate-400">Loading settings…</p>
          ) : (
            <>
              {error && (
                <div className="rounded-lg border border-rose-500/40 bg-rose-950/50 px-3 py-2 text-rose-200">
                  {error}
                </div>
              )}
              {savedBanner && (
                <div className="flex items-center gap-1.5 rounded-lg border border-emerald-500/40 bg-emerald-950/50 px-3 py-2 text-emerald-200">
                  <Check className="h-3.5 w-3.5" />
                  Settings saved locally.
                </div>
              )}

              <div className="space-y-3">
                <h3 className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                  Per-Role Model Routing
                </h3>
                <label className="block">
                  <span className="text-slate-300">Cached Story Model (CACHE_STORY_MODEL)</span>
                  <input
                    type="text"
                    value={cacheStoryModel}
                    onChange={(e) => setCacheStoryModel(e.target.value)}
                    className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-100"
                    placeholder="gemini-3.8-flash"
                  />
                </label>

                <label className="block">
                  <span className="text-slate-300">
                    Story-Detached Discourse Model (DISCOURSE_MODEL)
                  </span>
                  <input
                    type="text"
                    value={discourseModel}
                    onChange={(e) => setDiscourseModel(e.target.value)}
                    className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-100"
                    placeholder="Optional (defaults to CACHE_STORY_MODEL)"
                  />
                </label>

                <label className="block">
                  <span className="text-slate-300">
                    Structured JSON Model (STRUCTURED_JSON_MODEL)
                  </span>
                  <input
                    type="text"
                    value={structuredJsonModel}
                    onChange={(e) => setStructuredJsonModel(e.target.value)}
                    className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-100"
                    placeholder="gemini-3.8-flash"
                  />
                </label>
              </div>

              <div className="grid grid-cols-2 gap-3 border-t border-slate-800 pt-3">
                <label className="block">
                  <span className="text-slate-300">Max Cached Calls / Tick</span>
                  <input
                    type="number"
                    min={0}
                    value={maxCachedCalls}
                    onChange={(e) => setMaxCachedCalls(e.target.value)}
                    className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-100"
                  />
                </label>

                <label className="block">
                  <span className="text-slate-300">Story Cache TTL (min)</span>
                  <input
                    type="number"
                    min={1}
                    value={cacheTtlMinutes}
                    onChange={(e) => setCacheTtlMinutes(e.target.value)}
                    className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-100"
                  />
                </label>

                <label className="block">
                  <span className="text-slate-300">Discourse Thinking Budget</span>
                  <input
                    type="number"
                    min={0}
                    value={discourseThinking}
                    onChange={(e) => setDiscourseThinking(e.target.value)}
                    placeholder="Blank = model default"
                    className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-100"
                  />
                </label>

                <label className="block">
                  <span className="text-slate-300">Structured Thinking Budget</span>
                  <input
                    type="number"
                    min={0}
                    value={structuredThinking}
                    onChange={(e) => setStructuredThinking(e.target.value)}
                    placeholder="Blank = model default"
                    className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-100"
                  />
                </label>

                <label className="col-span-2 block">
                  <span className="text-slate-300">
                    Gemini Thinking Level (optional, overrides budget on Gemini 4+)
                  </span>
                  <select
                    value={thinkingLevel}
                    onChange={(e) => setThinkingLevel(e.target.value)}
                    className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-100"
                  >
                    <option value="">Unset (use numeric budget)</option>
                    <option value="minimal">Minimal</option>
                    <option value="low">Low</option>
                    <option value="medium">Medium</option>
                    <option value="high">High</option>
                  </select>
                </label>

                <label className="col-span-2 block">
                  <span className="text-slate-300">
                    Crowd Density (Batched Background Replies)
                  </span>
                  <select
                    value={crowdDensity}
                    onChange={(e) => setCrowdDensity(e.target.value as CrowdDensity)}
                    className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-100"
                  >
                    <option value="compact">Compact — Single-agent only</option>
                    <option value="standard">Standard — Balanced batched crowd</option>
                    <option value="bustling">Bustling — High-volume crowd</option>
                  </select>
                </label>
              </div>

              <div className="space-y-3 border-t border-slate-800 pt-3">
                <div className="flex items-center justify-between">
                  <h3 className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                    <KeyRound className="h-3.5 w-3.5 text-amber-400" />
                    BYOK Provider Keys &amp; Endpoint
                  </h3>
                  <div className="flex items-center gap-1.5 text-[10px]">
                    <span
                      className={`rounded px-1.5 py-0.5 font-medium ${
                        hasGeminiKey
                          ? "bg-emerald-950/80 text-emerald-300"
                          : "bg-slate-800 text-slate-400"
                      }`}
                    >
                      Gemini: {hasGeminiKey ? "Configured" : "Unset"}
                    </span>
                    <span
                      className={`rounded px-1.5 py-0.5 font-medium ${
                        hasOpenaiKey
                          ? "bg-emerald-950/80 text-emerald-300"
                          : "bg-slate-800 text-slate-400"
                      }`}
                    >
                      OpenAI: {hasOpenaiKey ? "Configured" : "Unset"}
                    </span>
                    <span
                      className={`rounded px-1.5 py-0.5 font-medium ${
                        hasAnthropicKey
                          ? "bg-emerald-950/80 text-emerald-300"
                          : "bg-slate-800 text-slate-400"
                      }`}
                    >
                      Anthropic: {hasAnthropicKey ? "Configured" : "Unset"}
                    </span>
                  </div>
                </div>

                <label className="block">
                  <span className="text-slate-300">OpenAI-Compatible Base URL</span>
                  <input
                    type="text"
                    value={openaiBaseUrl}
                    onChange={(e) => setOpenaiBaseUrl(e.target.value)}
                    placeholder="https://openrouter.ai/api/v1 (optional)"
                    className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-100"
                  />
                </label>

                <div className="grid grid-cols-2 gap-3">
                  <label className="block">
                    <span className="text-slate-300">Update Gemini API Key</span>
                    <input
                      type="password"
                      value={geminiApiKey}
                      onChange={(e) => setGeminiApiKey(e.target.value)}
                      placeholder="Leave blank to keep current"
                      autoComplete="off"
                      className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-100"
                    />
                  </label>

                  <label className="block">
                    <span className="text-slate-300">Update OpenAI API Key</span>
                    <input
                      type="password"
                      value={openaiApiKey}
                      onChange={(e) => setOpenaiApiKey(e.target.value)}
                      placeholder="Leave blank to keep current"
                      autoComplete="off"
                      className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-100"
                    />
                  </label>

                  <label className="col-span-2 block">
                    <span className="text-slate-300">Update Anthropic API Key</span>
                    <input
                      type="password"
                      value={anthropicApiKey}
                      onChange={(e) => setAnthropicApiKey(e.target.value)}
                      placeholder="Leave blank to keep current (sk-ant-...)"
                      autoComplete="off"
                      className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-100"
                    />
                  </label>
                </div>
              </div>

              <div className="flex items-center justify-end gap-2 border-t border-slate-800 pt-3">
                <button
                  type="button"
                  onClick={onClose}
                  className="rounded-md border border-slate-700 bg-slate-950 px-3 py-1.5 font-medium text-slate-300 hover:bg-slate-800"
                >
                  Close
                </button>
                <button
                  type="submit"
                  disabled={saving}
                  className="rounded-md bg-indigo-600 px-3.5 py-1.5 font-semibold text-white hover:bg-indigo-500 disabled:opacity-50"
                >
                  {saving ? "Saving…" : "Save Settings"}
                </button>
              </div>
            </>
          )}
        </form>
      </div>
    </div>
  );
}
