import { api } from "./api.js";
import { createCart } from "./cart.js";
import { createChat } from "./chat.js";
import { createOrders } from "./orders.js";
import { $, button, categoryName, el, empty, initDialogs, money, productArt, showError, toast } from "./ui.js";

const state = { customers: [], customer: null, sellers: new Map(), catalog: [], category: "", search: "", color: "", fit: "", sort: "name", request: 0 };
const chat = createChat(() => state.customer);
const orders = createOrders(() => state.customer, orderId => chat.open(orderId));
const cart = createCart(() => state.customer, async order => { navigate("orders"); await orders.show(order); });
initDialogs();

function navigate(view) {
  $("#store-view").hidden = view !== "shop";
  $("#orders-view").hidden = view !== "orders";
  $("#shop-nav").classList.toggle("active", view === "shop");
  $("#orders-nav").classList.toggle("active", view === "orders");
  if (view === "orders") orders.load();
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function renderCategories() {
  const counts = new Map();
  state.catalog.forEach(product => counts.set(product.category, (counts.get(product.category) || 0) + 1));
  const categories = [["", state.catalog.length], ...[...counts].sort(([a], [b]) => a.localeCompare(b))];
  $("#category-filters").replaceChildren(...categories.map(([value, count]) => {
    const node = button("", `category-button ${state.category === value ? "selected" : ""}`, () => { state.category = value; renderCategories(); loadProducts(); });
    node.setAttribute("aria-pressed", String(state.category === value));
    node.append(el("span", "", value ? categoryName(value) : "All pieces"), el("span", "category-count", count));
    return node;
  }));
}

function fillFilter(id, attribute, label) {
  const select = $(id);
  select.replaceChildren(new Option(label, ""));
  [...new Set(state.catalog.map(product => product.attributes?.[attribute]).filter(Boolean))].sort().forEach(value => select.append(new Option(categoryName(value), value)));
}

function productCard(product) {
  const card = el("article", "product-card");
  const imageButton = button("", "product-image-button", () => showProduct(product.id));
  imageButton.setAttribute("aria-label", `View ${product.title}`);
  imageButton.append(productArt(product));
  const quickAdd = button("+", "quick-add", () => cart.add(product));
  quickAdd.setAttribute("aria-label", `Add ${product.title} to bag`);
  const image = el("div", "product-image-wrap");
  image.append(imageButton, quickAdd);
  const detail = el("div", "product-card-details");
  const title = button(product.title, "product-title", () => showProduct(product.id));
  const top = el("div", "product-title-row");
  top.append(title, el("span", "product-price", money(product.unit_price_minor, product.currency)));
  const meta = el("div", "product-card-meta");
  meta.append(el("span", "muted", [product.attributes?.color, product.attributes?.size].filter(Boolean).join(" · ")));
  meta.append(el("span", "product-rating", product.review_count ? `★ ${Number(product.rating_average).toFixed(1)} (${product.review_count})` : "No reviews yet"));
  detail.append(top, meta);
  card.append(image, detail);
  return card;
}

async function loadProducts() {
  const request = ++state.request;
  const status = $("#catalog-status");
  status.hidden = false;
  status.textContent = "Finding your pieces…";
  status.classList.remove("error-message");
  const params = new URLSearchParams({ limit: "100", sort: state.sort });
  for (const key of ["category", "color", "fit"]) if (state[key]) params.set(key, state[key]);
  if (state.search) params.set("q", state.search);
  try {
    const result = await api(`/products?${params}`);
    if (request !== state.request) return;
    $("#result-count").textContent = `${result.total} ${result.total === 1 ? "piece" : "pieces"}${state.category ? ` · ${categoryName(state.category)}` : " for everyday"}`;
    status.hidden = true;
    if (!result.items.length) empty($("#product-grid"), "Nothing here just yet.", "Try a different color, fit, or search.");
    else $("#product-grid").replaceChildren(...result.items.map(productCard));
  } catch (error) {
    if (request !== state.request) return;
    status.textContent = error.message;
    status.classList.add("error-message");
    $("#result-count").textContent = "Collection unavailable";
    empty($("#product-grid"), "We couldn’t load the collection.", "Please check that the store is connected, then try again.");
    $("#product-grid").append(button("Try again", "secondary-button", loadProducts));
  }
}

let productRequest = 0;
async function showProduct(id) {
  const request = ++productRequest;
  const dialog = $("#product-dialog");
  const content = $("#product-details");
  if (!dialog.open) dialog.showModal();
  content.replaceChildren(el("p", "loading-copy", "A closer look…"));
  try {
    const [product, result] = await Promise.all([api(`/products/${id}`), api(`/products/${id}/reviews?limit=100`)]);
    if (request !== productRequest) return;
    const overview = el("div", "product-overview");
    overview.append(productArt(product, "detail-art"));
    const info = el("div", "product-info");
    info.append(el("p", "eyebrow", categoryName(product.category)), el("h2", "", product.title), el("p", "detail-price", money(product.unit_price_minor, product.currency)));
    if (product.review_count) info.append(el("p", "product-rating", `★ ${Number(product.rating_average).toFixed(1)} · ${product.review_count} reviews`));
    info.append(el("p", "product-description", product.description));
    const attributes = el("dl", "product-attributes");
    Object.entries(product.attributes || {}).forEach(([key, value]) => {
      attributes.append(el("dt", "", categoryName(key)), el("dd", "", String(value)));
    });
    info.append(attributes, button("Add to bag →", "primary-button", () => cart.add(product)));
    const seller = state.sellers.get(product.seller_id);
    if (seller) info.append(el("p", "seller-note", `Sold by ${seller.name}${seller.rating_count ? ` · ${Number(seller.rating_average).toFixed(1)}/5 from ${seller.rating_count} seller ratings` : " · Not yet rated"}`));
    overview.append(info);
    const reviews = el("section", "product-reviews");
    reviews.append(el("h3", "", `From other everyday people (${result.total})`));
    if (!result.items.length) reviews.append(el("p", "muted", "No reviews for this piece yet."));
    result.items.forEach(review => {
      const row = el("article", "review-card");
      const meta = el("div", "review-meta");
      meta.append(el("strong", "", review.author_name), el("span", "product-rating", `${"★".repeat(review.rating)}${"☆".repeat(5 - review.rating)}`));
      if (review.verified_purchase) meta.append(el("span", "verified-label", "Verified purchase"));
      row.append(meta);
      if (review.title) row.append(el("h4", "", review.title));
      row.append(el("p", "", review.body));
      reviews.append(row);
    });
    content.replaceChildren(overview, reviews);
  } catch (error) { if (request === productRequest) showError(content, error); }
}

async function initialize() {
  try {
    const [customers, products, sellers] = await Promise.all([api("/customers?limit=100"), api("/products?limit=100"), api("/sellers?limit=100")]);
    state.customers = customers.items;
    state.customer = state.customers[0] || null;
    state.catalog = products.items;
    state.sellers = new Map(sellers.items.map(seller => [seller.id, seller]));
    const select = $("#customer-select");
    select.replaceChildren(...state.customers.map(customer => new Option(customer.display_name.replace(/ Demo$/, ""), customer.id)));
    if (!state.customers.length) select.append(new Option("No customers available", ""));
    renderCategories();
    fillFilter("#color-filter", "color", "All colors");
    fillFilter("#fit-filter", "fit", "All fits");
    cart.refresh();
    chat.loadNotifications();
    await loadProducts();
  } catch (error) {
    $("#customer-select").replaceChildren(new Option("Unavailable", ""));
    showError($("#product-grid"), error);
    $("#product-grid").append(button("Try again", "secondary-button", initialize));
    $("#result-count").textContent = "Collection unavailable";
  }
}

$("#shop-nav").addEventListener("click", () => navigate("shop"));
$("#orders-nav").addEventListener("click", () => navigate("orders"));
$("#refresh-orders").addEventListener("click", orders.load);
$("#customer-select").addEventListener("change", event => {
  state.customer = state.customers.find(customer => customer.id === event.target.value) || null;
  cart.refresh();
  chat.reset();
  if (!$("#orders-view").hidden) orders.load();
  if ($("#order-dialog").open) $("#order-dialog").close();
  toast(`Shopping as ${state.customer?.display_name || "a new customer"}.`);
});
$("#color-filter").addEventListener("change", event => { state.color = event.target.value; loadProducts(); });
$("#fit-filter").addEventListener("change", event => { state.fit = event.target.value; loadProducts(); });
$("#sort-select").addEventListener("change", event => { state.sort = event.target.value; loadProducts(); });
let searchTimer;
$("#search-input").addEventListener("input", event => {
  clearTimeout(searchTimer);
  state.search = event.target.value.trim();
  searchTimer = setTimeout(loadProducts, 250);
});
$("#clear-filters").addEventListener("click", () => {
  state.category = state.color = state.fit = state.search = "";
  $("#color-filter").value = $("#fit-filter").value = $("#search-input").value = "";
  renderCategories();
  loadProducts();
});
initialize();
