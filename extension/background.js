const RIOT_AUTH_URL =
  "https://auth.riotgames.com/authorize" +
  "?redirect_uri=https%3A%2F%2Fplayvalorant.com%2Fopt_in" +
  "&client_id=play-valorant-web-prod" +
  "&response_type=token%20id_token" +
  "&nonce=1";

const RIOT_COOKIE_URL = "https://auth.riotgames.com";
const PENDING_TTL_MS = 10 * 60 * 1000;

let submissionInFlight = false;
let resumeInFlight = false;

function normalizePairEndpoint(serverUrl) {
  const parsed = new URL(serverUrl);
  const basePath = parsed.pathname.replace(/\/+$/, "");
  if (basePath.endsWith("/pair")) {
    return `${parsed.origin}${basePath}`;
  }
  return `${parsed.origin}${basePath}/pair`;
}

async function setStatus(state, message) {
  await chrome.storage.local.set({
    lastStatus: {
      state,
      message,
      updatedAt: Date.now(),
    },
  });
}

async function setBadge(text, color) {
  try {
    await chrome.action.setBadgeText({ text });
    if (color) {
      await chrome.action.setBadgeBackgroundColor({ color });
    }
  } catch (_) {
    // Badge updates are best-effort.
  }
}

async function submitPairing(serverUrl, code, ssidValue, tabId) {
  if (submissionInFlight) {
    return { ok: false, error: "이미 전송이 진행 중입니다." };
  }
  submissionInFlight = true;
  try {
    await setStatus("submitting", "CLI 수신 서버로 인증 정보를 전송 중입니다...");
    await setBadge("...", "#3b82f6");

    const endpoint = normalizePairEndpoint(serverUrl);
    const response = await fetch(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code, ssid: ssidValue }),
    });

    let payload = null;
    try {
      payload = await response.json();
    } catch (_) {
      payload = null;
    }

    if (response.ok && payload && payload.ok) {
      const msg = payload.message || "인증 및 등록이 완료되었습니다.";
      await chrome.storage.local.remove("pairingCodeDraft");
      await setStatus("success", msg);
      await setBadge("OK", "#16a34a");
      if (typeof tabId === "number") {
        chrome.tabs.remove(tabId).catch(() => {});
      }
      return { ok: true, message: msg };
    }

    const errMsg =
      (payload && payload.error) || `등록 실패 (HTTP ${response.status})`;
    await setStatus("error", errMsg);
    await setBadge("!", "#dc2626");
    return { ok: false, error: errMsg };
  } catch (err) {
    const errMsg = `서버에 연결하지 못했습니다: ${err && err.message ? err.message : "네트워크 오류"}`;
    await setStatus("error", errMsg);
    await setBadge("!", "#dc2626");
    return { ok: false, error: errMsg };
  } finally {
    submissionInFlight = false;
  }
}

async function handleStartPairing(serverUrl, code) {
  await chrome.storage.local.remove("pendingPairing");

  const existingCookie = await chrome.cookies.get({
    url: RIOT_COOKIE_URL,
    name: "ssid",
  });

  if (existingCookie && existingCookie.value) {
    return submitPairing(serverUrl, code, existingCookie.value, null);
  }

  const tab = await chrome.tabs.create({ url: RIOT_AUTH_URL });
  await chrome.storage.local.set({
    pendingPairing: {
      serverUrl,
      code,
      createdAt: Date.now(),
      tabId: typeof tab.id === "number" ? tab.id : null,
    },
  });
  await setStatus(
    "waiting",
    "라이엇 로그인 탭을 열었습니다. 로그인을 완료하면 자동으로 등록됩니다."
  );
  await setBadge("...", "#f59e0b");
  return { ok: true, waiting: true };
}

async function resumePendingPermissionPairing() {
  if (resumeInFlight) {
    return { ok: true, resumed: false };
  }
  resumeInFlight = true;
  try {
    const stored = await chrome.storage.local.get("pendingPermissionPairing");
    const pending = stored && stored.pendingPermissionPairing;
    if (!pending || !pending.serverUrl || !pending.code || !pending.origin) {
      return { ok: true, resumed: false };
    }

    if (Date.now() - Number(pending.createdAt || 0) > PENDING_TTL_MS) {
      await chrome.storage.local.remove("pendingPermissionPairing");
      await setStatus("error", "대기 시간이 만료되었습니다. CLI에서 다시 시작하세요.");
      await setBadge("!", "#dc2626");
      return { ok: false, error: "대기 시간이 만료되었습니다." };
    }

    const granted = await chrome.permissions.contains({
      origins: [`${pending.origin}/*`],
    });
    if (!granted) {
      return { ok: false, resumed: false };
    }

    await chrome.storage.local.remove("pendingPermissionPairing");
    return await handleStartPairing(pending.serverUrl, pending.code);
  } finally {
    resumeInFlight = false;
  }
}

chrome.permissions.onAdded.addListener(() => {
  resumePendingPermissionPairing().catch(async (err) => {
    const msg = err && err.message ? err.message : "권한 허용 후 등록 재개 중 오류가 발생했습니다.";
    await setStatus("error", msg);
    await setBadge("!", "#dc2626");
  });
});

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (!message || typeof message !== "object") {
    return false;
  }

  if (message.type === "START_PAIRING") {
    handleStartPairing(message.serverUrl, message.code)
      .then((result) => sendResponse(result))
      .catch(async (err) => {
        const msg = err && err.message ? err.message : "요청 처리 중 오류가 발생했습니다.";
        await setStatus("error", msg);
        await setBadge("!", "#dc2626");
        sendResponse({ ok: false, error: msg });
      });
    return true;
  }

  if (message.type === "RESUME_PENDING_PERMISSION") {
    resumePendingPermissionPairing()
      .then((result) => sendResponse(result))
      .catch(async (err) => {
        const msg = err && err.message ? err.message : "권한 허용 후 등록 재개 중 오류가 발생했습니다.";
        await setStatus("error", msg);
        await setBadge("!", "#dc2626");
        sendResponse({ ok: false, error: msg });
      });
    return true;
  }

  if (message.type === "CANCEL_PAIRING") {
    chrome.storage.local
      .remove(["pendingPairing", "pendingPermissionPairing"])
      .then(() => setStatus("idle", "대기 중인 등록을 취소했습니다."))
      .then(() => setBadge("", null))
      .then(() => sendResponse({ ok: true }))
      .catch(() => sendResponse({ ok: false }));
    return true;
  }

  return false;
});

chrome.cookies.onChanged.addListener(async (changeInfo) => {
  if (!changeInfo || changeInfo.removed) {
    return;
  }

  const cookie = changeInfo.cookie;
  if (!cookie || cookie.name !== "ssid" || !cookie.value) {
    return;
  }

  const domain = (cookie.domain || "").replace(/^\./, "").toLowerCase();
  if (domain !== "auth.riotgames.com") {
    return;
  }

  const stored = await chrome.storage.local.get("pendingPairing");
  const pending = stored && stored.pendingPairing;
  if (!pending || !pending.serverUrl || !pending.code) {
    return;
  }

  if (Date.now() - Number(pending.createdAt || 0) > PENDING_TTL_MS) {
    await chrome.storage.local.remove("pendingPairing");
    await setStatus("error", "대기 시간이 만료되었습니다. CLI에서 다시 시작하세요.");
    await setBadge("!", "#dc2626");
    return;
  }

  await chrome.storage.local.remove("pendingPairing");
  await submitPairing(pending.serverUrl, pending.code, cookie.value, pending.tabId);
});
