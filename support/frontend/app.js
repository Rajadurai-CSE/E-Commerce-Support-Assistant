import { api, post } from "./api.js";
import { $, date, el, humanize, toast } from "./ui.js";

const state = { tickets: [], selected: null, detail: null, status: "", search: "", refreshing: false, actionPending: false, messages: "", generation: 0, detailRequest: 0 };
const actionKeys = new Map();

function setConnection(connected) {
  $("#connection-indicator").classList.toggle("connected", connected);
  $("#connection-text").textContent = connected ? "Connected" : "Connection unavailable";
  if (connected) $("#last-refresh").textContent = `Updated ${new Intl.DateTimeFormat("en-IN", { hour: "2-digit", minute: "2-digit" }).format(new Date())}`;
}

function showError(error) {
  $("#action-error").textContent = error.message;
  $("#action-error").hidden = false;
}

function renderQueue() {
  const matching = state.tickets.filter(ticket => `${ticket.ticket_number} ${ticket.title} ${ticket.description}`.toLowerCase().includes(state.search));
  const queue = $("#ticket-queue");
  if (!matching.length) {
    const empty = el("div", "queue-empty");
    empty.append(el("span", "", "○"), el("h3", "", state.search ? "No matching tickets" : "All clear here."), el("p", "", state.search ? "Try another search." : "Customer support requests will appear in this queue."));
    queue.replaceChildren(empty);
    return;
  }
  queue.replaceChildren(...matching.map(ticket => {
    const row = el("button", `queue-ticket ${state.selected === ticket.id ? "selected" : ""}`);
    row.type = "button";
    row.setAttribute("aria-pressed", String(state.selected === ticket.id));
    const top = el("div", "queue-ticket-top");
    top.append(el("span", "ticket-reference", ticket.ticket_number), el("span", `status-badge status-${ticket.status}`, humanize(ticket.status)));
    row.append(top, el("h3", "", ticket.title), el("p", "ticket-excerpt", ticket.description), el("small", "muted", `Opened ${date(ticket.created_at)}`));
    row.addEventListener("click", () => selectTicket(ticket.id));
    return row;
  }));
}

async function refresh() {
  if (state.refreshing || state.actionPending) return;
  state.refreshing = true;
  const requestedStatus = state.status;
  try {
    const params = new URLSearchParams({ limit: "100" });
    if (requestedStatus) params.set("status", requestedStatus);
    const result = await api(`/tickets?${params}`);
    if (requestedStatus !== state.status) return;
    state.tickets = result.items || [];
    $("#queue-count").textContent = `${result.total ?? state.tickets.length} ${(result.total ?? state.tickets.length) === 1 ? "ticket" : "tickets"}${state.status ? ` · ${humanize(state.status)}` : " in the queue"}`;
    $("#queue-error").hidden = true;
    setConnection(true);
    renderQueue();
    if (state.selected) await loadSelected();
  } catch (error) {
    if (requestedStatus !== state.status) return;
    setConnection(false);
    $("#queue-error").textContent = error.message;
    $("#queue-error").hidden = false;
  } finally {
    state.refreshing = false;
    if (requestedStatus !== state.status) refresh();
  }
}

async function selectTicket(id) {
  if (state.actionPending) return;
  state.selected = id;
  state.detail = null;
  state.messages = "";
  state.generation++;
  $("#update-input").value = "";
  $("#meaningful").checked = $("#urgent").checked = false;
  $("#resolution-input").value = "";
  $("#action-error").hidden = true;
  $("#no-case").hidden = true;
  $("#case-panel").hidden = false;
  $("#case-title").textContent = "Opening case…";
  $("#customer-conversation").replaceChildren(el("p", "loading-copy", "Loading conversation…"));
  renderDetail();
  renderQueue();
  await loadSelected();
}

async function loadSelected() {
  const id = state.selected;
  const generation = state.generation;
  const request = ++state.detailRequest;
  const current = () => state.selected === id && state.generation === generation && request === state.detailRequest;
  try {
    const detail = await api(`/tickets/${id}`);
    if (!current()) return;
    if (!detail.conversation && detail.conversation_id) detail.conversation = await api(`/conversations/${detail.conversation_id}`);
    if (!current()) return;
    state.detail = detail;
    renderDetail();
  } catch (error) { if (current()) showError(error); }
}

