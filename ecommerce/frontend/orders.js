import { api, customerPath } from "./api.js";
import { $, badge, button, date, el, empty, humanize, money, showError } from "./ui.js";

export function createOrders(getCustomer, openChat) {
  let currentOrders = [];
  let listRequest = 0;
  let detailRequest = 0;

  async function load() {
    const request = ++listRequest;
    const customer = getCustomer();
    const list = $("#orders-list");
    if (!customer) return empty(list, "Choose a customer to see their orders.");
    list.replaceChildren(el("p", "loading-copy", "Finding your orders…"));
    try {
      const result = await api(`${customerPath(customer)}/orders?limit=100`);
      if (getCustomer()?.id !== customer.id || request !== listRequest) return;
      currentOrders = result.items;
      if (!currentOrders.length) return empty(list, "Your story starts here.", "Once you place an order, you’ll find all its details here.");
      list.replaceChildren(...currentOrders.map(orderCard));
    } catch (error) { if (getCustomer()?.id === customer.id && request === listRequest) showError(list, error); }
    return currentOrders;
  }

  function orderCard(order) {
    const card = el("article", "order-card");
    const heading = el("div", "order-card-top");
    const reference = el("div");
    reference.append(el("p", "eyebrow", "ORDER"), el("h3", "", order.order_number));
    heading.append(reference, badge(order.status));
    const facts = el("div", "order-facts");
    facts.append(fact("Placed", date(order.placed_at)), fact("Order total", money(order.total_minor, order.currency)), fact("Delivery promise", order.promised_delivery_at ? date(order.promised_delivery_at) : "Awaiting an update"));
    const actions = el("div", "order-actions");
    actions.append(button("View order ↗", "secondary-button", () => show(order.id)), button("Get help", "text-button", () => openChat(order.id)));
    if (order.delivery_overdue) actions.prepend(el("span", "late-label", "Delivery promise passed"));
    card.append(heading, facts, actions);
    return card;
  }

  function fact(label, value) {
    const block = el("div", "fact");
    block.append(el("span", "muted", label), el("p", "", value));
    return block;
  }

  async function show(orderOrId) {
    const customer = getCustomer();
    if (!customer) return;
    const request = ++detailRequest;
    const dialog = $("#order-dialog");
    const content = $("#order-details");
    if (!dialog.open) dialog.showModal();
    content.replaceChildren(el("p", "loading-copy", "Opening your order…"));
    try {
      const order = typeof orderOrId === "object" ? orderOrId : await api(`${customerPath(customer)}/orders/${orderOrId}`);
      if (request !== detailRequest) return;
      if (getCustomer()?.id !== customer.id) return;
      renderDetail(content, order);
    } catch (error) { if (request === detailRequest && getCustomer()?.id === customer.id) showError(content, error); }
  }

  function renderDetail(content, order) {
    const heading = el("div", "order-detail-heading");
    heading.append(el("p", "eyebrow", "YOUR ORDER"), el("h2", "", order.order_number), badge(order.status), el("p", "muted", `Placed ${date(order.placed_at)}`));
    const items = el("section", "detail-section");
    items.append(el("h3", "", "The good things inside"));
    order.items.forEach(item => {
      const row = el("div", "detail-item");
      const text = el("div");
      text.append(el("strong", "", item.title_snapshot), el("p", "muted", `Qty ${item.quantity} · ${Object.values(item.attributes_snapshot || {}).join(" · ")}`));
      row.append(text, el("strong", "", money(item.quantity * item.unit_price_minor, order.currency)));
      items.append(row);
    });
    const tracking = el("section", "detail-section");
    tracking.append(el("h3", "", "On its way to you"));
    if (!order.shipments.length) tracking.append(el("p", "muted", "Your order is being prepared. Carrier tracking will appear here when it becomes available."));
    order.shipments.forEach((shipment, index) => {
      const parcel = el("article", "parcel");
      const parcelHeader = el("div", "parcel-heading");
      parcelHeader.append(el("strong", "", `Parcel ${index + 1}`), badge(shipment.status));
      parcel.append(parcelHeader, el("p", "muted", [shipment.carrier, shipment.tracking_number].filter(Boolean).join(" · ")));
      const names = shipment.items.map(allocation => order.items.find(item => item.id === allocation.order_item_id)?.title_snapshot || "Purchased item");
      parcel.append(el("p", "parcel-items", names.join(" · ")));
      if (shipment.promised_delivery_at) parcel.append(el("p", shipment.delivery_overdue ? "late-label" : "muted", `Promised by ${date(shipment.promised_delivery_at)}`));
      const timeline = el("ol", "timeline");
      shipment.events.forEach(event => {
        const entry = el("li");
        entry.append(el("strong", "", event.description || humanize(event.event_type)), el("p", "muted", `${date(event.occurred_at)}${event.location ? ` · ${event.location}` : ""}`));
        timeline.append(entry);
      });
      parcel.append(timeline);
      tracking.append(parcel);
    });
    const checkout = el("section", "detail-section checkout-summary");
    const address = order.shipping_address_snapshot || {};
    const payment = order.payment_snapshot || {};
    checkout.append(fact("Delivery address", [address.recipient_name, address.address_line1, address.city, address.postal_code].filter(Boolean).join(", ")), fact("Payment", payment.display_label || humanize(order.payment_status)), fact("Total", money(order.total_minor, order.currency)));
    const refunds = el("section", "detail-section");
    if (order.refunds.length) {
      refunds.append(el("h3", "", "Refund updates"));
      order.refunds.forEach(refund => {
        const row = el("div", "refund-row");
        row.append(el("strong", "", money(refund.amount_minor, order.currency)), badge(refund.status));
        if (refund.promised_by) row.append(el("p", refund.overdue ? "late-label" : "muted", `Promised by ${date(refund.promised_by)}`));
        if (refund.reference) row.append(el("p", "muted", refund.reference));
        refunds.append(row);
      });
    }
    const help = button("Need a hand with this order? →", "primary-button", () => { $("#order-dialog").close(); openChat(order.id); });
    content.replaceChildren(heading, items, tracking, checkout, refunds, help);
  }

  return { load, show, get items() { return currentOrders; } };
}
