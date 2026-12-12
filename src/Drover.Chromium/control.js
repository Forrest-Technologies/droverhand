import { mobileAction, releaseMobile, supportsDebugger } from "./mobile.js";

const ProtocolVersion = "1.3";
const StateKey = "drover.chromium.control.v1";
const SharedStateKey = "drover.chromium.shared.v1";
const MaxText = 8_000;
const MaxNodes = 100;
const HandoffTimeoutMs = 5 * 60 * 1_000;
const MaxConsoleEntries = 25;
const MaxConsoleText = 2_000;
const ControlWorld = "DroverChromiumControl";
const InputActions = new Set(["type", "handoff", "key", "click", "doubleClick", "move", "drag", "scroll", "select"]);
const AllowedButtons = new Set(["left", "middle", "right"]);
const EditableRoles = new Set(["combobox", "searchbox", "spinbutton", "textbox"]);
const AllowedKeys = new Map([
    ["backspace", { key: "Backspace", code: "Backspace", windowsVirtualKeyCode: 8 }],
    ["tab", { key: "Tab", code: "Tab", windowsVirtualKeyCode: 9 }],
    ["enter", { key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 }],
    ["escape", { key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 }],
    ["page_up", { key: "PageUp", code: "PageUp", windowsVirtualKeyCode: 33 }],
    ["page_down", { key: "PageDown", code: "PageDown", windowsVirtualKeyCode: 34 }],
    ["end", { key: "End", code: "End", windowsVirtualKeyCode: 35 }],
    ["home", { key: "Home", code: "Home", windowsVirtualKeyCode: 36 }],
    ["arrow_left", { key: "ArrowLeft", code: "ArrowLeft", windowsVirtualKeyCode: 37 }],
    ["arrow_up", { key: "ArrowUp", code: "ArrowUp", windowsVirtualKeyCode: 38 }],
    ["arrow_right", { key: "ArrowRight", code: "ArrowRight", windowsVirtualKeyCode: 39 }],
    ["arrow_down", { key: "ArrowDown", code: "ArrowDown", windowsVirtualKeyCode: 40 }],
    ["delete", { key: "Delete", code: "Delete", windowsVirtualKeyCode: 46 }],
]);
const ModifierKeys = new Map([
    ["alt", { bit: 1, key: "Alt", code: "AltLeft", windowsVirtualKeyCode: 18 }],
    ["control", { bit: 2, key: "Control", code: "ControlLeft", windowsVirtualKeyCode: 17 }],
    ["meta", { bit: 4, key: "Meta", code: "MetaLeft", windowsVirtualKeyCode: 91 }],
    ["shift", { bit: 8, key: "Shift", code: "ShiftLeft", windowsVirtualKeyCode: 16 }],
]);

const owners = new Map();
const shared = new Map();
const attached = new Set();
const consoleEntries = new Map();
const handoffTabs = new Set();
const controlContexts = new Map();
const mainFrames = new Map();
// Actions run one at a time. Teardown runs immediately, including while a Chromium API call is pending.
let session = new AbortController();
let activeSignal;
const generations = new Map();
const pointerPositions = new Map();
const openingTabs = new Set();
const unsafeTabs = new Set();
const detachWaiters = new Map();
const stopTokens = new Map();
let loaded;
let queue = Promise.resolve();
let stopHandler;
let stopping = false;

function chromeApi() {
    if (!globalThis.chrome?.tabs
        || !globalThis.chrome?.storage?.local
        || (!supportsDebugger() && typeof globalThis.chrome?.scripting?.executeScript !== "function")) {
        throw new Error("Chromium control needs tabs, storage, and either debugger or scripting support.");
    }

    return globalThis.chrome;
}

async function load() {
    if (loaded) {
        return loaded;
    }

    loaded = (async () => {
        const persisted = await controlStorage()?.get([StateKey, SharedStateKey]) ?? {};
        const state = persisted[StateKey] ?? {};
        const pending = persisted[SharedStateKey] ?? {};
        for (const [tab, owner] of Object.entries(state.owners ?? {})) {
            owners.set(Number(tab), owner);
        }
        for (const [tab, origin] of Object.entries(pending)) {
            shared.set(Number(tab), origin);
        }
        registerListeners();
    })();
    return loaded;
}

async function save() {
    const storage = controlStorage();
    if (!storage) {
        return;
    }
    const persistedOwners = Object.fromEntries(owners);
    await storage.set({
        [StateKey]: { owners: persistedOwners },
        [SharedStateKey]: Object.fromEntries(shared),
    });
}

function controlStorage() {
    return chromeApi().storage.session ?? null;
}

function supportsGroups() {
    return typeof chromeApi().tabs.group === "function" && typeof chromeApi().tabGroups?.update === "function";
}

function capabilities() {
    const native = supportsDebugger();
    return { tabScreenshot: native, nativeInput: native };
}

function registerListeners() {
    chromeApi().tabs.onRemoved.addListener(tabId => {
        owners.delete(tabId);
        shared.delete(tabId);
        attached.delete(tabId);
        mainFrames.delete(tabId);
        controlContexts.delete(tabId);
        stopTokens.delete(tabId);
        consoleEntries.delete(tabId);
        handoffTabs.delete(tabId);
        void save();
    });
    chromeApi().tabs.onUpdated.addListener((tabId, change) => {
        if (change.url || change.status === "loading") {
            generations.set(tabId, (generations.get(tabId) ?? 0) + 1);
        }
        const origin = owners.get(tabId)?.origin ?? shared.get(tabId);
        if (change.url && origin && !safeUrl(change.url, origin)) {
            unsafeTabs.add(tabId);
            void forget(tabId);
        }
    });
    if (!supportsDebugger()) {
        return;
    }
    chromeApi().debugger.onDetach.addListener((source, reason) => {
        if (!source.tabId) {
            return;
        }

        detachWaiters.get(source.tabId)?.();
        attached.delete(source.tabId);
        controlContexts.delete(source.tabId);
        mainFrames.delete(source.tabId);
        stopTokens.delete(source.tabId);
        consoleEntries.delete(source.tabId);
        handoffTabs.delete(source.tabId);
        if (reason === "canceled_by_user" || reason === "replaced_with_devtools") {
            owners.delete(source.tabId);
            shared.delete(source.tabId);
            void save();
        }
    });
    chromeApi().debugger.onEvent.addListener((source, method, parameters) => {
        if (!source.tabId || !attached.has(source.tabId)) {
            return;
        }
        if (method === "Page.frameNavigated" && !parameters.frame?.parentId) {
            mainFrames.set(source.tabId, parameters.frame.id);
            const origin = owners.get(source.tabId)?.origin;
            if (origin && !safeUrl(parameters.frame.url, origin)) {
                unsafeTabs.add(source.tabId);
                void forget(source.tabId);
                return;
            }
        }
        if (unsafeTabs.has(source.tabId)) {
            return;
        }

        if (method === "Runtime.consoleAPICalled"
            && controlContexts.get(source.tabId) === parameters.executionContextId
            && stopTokens.has(source.tabId) && parameters.args?.[0]?.value === stopTokens.get(source.tabId)) {
            void stopFromBrowser();
        } else if (method === "Runtime.consoleAPICalled" && !handoffTabs.has(source.tabId)) {
            const parts = (parameters.args ?? []).map(argument => primitive(argument)).filter(Boolean);
            recordConsole(source.tabId, parameters.type ?? "log", parts.join(" "));
        } else if (method === "Log.entryAdded" && !handoffTabs.has(source.tabId)) {
            recordConsole(source.tabId, parameters.entry?.level ?? "log", parameters.entry?.text ?? "");
        } else if (method === "Runtime.executionContextCreated" && parameters.context?.name === ControlWorld
            && mainFrames.has(source.tabId) && parameters.context.auxData?.frameId === mainFrames.get(source.tabId)) {
            void identifyOverlay(source.tabId, parameters.context);
        } else if (method === "Runtime.executionContextDestroyed"
            && controlContexts.get(source.tabId) === parameters.executionContextId) {
            controlContexts.delete(source.tabId);
        } else if (method === "Runtime.executionContextsCleared") {
            controlContexts.delete(source.tabId);
            generations.set(source.tabId, (generations.get(source.tabId) ?? 0) + 1);
        } else if (method === "Page.frameNavigated" && !parameters.frame?.parentId) {
            generations.set(source.tabId, (generations.get(source.tabId) ?? 0) + 1);
        }
    });
}

