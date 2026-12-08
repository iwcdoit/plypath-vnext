import { useState } from "react";
import type { Options, Task } from "../../lib/types";

function read<T>(key: string, fallback: T): T {
  const stored = sessionStorage.getItem(key);
  try { return JSON.parse(stored ?? "null") ?? fallback; }
  catch { return typeof fallback === "string" && stored !== null ? stored as T : fallback; }
}

export function useStoredDraft<T>(key: string, fallback: T) {
  const [value, put] = useState(() => read(key, fallback));
  const set = (next: T) => {
    put(next);
    sessionStorage.setItem(key, JSON.stringify(next));
  };
  const clear = () => {
    put(fallback);
    sessionStorage.removeItem(key);
  };
  return [value, set, clear] as const;
}

export function baseOptions(task?: Task, defaultOwner?: string): Options {
  return {
    owner_profile_id: task?.current_owner || defaultOwner || "auto",
    priority: "balanced", owner_speed: task?.owner_speed || "native",
    collaboration_preference: task?.collaboration_preference ?? "on_demand",
    preferred_collaborator: task?.preferred_collaborator || null,
    max_parallel_delegations: task?.max_parallel_delegations || 2,
    ...task?.default_execution_options,
  };
}
