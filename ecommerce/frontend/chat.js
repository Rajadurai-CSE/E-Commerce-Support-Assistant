import { api, customerPath, post } from "./api.js";
import { $, button, date, el, empty, humanize, showError, toast } from "./ui.js";

export function createChat(getCustomer) {
  let conversation = null;
  let busy = false;
  let generation = 0;
  let notifications = [];
  let lastMessages = "";
  let orderOptionsRequest = 0;
  let ticketsRequest = 0;
  let notificationsRequest = 0;
  const requestKeys = new Map();

  const path = () => `${customerPath(getCustomer())}/conversations/${conversation.id}`;
  const isCurrent = (customer, ownGeneration) => getCustomer()?.id === customer.id && generation === ownGeneration;

  async function postOnce(endpoint, payload, keyField = "request_id") {
    const fingerprint = JSON.stringify({ endpoint, ...payload });
    if (!requestKeys.has(fingerprint)) requestKeys.set(fingerprint, crypto.randomUUID());
    const result = await post(endpoint, { ...payload, [keyField]: requestKeys.get(fingerprint) });
    requestKeys.delete(fingerprint);
    return result;
  }

  function status(message, error = false) {
    const node = $("#chat-status");
    node.textContent = message;
    node.classList.toggle("error-message", error);
    node.hidden = !message;
  }

  function setBusy(value) {
    busy = value;
    renderControls();
  }

  function finishRequest(ownGeneration) {
    if (generation !== ownGeneration) return;
    const error = $("#chat-status").classList.contains("error-message") ? $("#chat-status").textContent : "";
    busy = false;
    renderControls();
    if (error) status(error, true);
  }

  function renderControls() {
    const allowed = Boolean(conversation?.can_send_message) && !busy;
    $("#chat-input").disabled = !allowed;
    $("#chat-send").disabled = !allowed;
    $("#chat-order").disabled = busy;
    const mode = conversation?.mode;
    const pending = mode === "ai" && Boolean(conversation.confirmation_id);
    const eligible = !pending && mode === "ai" && conversation.escalation_eligible === true;
    const linked = Boolean(conversation?.ticket_id);
    const waiting = mode === "waiting_for_human" || (mode === "follow_up" && conversation?.handoff_id);
    const expired = waiting && mode === "follow_up";
    $("#chat-choices").hidden = busy || !(pending || waiting || eligible || linked);
    const confirm = $('[data-choice="confirm"]');
    confirm.hidden = !pending;
    confirm.textContent = conversation?.confirmation_action === "ticket" ? "Confirm and open ticket" : "Confirm and join queue";
    $('[data-choice="decline"]').hidden = !pending;
    $('[data-choice="keep_waiting"]').hidden = !expired;
    $('[data-choice="ticket"]').hidden = !expired;
    $('[data-choice="ticket"]').textContent = linked ? "Return to ticket" : "Switch to ticket";
    $('[data-choice="cancel"]').hidden = !waiting || (linked && expired);
    $("#chat-ticket").hidden = !linked;
    $('[data-choice="connect"]').hidden = !eligible;
    $('[data-choice="wait"]').hidden = !eligible || !linked || conversation.escalation_choice === "wait";
    if (conversation && [...$("#chat-order").options].some(option => option.value === (conversation.order_id || ""))) $("#chat-order").value = conversation.order_id || "";
    $("#chat-subtitle").textContent = ({ ai: "STILL. customer care", human: "Connected to human support", waiting_for_human: "Waiting for a support agent", follow_up: expired ? "Choose how to continue" : "Waiting for an update", closed: "This conversation is closed" })[mode] || "STILL. customer care";
    if (busy) status("One moment…");
    else if (pending) status("Use the buttons to confirm, or send a new message to change your request.");
    else if (expired) status("No agent has joined yet. Choose how to continue.");
    else if (mode === "waiting_for_human") {
      const remaining = conversation.wait_expires_at ? Math.max(0, Math.ceil((new Date(conversation.wait_expires_at) - Date.now()) / 1000)) : null;
      status(remaining === null ? "Your request is pending. We’ll update you here." : `Your request is pending. Checking availability · ${Math.floor(remaining / 60)}:${String(remaining % 60).padStart(2, "0")}`);
    } else if (mode === "follow_up") status("Your case is saved for follow-up. We’ll notify you here when support posts an update.");
    else if (mode === "closed") status(linked ? "This case is closed. You can follow up from your tickets." : "Live chat ended. Open a new chat if you need help.");
    else if (eligible && conversation.response_status === "overdue") status("The ticket response deadline has passed. You can keep waiting or connect to support.");
    else if (mode === "ai" && conversation.response_status === "pending" && conversation.response_due_at) status(`Support response due by ${date(conversation.response_due_at)}.`);
    else status("");
  }

  function render() {
    const feed = $("#chat-messages");
    const signature = JSON.stringify(conversation?.messages || []);
    if (signature !== lastMessages || !feed.children.length) {
      const nearBottom = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 100;
      const messages = conversation?.messages || [];
      if (!messages.length) {
        const intro = el("div", "chat-welcome");
        intro.append(el("span", "chat-welcome-mark", "✳"), el("h3", "", "A little help, right here."), el("p", "", "Ask about a delivery, a refund, a support ticket or our policies."));
        const prompts = el("div", "chat-prompts");
        for (const prompt of ["Where is my order?", "What is the refund policy?", "I need help with a missing item."]) prompts.append(button(prompt, "prompt-button", () => send(prompt)));
        intro.append(prompts);
        feed.replaceChildren(intro);
      } else {
        feed.replaceChildren(...messages.map(message => {
          const row = el("div", `chat-message message-${message.sender_type}`);
          row.append(el("span", "message-label", ({ customer: "You", assistant: "STILL. assistant", agent: "Support", system: "Update" })[message.sender_type] || "Update"));
          row.append(el("p", "message-body", message.content));
          if (message.citations?.length) {
            const sources = el("div", "message-sources");
            message.citations.forEach(citation => sources.append(el("span", "source-tag", citation.title || citation.reference || "Policy source")));
            row.append(sources);
          }
          return row;
        }));
      }
      lastMessages = signature;
      if (nearBottom || messages.at(-1)?.sender_type === "customer") feed.scrollTop = feed.scrollHeight;
    }
    renderControls();
  }

  async function loadOrderOptions(selected = "") {
    const request = ++orderOptionsRequest;
    const customer = getCustomer();
    const select = $("#chat-order");
    select.replaceChildren(new Option("General question", ""));
    if (!customer) return;
    try {
      const result = await api(`${customerPath(customer)}/orders?limit=100`);
      if (getCustomer()?.id !== customer.id || request !== orderOptionsRequest) return;
      result.items.forEach(order => select.append(new Option(order.order_number, order.id)));
      select.value = selected || "";
    } catch (error) { if (getCustomer()?.id === customer.id && request === orderOptionsRequest) status(error.message, true); }
  }

  async function open(orderId) {
    const customer = getCustomer();
    if (!customer) return toast("Please choose a customer first.");
    $("#chat-panel").hidden = false;
    $("#chat-launcher").setAttribute("aria-expanded", "true");
    if (conversation && conversation.mode !== "closed" && (orderId === undefined || (conversation.order_id || null) === orderId)) {
      const ownGeneration = generation;
      await loadOrderOptions(conversation.order_id);
      if (!isCurrent(customer, ownGeneration)) return;
      render();
      return refresh();
    }
    orderId = orderId || null;
    const ownGeneration = ++generation;
    conversation = null;
    lastMessages = "";
    $("#chat-messages").replaceChildren(el("p", "loading-copy", "Opening support…"));
    setBusy(true);
    await loadOrderOptions(orderId);
    if (!isCurrent(customer, ownGeneration)) return;
    try {
      const conversations = await api(`${customerPath(customer)}/conversations?limit=100`);
      if (!isCurrent(customer, ownGeneration)) return;
      const match = conversations.items.find(item => (item.order_id || null) === (orderId || null) && item.mode !== "closed");
      const result = match ? await api(`${customerPath(customer)}/conversations/${match.id}`) : await post(`${customerPath(customer)}/conversations`, { order_id: orderId, issue_type: null });
      if (!isCurrent(customer, ownGeneration)) return;
      conversation = result;
      render();
    } catch (error) {
      if (!isCurrent(customer, ownGeneration)) return;
      status(error.message, true);
      const feed = $("#chat-messages");
      empty(feed, "We couldn’t open support just yet.", error.message);
      feed.append(button("Try again", "secondary-button", () => open(orderId)));
    } finally {
      finishRequest(ownGeneration);
    }
  }

  async function openConversation(id) {
    const customer = getCustomer();
    if (!customer) return;
    const ownGeneration = ++generation;
    conversation = null;
    $("#chat-messages").replaceChildren(el("p", "loading-copy", "Opening support…"));
    setBusy(true);
    $("#chat-panel").hidden = false;
    $("#chat-launcher").setAttribute("aria-expanded", "true");
    try {
      const result = await api(`${customerPath(customer)}/conversations/${id}`);
      if (!isCurrent(customer, ownGeneration)) return;
      conversation = result;
      lastMessages = "";
      await loadOrderOptions(conversation.order_id);
      if (!isCurrent(customer, ownGeneration)) return;
      render();
    } catch (error) { if (isCurrent(customer, ownGeneration)) status(error.message, true); }
    finally { finishRequest(ownGeneration); }
  }

  async function refresh() {
    if (busy || !conversation || !getCustomer()) return;
    const id = conversation.id;
    const ownGeneration = generation;
    try {
      const latest = await api(path());
      if (ownGeneration !== generation || id !== conversation?.id || latest.version < conversation.version) return;
      conversation = latest;
      render();
    } catch (error) { if (ownGeneration === generation && id === conversation?.id) status(error.message, true); }
  }

  async function send(content) {
    content = content.trim();
    if (!content || busy || !conversation?.can_send_message) return;
    const ownGeneration = generation;
    const endpoint = path();
    setBusy(true);
    $("#chat-input").value = "";
    try {
      const result = await postOnce(endpoint + "/messages", { content }, "client_message_id");
      if (ownGeneration !== generation) return;
      conversation = result.conversation || result;
      render();
      $("#chat-messages").scrollTop = $("#chat-messages").scrollHeight;
    } catch (error) {
      if (ownGeneration !== generation) return;
      $("#chat-input").value = content;
      status(error.message, true);
    } finally {
      finishRequest(ownGeneration);
    }
  }

  async function choice(value) {
    if (busy || !conversation) return;
    const ownGeneration = generation;
    const endpoint = path() + "/choice";
    setBusy(true);
    try {
      const result = await postOnce(endpoint, {
        choice: value,
        confirmation_id: conversation.confirmation_id,
        handoff_id: conversation.handoff_id,
      });
      if (ownGeneration !== generation) return;
      conversation = result;
      render();
    } catch (error) { if (ownGeneration === generation) status(error.message, true); }
    finally { finishRequest(ownGeneration); }
  }

  async function showTickets(ticketId = null) {
    const customer = getCustomer();
    const request = ++ticketsRequest;
    const current = () => getCustomer()?.id === customer?.id && request === ticketsRequest;
    const dialog = $("#tickets-dialog");
    if (!dialog.open) dialog.showModal();
    const list = $("#tickets-list");
    if (!customer) return empty(list, "Choose a customer to see support tickets.");
    list.replaceChildren(el("p", "loading-copy", "Checking your tickets…"));
    try {
      const result = ticketId
        ? { items: [await api(`${customerPath(customer)}/tickets/${ticketId}`)] }
        : await api(`${customerPath(customer)}/tickets?limit=100`);
      if (!current()) return;
      if (!result.items.length) return empty(list, "Nothing to follow up on.", "Support tickets will appear here when a case needs further attention.");
      list.replaceChildren(...result.items.map(ticket => {
        const card = el("article", "ticket-card");
        const top = el("div", "ticket-card-top");
        top.append(el("strong", "", ticket.ticket_number), el("span", `status-badge status-${ticket.status}`, humanize(ticket.status)));
        card.append(top, el("h3", "", ticket.title), el("p", "muted", ticket.description));
        if (ticket.progress_summary) card.append(el("p", "", `Support update · ${ticket.progress_summary}`));
        if (ticket.response_status === "overdue") card.append(el("p", "muted", "Support response overdue"));
        else if (ticket.response_status === "pending" && ticket.response_due_at) card.append(el("p", "muted", `Response commitment: ${date(ticket.response_due_at)}`));
        const actions = el("div", "order-actions");
        actions.append(button("View updates", "secondary-button", async () => {
          if (!current()) return;
          try {
            const detail = await api(`${customerPath(customer)}/tickets/${ticket.id}`);
            if (!current()) return;
            const history = card.querySelector(".ticket-history") || el("div", "ticket-history");
            history.replaceChildren(...(detail.events || []).map(event => {
              const row = el("div"); row.append(el("p", "", event.summary), el("small", "muted", date(event.created_at))); return row;
            }));
            if (!history.children.length) history.append(el("p", "muted", "Your ticket is saved. Updates will appear here."));
            card.append(history);
          } catch (error) { if (current()) toast(error.message); }
        }));
        if (ticket.status === "resolved") {
          const followUp = button("Follow up", "text-button", async () => {
            if (!current() || followUp.disabled) return;
            followUp.disabled = true;
            try {
              const result = await postOnce(`${customerPath(customer)}/tickets/${ticket.id}/reopen`, {});
              if (!current()) return;
              dialog.close();
              await openConversation(result.id);
            } catch (error) { if (current()) toast(error.message); }
            finally { followUp.disabled = false; }
          });
          actions.append(followUp);
        } else if (ticket.conversation_id) actions.append(button("Open conversation", "text-button", () => {
          if (!current()) return;
          dialog.close();
          openConversation(ticket.conversation_id);
        }));
        card.append(actions);
        return card;
      }));
    } catch (error) { if (current()) showError(list, error); }
  }

  async function loadNotifications() {
    if (!getCustomer()) return;
    const id = getCustomer().id;
    try {
      const result = await api(`${customerPath(getCustomer())}/notifications?after=0`);
      if (getCustomer()?.id !== id) return;
      notifications = result.items || [];
      const count = notifications.filter(item => !item.read_at).length;
      $("#notification-count").textContent = count;
      $("#notification-count").hidden = !count;
      $("#notifications-button").setAttribute("aria-label", `Notifications${count ? `, ${count} unread` : ""}`);
    } catch { /* The store remains usable when support is temporarily unavailable. */ }
  }

  async function showNotifications() {
    const customer = getCustomer();
    const request = ++notificationsRequest;
    const current = () => getCustomer()?.id === customer?.id && request === notificationsRequest;
    const dialog = $("#notifications-dialog");
    if (!dialog.open) dialog.showModal();
    const list = $("#notifications-list");
    if (!customer) return empty(list, "Choose a customer to see updates.");
    list.replaceChildren(el("p", "loading-copy", "Checking your updates…"));
    try {
      const result = await api(`${customerPath(customer)}/notifications?after=0`);
      if (!current()) return;
      notifications = result.items || [];
      if (!notifications.length) return empty(list, "You’re all caught up.", "We’ll keep your order and support updates here.");
      list.replaceChildren(...[...notifications].reverse().map(notification => {
        const row = button("", `notification-row ${notification.read_at ? "" : "unread"}`, async () => {
          if (!current() || row.disabled) return;
          row.disabled = true;
          try {
            await post(`${customerPath(customer)}/notifications/${notification.id}/read`, {});
            if (!current()) return;
            dialog.close();
            await loadNotifications();
            if (!current()) return;
            if (notification.conversation_id) await openConversation(notification.conversation_id);
            else await showTickets();
          } catch (error) { if (current()) toast(error.message); }
          finally { row.disabled = false; }
        });
        row.append(el("span", "", notification.text), el("small", "muted", date(notification.created_at)));
        return row;
      }));
    } catch (error) { if (current()) showError(list, error); }
  }

  function reset() {
    generation++;
    orderOptionsRequest++;
    ticketsRequest++;
    notificationsRequest++;
    conversation = null;
    busy = false;
    lastMessages = "";
    notifications = [];
    $("#chat-panel").hidden = true;
    $("#chat-launcher").setAttribute("aria-expanded", "false");
    $("#notification-count").hidden = true;
    $("#notifications-button").setAttribute("aria-label", "Notifications");
    $("#chat-input").value = "";
    $("#chat-messages").replaceChildren();
    for (const id of ["tickets-dialog", "notifications-dialog"]) if ($(`#${id}`).open) $(`#${id}`).close();
    loadNotifications();
  }

  $("#chat-launcher").addEventListener("click", () => $("#chat-panel").hidden ? open() : $("#chat-close").click());
  $("#chat-close").addEventListener("click", () => { $("#chat-panel").hidden = true; $("#chat-launcher").setAttribute("aria-expanded", "false"); });
  $("#chat-order").addEventListener("change", event => open(event.target.value || null));
  $("#chat-form").addEventListener("submit", event => { event.preventDefault(); send($("#chat-input").value); });
  $("#chat-input").addEventListener("keydown", event => { if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); send(event.target.value); } });
  $("#chat-choices").querySelectorAll("[data-choice]").forEach(node => node.addEventListener("click", () => choice(node.dataset.choice)));
  $("#chat-ticket").addEventListener("click", () => showTickets(conversation?.ticket_id));
  $("#tickets-nav").addEventListener("click", () => showTickets());
  $("#notifications-button").addEventListener("click", showNotifications);
  $("#footer-help").addEventListener("click", () => open());
  setInterval(() => { if (!$("#chat-panel").hidden) refresh(); }, 3000);
  setInterval(loadNotifications, 8000);
  return { open, openConversation, reset, showTickets, loadNotifications };
}
