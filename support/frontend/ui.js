export const $ = selector => document.querySelector(selector);
export const humanize = value => String(value || "").replaceAll("_", " ");
export const date = value => value ? new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }).format(new Date(value)) : "Not set";
export function el(tag, className = "", text = null) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== null) node.textContent = text;
  return node;
}
let timer;
export function toast(message) {
  clearTimeout(timer);
  $("#toast").textContent = message;
  $("#toast").hidden = false;
  timer = setTimeout(() => { $("#toast").hidden = true; }, 3500);
}