// Older Chromium builds can report several same-named worlds for the main frame on reload.
// Only the top document's installed overlay can receive pointer updates or send Stop.
async function identifyOverlay(tabId, context) {
    const token = stopTokens.get(tabId);
    if (!token) return;
    const result = await command(tabId, "Runtime.evaluate", {
        contextId: context.id,
        expression: 'window === window.top && typeof globalThis.__droverPointer === "function"',
        returnByValue: true,
    }).catch(() => null);
    if (result?.result?.value === true && token === stopTokens.get(tabId)
        && context.auxData.frameId === mainFrames.get(tabId) && attached.has(tabId)) {
        controlContexts.set(tabId, context.id);
    }
}

async function stopFromBrowser() {
    if (stopping) {
        return;
    }
    stopping = true;
    try {
        if (stopHandler) {
            await stopHandler();
        } else {
            await release();
        }
    } finally {
        stopping = false;
    }
}

async function forget(tabId) {
    owners.delete(tabId);
    shared.delete(tabId);
    consoleEntries.delete(tabId);
    handoffTabs.delete(tabId);
    stopTokens.delete(tabId);
    if (attached.delete(tabId)) {
        await detach(tabId);
    }
    if (!supportsDebugger()) {
        await releaseMobile(tabId);
    }
    unsafeTabs.delete(tabId);
    await save();
}

function primitive(argument) {
    if (argument.type === "string") {
        return argument.value;
    }
    if (["number", "boolean", "bigint", "undefined"].includes(argument.type)) {
        return argument.description ?? String(argument.value);
    }
    return argument.subtype === "null" ? "null" : argument.description ?? `[${argument.type}]`;
}

function recordConsole(tabId, level, text) {
    const entries = consoleEntries.get(tabId) ?? [];
    entries.push({ level: String(level).slice(0, 16), text: redact(String(text)).slice(0, MaxConsoleText) });
    if (entries.length > MaxConsoleEntries) {
        entries.splice(0, entries.length - MaxConsoleEntries);
    }
    consoleEntries.set(tabId, entries);
}

function redact(text) {
    return text
        .replace(/\bauthorization\b\s*[:=]\s*(?:bearer\s+)?\S+/gi, "authorization=[redacted]")
        .replace(/\b(password|passwd|pwd|secret|token|api[_ -]?key|authorization)\b\s*[:=]\s*\S+/gi, "$1=[redacted]")
        .replace(/\bbearer\s+\S+/gi, "Bearer [redacted]")
        .replace(/\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b/g, "[redacted]")
        .replace(/\b(sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9_]{16,}|github_pat_[A-Za-z0-9_]{16,}|xox[abprs]-[A-Za-z0-9-]{10,})\b/g, "[redacted]");
}

function safeUrl(value, serverOrigin) {
    try {
        const url = new URL(value);
        if (!["https:", "http:"].includes(url.protocol)
            || url.username
            || url.password
            || url.hostname === "chromewebstore.google.com"
            || (url.hostname === "chrome.google.com" && url.pathname.startsWith("/webstore"))
            || [...url.searchParams.keys()].some(sensitiveName)
            || /(?:access_token|id_token|auth|code|credential|password|secret|token)=/i.test(url.hash)) {
            return false;
        }
        if (serverOrigin && url.origin === new URL(serverOrigin).origin) {
            return false;
        }
        return true;
    } catch {
        return false;
    }
}

function sensitiveName(name) {
    return /^(?:access_token|api_?key|auth|code|credential|id_token|key|password|secret|session|token)$/i.test(name);
}

function ownerOf(request) {
    const botId = requiredText(request.botId, "botId", 128);
    const conversation = requiredText(request.conversation, "conversation", 128);
    const run = requiredText(request.run, "run", 128);
    // Bot names can be 200 characters. Only the visible label needs to fit the control overlay.
    const bot = [...displayText(request.bot, "bot", 200)].slice(0, 80).join("");
    const origin = requiredOrigin(request.origin);
    return { key: `${origin}:${botId}:${conversation}`, botId, conversation, run, bot, origin };
}

function displayText(value, name, maximum) {
    if (typeof value !== "string") {
        throw new Error(`${name} must be text of at most ${maximum} characters.`);
    }
    const text = value
        .replace(/[\u0000-\u001f\u007f-\u009f\u200e\u200f\u202a-\u202e\u2066-\u2069]/gu, " ")
        .replace(/\s+/gu, " ")
        .trim();
    if (!text || text.length > maximum) {
        throw new Error(`${name} must be text of at most ${maximum} characters.`);
    }
    return text;
}

function requiredText(value, name, maximum) {
    if (typeof value !== "string" || !value.trim() || value.length > maximum || [...value].some(character => character < " ")) {
        throw new Error(`${name} must be text of at most ${maximum} characters.`);
    }
    return value.trim();
}

function requiredInput(value, name, maximum) {
    if (typeof value !== "string"
        || value.length < 1
        || value.length > maximum
        || [...value].some(character => character < " " && character !== "\n" && character !== "\t")) {
        throw new Error(`${name} must be text of at most ${maximum} characters.`);
    }
    return value;
}

function requiredOrigin(value) {
    try {
        const url = new URL(value);
        const loopback = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
        if ((url.protocol !== "https:" && !(url.protocol === "http:" && loopback))
            || url.username
            || url.password
            || url.pathname !== "/"
            || url.search
            || url.hash) {
            throw new Error();
        }
        return url.origin;
    } catch {
        throw new Error("origin must be an HTTP or HTTPS server origin.");
    }
}

function checkAbort(signal) {
    if (signal?.aborted) {
        throw signal.reason ?? new DOMException("The browser action was stopped.", "AbortError");
    }
}

async function serialized(work, signal) {
    checkAbort(signal);
    const previous = queue;
    let finish;
    queue = new Promise(resolve => { finish = resolve; });
    await previous;
    try {
        checkAbort(signal);
        return await work();
    } finally {
        finish();
    }
}

function target(tabId) {
    return { tabId };
}

async function command(tabId, method, parameters = {}) {
    checkAbort(activeSignal);
    return await chromeApi().debugger.sendCommand(target(tabId), method, parameters);
}

