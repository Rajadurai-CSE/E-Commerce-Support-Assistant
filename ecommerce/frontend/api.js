export async function api(path, options = {}) {
  let response;
  try {
    response = await fetch(`/api/v1${path}`, {
      ...options,
      headers: { "Content-Type": "application/json", ...options.headers },
    });
  } catch {
    throw new Error("We couldn’t reach the store. Please check your connection and try again.");
  }
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = body?.detail;
    let message = typeof detail === "string" ? detail : detail?.message;
    if (Array.isArray(detail)) message = detail.map(item => item.msg).join(". ");
    const error = new Error(message || "This request couldn’t be completed. Please try again.");
    error.code = detail?.code;
    throw error;
  }
  return body;
}

export const post = (path, body, headers = {}) => api(path, {
  method: "POST", body: JSON.stringify(body), headers,
});
export const customerPath = customer => `/customers/${encodeURIComponent(customer.id)}`;
