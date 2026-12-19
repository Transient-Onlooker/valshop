const form = document.getElementById("pair-form");
const serverUrlInput = document.getElementById("server-url");
const pairingCodeInput = document.getElementById("pairing-code");
const submitBtn = document.getElementById("submit-btn");
const statusBox = document.getElementById("status-box");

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

async function ensureOriginPermission(origin) {
  const pattern = `${origin}/*`;
  const alreadyGranted = await chrome.permissions.contains({
    origins: [pattern],
  });
  if (alreadyGranted) {
    return true;
  }
  return chrome.permissions.request({ origins: [pattern] });
}

async function initPopup() {
  const stored = await chrome.storage.local.get(["serverUrl", "lastStatus"]);
  if (stored.serverUrl) {
    serverUrlInput.value = stored.serverUrl;
  }
  if (stored.lastStatus) {
    renderStatus(stored.lastStatus);
  }
}

chrome.storage.onChanged.addListener((changes, areaName) => {
  if (areaName === "local" && changes.lastStatus) {
    renderStatus(changes.lastStatus.newValue);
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
    await chrome.storage.local.set({ serverUrl: normalizedUrl });

    const granted = await ensureOriginPermission(parsedUrl.origin);
    if (!granted) {
      renderStatus({
        state: "error",
        message: "서버 주소 접근 권한이 거부되었습니다. 다시 시도해 허용해 주세요.",
      });
      return;
    }

    renderStatus({
      state: "submitting",
      message: "쿠키 확인 및 등록을 시작합니다...",
    });

    const response = await chrome.runtime.sendMessage({
      type: "START_PAIRING",
      serverUrl: normalizedUrl,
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
      pairingCodeInput.value = "";
    } else {
      renderStatus({
        state: "error",
        message: (response && response.error) || "등록에 실패했습니다.",
      });
    }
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