async function attach(tabId, bot) {
    if (!supportsDebugger()) {
        return;
    }
    if (attached.has(tabId)) {
        return;
    }
    checkAbort(activeSignal);
    await chromeApi().debugger.attach(target(tabId), ProtocolVersion);
    attached.add(tabId);
    const stopToken = crypto.randomUUID();
    stopTokens.set(tabId, stopToken);
    try {
        await command(tabId, "Page.enable");
        await command(tabId, "Runtime.enable");
        await command(tabId, "Log.enable");
        await command(tabId, "Accessibility.enable");
        await command(tabId, "Page.addScriptToEvaluateOnNewDocument", { source: overlaySource(bot, stopToken), worldName: ControlWorld });
        const frames = await command(tabId, "Page.getFrameTree");
        mainFrames.set(tabId, frames.frameTree.frame.id);
        const isolated = await command(tabId, "Page.createIsolatedWorld", {
            frameId: frames.frameTree?.frame?.id,
            worldName: ControlWorld,
            grantUniveralAccess: false,
        });
        controlContexts.set(tabId, isolated.executionContextId);
        await command(tabId, "Runtime.evaluate", {
            expression: overlaySource(bot, stopToken),
            contextId: isolated.executionContextId,
            returnByValue: true,
        });
    } catch (error) {
        attached.delete(tabId);
        stopTokens.delete(tabId);
        await detach(tabId);
        throw error;
    }
}

async function detach(tabId) {
    if (!supportsDebugger()) {
        await releaseMobile(tabId);
        return;
    }
    let observed;
    const detached = new Promise(resolve => { observed = resolve; });
    detachWaiters.set(tabId, observed);
    let timeout;
    try {
        await chromeApi().debugger.detach(target(tabId));
        await Promise.race([
            detached,
            new Promise(resolve => { timeout = setTimeout(resolve, 1_000); }),
        ]);
    } catch {
        // A closed tab or user-detached debugger is already stopped.
    } finally {
        clearTimeout(timeout);
        if (detachWaiters.get(tabId) === observed) {
            detachWaiters.delete(tabId);
        }
    }
}

function overlaySource(bot, stopToken) {
    return `(() => {
        if (window !== window.top || globalThis.__droverPointer) return;
        const host = document.createElement("div");
        host.id = "drover-browser-control";
        host.style.setProperty("position","fixed","important"); host.style.setProperty("inset","0","important"); host.style.setProperty("z-index","2147483647","important"); host.style.setProperty("pointer-events","none","important"); host.style.setProperty("display","block","important");
        host.style.setProperty("visibility", "visible", "important");
        host.style.setProperty("opacity", "1", "important");
        const fixedStyle = host.getAttribute("style");
        const shadow = host.attachShadow({mode:"closed"});
        const style = document.createElement("style");
        style.textContent = ":host{all:initial}.p{position:fixed;display:none;width:30px;height:38px;filter:drop-shadow(0 0 2px #111) drop-shadow(0 0 7px #8f7cff) drop-shadow(0 0 12px #8f7cff);transform:translate(-2px,-2px)}.p svg{width:30px;height:38px;overflow:visible}.n{position:fixed;display:none;padding:3px 7px;border:2px solid #fff;border-radius:5px;background:#17151f;color:#fff;box-shadow:0 0 0 3px #6c5ce766;font:600 12px system-ui;white-space:nowrap}.s{position:fixed;right:16px;top:16px;display:flex;align-items:center;gap:10px;padding:8px 10px 8px 12px;border:2px solid #fff;border-radius:9px;background:#17151f;color:#fff;box-shadow:0 0 0 5px #6c5ce766,0 3px 12px #0008;font:600 13px system-ui;pointer-events:auto}.s button{border:0;border-radius:6px;padding:7px 12px;background:#fff;color:#17151f;font:700 13px system-ui;cursor:pointer}.s button:focus-visible{outline:3px solid #a99dff;outline-offset:2px}.c{display:none;background:#b9ffb0!important;color:#132011!important;pointer-events:auto!important}";
        const pointer = document.createElement("div"); pointer.className = "p"; pointer.innerHTML = '<svg viewBox="0 0 30 38" aria-hidden="true"><path d="M3 2v29l8-8 7 14 7-4-7-13h11z" fill="#fff" stroke="#352768" stroke-width="3" stroke-linejoin="round"/></svg>';
        const name = document.createElement("div"); name.className = "n";
        const status = document.createElement("div"); status.className = "s";
        const statusName = document.createElement("span");
        statusName.textContent = ${JSON.stringify(bot)}+" controls this tab";
        const stop = document.createElement("button"); stop.type = "button"; stop.textContent = "Stop"; stop.setAttribute("aria-label", "Stop browser control");
        const continueButton = document.createElement("button"); continueButton.type = "button"; continueButton.textContent = "Continue"; continueButton.className = "c"; continueButton.setAttribute("aria-label", "Continue browser control after sensitive input");
        let finishHandoff, handoffTimer;
        const stopControl = event => { if (event.isTrusted && (event.type === "click" || event.key === "Escape")) { event.preventDefault(); event.stopImmediatePropagation(); console.debug(${JSON.stringify(stopToken)}); } };
        stop.addEventListener("click", stopControl);
        document.addEventListener("keydown", stopControl, true);
        continueButton.addEventListener("click", event => { if (event.isTrusted && finishHandoff) { event.preventDefault(); event.stopImmediatePropagation(); const finish = finishHandoff; finishHandoff = null; clearTimeout(handoffTimer); continueButton.style.display = "none"; statusName.textContent = ${JSON.stringify(bot)}+" controls this tab"; finish(true); } });
        status.append(statusName, continueButton, stop); shadow.append(style, pointer, name, status);
        const mount = () => {
            const root = document.documentElement;
            if (!root) return;
            if (host.parentNode !== root) root.append(host);
            if (host.getAttribute("style") !== fixedStyle) host.setAttribute("style", fixedStyle);
            host.removeAttribute("hidden");
            host.removeAttribute("inert");
            observer.observe(root, { childList: true });
        };
        const observer = new MutationObserver(mount);
        observer.observe(document, { childList: true });
        observer.observe(host, { attributes: true, attributeFilter: ["style", "hidden", "inert"] });
        mount();
        globalThis.__droverPointer = (x,y,label,show) => { pointer.style.left=x+"px"; pointer.style.top=y+"px"; pointer.style.display=show?"block":"none"; name.style.top=(y+20)+"px"; name.style.display=show?"block":"none"; name.textContent=label; name.style.left=Math.max(8,Math.min(x+32,innerWidth-name.offsetWidth-8))+"px"; statusName.textContent=label+" controls this tab"; };
        globalThis.__droverHandoff = (x,y) => { pointer.style.left=x+"px"; pointer.style.top=y+"px"; pointer.style.display="block"; name.style.display="none"; statusName.textContent="Your turn · enter sensitive information"; continueButton.style.display="block"; return new Promise(resolve => { finishHandoff = resolve; handoffTimer=setTimeout(()=>{if(finishHandoff===resolve){finishHandoff=null;continueButton.style.display="none";statusName.textContent=${JSON.stringify(bot)}+" controls this tab";resolve(false);}},${HandoffTimeoutMs}); }); };
        globalThis.__droverRemove = () => { finishHandoff?.(false); finishHandoff=null; clearTimeout(handoffTimer); observer.disconnect(); stop.removeEventListener("click",stopControl); document.removeEventListener("keydown",stopControl,true); host.remove(); delete globalThis.__droverPointer; delete globalThis.__droverHandoff; delete globalThis.__droverRemove; };
    })()`;
}

