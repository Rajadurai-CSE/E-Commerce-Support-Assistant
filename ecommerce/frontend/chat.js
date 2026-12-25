import { api, customerPath, post } from "./api.js";
import { $, button, date, el, empty, humanize, showError, toast } from "./ui.js";

const RECENT_ORDERS = 3;
const ORDER_PAGE_SIZE = 100;

export function createChat(getCustomer) {
  let conversation = null;
  let busy = false;
  let generation = 0;
  let notifications = [];
  let lastMessages = "";
  let orderOptionsRequest = 0;
  let orders = [];
  let orderDetail = null;
  const itemChoices = el("div", "chat-items");
  itemChoices.setAttribute("role", "group");
  itemChoices.setAttribute("aria-label", "Choose an item or the entire order");
  itemChoices.hidden = true;
  let ticketsRequest = 0;
  let notificationsRequest = 0;
  const requestKeys = new Map();
  const quick = el("details", "quick-help");
  const retention = el("div", "chat-retention");
  const notice = el("span");
  const clearDialog = $("#clear-chat-dialog");
  const clearButton = button("Clear chat", "chat-clear", () => {
    if (busy || !conversation?.general_chat_retention_hours) return;
    const target = conversation;
    $("#confirm-clear-chat").onclick = () => clearChat(target);
    clearDialog.showModal();
  });
  clearDialog.addEventListener("close", () => { $("#confirm-clear-chat").onclick = null; });
  retention.hidden = true;
  retention.append(notice, clearButton);
  const shortcuts = el("div", "quick-actions");
  quick.append(el("summary", "", "Quick help"), shortcuts);
  $(".chat-order-label").after(retention, itemChoices, quick);
  let quickScope = "";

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
    const hours = conversation?.general_chat_retention_hours;
    retention.hidden = !hours || mode !== "ai" || linked || Boolean(conversation?.order_id);
    clearButton.disabled = busy || !conversation?.messages?.length;
    if (!retention.hidden) {
      notice.textContent = `Clears after ${hours} ${hours === 1 ? "hour" : "hours"} of inactivity.`;
    }
    const scope = JSON.stringify([conversation?.id, conversation?.order_id, conversation?.selected_order_item_id, linked, pending, mode]);
    if (scope !== quickScope) {
      quickScope = scope;
      quick.open = false;
      renderShortcuts();
      renderItems();
    }
    for (const control of $("#chat-panel").querySelectorAll(".chat-items button, .order-picker button")) control.disabled = busy || mode !== "ai";
    quick.hidden = mode !== "ai" || pending;
    for (const control of quick.querySelectorAll("button, select")) control.disabled = busy;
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
    const signature = JSON.stringify([conversation?.mode, conversation?.messages]);
    if (signature !== lastMessages || !feed.children.length) {
      const nearBottom = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 100;
      const messages = conversation?.messages || [];
      if (!messages.length) {
        const intro = el("div", "chat-welcome");
        intro.append(el("span", "chat-welcome-mark", "✳"), el("h3", "", "A little help, right here."), el("p", "", "Ask about a delivery, a refund, a support ticket or our policies."));
        const prompts = el("div", "chat-prompts");
        const questions = conversation?.order_id
          ? ["Where is my delivery?", "Check my refund status"]
          : ["I need help with an order", "What is the return window?", "How long does standard delivery take?", "How are refunds paid?"];
        for (const prompt of questions) prompts.append(button(prompt, "prompt-button", () => send(prompt)));
        intro.append(prompts);
        feed.replaceChildren(intro);
      } else {
        feed.replaceChildren(...messages.map(message => {
          const row = el("div", `chat-message message-${message.sender_type}`);
          row.append(el("span", "message-label", ({ customer: "You", assistant: "STILL. assistant", agent: "Support", system: "Update" })[message.sender_type] || "Update"));
          row.append(el("p", "message-body", message.content));
          if (message === messages.at(-1) && conversation.mode === "ai" && message.selection === "order" && !conversation.order_id) {
            row.append(orderPicker(message.id));
          }
          if (message.citations?.length) {
            const sources = el("div", "message-sources");
            const labels = new Set(message.citations.map(citation => citation.title || citation.reference || "Policy source"));
            for (const label of labels) sources.append(el("span", "source-tag", label));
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

  function orderPicker(promptId) {
    const picker = el("div", "order-picker");
    function show(rows) {
      picker.replaceChildren();
      for (const order of rows) {
        const card = button("", "chat-order-card", () => open(order.id, promptId));
        const label = el("span");
        label.append(el("strong", "", order.order_number), el("span", "", humanize(order.status)));
        const titles = order.item_titles || [];
        card.append(label, el("small", "", titles.join(", ") || date(order.placed_at)));
        card.title = "Open order chat and continue your question";
        picker.append(card);
      }
      if (!rows.length) picker.append(el("p", "muted", "No orders available."));
      if (rows.length < orders.length) picker.append(button(`View all orders (${orders.length})`, "prompt-button", () => show(orders)));
    }
    show(orders.slice(0, RECENT_ORDERS));
    return picker;
  }

  function renderItems() {
    itemChoices.replaceChildren();
    itemChoices.hidden = !conversation?.order_id || conversation.mode !== "ai" || orderDetail?.id !== conversation.order_id;
    if (itemChoices.hidden) return;
    const selected = conversation.selected_order_item_id || null;
    const option = (id, label) => {
      const control = button(label, "chat-item", () => {
        if (busy) return;
        const prompt = conversation.messages.at(-1);
        const promptId = id && prompt?.selection === "item" ? prompt.id : null;
        if (selected !== id || promptId) selectItem(id, promptId);
      });
      control.setAttribute("aria-pressed", String(selected === id));
      itemChoices.append(control);
    };
    option(null, "Entire order");
    orderDetail.items.forEach((item, index) => {
      const repeated = orderDetail.items.some(other => other.id !== item.id && other.title_snapshot === item.title_snapshot);
      const suffix = repeated ? ` · ${item.sku_snapshot} (#${index + 1})` : "";
      option(item.id, item.title_snapshot + suffix);
    });
  }

  async function selectItem(itemId, promptId = null) {
    const ownGeneration = generation;
    const endpoint = path();
    setBusy(true);
    try {
      const view = await post(endpoint + "/selection", {
        item_id: itemId, prompt_id: promptId, expected_version: conversation.version,
      });
      if (ownGeneration !== generation) return;
      conversation = view;
      render();
      $("#chat-messages").scrollTop = $("#chat-messages").scrollHeight;
    } catch (error) {
      if (ownGeneration === generation) status(error.message, true);
    } finally {
      finishRequest(ownGeneration);
    }
  }

  function renderShortcuts() {
    shortcuts.replaceChildren();
    const add = (label, action) => shortcuts.append(button(label, "prompt-button", () => runAction(action)));
    if (conversation?.ticket_id) add("Ticket status", "ticket");
    if (!conversation?.order_id) {
      shortcuts.append(button("Choose an order above", "prompt-button", () => $("#chat-order").focus()));
      shortcuts.append(button("My tickets", "prompt-button", () => showTickets()));
      return;
    }
    add("Track delivery", "tracking");
    add("Check refund", "refund");
    add("Order details", "details");
    if (!conversation.ticket_id) {
      add("Missing item", "missing_item");
      shortcuts.append(el("p", "quick-note", "A missed delivery or refund promise opens or reuses a support ticket."));
    }
  }

  async function runAction(action, subjectId = null) {
    if (busy || conversation?.mode !== "ai" || conversation.confirmation_id) return;
    const ownGeneration = generation;
    const version = conversation.version;
    setBusy(true);
    try {
      if (!subjectId && ["tracking", "refund", "missing_item"].includes(action)) {
        const order = await api(`${customerPath(getCustomer())}/orders/${conversation.order_id}`);
        if (ownGeneration !== generation) return;
        const itemId = conversation.selected_order_item_id;
        const [rows, field, label] = {
          tracking: [order.shipments.filter(row => !itemId || row.items.some(item => item.order_item_id === itemId)), "tracking_number", "parcel"],
          refund: [order.refunds.filter(row => !itemId || row.order_item_id === itemId), "reference", "refund"],
          missing_item: [order.items, "title_snapshot", "item"],
        }[action];
        if (action === "missing_item" && itemId) subjectId = itemId;
        else if (action === "missing_item" || rows.length > 1) {
          const select = el("select");
          const prompt = label === "item" ? "Choose an item" : `Choose a ${label}`;
          select.setAttribute("aria-label", prompt);
          select.append(new Option(prompt, ""));
          rows.forEach((row, i) => select.append(new Option(`${i + 1}. ${row[field] || humanize(row.status)}`, row.id)));
          const proceed = button(action === "missing_item" ? "Review report" : "Check status", "prompt-button", () => {
            if (!select.value) return select.focus();
            runAction(action, select.value);
          });
          shortcuts.replaceChildren(select, proceed, button("Back", "prompt-button", renderShortcuts));
          select.focus();
          return;
        }
      }
      const result = await postOnce(path() + "/actions", {
        action, subject_id: subjectId, expected_version: version,
      });
      if (ownGeneration !== generation) return;
      conversation = result;
      quick.open = false;
      renderShortcuts();
      render();
      $("#chat-messages").scrollTop = $("#chat-messages").scrollHeight;
    } catch (error) {
      if (ownGeneration === generation) status(error.message, true);
    } finally {
      finishRequest(ownGeneration);
    }
  }

  async function loadOrderOptions(selected = "") {
    const request = ++orderOptionsRequest;
    const customer = getCustomer();
    const select = $("#chat-order");
    select.replaceChildren(new Option("General question", ""));
    orders = [];
    orderDetail = null;
    itemChoices.hidden = true;
    if (!customer) return;
    try {
      const root = customerPath(customer) + "/orders";
      const [first, detail] = await Promise.all([
        api(root + "?limit=" + ORDER_PAGE_SIZE), selected ? api(root + "/" + selected) : null,
      ]);
      const rows = first.items;
      while (rows.length < first.total) {
        if (getCustomer()?.id !== customer.id || request !== orderOptionsRequest) return;
        const next = await api(root + "?limit=" + ORDER_PAGE_SIZE + "&offset=" + rows.length);
        if (!next.items.length) break;
        rows.push(...next.items);
      }
      if (getCustomer()?.id !== customer.id || request !== orderOptionsRequest) return;
      orders = rows;
      orderDetail = detail;
      quickScope = "";
      lastMessages = "";
      orders.forEach(order => select.append(new Option(order.order_number, order.id)));
      select.value = selected || "";
    } catch (error) { if (getCustomer()?.id === customer.id && request === orderOptionsRequest) status(error.message, true); }
  }

  async function open(orderId, promptId = null) {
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
    $("#chat-input").value = "";
    lastMessages = "";
    $("#chat-messages").replaceChildren(el("p", "loading-copy", "Opening support…"));
    setBusy(true);
    await loadOrderOptions(orderId);
    if (!isCurrent(customer, ownGeneration)) return;
    try {
      const result = await post(`${customerPath(customer)}/conversations`, { order_id: orderId, resume: true });
      if (!isCurrent(customer, ownGeneration)) return;
      conversation = result;
      render();
      if (promptId) {
        if (result.mode === "ai" && !result.confirmation_id) await selectItem(null, promptId);
        else status("Your question is still in general chat. Finish the current support request first.", true);
      }
    } catch (error) {
      if (!isCurrent(customer, ownGeneration)) return;
      status(error.message, true);
      const feed = $("#chat-messages");
      empty(feed, "We couldn’t open support just yet.", error.message);
      feed.append(button("Try again", "secondary-button", () => open(orderId, promptId)));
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

  function chatGone(error) {
    return conversation?.general_chat_retention_hours &&
      (error.code === "chat_expired" || error.code === "not_found");
  }

  async function reopenGeneral(draft = "") {
    const customer = getCustomer();
    clearDialog.close();
    conversation = null;
    requestKeys.clear();
    const opening = open(null);
    const ownGeneration = generation;
    await opening;
    if (!isCurrent(customer, ownGeneration) || !conversation || conversation.order_id) return;
    $("#chat-input").value = draft;
    toast("The previous general chat was cleared. A fresh chat is ready.");
  }

  async function clearChat(target) {
    clearDialog.close();
    if (busy || target.id !== conversation?.id || target.version !== conversation.version) {
      toast("The chat changed. Review it before clearing.");
      return;
    }
    const ownGeneration = generation;
    setBusy(true);
    try {
      const fresh = await post(path() + "/clear", { expected_version: target.version });
      if (ownGeneration !== generation) return;
      conversation = fresh;
      requestKeys.clear();
      $("#chat-input").value = "";
      render();
      toast("General chat cleared.");
    } catch (error) {
      if (ownGeneration !== generation) return;
      if (chatGone(error)) return reopenGeneral();
      status(error.message, true);
    } finally {
      finishRequest(ownGeneration);
    }
  }

  async function refresh() {
    if (busy || !conversation || !getCustomer()) return;
    const id = conversation.id;
    const ownGeneration = generation;
    try {
      const latest = await api(path());
      if (busy || ownGeneration !== generation || id !== conversation?.id || latest.version < conversation.version) return;
      conversation = latest;
      render();
    } catch (error) {
      if (ownGeneration !== generation || id !== conversation?.id || busy) return;
      if (chatGone(error)) return reopenGeneral($("#chat-input").value);
      status(error.message, true);
    }
  }

  async function send(content) {
    content = content.trim();
    if (!content || busy || !conversation?.can_send_message) return;
    const ownGeneration = generation;
    const endpoint = path();
    setBusy(true);
    $("#chat-input").value = "";
    try {
      const body = { content };
      // A different tab may have switched items since this question was composed.
      if (conversation.order_id && conversation.mode === "ai" && !conversation.confirmation_id) {
        body.expected_version = conversation.version;
      }
      const result = await postOnce(endpoint + "/messages", body, "client_message_id");
      if (ownGeneration !== generation) return;
      conversation = result.conversation || result;
      render();
      $("#chat-messages").scrollTop = $("#chat-messages").scrollHeight;
    } catch (error) {
      if (ownGeneration !== generation) return;
      if (chatGone(error)) return reopenGeneral(content);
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
    clearDialog.close();
    retention.hidden = true;
    generation++;
    orderOptionsRequest++;
    ticketsRequest++;
    notificationsRequest++;
    conversation = null;
    orders = [];
    orderDetail = null;
    itemChoices.replaceChildren();
    itemChoices.hidden = true;
    $("#chat-order").replaceChildren(new Option("General question", ""));
    requestKeys.clear();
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
