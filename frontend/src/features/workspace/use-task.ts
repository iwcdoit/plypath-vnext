import { useEffect, useRef, useState } from "react";
import { api, describeError, taskPath } from "../../lib/api";
import type { Detail, Task, TaskEvent } from "../../lib/types";

type Live = { id: string; detail: Detail | null; events: TaskEvent[]; error: string; disconnected: boolean };

export function useTask(id: string | null, updateTask: (task: Task) => void) {
  const [live, setLive] = useState<Live | null>(null);
  const refreshRef = useRef<() => Promise<void>>(async () => {});
  const updateRef = useRef(updateTask);
  updateRef.current = updateTask;

  useEffect(() => {
    if (!id) return;
    const taskId = id;
    const path = taskPath(taskId);
    const controller = new AbortController();
    const signal = controller.signal;
    let cursor = 0;
    let source: EventSource | undefined;
    let reconnectTimer: number | undefined;
    let flushTimer: number | undefined;
    let refreshTimer: number | undefined;
    let refreshPending: Promise<void> | undefined;
    let refreshAgain = false;
    let eventBuffer: TaskEvent[] = [];
    setLive({ id: taskId, detail: null, events: [], error: "", disconnected: false });

    const apply = (transform: (current: Live) => Live) => {
      if (!signal.aborted) setLive(current => current?.id === taskId ? transform(current) : current);
    };
    async function refresh() {
      if (signal.aborted) return;
      if (refreshPending) {
        refreshAgain = true;
        return refreshPending;
      }
      refreshPending = (async () => {
        do {
          refreshAgain = false;
          try {
            const detail = await api<Detail>(path + "/workbench", undefined, "GET", signal);
            if (signal.aborted) return;
            apply(current => current.detail && current.detail.task.revision >= detail.task.revision
              ? current : { ...current, detail, error: "" });
            updateRef.current(detail.task);
          } catch (error) {
            apply(current => ({ ...current, error: describeError(error) }));
          }
        } while (refreshAgain && !signal.aborted);
      })();
      try { await refreshPending; } finally { refreshPending = undefined; }
    }
    refreshRef.current = refresh;

    function append(batch: TaskEvent[]) {
      const incoming = batch.filter(event => event.seq > cursor);
      if (!incoming.length) return;
      cursor = incoming.at(-1)!.seq;
      apply(current => ({ ...current, events: [...current.events, ...incoming] }));
    }
    function stream() {
      if (signal.aborted) return;
      source = new EventSource("/api" + path + "/events?stream=true&after=" + cursor);
      source.onopen = () => {
        apply(current => ({ ...current, disconnected: false }));
        void refresh();
      };
      source.onerror = () => apply(current => ({ ...current, disconnected: true }));
      source.onmessage = message => {
        try {
          const event = JSON.parse(message.data) as TaskEvent;
          eventBuffer.push(event);
          if (flushTimer === undefined) flushTimer = window.setTimeout(() => {
            const batch = eventBuffer;
            eventBuffer = [];
            flushTimer = undefined;
            append(batch);
          }, 80);
          if (!event.kind.startsWith("agent.") && refreshTimer === undefined) {
            refreshTimer = window.setTimeout(() => {
              refreshTimer = undefined;
              void refresh();
            }, 180);
          }
        } catch { /* The event stream reconnects from the last accepted cursor. */ }
      };
    }
    async function history() {
      try {
        for (;;) {
          const batch = await api<TaskEvent[]>(path + "/events?after=" + cursor, undefined, "GET", signal);
          if (signal.aborted) return;
          append(batch);
          if (batch.length < 500) break;
        }
        stream();
      } catch {
        apply(current => ({ ...current, disconnected: true }));
        if (!signal.aborted) reconnectTimer = window.setTimeout(() => void history(), 2000);
      }
    }
    void refresh();
    void history();
    return () => {
      controller.abort();
      source?.close();
      window.clearTimeout(reconnectTimer);
      window.clearTimeout(flushTimer);
      window.clearTimeout(refreshTimer);
    };
  }, [id]);

  return {
    detail: live?.id === id ? live?.detail ?? null : null,
    events: live?.id === id ? live?.events ?? [] : [],
    error: live?.id === id ? live?.error ?? "" : "",
    disconnected: live?.id === id ? live?.disconnected ?? false : false,
    refresh: () => refreshRef.current(),
  };
}