async function showPointer(tabId, x, y, bot, show = true) {
    const expression = `globalThis.__droverPointer(${JSON.stringify(x)},${JSON.stringify(y)},${JSON.stringify(bot)},${show})`;
    const result = await evaluateControl(tabId, expression);
    if (result.exceptionDetails) throw new Error("The visible pointer is unavailable. Read the page again.");
}

async function evaluateControl(tabId, expression) {
    const contextId = controlContexts.get(tabId);
    if (!contextId) {
        throw new Error("The page control is not ready. Try the action again.");
    }
    return await command(tabId, "Runtime.evaluate", { expression, contextId, returnByValue: true });
}

async function tabFor(request, owner) {
    if (!Number.isInteger(request.tab) || request.tab <= 0) {
        throw new Error("tab must be a Chromium tab id.");
    }
    let tab = await chromeApi().tabs.get(request.tab);
    validateTab(tab, owner.origin);
    const current = owners.get(tab.id);
    if (!current && shared.get(tab.id) === owner.origin) {
        shared.delete(tab.id);
        owners.set(tab.id, { ...owner, managedGroup: supportsGroups() && (tab.groupId ?? -1) === -1 });
        await save();
        await group(tab.id, owners.get(tab.id));
        tab = await chromeApi().tabs.get(request.tab);
    } else if (!current || current.key !== owner.key) {
        throw new Error("That tab is not controlled by this bot in this conversation. Share it from the add-on first.");
    }
    await ensureAccess(tab.id, owner);
    await attach(tab.id, owner.bot);
    return await ensureAccess(tab.id, owner);
}

async function validateGroup(tab, owner) {
    if (owner.managedGroup && (!Number.isInteger(owner.groupId) || tab.groupId !== owner.groupId)) {
        await forget(tab.id);
        throw new Error("That tab left its Drover control group. Share it again to restore access.");
    }
}

async function ensureAccess(tabId, owner, generation) {
    const tab = await chromeApi().tabs.get(tabId);
    try {
        validateTab(tab, owner.origin);
    } catch (error) {
        await forget(tabId);
        throw error;
    }
    const current = owners.get(tabId);
    if (!current || current.key !== owner.key) {
        throw new Error("Browser access stopped before the action finished.");
    }
    await validateGroup(tab, current);
    if (generation !== undefined && (generations.get(tabId) ?? 0) !== generation) {
        throw new Error("The page changed during the action. Read it again before continuing.");
    }
    return tab;
}

function validateTab(tab, origin) {
    if (!tab || !Number.isInteger(tab.id) || tab.incognito || !safeUrl(tab.url ?? "", origin)) {
        throw new Error("Only ordinary web tabs away from the DroverHand server can be controlled.");
    }
}

async function group(tabId, owner) {
    if (!owner.managedGroup || !supportsGroups()) {
        return;
    }
    const candidates = [...owners]
        .filter(([, value]) => value.key === owner.key && value.managedGroup)
        .map(([id]) => id);
    const siblings = [];
    for (const id of candidates) {
        try {
            const tab = await chromeApi().tabs.get(id);
            const current = owners.get(id);
            if (id === tabId && !Number.isInteger(current.groupId)) {
                siblings.push(id);
            } else if (Number.isInteger(current.groupId) && tab.groupId === current.groupId) {
                siblings.push(id);
            } else {
                await forget(id);
            }
        } catch {
            owners.delete(id);
        }
    }
    checkAbort(activeSignal);
    const groupId = await chromeApi().tabs.group({ tabIds: siblings.includes(tabId) ? siblings : [...siblings, tabId] });
    checkAbort(activeSignal);
    await chromeApi().tabGroups.update(groupId, { title: `Drover: ${owner.bot}`, color: "purple", collapsed: false });
    for (const id of siblings) {
        const current = owners.get(id);
        if (current) {
            owners.set(id, { ...current, groupId });
        }
    }
    await save();
}

async function open(request, owner, signal) {
    const url = request.url;
    if (!safeUrl(url, owner.origin)) {
        throw new Error("url must be an ordinary HTTP or HTTPS page away from the DroverHand server.");
    }
    checkAbort(activeSignal);
    const created = await chromeApi().tabs.create({ url, active: true });
    openingTabs.add(created.id);
    try {
        const tab = await waitForCommittedTab(created.id, owner.origin, signal);
        checkAbort(signal);
        validateTab(tab, owner.origin);
        owners.set(tab.id, { ...owner, managedGroup: supportsGroups() });
        await save();
        await group(tab.id, owners.get(tab.id));
        await ensureAccess(tab.id, owner);
        await attach(tab.id, owner.bot);
        if (!supportsDebugger()) {
            await mobileAction(tab, { ...request, action: "watch" }, owner, signal).catch(() => undefined);
        }
        const current = await ensureAccess(tab.id, owner);
        return { ...tabResult(current), capabilities: capabilities() };
    } catch (error) {
        await chromeApi().tabs.remove(created.id).catch(() => undefined);
        throw error;
    } finally {
        openingTabs.delete(created.id);
    }
}

async function waitForCommittedTab(tabId, origin, signal) {
    return await new Promise((resolve, reject) => {
        let finished = false;
        const finish = (action, value) => {
            if (finished) {
                return;
            }
            finished = true;
            clearTimeout(timer);
            signal?.removeEventListener("abort", stopped);
            chromeApi().tabs.onUpdated.removeListener(changed);
            chromeApi().tabs.onRemoved.removeListener(removed);
            action(value);
        };
        const inspect = tab => {
            if (!tab?.url) {
                return;
            }
            if (!/^https?:/u.test(tab.url) && tab.status === "loading" && safeUrl(tab.pendingUrl ?? "", origin)) {
                return;
            }
            if (!safeUrl(tab.url, origin)) {
                finish(reject, new Error("The opened tab reached a protected page or the DroverHand server."));
                return;
            }
            finish(resolve, tab);
        };
        const changed = (changedId, change, tab) => {
            if (changedId === tabId && change.url) {
                inspect({ ...tab, url: change.url });
            }
        };
        const removed = removedId => {
            if (removedId === tabId) {
                finish(reject, new DOMException("The browser action was stopped.", "AbortError"));
            }
        };
        const stopped = () => finish(reject, signal.reason ?? new DOMException("The browser action was stopped.", "AbortError"));
        const timer = setTimeout(() => finish(reject, new Error("The browser did not open the page in time.")), 10_000);
        chromeApi().tabs.onUpdated.addListener(changed);
        chromeApi().tabs.onRemoved.addListener(removed);
        signal?.addEventListener("abort", stopped, { once: true });
        if (signal?.aborted) {
            stopped();
            return;
        }
        void chromeApi().tabs.get(tabId).then(inspect, error => finish(reject, error));
    });
}

async function list(owner) {
    const results = [];
    for (const [tabId, current] of owners) {
        if (current.key !== owner.key) {
            continue;
        }
        try {
            const tab = await chromeApi().tabs.get(tabId);
            validateTab(tab, owner.origin);
            await validateGroup(tab, current);
            results.push(tabResult(tab));
        } catch {
            owners.delete(tabId);
        }
    }
    for (const [tabId, origin] of shared) {
        if (origin !== owner.origin) {
            continue;
        }
        try {
            const tab = await chromeApi().tabs.get(tabId);
            validateTab(tab, owner.origin);
            results.push({ ...tabResult(tab), shared: true });
        } catch {
            shared.delete(tabId);
        }
    }
    await save();
    return { tabs: results, capabilities: capabilities() };
}

