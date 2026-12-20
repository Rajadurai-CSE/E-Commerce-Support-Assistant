import { api, customerPath, post } from "./api.js";
import { $, button, el, empty, money, productArt, showError, toast } from "./ui.js";

export function createCart(getCustomer, onOrder) {
  const bags = new Map();
  const requestKeys = new Map();
  let submitting = false;
  let renderRequest = 0;

  function currentBag() {
    const id = getCustomer()?.id;
    if (!bags.has(id)) bags.set(id, new Map());
    return bags.get(id);
  }

  function updateCount() {
    $("#bag-count").textContent = [...currentBag().values()].reduce((sum, item) => sum + item.quantity, 0);
  }

  function add(product) {
    if (submitting) return toast("Your order is being placed. Please wait a moment.");
    if (!getCustomer()) return toast("Please choose a customer first.");
    const bag = currentBag();
    const old = bag.get(product.id);
    if (old?.quantity >= 10) return toast("You can add up to 10 of each item.");
    if (!old && bag.size >= 25) return toast("Your bag can hold up to 25 different products.");
    bag.set(product.id, { product, quantity: (old?.quantity || 0) + 1 });
    updateCount();
    toast(`${product.title} added to your bag.`);
  }

  async function render() {
    const request = ++renderRequest;
    const container = $("#bag-contents");
    const customer = getCustomer();
    if (!customer) return empty(container, "Choose a customer to start shopping.");
    const bag = currentBag();
    if (!bag.size) {
      empty(container, "A little room for something good.", "Your bag is empty. Explore the collection and make it yours.");
      container.append(button("Explore the collection", "primary-button", () => $("#bag-dialog").close()));
      return;
    }
    const lines = el("div", "bag-lines");
    for (const [id, item] of bag) {
      const row = el("div", "bag-line");
      row.append(productArt(item.product, "bag-art"));
      const detail = el("div", "bag-line-details");
      detail.append(el("h3", "", item.product.title));
      detail.append(el("p", "muted", [item.product.attributes.color, item.product.attributes.size].filter(Boolean).join(" · ")));
      const quantity = el("div", "quantity-control");
      const change = delta => {
        if (submitting) return;
        item.quantity += delta;
        if (item.quantity <= 0) bag.delete(id);
        if (item.quantity > 10) item.quantity = 10;
        updateCount();
        render();
      };
      const minus = button("−", "", () => change(-1));
      minus.setAttribute("aria-label", `Remove one ${item.product.title}`);
      const plus = button("+", "", () => change(1));
      plus.setAttribute("aria-label", `Add one ${item.product.title}`);
      plus.disabled = item.quantity >= 10;
      quantity.append(minus, el("span", "", item.quantity), plus);
      detail.append(quantity);
      row.append(detail, el("strong", "line-price", money(item.product.unit_price_minor * item.quantity, item.product.currency)));
      lines.append(row);
    }
    const total = [...bag.values()].reduce((sum, item) => sum + item.quantity * item.product.unit_price_minor, 0);
    const totalRow = el("div", "bag-total");
    totalRow.append(el("span", "", "Items total"), el("strong", "", money(total)));
    const form = el("form", "checkout-form");
    const profiles = el("div", "checkout-profiles");
    const formError = el("div", "checkout-error");
    formError.setAttribute("role", "alert");
    const submit = button("Place order →", "primary-button checkout-submit");
    submit.type = "submit";
    submit.disabled = true;
    form.append(el("h3", "", "Make it yours"), el("p", "muted", "Still uses dummy payments. No card is charged and no cash is collected. Do not enter real payment details."), profiles, formError, submit);
    container.replaceChildren(lines, totalRow, form);

    let addresses;
    let payments;
    try {
      [addresses, payments] = await Promise.all([
        api(`${customerPath(customer)}/addresses`), api(`${customerPath(customer)}/payment-methods`),
      ]);
      if (getCustomer()?.id !== customer.id || request !== renderRequest) return;
      const addressSelect = createSelect("Delivery address", addresses, address => `${address.label} — ${address.address_line1}, ${address.city}`, "checkout-address");
      const paymentSelect = createSelect("Payment method", payments, payment => payment.display_label, "checkout-payment");
      profiles.replaceChildren(addressSelect, paymentSelect);
      if (!addresses.length || !payments.length) formError.textContent = "This customer needs a saved address and payment method before checkout.";
      else submit.disabled = false;
    } catch (error) {
      if (getCustomer()?.id !== customer.id || request !== renderRequest) return;
      showError(profiles, error);
    }

    form.addEventListener("submit", async event => {
      event.preventDefault();
      if (submitting || getCustomer()?.id !== customer.id || request !== renderRequest || !addresses?.length || !payments?.length) return;
      const payload = {
        shipping_address_id: form.querySelector("#checkout-address").value,
        payment_method_id: form.querySelector("#checkout-payment").value,
        items: [...bag.values()].map(item => ({ product_id: item.product.id, quantity: item.quantity })).sort((a, b) => a.product_id.localeCompare(b.product_id)),
      };
      const fingerprint = JSON.stringify({ customer: customer.id, ...payload });
      if (!requestKeys.has(fingerprint)) requestKeys.set(fingerprint, crypto.randomUUID());
      submitting = true;
      formError.textContent = "";
      submit.disabled = true;
      submit.textContent = "Placing your order…";
      profiles.querySelectorAll("select").forEach(select => { select.disabled = true; });
      $("#customer-select").disabled = true;
      try {
        const order = await post(`${customerPath(customer)}/orders`, payload, { "Idempotency-Key": requestKeys.get(fingerprint) });
        bag.clear();
        updateCount();
        requestKeys.delete(fingerprint);
        $("#bag-dialog").close();
        toast(`Order ${order.order_number} placed.`);
        try { await onOrder(order); }
        catch { toast(`Order ${order.order_number} placed. Open My orders to see its details.`); }
      } catch (error) {
        formError.textContent = error.message;
      } finally {
        submitting = false;
        submit.disabled = false;
        submit.textContent = "Place order →";
        profiles.querySelectorAll("select").forEach(select => { select.disabled = false; });
        $("#customer-select").disabled = false;
      }
    });
  }

  function createSelect(labelText, options, format, id) {
    const label = el("label", "form-field");
    label.append(el("span", "", labelText));
    const select = el("select");
    select.id = id;
    select.required = true;
    options.forEach(item => {
      const option = el("option", "", format(item));
      option.value = item.id;
      option.selected = item.is_default;
      select.append(option);
    });
    label.append(select);
    return label;
  }

  $("#bag-button").addEventListener("click", () => {
    if (submitting) return toast("Your order is being placed. Please wait a moment.");
    if (!$("#bag-dialog").open) $("#bag-dialog").showModal();
    render();
  });
  return { add, updateCount, refresh: () => { updateCount(); if ($("#bag-dialog").open) render(); } };
}
