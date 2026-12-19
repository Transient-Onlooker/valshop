// GitHub Secret Gist raw URL 또는 로컬 shop.json 경로를 지정하세요.
// URL 쿼리 파라미터 (?src=https://gist.githubusercontent.com/...)로도 오버라이드할 수 있습니다.
const DEFAULT_SHOP_URL = "./shop.json";

function getShopSourceUrl() {
  const params = new URLSearchParams(window.location.search);
  const src = params.get("src");
  return src && src.trim() ? src.trim() : DEFAULT_SHOP_URL;
}

function formatVp(value) {
  if (value === null || value === undefined) return "-";
  return `${Number(value).toLocaleString("ko-KR")} VP`;
}

function formatRemaining(expiresAt) {
  if (!expiresAt) return "만료 정보 없음";
  const nowSec = Math.floor(Date.now() / 1000);
  const diff = Math.max(0, Number(expiresAt) - nowSec);
  if (diff === 0) return "갱신 대기 중";

  const days = Math.floor(diff / 86400);
  const hours = Math.floor((diff % 86400) / 3600);
  const minutes = Math.floor((diff % 3600) / 60);
  const seconds = diff % 60;
  const pad = (n) => String(n).padStart(2, "0");

  if (days > 0) {
    return `${days}일 ${pad(hours)}:${pad(minutes)}:${pad(seconds)}`;
  }
  return `${pad(hours)}:${pad(minutes)}:${pad(seconds)}`;
}

function formatTimestamp(unixSec) {
  if (!unixSec) return "-";
  const date = new Date(Number(unixSec) * 1000);
  return date.toLocaleString("ko-KR", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function createMediaBox(iconUrl, altText) {
  const media = document.createElement("div");
  media.className = "media";
  if (iconUrl) {
    const img = document.createElement("img");
    img.src = iconUrl;
    img.alt = altText || "";
    img.loading = "lazy";
    media.appendChild(img);
  }
  return media;
}

function renderBundles(bundles) {
  const grid = document.getElementById("bundles-grid");
  grid.textContent = "";

  if (!Array.isArray(bundles) || bundles.length === 0) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent = "표시할 번들이 없습니다.";
    grid.appendChild(empty);
    return;
  }

  for (const bundle of bundles) {
    const card = document.createElement("article");
    card.className = "card bundle";

    card.appendChild(createMediaBox(bundle.icon, bundle.name));

    const body = document.createElement("div");
    body.className = "card-body";

    const title = document.createElement("div");
    title.className = "item-name";
    title.textContent = bundle.name || bundle.uuid || "알 수 없는 번들";

    const priceRow = document.createElement("div");
    priceRow.className = "price-row";

    const price = document.createElement("span");
    price.className = "price-vp";
    price.textContent = formatVp(bundle.price_vp);

    const timer = document.createElement("span");
    timer.className = "countdown";
    timer.dataset.expiresAt = bundle.expires_at ? String(bundle.expires_at) : "";
    timer.textContent = formatRemaining(bundle.expires_at);

    priceRow.appendChild(price);
    priceRow.appendChild(timer);
    body.appendChild(title);
    body.appendChild(priceRow);
    card.appendChild(body);
    grid.appendChild(card);
  }
}

function renderDailyShop(dailyShop) {
  const grid = document.getElementById("daily-grid");
  const countdownEl = document.getElementById("daily-countdown");
  grid.textContent = "";

  const expiresAt = dailyShop && dailyShop.expires_at ? dailyShop.expires_at : 0;
  countdownEl.dataset.expiresAt = expiresAt ? String(expiresAt) : "";
  countdownEl.textContent = formatRemaining(expiresAt);

  const items = (dailyShop && Array.isArray(dailyShop.items)) ? dailyShop.items : [];
  if (items.length === 0) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent = "표시할 일일 상점 아이템이 없습니다.";
    grid.appendChild(empty);
    return;
  }

  for (const item of items) {
    const card = document.createElement("article");
    card.className = "card";

    const bar = document.createElement("div");
    bar.className = "tier-bar";
    if (item.tier_color) {
      bar.style.backgroundColor = item.tier_color;
    }
    card.appendChild(bar);
    card.appendChild(createMediaBox(item.icon, item.name));

    const body = document.createElement("div");
    body.className = "card-body";

    const header = document.createElement("div");
    const name = document.createElement("div");
    name.className = "item-name";
    name.textContent = item.name || item.offer_id || "알 수 없는 스킨";

    const tier = document.createElement("span");
    tier.className = "tier-badge";
    tier.textContent = item.tier || "";
    header.appendChild(name);
    header.appendChild(tier);

    const priceRow = document.createElement("div");
    priceRow.className = "price-row";
    const price = document.createElement("span");
    price.className = "price-vp";
    price.textContent = formatVp(item.price_vp);
    priceRow.appendChild(price);

    body.appendChild(header);
    body.appendChild(priceRow);
    card.appendChild(body);
    grid.appendChild(card);
  }
}