function tabResult(tab) {
    return { tab: tab.id, title: String(tab.title ?? "").slice(0, 512), url: tab.url };
}

async function read(tabId, request) {
    const tree = await command(tabId, "Accessibility.getFullAXTree", { depth: 16 });
    const find = typeof request.find === "string" ? request.find.trim().toLocaleLowerCase() : "";
    const offset = Number.isInteger(request.offset) && request.offset >= 0 ? request.offset : 0;
    const entries = [];
    for (const node of tree.nodes ?? []) {
        if (node.ignored || isProtected(node)) {
            continue;
        }
        const role = node.role?.value ?? "";
        const name = clean(node.name?.value);
        const raw = node.value?.value;
        const value = role === "spinbutton" && Number.isFinite(raw) ? String(raw) : clean(raw);
        if (node.backendDOMNodeId
            && EditableRoles.has(role)
            && sensitiveField((await command(tabId, "DOM.describeNode", {
                backendNodeId: node.backendDOMNodeId,
                depth: 0,
                pierce: false,
            })).node)) {
            continue;
        }
        if (!name && !value && !interactive(role)) {
            continue;
        }
        const text = [role, name, value].filter(Boolean).join(" ").slice(0, MaxText);
        if (find && !text.toLocaleLowerCase().includes(find)) {
            continue;
        }
        const element = node.backendDOMNodeId && interactive(role)
            ? { ref: `e${node.backendDOMNodeId}`, role, name: name.slice(0, 512), value: value.slice(0, 512) }
            : null;
        entries.push({ text, element });
    }
    const page = [];
    const lines = [];
    let length = 0;
    let next = offset;
    while (next < entries.length && next - offset < MaxNodes) {
        const entry = entries[next];
        const added = entry.text.length + (lines.length ? 1 : 0);
        if (lines.length && length + added > MaxText) {
            break;
        }
        lines.push(entry.text);
        length += added;
        if (entry.element) {
            page.push(entry.element);
        }
        next += 1;
    }
    const tab = await chromeApi().tabs.get(tabId);
    return {
        tab: tabId,
        title: String(tab.title ?? "").slice(0, 512),
        url: tab.url,
        text: lines.join("\n"),
        elements: page,
        nextOffset: next < entries.length ? next : null,
        capabilities: capabilities(),
    };
}

function clean(value) {
    return typeof value === "string" ? value.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/g, " ").trim() : "";
}

function isProtected(node) {
    return (node.properties ?? []).some(property => property.name === "protected" && property.value?.value === true)
        || node.role?.value === "spinbutton" && sensitiveLabel(node.name?.value ?? "");
}

function interactive(role) {
    return ["button", "checkbox", "combobox", "link", "listbox", "menuitem", "radio", "searchbox", "slider", "spinbutton", "switch", "tab", "textbox"].includes(role);
}

function backendId(reference) {
    const match = /^e([1-9]\d*)$/.exec(reference ?? "");
    if (!match) {
        throw new Error("element must be a ref returned by read.");
    }
    return Number(match[1]);
}

async function center(tabId, reference) {
    const backendNodeId = backendId(reference);
    await command(tabId, "DOM.scrollIntoViewIfNeeded", { backendNodeId });
    const box = await command(tabId, "DOM.getBoxModel", { backendNodeId });
    const quad = box.model?.content ?? box.model?.border;
    if (!quad || quad.length !== 8) {
        throw new Error("That element is no longer visible. Read the page again.");
    }
    return { x: (quad[0] + quad[2] + quad[4] + quad[6]) / 4, y: (quad[1] + quad[3] + quad[5] + quad[7]) / 4 };
}

async function point(tabId, request) {
    const metrics = await command(tabId, "Page.getLayoutMetrics");
    const viewport = metrics.cssVisualViewport ?? metrics.visualViewport;
    const value = request.element
        ? await center(tabId, request.element)
        : Number.isFinite(request.x) && Number.isFinite(request.y)
            ? { x: request.x, y: request.y }
            : { x: viewport?.clientWidth / 2, y: viewport?.clientHeight / 2 };
    if (!Number.isFinite(value.x) || !Number.isFinite(value.y)) {
        throw new Error("Give an element ref or finite x and y coordinates.");
    }
    if (!viewport || value.x < 0 || value.y < 0 || value.x > viewport.clientWidth || value.y > viewport.clientHeight) {
        throw new Error("The point is outside the visible page.");
    }
    return value;
}

async function waitForFrame(signal) {
    await new Promise((resolve, reject) => {
        const done = () => {
            signal?.removeEventListener("abort", stopped);
            resolve();
        };
        const timer = setTimeout(done, 16);
        const stopped = () => {
            clearTimeout(timer);
            signal?.removeEventListener("abort", stopped);
            reject(signal.reason ?? new DOMException("The browser action was stopped.", "AbortError"));
        };
        signal?.addEventListener("abort", stopped, { once: true });
    });
}

async function startsAt(tabId) {
    if (pointerPositions.has(tabId)) {
        return pointerPositions.get(tabId);
    }
    const metrics = await command(tabId, "Page.getLayoutMetrics");
    const viewport = metrics.cssVisualViewport ?? metrics.visualViewport;
    return { x: viewport.clientWidth / 2, y: viewport.clientHeight / 2 };
}

async function move(tabId, from, to, bot, button = "none", signal, generation) {
    const motion = await evaluateControl(tabId, "globalThis.matchMedia?.('(prefers-reduced-motion: reduce)').matches === true");
    const reduced = motion.result?.value === true;
    const steps = reduced ? 1 : Math.max(2, Math.min(30, Math.ceil(Math.hypot(to.x - from.x, to.y - from.y) / 35)));
    for (let index = 1; index <= steps; index += 1) {
        checkAbort(signal);
        if ((generations.get(tabId) ?? 0) !== generation) {
            throw new Error("The page changed during pointer movement. Read it again before continuing.");
        }
        const x = from.x + (to.x - from.x) * index / steps;
        const y = from.y + (to.y - from.y) * index / steps;
        await command(tabId, "Input.dispatchMouseEvent", { type: "mouseMoved", x, y, button });
        await showPointer(tabId, x, y, bot);
        pointerPositions.set(tabId, { x, y });
        if (!reduced && index < steps) {
            await waitForFrame(signal);
        }
    }
}

async function mouse(tabId, request, owner, signal, generation) {
    const to = await point(tabId, request);
    const from = await startsAt(tabId);
    const button = request.button ?? "left";
    if (!AllowedButtons.has(button)) {
        throw new Error("button must be left, middle, or right.");
    }
    await ensureAccess(tabId, owner, generation);
    if (request.action === "move") {
        await move(tabId, from, to, owner.bot, "none", signal, generation);
        return { done: true };
    }
    if (request.action === "drag") {
        const end = await point(tabId, { x: request.toX, y: request.toY });
        if (!Number.isFinite(end.x) || !Number.isFinite(end.y)) {
            throw new Error("drag needs finite toX and toY coordinates.");
        }
        await move(tabId, from, to, owner.bot, "none", signal, generation);
        await command(tabId, "Input.dispatchMouseEvent", { type: "mousePressed", ...to, button, clickCount: 1 });
        await move(tabId, to, end, owner.bot, button, signal, generation);
        await command(tabId, "Input.dispatchMouseEvent", { type: "mouseReleased", ...end, button, clickCount: 1 });
        return { done: true };
    }
    await move(tabId, from, to, owner.bot, "none", signal, generation);
    const count = request.action === "doubleClick" ? 2 : 1;
    for (let clickCount = 1; clickCount <= count; clickCount++) {
        await ensureAccess(tabId, owner, generation);
        await command(tabId, "Input.dispatchMouseEvent", { type: "mousePressed", ...to, button, clickCount });
        await command(tabId, "Input.dispatchMouseEvent", { type: "mouseReleased", ...to, button, clickCount });
    }
    return { done: true };
}

