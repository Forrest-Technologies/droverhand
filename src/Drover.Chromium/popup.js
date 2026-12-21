import { checkOrigin } from "./connector-client.js";
import { supportsDebugger } from "./mobile.js";

const elements = Object.fromEntries([...document.querySelectorAll("[id]")].map((element) => [element.id, element]));
let state = null;
let focusedRequest = false;

elements["pair-form"].addEventListener("submit", (event) => void pair(event));
elements["access-mode"].addEventListener("change", () => void command({ type: "mode", mode: elements["access-mode"].value }));
elements["pause-access"].addEventListener("click", () => void command({ type: "pause" }));
elements["resume-access"].addEventListener("click", () => void command({ type: "resume" }));
elements["block-access"].addEventListener("click", () => void command({ type: "block" }));
elements["allow-request"].addEventListener("click", () => void decide(true));
elements["deny-request"].addEventListener("click", () => void decide(false));
elements["share-tab"].addEventListener("click", () => void shareTab());
elements["open-computers"].addEventListener("click", () => void openComputers());
elements.disconnect.addEventListener("click", () => void disconnect());
elements.version.textContent = `Version ${chrome.runtime.getManifest().version}`;

void refresh();
const refreshTimer = setInterval(() => void refresh(), 1000);
window.addEventListener("unload", () => clearInterval(refreshTimer));

async function refresh() {
    try {
        const response = await chrome.runtime.sendMessage({ type: "state" });
        if (!response?.ok) {
            throw new Error(response?.error ?? "The browser connector did not answer.");
        }
        state = response.state;
        render();
    } catch (error) {
        showError(error);
    }
}

async function pair(event) {
    event.preventDefault();
    clearError();
    try {
        const origin = checkOrigin(elements.origin.value);
        const origins = permissionOrigins(origin);
        const granted = await chrome.permissions.contains({ origins }) || await chrome.permissions.request({ origins });
        if (!granted) {
            throw new Error("Allow access to this DroverHand server to connect the browser.");
        }
        const response = await command({
            type: "pair",
            origin,
            name: elements["browser-name"].value,
            code: elements["pair-code"].value,
        });
        if (!response) {
            await refresh();
            if (!state?.paired) await chrome.permissions.remove({ origins });
            return;
        }
        elements["pair-code"].value = "";
    } catch (error) {
        showError(error);
    }
}

async function decide(allow) {
    if (!state?.pending) {
        showError(new Error("There is no browser request waiting for an answer."));
        return;
    }
    await command({
        type: "decide",
        allow,
        jobId: state.pending.jobId,
        nonce: state.pending.nonce,
    });
}

async function command(message) {
    clearError();
    try {
        const response = await chrome.runtime.sendMessage(message);
        if (!response?.ok) {
            throw new Error(response?.error ?? "The browser connector did not answer.");
        }
        state = response.state;
        render();
        return response;
    } catch (error) {
        showError(error);
        return null;
    }
}

async function shareTab() {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!Number.isInteger(tab?.id) || tab.url?.startsWith("chrome-extension:")) {
        showError(new Error("Open the extension from the web tab you want to share."));
        return;
    }
    const response = await command({ type: "share", tabId: tab.id });
    if (response) {
        elements.shared.hidden = false;
    }
}

async function openComputers() {
    if (state?.credential?.origin) {
        await chrome.tabs.create({ url: `${state.credential.origin}/computers` });
    }
}

async function disconnect() {
    const response = await command({ type: "disconnect" });
    if (response?.origin) {
        await chrome.permissions.remove({ origins: permissionOrigins(response.origin) })
            .catch(() => showError(new Error("Remove any remaining site permissions in the browser’s extension settings.")));
        if (!response.removed) showError(new Error("Disconnected here. Remove this browser in Computers when the server is available."));
    }
}

function render() {
    if (!state) {
        return;
    }
    elements.status.textContent = state.status;
    elements.compatibility.hidden = state.compatible;
    elements["fallback-warning"].hidden = !state.compatible || supportsDebugger();
    elements["pair-panel"].hidden = state.paired;
    elements["connected-panel"].hidden = !state.paired;
    elements["state-badge"].textContent = state.blocked ? "Blocked" : state.paused ? "Paused"
        : state.controlling ? "In use" : state.paired ? "Paired" : "Not connected";
    elements.status.hidden = state.status === elements["state-badge"].textContent;
    if (!state.paired || state.paused || state.blocked) elements.shared.hidden = true;
    if (!state.paired) {
        focusedRequest = false;
        return;
    }

    elements["browser-title"].textContent = state.credential.connectorName || "Connected browser";
    elements["server-line"].textContent = `${state.credential.accountName} · ${state.credential.spaceName}`;
    elements["server-origin"].textContent = state.credential.origin;
    elements["access-mode"].value = state.mode;
    elements["access-mode"].disabled = !state.compatible || state.blocked || state.resuming;
    elements["pause-access"].hidden = state.paused || state.blocked;
    elements["resume-access"].hidden = (!state.paused && !state.blocked) || !state.compatible;
    elements["share-tab"].disabled = state.paused || state.blocked || !state.compatible;
    elements["block-access"].hidden = state.blocked;

    const pending = state.pending;
    elements["request-card"].hidden = !pending;
    if (pending) {
        elements["request-bot"].textContent = pending.bot;
        elements["request-action"].textContent = pending.action.replaceAll("_", " ");
        if (!focusedRequest) {
            elements["deny-request"].focus();
            focusedRequest = true;
        }
    } else {
        focusedRequest = false;
    }
}

function permissionOrigins(origin) {
    const parsed = new URL(origin);
    return supportsDebugger() ? [`${parsed.protocol}//${parsed.hostname}/*`] : ["https://*/*", "http://*/*"];
}

function showError(error) {
    elements.error.textContent = error?.message || "The browser connector failed.";
    elements.error.hidden = false;
}

function clearError() {
    elements.error.hidden = true;
    elements.error.textContent = "";
}