function renderNightMarket(nightMarket) {
  const section = document.getElementById("night-market-section");
  const grid = document.getElementById("night-grid");
  const countdownEl = document.getElementById("night-countdown");
  grid.textContent = "";

  if (!nightMarket || !Array.isArray(nightMarket.items) || nightMarket.items.length === 0) {
    section.classList.add("hidden");
    return;
  }

  section.classList.remove("hidden");
  countdownEl.dataset.expiresAt = nightMarket.expires_at ? String(nightMarket.expires_at) : "";
  countdownEl.textContent = formatRemaining(nightMarket.expires_at);

  for (const item of nightMarket.items) {
    const card = document.createElement("article");
    card.className = "card";

    const bar = document.createElement("div");
    bar.className = "tier-bar";
    if (item.tier_color) {
      bar.style.backgroundColor = item.tier_color;
    }
    card.appendChild(bar);
    card.appendChild(createMediaBox(item.icon, item.name));

    const body = document.createElement("div");
    body.className = "card-body";

    const header = document.createElement("div");
    const name = document.createElement("div");
    name.className = "item-name";
    name.textContent = item.name || item.offer_id || "알 수 없는 스킨";

    const tier = document.createElement("span");
    tier.className = "tier-badge";
    tier.textContent = item.tier || "";
    header.appendChild(name);
    header.appendChild(tier);

    const priceRow = document.createElement("div");
    priceRow.className = "price-row";

    const prices = document.createElement("div");
    const orig = document.createElement("span");
    orig.className = "price-orig";
    orig.textContent = formatVp(item.original_vp);

    const disc = document.createElement("span");
    disc.className = "price-vp";
    disc.textContent = formatVp(item.discount_vp);
    prices.appendChild(orig);
    prices.appendChild(disc);

    const badge = document.createElement("span");
    badge.className = "discount-badge";
    badge.textContent = item.discount_percent != null ? `-${item.discount_percent}%` : "";

    priceRow.appendChild(prices);
    priceRow.appendChild(badge);
    body.appendChild(header);
    body.appendChild(priceRow);
    card.appendChild(body);
    grid.appendChild(card);
  }
}

function tickCountdowns() {
  const nodes = document.querySelectorAll("[data-expires-at]");
  for (const el of nodes) {
    const raw = el.dataset.expiresAt;
    if (raw) {
      el.textContent = formatRemaining(Number(raw));
    }
  }
}

async function init() {
  const errorBanner = document.getElementById("error-banner");
  const expiredBanner = document.getElementById("expired-banner");
  const sourceUrl = getShopSourceUrl();

  try {
    const res = await fetch(sourceUrl, { cache: "no-store" });
    if (!res.ok) {
      throw new Error(`HTTP ${res.status}`);
    }
    const data = await res.json();

    document.getElementById("cycle-label").textContent = `사이클: ${data.cycle_utc || "-"} UTC`;
    document.getElementById("updated-label").textContent = `갱신: ${formatTimestamp(data.fetched_at)}`;

    if (data.status === "ssid_expired") {
      expiredBanner.classList.remove("hidden");
    } else {
      expiredBanner.classList.add("hidden");
    }

    renderBundles(data.bundles);
    renderDailyShop(data.daily_shop);
    renderNightMarket(data.night_market);

    tickCountdowns();
    window.setInterval(tickCountdowns, 1000);
  } catch (err) {
    errorBanner.textContent = `shop.json을 불러오지 못했습니다 (${sourceUrl}): ${err.message}`;
    errorBanner.classList.remove("hidden");
  }
}

document.addEventListener("DOMContentLoaded", init);
