export async function api(path, options = {}) {
  let response;
  try {
    response = await fetch(`/api/v1${path}`, { ...options, headers: { "Content-Type": "application/json", ...options.headers } });
  } catch {
    throw new Error("The support service is unreachable. Please check the connection and try again.");
  }
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = body?.detail;
    const message = typeof detail === "string" ? detail : Array.isArray(detail) ? detail.map(item => item.msg).join(". ") : detail?.message;
    throw new Error(message || "The action could not be completed. Please try again.");
  }
  return body;
}

export const post = (path, body) => api(path, { method: "POST", body: JSON.stringify(body) });