async function requireEditableField(tabId, backendNodeId) {
    const node = await command(tabId, "Accessibility.getPartialAXTree", { backendNodeId, fetchRelatives: false });
    if (!node.nodes?.length || node.nodes.some(isProtected)) {
        throw new Error("Bots cannot type in a password or protected field.");
    }
    const role = node.nodes[0].role?.value;
    if (!EditableRoles.has(role)) {
        throw new Error("Use type on an editable text or number field returned by read.");
    }
    const described = await command(tabId, "DOM.describeNode", { backendNodeId, depth: 0, pierce: false });
    if (sensitiveField(described.node)) {
        throw new Error("Bots cannot type in a password, sign-in code, or other sensitive field.");
    }
}

async function type(tabId, request, owner, generation) {
    if (!request.element) {
        throw new Error("type needs an element ref so password fields stay protected.");
    }
    const backendNodeId = backendId(request.element);
    await requireEditableField(tabId, backendNodeId);
    const text = requiredInput(request.text, "text", 20_000);
    const position = await center(tabId, request.element);
    await ensureAccess(tabId, owner, generation);
    await showPointer(tabId, position.x, position.y, owner.bot);
    await command(tabId, "DOM.focus", { backendNodeId });
    const executionContextId = controlContexts.get(tabId);
    if (!executionContextId) {
        throw new Error("The page changed. Read it again before typing.");
    }
    await ensureAccess(tabId, owner, generation);
    await requireEditableField(tabId, backendNodeId);
    const resolved = await command(tabId, "DOM.resolveNode", { backendNodeId, executionContextId });
    const objectId = resolved.object?.objectId;
    if (!objectId) {
        throw new Error("The field is no longer available. Read the page again.");
    }
    try {
        const selected = await command(tabId, "Runtime.callFunctionOn", {
            objectId,
            functionDeclaration: selectField.toString(),
            arguments: [{ value: text }],
            returnByValue: true,
        });
        if (selected.result?.value !== true) {
            throw new Error("The field is not editable or lost focus. Read the page again.");
        }
        await ensureAccess(tabId, owner, generation);
        await requireEditableField(tabId, backendNodeId);
        const ready = await command(tabId, "Runtime.callFunctionOn", {
            objectId,
            functionDeclaration: `function() {
                return this.isConnected && this.getRootNode().activeElement === this
                    && !this.matches(":disabled, [readonly], input[type=password], input[type=file]");
            }`,
            returnByValue: true,
        });
        if (ready.result?.value !== true) {
            throw new Error("The field changed before typing. Read the page again.");
        }
        await command(tabId, "Input.insertText", { text });
    } finally {
        await command(tabId, "Runtime.releaseObject", { objectId }).catch(() => {});
    }
    return { done: true };
}

// Runs in the isolated control world on the exact element returned by read.
function selectField(text) {
    if (!this.isConnected || this.getRootNode().activeElement !== this || this.matches(":disabled, [aria-readonly=true]")) {
        return false;
    }
    if (this instanceof HTMLTextAreaElement || this instanceof HTMLInputElement
        && ["text", "search", "email", "tel", "url", "number"].includes(this.type)) {
        if (this.readOnly) return false;
        if (this.type === "number") {
            const probe = document.createElement("input");
            probe.type = "number";
            probe.value = text;
            if (!probe.value) return false;
        }
        this.select();
    } else if (this.isContentEditable) {
        getSelection().selectAllChildren(this);
    } else {
        return false;
    }
    return this.getRootNode().activeElement === this;
}

async function handoff(tabId, request, owner, generation) {
    const tree = await command(tabId, "Accessibility.getFullAXTree", { depth: 16 });
    const find = requiredText(request.find, "find", 512).toLocaleLowerCase();
    let chosen;
    for (const node of tree.nodes ?? []) {
        if (!node.backendDOMNodeId || !EditableRoles.has(node.role?.value)) {
            continue;
        }
        const described = await command(tabId, "DOM.describeNode", {
            backendNodeId: node.backendDOMNodeId,
            depth: 0,
            pierce: false,
        });
        const label = clean(node.name?.value).toLocaleLowerCase();
        if ((isProtected(node) || sensitiveField(described.node)) && label.includes(find)) {
            chosen = node;
            break;
        }
    }
    if (!chosen) {
        throw new Error("No matching sensitive field is visible. Give part of its accessible label in find.");
    }
    const reference = `e${chosen.backendDOMNodeId}`;
    const position = await center(tabId, reference);
    await ensureAccess(tabId, owner, generation);
    handoffTabs.add(tabId);
    consoleEntries.delete(tabId);
    try {
        const contextId = controlContexts.get(tabId);
        if (!Number.isInteger(contextId)) {
            throw new Error("The page control is not ready. Try the handoff again.");
        }
        await command(tabId, "DOM.focus", { backendNodeId: chosen.backendDOMNodeId });
        const result = await command(tabId, "Runtime.evaluate", {
            expression: `globalThis.__droverHandoff(${JSON.stringify(position.x)},${JSON.stringify(position.y)})`,
            contextId,
            returnByValue: true,
            awaitPromise: true,
        });
        if (result.result?.value !== true) {
            throw new Error("Sensitive input handoff was stopped.");
        }
        await ensureAccess(tabId, owner, generation);
        return { done: true, userEntered: true };
    } finally {
        consoleEntries.delete(tabId);
        handoffTabs.delete(tabId);
    }
}

async function network(tabId) {
    const result = await evaluateControl(tabId, `(() => {
        const origin = location.origin;
        return performance.getEntriesByType("resource").filter(entry => {
            try { return new URL(entry.name).origin === origin; } catch { return false; }
        }).slice(-100).map(entry => ({
            initiator: String(entry.initiatorType || "other").slice(0, 32),
            durationMs: Math.round(entry.duration),
            transferBytes: Math.max(0, Number(entry.transferSize) || 0),
            decodedBytes: Math.max(0, Number(entry.decodedBodySize) || 0),
            status: Math.max(0, Number(entry.responseStatus) || 0),
            protocol: String(entry.nextHopProtocol || "").slice(0, 24),
        }));
    })()`);
    return { entries: Array.isArray(result.result?.value) ? result.result.value : [] };
}

function sensitiveLabel(value) {
    return /(?:auth|credential|one.?time|otp|passcode|password|secret|token|verification.?code|card.?number|security.?code|cvv|cvc)/i.test(value);
}

function sensitiveField(node) {
    const attributes = new Map();
    for (let index = 0; index < (node?.attributes?.length ?? 0); index += 2) {
        attributes.set(node.attributes[index].toLocaleLowerCase(), node.attributes[index + 1] ?? "");
    }
    if ((attributes.get("type") ?? "").toLocaleLowerCase() === "password") {
        return true;
    }
    if (/(?:^|\s)(?:current-password|new-password|one-time-code|cc-\S+)(?:\s|$)/i.test(attributes.get("autocomplete") ?? "")) {
        return true;
    }
    return ["name", "id", "aria-label", "placeholder"].some(attribute =>
        sensitiveLabel(attributes.get(attribute) ?? ""));
}

