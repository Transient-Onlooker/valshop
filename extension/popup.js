const form = document.getElementById("pair-form");
const serverUrlInput = document.getElementById("server-url");
const pairingCodeInput = document.getElementById("pairing-code");
const submitBtn = document.getElementById("submit-btn");
const statusBox = document.getElementById("status-box");
const securityWarn = document.getElementById("security-warn");

function renderStatus(statusObj) {
  if (!statusObj || !statusObj.message) {
    statusBox.className = "status hidden";
    statusBox.textContent = "";
    return;
  }
  const state = statusObj.state || "idle";
  statusBox.className = `status ${state}`;
  statusBox.textContent = statusObj.message;
}

function isPrivateOrLocalHost(hostname) {
  const host = hostname.toLowerCase();
  if (
    host === "localhost" ||
    host === "::1" ||
    host === "[::1]" ||
    host.endsWith(".local") ||
    host.endsWith(".ts.net")
  ) {
    return true;
  }
  const parts = host.split(".").map((n) => Number(n));
  if (parts.length !== 4 || parts.some((n) => !Number.isInteger(n) || n < 0 || n > 255)) {
    return false;
  }
  const [a, b] = parts;
  if (a === 127 || a === 10) return true;
  if (a === 192 && b === 168) return true;
  if (a === 172 && b >= 16 && b <= 31) return true;
  // Carrier-Grade NAT / Tailscale (100.64.0.0/10)
  if (a === 100 && b >= 64 && b <= 127) return true;
  return false;
}

function updateSecurityWarning(rawUrl) {
  if (!securityWarn) return;
  try {
    const parsed = new URL(rawUrl.trim());
    const showWarn =
      parsed.protocol === "http:" && !isPrivateOrLocalHost(parsed.hostname);
    securityWarn.classList.toggle("hidden", !showWarn);
  } catch (_) {
    securityWarn.classList.add("hidden");
  }
}

function validateServerUrl(raw) {
  const trimmed = raw.trim();
  let parsed;
  try {
    parsed = new URL(trimmed);
  } catch (_) {
    throw new Error("올바른 서버 주소(http:// 또는 https://)를 입력하세요.");
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    throw new Error("http:// 또는 https:// 주소만 지원합니다.");
  }
  return parsed;
}

function saveServerUrlDraft() {
  updateSecurityWarning(serverUrlInput.value);
  chrome.storage.local.set({ serverUrl: serverUrlInput.value }).catch(() => {});
}

function savePairingCodeDraft() {
  chrome.storage.local
    .set({ pairingCodeDraft: pairingCodeInput.value })
    .catch(() => {});
}

async function clearPairingCodeDraft() {
  pairingCodeInput.value = "";
  await chrome.storage.local.remove("pairingCodeDraft");
}

async function startPairingInBackground(serverUrl, code) {
  renderStatus({
    state: "submitting",
    message: "쿠키 확인 및 등록을 시작합니다...",
  });

  const response = await chrome.runtime.sendMessage({
    type: "START_PAIRING",
    serverUrl,
    code,
  });

  if (response && response.ok && response.waiting) {
    renderStatus({
      state: "waiting",
      message: "라이엇 로그인 탭을 열었습니다. 로그인을 완료하면 자동으로 등록됩니다.",
    });
  } else if (response && response.ok) {
    renderStatus({
      state: "success",
      message: response.message || "등록이 완료되었습니다.",
    });
    await clearPairingCodeDraft();
  } else {
    renderStatus({
      state: "error",
      message: (response && response.error) || "등록에 실패했습니다.",
    });
  }
}

async function initPopup() {
  const stored = await chrome.storage.local.get([
    "serverUrl",
    "pairingCodeDraft",
    "lastStatus",
    "pendingPermissionPairing",
  ]);
  if (typeof stored.serverUrl === "string") {
    serverUrlInput.value = stored.serverUrl;
    updateSecurityWarning(stored.serverUrl);
  }
  if (typeof stored.pairingCodeDraft === "string") {
    pairingCodeInput.value = stored.pairingCodeDraft;
  }
  if (stored.lastStatus) {
    renderStatus(stored.lastStatus);
  }

  // Fallback resume if permission was granted while popup was closed and onAdded missed
  const pendingPerm = stored.pendingPermissionPairing;
  if (pendingPerm && pendingPerm.origin) {
    const granted = await chrome.permissions.contains({
      origins: [`${pendingPerm.origin}/*`],
    });
    if (granted) {
      chrome.runtime
        .sendMessage({ type: "RESUME_PENDING_PERMISSION" })
        .catch(() => {});
    }
  }
}

serverUrlInput.addEventListener("input", saveServerUrlDraft);
serverUrlInput.addEventListener("change", saveServerUrlDraft);
pairingCodeInput.addEventListener("input", savePairingCodeDraft);
pairingCodeInput.addEventListener("change", savePairingCodeDraft);

chrome.storage.onChanged.addListener((changes, areaName) => {
  if (areaName !== "local") {
    return;
  }
  if (changes.lastStatus) {
    const nextStatus = changes.lastStatus.newValue;
    renderStatus(nextStatus);
    if (nextStatus && nextStatus.state === "success") {
      clearPairingCodeDraft().catch(() => {});
    }
  }
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  submitBtn.disabled = true;

  try {
    const parsedUrl = validateServerUrl(serverUrlInput.value);
    const code = pairingCodeInput.value.trim().toUpperCase();
    if (!code) {
      throw new Error("페어링 코드를 입력하세요.");
    }

    const normalizedUrl = parsedUrl.toString().replace(/\/+$/, "");
    await chrome.storage.local.set({
      serverUrl: normalizedUrl,
      pairingCodeDraft: code,
    });

    const originPattern = `${parsedUrl.origin}/*`;
    const alreadyGranted = await chrome.permissions.contains({
      origins: [originPattern],
    });

    if (alreadyGranted) {
      await chrome.storage.local.remove("pendingPermissionPairing");
      await startPairingInBackground(normalizedUrl, code);
      return;
    }

    // Save intent BEFORE requesting permission because Chrome's permission prompt
    // closes the popup on many platforms, cutting off any await continuation here.
    await chrome.storage.local.set({
      pendingPermissionPairing: {
        serverUrl: normalizedUrl,
        origin: parsedUrl.origin,
        code,
        createdAt: Date.now(),
      },
      lastStatus: {
        state: "waiting",
        message: "서버 주소 접근 권한을 허용하면 자동으로 등록이 이어집니다.",
        updatedAt: Date.now(),
      },
    });
    renderStatus({
      state: "waiting",
      message: "서버 주소 접근 권한을 허용하면 자동으로 등록이 이어집니다.",
    });

    const granted = await chrome.permissions.request({
      origins: [originPattern],
    });

    // Reached only on platforms where the popup stays open during permission prompt.
    if (!granted) {
      await chrome.storage.local.remove("pendingPermissionPairing");
      renderStatus({
        state: "error",
        message: "서버 주소 접근 권한이 거부되었습니다. 다시 시도해 허용해 주세요.",
      });
      return;
    }

    await chrome.runtime.sendMessage({ type: "RESUME_PENDING_PERMISSION" });
  } catch (err) {
    renderStatus({
      state: "error",
      message: err && err.message ? err.message : "요청 처리 중 오류가 발생했습니다.",
    });
  } finally {
    submitBtn.disabled = false;
  }
});

document.addEventListener("DOMContentLoaded", initPopup);
