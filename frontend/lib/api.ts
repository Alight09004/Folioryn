export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && !(init.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }
  if (init.method && init.method.toUpperCase() !== "GET") {
    headers.set("X-Folioryn-Request", "1");
  }
  const response = await fetch(`/backend${path}`, {
    ...init,
    headers,
    credentials: "include",
    cache: "no-store",
  });
  if (!response.ok) {
    const value = await response.json().catch(() => ({}));
    const detail = typeof value.detail === "string" ? value.detail
      : Array.isArray(value.detail) ? value.detail.map((issue: {loc?: unknown[]; msg?: string}) => {
          const field = Array.isArray(issue.loc) ? issue.loc.filter(part => part !== "body" && part !== "query").join(".") : "";
          return `${field ? `${field}: ` : ""}${issue.msg || "Invalid input"}`;
        }).join("; ")
      : response.status === 422 ? "The request has invalid or missing information. Please check the entered values."
      : `Request failed (${response.status})`;
    throw new ApiError(response.status, detail);
  }
  return response.status === 204 ? (undefined as T) : response.json() as Promise<T>;
}

export function json(body: unknown): RequestInit {
  return { method: "POST", body: JSON.stringify(body) };
}