function normalizedKeys(keys) {
    if (!Array.isArray(keys) || keys.length < 1 || keys.length > 8) {
        throw new Error("keys must hold from 1 to 8 navigation keys.");
    }
    return keys.map(value => {
        const name = String(value).toLowerCase();
        const direction = /^(?:arrow_?)?(up|down|left|right)$/.exec(name);
        if (direction) return `arrow_${direction[1]}`;
        return name === "ctrl" ? "control" : name;
    });
}

// Some platforms open a popup instead of changing a collapsed select on ArrowDown.
function moveSelection(direction) {
    const field = document.activeElement;
    if (!(field instanceof HTMLSelectElement) || field.multiple || field.size > 1) return false;
    if (field.matches(":disabled")) return true;
    const options = field.options;
    let index = field.selectedIndex;
    if (index < 0 && direction < 0) index = options.length;
    for (index += direction; index >= 0 && index < options.length; index += direction) {
        if (options[index].matches(":disabled") || options[index].hidden) continue;
        field.selectedIndex = index;
        field.dispatchEvent(new Event("input", { bubbles: true }));
        field.dispatchEvent(new Event("change", { bubbles: true }));
        break;
    }
    return true;
}

async function pressKeys(tabId, request) {
    const names = request.keys;
    const modifiers = names.filter(name => ModifierKeys.has(name));
    const ordinary = names.filter(name => !ModifierKeys.has(name));
    if (modifiers.length === 0) {
        const keys = ordinary.map(value => AllowedKeys.get(value));
        if (keys.some(value => !value)) {
            throw new Error("A printable key needs control, alt, meta, or shift. Use type for text.");
        }
        for (const key of keys) {
            if (key.key === "ArrowDown" || key.key === "ArrowUp") {
                const direction = key.key === "ArrowDown" ? 1 : -1;
                const moved = await evaluateControl(tabId, `(${moveSelection})(${direction})`);
                if (moved.result?.value === true) continue;
            }
            await command(tabId, "Input.dispatchKeyEvent", { type: "keyDown", ...key });
            await command(tabId, "Input.dispatchKeyEvent", { type: "keyUp", ...key });
        }
        return { done: true };
    }
    if (ordinary.length !== 1 || new Set(modifiers).size !== modifiers.length) {
        throw new Error("A key chord needs unique modifiers and one key.");
    }
    const digit = modifiers.length === 1 && modifiers[0] === "control" && /^[0-9]$/.test(ordinary[0]);
    const chordKey = digit
        ? { key: ordinary[0], code: `Digit${ordinary[0]}`, windowsVirtualKeyCode: ordinary[0].charCodeAt(0) }
        : /^[a-z]$/.test(ordinary[0])
        ? { key: ordinary[0], code: `Key${ordinary[0].toUpperCase()}`, windowsVirtualKeyCode: ordinary[0].toUpperCase().charCodeAt(0) }
        : AllowedKeys.get(ordinary[0]);
    if (!chordKey) {
        throw new Error("Unsupported chord. Use type with the field reference for numbers and text.");
    }
    if (["c", "v", "x"].includes(ordinary[0])) {
        throw new Error("That chord is not allowed. Clipboard actions use a separately protected tool.");
    }
    let bits = 0;
    const held = modifiers.map(name => ModifierKeys.get(name));
    for (const modifier of held) {
        bits |= modifier.bit;
        await command(tabId, "Input.dispatchKeyEvent", { type: "rawKeyDown", ...modifier, modifiers: bits });
    }
    const commands = ordinary[0] === "a" && (bits === 2 || bits === 4) ? ["selectAll"] : [];
    await command(tabId, "Input.dispatchKeyEvent", { type: "keyDown", ...chordKey, modifiers: bits, commands });
    await command(tabId, "Input.dispatchKeyEvent", { type: "keyUp", ...chordKey, modifiers: bits });
    for (const modifier of held.reverse()) {
        bits &= ~modifier.bit;
        await command(tabId, "Input.dispatchKeyEvent", { type: "keyUp", ...modifier, modifiers: bits });
    }
    return { done: true };
}

async function scroll(tabId, request, owner, generation) {
    const at = await point(tabId, request);
    const amount = request.amount ?? 500;
    if (!Number.isFinite(amount) || amount <= 0 || amount > 10_000) {
        throw new Error("amount must be from 1 to 10000 pixels.");
    }
    const directions = { up: [0, -amount], down: [0, amount], left: [-amount, 0], right: [amount, 0] };
    const delta = directions[request.direction];
    if (!delta) {
        throw new Error("direction must be up, down, left, or right.");
    }
    await ensureAccess(tabId, owner, generation);
    await showPointer(tabId, at.x, at.y, owner.bot);
    await command(tabId, "Input.dispatchMouseEvent", { type: "mouseWheel", ...at, deltaX: delta[0], deltaY: delta[1] });
    return { done: true };
}

async function select(tabId, request, owner, generation) {
    const backendNodeId = backendId(request.element);
    const text = requiredText(request.text, "text", 512);
    const resolved = await command(tabId, "DOM.resolveNode", { backendNodeId });
    if (!resolved.object?.objectId) {
        throw new Error("That element is no longer available. Read the page again.");
    }
    await ensureAccess(tabId, owner, generation);
    const result = await command(tabId, "Runtime.callFunctionOn", {
        objectId: resolved.object.objectId,
        functionDeclaration: "function(value){if(!(this instanceof HTMLSelectElement))return false;const option=[...this.options].find(x=>x.value===value||x.text===value);if(!option)return false;this.value=option.value;this.dispatchEvent(new Event('input',{bubbles:true}));this.dispatchEvent(new Event('change',{bubbles:true}));return true}",
        arguments: [{ value: text }],
        returnByValue: true,
    });
    if (result.result?.value !== true) {
        throw new Error("That option is not present in the selected list.");
    }
    const position = await center(tabId, request.element);
    await showPointer(tabId, position.x, position.y, owner.bot);
    return { done: true };
}

async function screenshot(tabId) {
    const metrics = await command(tabId, "Page.getLayoutMetrics");
    const viewport = metrics.cssVisualViewport ?? metrics.visualViewport;
    const density = await evaluateControl(
        tabId,
        "Number.isFinite(globalThis.devicePixelRatio) ? globalThis.devicePixelRatio : 1");
    const devicePixelRatio = Number(density.result?.value) || 1;
    if (devicePixelRatio < 0.1 || devicePixelRatio > 8) {
        throw new Error("The browser reported an unsupported screen scale.");
    }
    const cssWidth = Math.round(viewport.clientWidth);
    const cssHeight = Math.round(viewport.clientHeight);
    const captured = await command(tabId, "Page.captureScreenshot", {
        format: "png",
        fromSurface: true,
        captureBeyondViewport: false,
        clip: {
            x: viewport.pageX ?? 0,
            y: viewport.pageY ?? 0,
            width: cssWidth,
            height: cssHeight,
            scale: 1 / devicePixelRatio,
        },
    });
    const padding = captured.data.endsWith("==") ? 2 : captured.data.endsWith("=") ? 1 : 0;
    const bytes = Math.floor(captured.data.length * 3 / 4) - padding;
    if (bytes > 4 * 1024 * 1024) {
        throw new Error("The browser picture is over 4 MiB, so it was not sent.");
    }
    return {
        picture: captured.data,
        width: cssWidth,
        height: cssHeight,
        cssWidth,
        cssHeight,
        coordinateScale: 1,
    };
}

