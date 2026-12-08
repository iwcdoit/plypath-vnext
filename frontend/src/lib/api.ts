export class ApiError extends Error {
  constructor(message: string, readonly code?: string, readonly status?: number) { super(message); }
}

export async function api<T>(path: string, body?: unknown, method = "POST", signal?: AbortSignal): Promise<T> {
  const abort = AbortSignal.timeout(path === "/health" ? 4000 : body === undefined ? 12000 : 60000);
  const requestSignal = new AbortController();
  const cancel = () => requestSignal.abort();
  signal?.addEventListener("abort", cancel, { once: true });
  abort.addEventListener("abort", cancel, { once: true });
  if (signal?.aborted) cancel();
  try {
    const response = await fetch("/api" + path, {
      signal: requestSignal.signal,
      ...(body === undefined ? {} : { method, headers: { "Content-Type": "application/json", "X-Plypath-Request": "1" }, body: JSON.stringify(body) }),
    });
    const data = await response.json().catch(() => null);
    if (!response.ok) {
      const detail = Array.isArray(data?.detail) ? data.detail.map((item: {msg:string}) => item.msg).join("，") : data?.detail;
      throw new ApiError(data?.message || detail || "请求未完成", data?.error, response.status);
    }
    return data as T;
  } catch (error) {
    if (abort.aborted) throw new ApiError("本地服务响应超时。可重新连接查看任务状态。", "timeout");
    throw error;
  } finally {
    signal?.removeEventListener("abort", cancel);
    abort.removeEventListener("abort", cancel);
  }
}

export const taskPath = (id: string) => "/tasks/" + encodeURIComponent(id);
export const artifactPath = (ref: string) => "/api/artifacts/" + ref.split("/").map(encodeURIComponent).join("/");
export const describeError = (error: unknown) => error instanceof Error ? error.message : "请求未完成";

declare global {
  interface Window {
    plypathDesktopTheme?: string;
    webkit?: { messageHandlers?: {
      plypathDesktop?: { postMessage(value: Record<string,string>): void };
      plypathDesktopClipboard?: { postMessage(value: string): Promise<boolean> };
    } };
  }
}
export const desktop = () => window.webkit?.messageHandlers?.plypathDesktop;

export async function copyText(value:string) {
  const native = window.webkit?.messageHandlers?.plypathDesktopClipboard;
  if (native) {
    if (!await native.postMessage(value)) throw new Error("无法写入系统剪贴板");
    return;
  }
  await navigator.clipboard.writeText(value);
}
