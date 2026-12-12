import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, fetchRuntime } from "../api/client";
import type {
  ConsoleEvent,
  EnergyPoint,
  FeedbackPayload,
  RuntimeStatus,
  TurnEvent,
  TurnPayload,
} from "../types/console";

export type StreamStatus = "connecting" | "live" | "reconnecting" | "offline";

const MAX_TURNS = 100;
const MAX_ENERGY_POINTS = 28;
const BASE_BACKOFF_MS = 1200;
const MAX_BACKOFF_MS = 20000;

interface UseConsoleStreamOptions {
  token: string;
  onUnauthorized: () => void;
}

export function useConsoleStream({
  token,
  onUnauthorized,
}: UseConsoleStreamOptions) {
  const [runtime, setRuntime] = useState<RuntimeStatus | null>(null);
  const [turns, setTurns] = useState<TurnEvent[]>([]);
  const [energyHistory, setEnergyHistory] = useState<EnergyPoint[]>([]);
  const [streamStatus, setStreamStatus] = useState<StreamStatus>("connecting");
  const [lastSyncAt, setLastSyncAt] = useState<number | null>(null);

  const esRef = useRef<EventSource | null>(null);
  const lastEventIdRef = useRef<string>("");
  const retryCountRef = useRef<number>(0);
  const retryTimerRef = useRef<number | null>(null);
  const disposedRef = useRef<boolean>(false);

  const pushEnergySample = useCallback((energy: number, ts = Date.now()) => {
    if (!Number.isFinite(energy)) return;
    setEnergyHistory((prev) => {
      const next = [...prev, { ts, energy: Math.round(energy * 10) / 10 }];
      return next.slice(-MAX_ENERGY_POINTS);
    });
  }, []);

  const refreshRuntime = useCallback(async () => {
    if (!token) return;
    try {
      const data = await fetchRuntime(token);
      setRuntime(data);
      setLastSyncAt(Date.now());
      pushEnergySample(data.global_energy);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
      }
    }
  }, [token, onUnauthorized, pushEnergySample]);

  const handleIncomingEvent = useCallback(
    (ev: ConsoleEvent) => {
      if (ev.event_id) {
        lastEventIdRef.current = ev.event_id;
      }

      if (ev.kind === "turn") {
        const turnEv = ev as unknown as TurnEvent;
        setTurns((prev) => {
          const idx = prev.findIndex(
            (item) =>
              item.event_id === turnEv.event_id ||
              (turnEv.turn_id && item.turn_id === turnEv.turn_id)
          );
          if (idx >= 0) {
            const copy = [...prev];
            copy[idx] = turnEv;
            return copy;
          }
          return [turnEv, ...prev].slice(0, MAX_TURNS);
        });

        const snap = (turnEv.payload as TurnPayload | undefined)?.state_snapshot;
        if (snap && typeof snap.energy === "number") {
          pushEnergySample(snap.energy, Date.parse(turnEv.timestamp) || Date.now());
          setRuntime((prev) => {
            if (!prev) return prev;
            const channels = { ...(prev.channels || prev.active_channels) };
            if (turnEv.channel_id) {
              channels[turnEv.channel_id] = {
                ...(channels[turnEv.channel_id] || {}),
                mood: snap.mood,
                social_battery: snap.social_battery,
                urge: snap.urge,
                last_updated_at: turnEv.timestamp,
              };
            }
            return {
              ...prev,
              global_energy: snap.energy,
              last_active_at: turnEv.timestamp,
              active_channels: channels,
              channels,
            };
          });
        }
        return;
      }

      if (ev.kind === "feedback" && ev.turn_id) {
        const fb = ev.payload as unknown as FeedbackPayload;
        setTurns((prev) =>
          prev.map((item) => {
            if (item.turn_id !== ev.turn_id) return item;
            return {
              ...item,
              payload: {
                ...item.payload,
                feedback: fb,
              },
            };
          })
        );
        return;
      }

      if (ev.kind === "state") {
        const p = ev.payload;
        setRuntime((prev) => {
          if (!prev) return prev;
          return {
            ...prev,
            shadow_mode:
              typeof p.shadow_mode === "boolean" ? p.shadow_mode : prev.shadow_mode,
            qq_guard_enabled:
              typeof p.qq_guard_enabled === "boolean"
                ? p.qq_guard_enabled
                : prev.qq_guard_enabled,
            qzone_enabled:
              typeof p.qzone_enabled === "boolean"
                ? p.qzone_enabled
                : prev.qzone_enabled,
            proactive_bubble_enabled:
              typeof p.proactive_bubble_enabled === "boolean"
                ? p.proactive_bubble_enabled
                : prev.proactive_bubble_enabled,
            global_energy:
              typeof p.global_energy === "number"
                ? p.global_energy
                : prev.global_energy,
          };
        });
        if (typeof p.global_energy === "number") {
          pushEnergySample(p.global_energy);
        }
        return;
      }

      if (ev.kind === "sticker") {
        const count = ev.payload.sticker_count;
        if (typeof count === "number") {
          setRuntime((prev) => (prev ? { ...prev, sticker_count: count } : prev));
        }
      }
    },
    [pushEnergySample]
  );

  const connectStream = useCallback(() => {
    if (!token || disposedRef.current) return;
    if (retryTimerRef.current !== null) {
      window.clearTimeout(retryTimerRef.current);
      retryTimerRef.current = null;
    }
    if (esRef.current) {
      esRef.current.close();
      esRef.current = null;
    }

    const params = new URLSearchParams({ token });
    if (lastEventIdRef.current) {
      params.set("last_event_id", lastEventIdRef.current);
    }

    setStreamStatus(retryCountRef.current > 0 ? "reconnecting" : "connecting");
    const es = new EventSource(`/api/stream?${params.toString()}`);
    esRef.current = es;

    es.onopen = () => {
      retryCountRef.current = 0;
      setStreamStatus("live");
    };

    const parseAndDispatch = (raw: MessageEvent<string>) => {
      try {
        const parsed = JSON.parse(raw.data) as ConsoleEvent;
        if (raw.lastEventId && !parsed.event_id) {
          parsed.event_id = raw.lastEventId;
        }
        handleIncomingEvent(parsed);
      } catch {
        // Ignore malformed frame
      }
    };

    es.addEventListener("turn", parseAndDispatch as EventListener);
    es.addEventListener("feedback", parseAndDispatch as EventListener);
    es.addEventListener("state", parseAndDispatch as EventListener);
    es.addEventListener("surf", parseAndDispatch as EventListener);
    es.addEventListener("sticker", parseAndDispatch as EventListener);

    es.onerror = () => {
      es.close();
      esRef.current = null;
      if (disposedRef.current) return;

      if (!navigator.onLine) {
        setStreamStatus("offline");
        return;
      }

      setStreamStatus("reconnecting");
      const delay = Math.min(
        BASE_BACKOFF_MS * Math.pow(1.75, retryCountRef.current),
        MAX_BACKOFF_MS
      );
      retryCountRef.current += 1;
      retryTimerRef.current = window.setTimeout(() => {
        if (!disposedRef.current) {
          void refreshRuntime();
          connectStream();
        }
      }, delay);
    };
  }, [token, handleIncomingEvent, refreshRuntime]);

  useEffect(() => {
    disposedRef.current = false;
    if (!token) return;

    void refreshRuntime();
    connectStream();

    // Mobile wake-up self-healing: immediately pull /api/runtime and heal SSE when returning to foreground
    const handleVisibility = () => {
      if (document.visibilityState === "visible") {
        void refreshRuntime();
        if (!esRef.current || esRef.current.readyState === EventSource.CLOSED) {
          retryCountRef.current = 0;
          connectStream();
        }
      }
    };

    const handleOnline = () => {
      retryCountRef.current = 0;
      void refreshRuntime();
      connectStream();
    };

    const handleOffline = () => {
      setStreamStatus("offline");
    };

    // Gentle 30s uptime/energy refresh fallback while visible
    const pollTimer = window.setInterval(() => {
      if (document.visibilityState === "visible" && navigator.onLine) {
        void refreshRuntime();
      }
    }, 30000);

    document.addEventListener("visibilitychange", handleVisibility);
    window.addEventListener("online", handleOnline);
    window.addEventListener("offline", handleOffline);

    return () => {
      disposedRef.current = true;
      window.clearInterval(pollTimer);
      if (retryTimerRef.current !== null) {
        window.clearTimeout(retryTimerRef.current);
      }
      if (esRef.current) {
        esRef.current.close();
        esRef.current = null;
      }
      document.removeEventListener("visibilitychange", handleVisibility);
      window.removeEventListener("online", handleOnline);
      window.removeEventListener("offline", handleOffline);
    };
  }, [token, refreshRuntime, connectStream]);

  return {
    runtime,
    setRuntime,
    turns,
    energyHistory,
    streamStatus,
    lastSyncAt,
    refreshRuntime,
  };
}