async function navigate(tabId, request, owner) {
    const url = request.url;
    if (!safeUrl(url, owner.origin)) {
        throw new Error("url must be an ordinary HTTP or HTTPS page away from the DroverHand server.");
    }
    await chromeApi().tabs.update(tabId, { url });
    return { done: true };
}

async function history(tabId, action, owner, generation) {
    if (action === "reload") {
        await chromeApi().tabs.reload(tabId);
        return { done: true };
    }
    if (!supportsDebugger()) {
        throw new Error("This browser cannot inspect the next history entry safely. Open its address directly.");
    }
    const history = await command(tabId, "Page.getNavigationHistory");
    const next = history.entries?.[history.currentIndex + (action === "back" ? -1 : 1)];
    if (next && !safeUrl(next.url, owner.origin)) {
        throw new Error("That history entry is a protected page or the DroverHand server.");
    }
    await ensureAccess(tabId, owner, generation);
    checkAbort(activeSignal);
    if (action === "back") {
        await chromeApi().tabs.goBack(tabId);
    } else {
        await chromeApi().tabs.goForward(tabId);
    }
    return { done: true };
}

async function perform(request, owner, signal) {
    if (request.action === "tabs") {
        return await list(owner);
    }
    if (request.action === "open") {
        return await open(request, owner, signal);
    }
    let tab = await tabFor(request, owner);
    const generation = generations.get(tab.id) ?? 0;
    checkAbort(signal);
    if (request.action === "key") {
        request = { ...request, keys: normalizedKeys(request.keys) };
    }
    const input = InputActions.has(request.action);
    // Background tabs can defer pointer events. Show the target in its own window before sending input.
    if (input && !tab.active) {
        await chromeApi().tabs.update(tab.id, { active: true });
        tab = await ensureAccess(tab.id, owner, generation);
        checkAbort(signal);
        if (!tab.active) {
            throw new Error("The controlled tab could not be activated. No input was sent.");
        }
    }
    if (!supportsDebugger() && (input || ["read", "console", "network", "handoff", "screenshot"].includes(request.action))) {
        await ensureAccess(tab.id, owner, generation);
        const result = await mobileAction(tab, request, owner, signal);
        if (result?.error) {
            throw new Error(result.error);
        }
        await ensureAccess(tab.id, owner, generation);
        if (request.action === "console") {
            return {
                entries: (result.entries ?? []).slice(0, MaxConsoleEntries).map(entry => ({
                    level: String(entry.level ?? "log").slice(0, 16),
                    text: redact(String(entry.text ?? "")).slice(0, MaxConsoleText),
                })),
                nextOffset: null,
            };
        }
        return request.action === "read" ? { ...result, url: tab.url, capabilities: capabilities() } : result;
    }
    switch (request.action) {
        case "navigate": return await navigate(tab.id, request, owner);
        case "back":
        case "forward":
        case "reload": return await history(tab.id, request.action, owner, generation);
        case "activate": await chromeApi().tabs.update(tab.id, { active: true }); return { done: true };
        case "close": await chromeApi().tabs.remove(tab.id); return { done: true };
        case "read": {
            const result = await read(tab.id, request);
            await ensureAccess(tab.id, owner, generation);
            return result;
        }
        case "screenshot": {
            const result = await screenshot(tab.id);
            await ensureAccess(tab.id, owner, generation);
            return result;
        }
        case "console": {
            const offset = Number.isInteger(request.offset) && request.offset >= 0 ? request.offset : 0;
            const entries = consoleEntries.get(tab.id) ?? [];
            const result = { entries: entries.slice(offset, offset + MaxConsoleEntries), nextOffset: offset + MaxConsoleEntries < entries.length ? offset + MaxConsoleEntries : null };
            await ensureAccess(tab.id, owner, generation);
            return result;
        }
        case "network": {
            const result = await network(tab.id);
            await ensureAccess(tab.id, owner, generation);
            return result;
        }
        case "click":
        case "doubleClick":
        case "move":
        case "drag": return await mouse(tab.id, request, owner, signal, generation);
        case "type": return await type(tab.id, request, owner, generation);
        case "handoff": return await handoff(tab.id, request, owner, generation);
        case "key": await ensureAccess(tab.id, owner, generation); return await pressKeys(tab.id, request);
        case "scroll": return await scroll(tab.id, request, owner, generation);
        case "select": return await select(tab.id, request, owner, generation);
        default: throw new Error("Unknown browser action.");
    }
}

export async function execute(request, caller) {
    const signal = caller ? AbortSignal.any([caller, session.signal]) : session.signal;
    return await serialized(async () => {
        await load();
        checkAbort(signal);
        if (!request || typeof request !== "object") {
            throw new Error("A browser action is required.");
        }
        const owner = ownerOf(request);
        activeSignal = signal;
        try {
            const result = await perform(request, owner, signal);
            checkAbort(signal);
            return result;
        } finally {
            activeSignal = undefined;
        }
    }, signal);
}

export async function share(tabId, origin) {
    const { signal } = session;
    return await serialized(async () => {
        await load();
        if (!Number.isInteger(tabId) || tabId <= 0) {
            throw new Error("tabId must be a Chromium tab id.");
        }
        const checkedOrigin = requiredOrigin(origin);
        const tab = await chromeApi().tabs.get(tabId);
        validateTab(tab, checkedOrigin);
        if (owners.has(tabId)) {
            throw new Error("That tab is already controlled. Stop its current access before sharing it again.");
        }
        checkAbort(signal);
        shared.set(tabId, checkedOrigin);
        await save();
        return { tab: tabId, title: String(tab.title ?? "").slice(0, 512), shared: true };
    });
}

export async function release() {
    session.abort(new DOMException("Browser access stopped.", "AbortError"));
    session = new AbortController();
    const pending = queue;
    await load();
    shared.clear();
    const tabs = supportsDebugger() ? [...attached] : [...owners.keys()];
    const pendingTabs = [...openingTabs];
    openingTabs.clear();
    await Promise.all(pendingTabs.map(tabId => chromeApi().tabs.remove(tabId).catch(() => undefined)));
    attached.clear();
    await Promise.all(tabs.map(async tabId => {
        if (supportsDebugger()) {
            try {
                const contextId = controlContexts.get(tabId);
                if (contextId) await chromeApi().debugger.sendCommand(target(tabId), "Runtime.evaluate", {
                    contextId, expression: "globalThis.__droverRemove?.()",
                });
            } catch {
                // The tab may have navigated or closed while access stopped.
            }
        }
        await detach(tabId);
    }));
    // Pending attaches see the cancellation before Page.enable and detach in their catch block.
    await pending;
    pointerPositions.clear();
    consoleEntries.clear();
    stopTokens.clear();
    await save();
}

export async function forgetAll() {
    await release();
    return await serialized(async () => {
        owners.clear();
        shared.clear();
        controlContexts.clear();
        generations.clear();
        pointerPositions.clear();
        unsafeTabs.clear();
        await save();
    });
}

export function setStopHandler(handler) {
    if (handler !== undefined && typeof handler !== "function") {
        throw new Error("The stop handler must be a function.");
    }
    stopHandler = handler;
}
