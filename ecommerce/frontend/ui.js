export const $ = selector => document.querySelector(selector);
export const money = (minor, currency = "INR") => new Intl.NumberFormat("en-IN", {
  style: "currency", currency, minimumFractionDigits: 0, maximumFractionDigits: 2,
}).format(minor / 100);
export const date = value => value ? new Intl.DateTimeFormat("en-IN", {
  day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
}).format(new Date(value)) : "Not available";
export const humanize = value => String(value || "").replaceAll("_", " ");
export const categoryName = value => ({ tshirts: "T-shirts", knitwear: "Knitwear" }[value] || humanize(value).replace(/^./, c => c.toUpperCase()));

export function el(tag, className = "", text = null) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== null) node.textContent = text;
  return node;
}

export function button(text, className, action) {
  const node = el("button", className, text);
  node.type = "button";
  if (action) node.addEventListener("click", action);
  return node;
}

export function empty(container, title, message = "") {
  const block = el("div", "empty-state");
  block.append(el("h3", "", title));
  if (message) block.append(el("p", "", message));
  container.replaceChildren(block);
}

export function showError(container, error) {
  const node = el("p", "error-message", error.message || String(error));
  node.setAttribute("role", "alert");
  container.replaceChildren(node);
}

let toastTimer;
export function toast(message) {
  const node = $("#toast");
  clearTimeout(toastTimer);
  node.textContent = message;
  node.hidden = false;
  toastTimer = setTimeout(() => { node.hidden = true; }, 3600);
}

export function badge(status) {
  return el("span", `status-badge status-${status}`, humanize(status));
}

export function initDialogs() {
  document.querySelectorAll("dialog").forEach(dialog => {
    dialog.querySelectorAll("[data-close]").forEach(close => close.addEventListener("click", () => dialog.close()));
    dialog.addEventListener("click", event => { if (event.target === dialog) dialog.close(); });
  });
}

const palette = {
  "light blue": "#91afc1", "dark blue": "#344b64", "mid blue": "#65859e", blue: "#7593ac",
  navy: "#344359", black: "#363735", white: "#e8e5da", "off white": "#e8e2d4", grey: "#9c9d95",
  green: "#66816b", olive: "#767c5a", sage: "#a2b29b", beige: "#c7b694", sand: "#c5b394",
  oat: "#d4c5aa", charcoal: "#666962", rust: "#b87957", cream: "#e5ddc9", brown: "#947259",
};

export function productArt(product, className = "") {
  const frame = el("div", `product-art ${className}`);
  frame.style.setProperty("--garment", palette[product.attributes?.color] || "#a2ab9a");
  const namespace = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(namespace, "svg");
  svg.setAttribute("viewBox", "0 0 300 360");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", `${product.attributes?.color || ""} ${product.title}`);
  const use = document.createElementNS(namespace, "use");
  const known = ["jeans", "tshirts", "shoes", "jackets", "bags", "shirts", "knitwear", "trousers"];
  use.setAttribute("href", `/assets/products.svg#${known.includes(product.category) ? product.category : "tshirts"}`);
  svg.append(use);
  frame.append(svg);
  return frame;
}