function renderDetail() {
  const ticket = state.detail;
  if (!ticket) {
    for (const id of ["claim-button", "live-button", "end-live-button", "send-update", "resolve-button", "update-input", "resolution-input"]) $(`#${id}`).disabled = true;
    for (const id of ["case-reference", "case-meta", "case-status", "case-description", "conversation-state", "message-count", "case-facts", "case-events"]) $(`#${id}`).replaceChildren();
    return;
  }
  const conversation = ticket.conversation;
  const resolved = ticket.status === "resolved";
  const live = conversation?.mode === "human";
  $("#case-reference").textContent = ticket.ticket_number;
  $("#case-title").textContent = ticket.title;
  $("#case-meta").textContent = `${humanize(ticket.issue_type)} · Opened ${date(ticket.created_at)}`;
  $("#case-status").className = `status-badge status-${ticket.status}`;
  $("#case-status").textContent = humanize(ticket.status);
  $("#case-description").textContent = ticket.description;
  $("#claim-button").disabled = state.actionPending || resolved || Boolean(ticket.claimed_at);
  $("#claim-button").textContent = ticket.claimed_at ? "Picked for review ✓" : "Pick for review";
  $("#live-button").hidden = live || resolved || !conversation?.wait_expires_at;
  $("#live-button").disabled = state.actionPending || !conversation;
  $("#end-live-button").hidden = !live;
  $("#end-live-button").disabled = state.actionPending;
  $("#conversation-state").textContent = ({ ai: "Assistant conversation", waiting_for_human: "Customer waiting · input paused", follow_up: "Asynchronous follow-up · customer input paused", human: "Live conversation · customer can reply", closed: "Conversation closed" })[conversation?.mode] || "No conversation attached";
  $("#update-form").hidden = resolved || !conversation;
  $("#resolution-section").hidden = resolved;
  $("#send-update").disabled = state.actionPending;
  $("#resolve-button").disabled = state.actionPending;
  $("#update-input").disabled = $("#meaningful").disabled = $("#urgent").disabled = state.actionPending || resolved;
  $("#resolution-input").disabled = state.actionPending || resolved;
  renderMessages(conversation?.messages || []);
  const facts = $("#case-facts");
  const context = ticket.commerce_context || {};
  facts.replaceChildren();
  for (const [label, value] of [
    ["Customer", context.customer_name || context.customer?.display_name || ticket.customer_id],
    ["Order", context.order_number || context.order?.order_number || ticket.order_id || "General inquiry"],
    ["Response", humanize(ticket.response_status)],
    ...(conversation?.handoff_summary ? [["Handoff", conversation.handoff_summary]] : []),
    ...(conversation?.completed_checks || []).map(item => [humanize(item.check), humanize(item.result)]),
    ["Original response deadline", ticket.response_due_at ? date(ticket.response_due_at) : "Not specified"],
    ["Picked for review", ticket.claimed_at ? date(ticket.claimed_at) : "Not yet picked"],
  ]) {
    const row = el("div", "fact"); row.append(el("span", "muted", label), el("p", "", value)); facts.append(row);
  }
  const events = $("#case-events");
  events.replaceChildren(...(ticket.events || []).map(event => {
    const row = el("li"); row.append(el("p", "", event.summary || humanize(event.event_type)), el("small", "muted", date(event.created_at))); return row;
  }));
  if (!events.children.length) events.append(el("li", "muted", "No case updates yet."));
}

function renderMessages(messages) {
  const signature = JSON.stringify(messages);
  if (signature === state.messages) return;
  const feed = $("#customer-conversation");
  const nearBottom = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 100;
  state.messages = signature;
  if (!messages.length) {
    feed.replaceChildren(el("p", "muted", "There are no conversation messages for this case yet."));
    $("#message-count").textContent = "";
    return;
  }
  feed.replaceChildren(...messages.map(message => {
    const row = el("article", `message message-${message.sender_type}`);
    const meta = el("div", "message-meta");
    meta.append(el("strong", "", ({ customer: "Customer", assistant: "STILL. assistant", agent: "Support", system: "System update" })[message.sender_type] || "Update"), el("small", "", date(message.created_at)));
    row.append(meta, el("p", "message-body", message.content));
    if (message.citations?.length) {
      const sources = el("div", "sources");
      message.citations.forEach(source => sources.append(el("span", "", source.title || source.reference || "Policy source")));
      row.append(sources);
    }
    return row;
  }));
  $("#message-count").textContent = `${messages.length} messages`;
  if (nearBottom) feed.scrollTop = feed.scrollHeight;
}

async function action(name, payload = {}) {
  if (!state.selected || !state.detail || state.actionPending) return;
  state.actionPending = true;
  $("#action-error").hidden = true;
  renderDetail();
  const id = state.selected;
  const fingerprint = JSON.stringify({ id, name, ...payload });
  if (!actionKeys.has(fingerprint)) actionKeys.set(fingerprint, crypto.randomUUID());
  try {
    await post(`/tickets/${id}/${name}`, { ...payload, request_id: actionKeys.get(fingerprint) });
    actionKeys.delete(fingerprint);
    if (name === "updates") {
      $("#update-input").value = "";
      $("#meaningful").checked = $("#urgent").checked = false;
    }
    if (name === "resolve") $("#resolution-input").value = "";
    await loadSelected();
    toast(({ claim: "Ticket picked for review.", live: "Live conversation started.", "end-live": "Live chat ended. Investigation can continue here.", updates: "Update posted to the customer.", resolve: "Ticket resolved and customer notified." })[name]);
  } catch (error) { showError(error); }
  finally {
    state.actionPending = false;
    renderDetail();
    refresh();
  }
}

$("#refresh-queue").addEventListener("click", refresh);
$("#queue-search").addEventListener("input", event => { state.search = event.target.value.trim().toLowerCase(); renderQueue(); });
document.querySelectorAll("[data-status]").forEach(button => {
  button.setAttribute("aria-pressed", String(button.dataset.status === state.status));
  button.addEventListener("click", () => {
    state.status = button.dataset.status;
    document.querySelectorAll("[data-status]").forEach(item => {
      item.classList.toggle("selected", item === button);
      item.setAttribute("aria-pressed", String(item === button));
    });
    refresh();
  });
});
$("#claim-button").addEventListener("click", () => action("claim"));
$("#live-button").addEventListener("click", () => action("live"));
$("#end-live-button").addEventListener("click", () => action("end-live"));
$("#update-form").addEventListener("submit", event => { event.preventDefault(); const content = $("#update-input").value.trim(); if (content) action("updates", { content, meaningful: $("#meaningful").checked, urgent: $("#urgent").checked }); });
$("#resolve-form").addEventListener("submit", event => { event.preventDefault(); const resolution = $("#resolution-input").value.trim(); if (resolution) action("resolve", { resolution }); });
refresh();
setInterval(refresh, 3000);
