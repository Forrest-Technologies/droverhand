import {
    HandoffTimeoutMs, NotRespondingMessage, markLayer, mobileAction, mobileCall, releaseMobile, requestedMarks, stepWords,
    supportsDebugger,
} from "./mobile.js";

const ProtocolVersion = "1.3";
const StateKey = "drover.chromium.control.v1";
const SharedStateKey = "drover.chromium.shared.v1";
const PrivateStateKey = "drover.chromium.private.v1";
const MaxText = 8_000;
const MaxNodes = 100;
const CommandDeadlineMs = 8_000;
const DrawProbeDeadlineMs = 3_000;
const NotDrawnMessage = "The page is not being drawn: the device screen is off or the browser window is hidden. "
    + "No input was sent. Screenshots, clicks, typing, and scrolling need a drawn page; read, console, and network still work. "
    + "Ask the person to wake the device or show the browser, then try again.";
const MaxConsoleEntries = 25;
const MaxConsoleText = 2_000;
const MaxPilotSteps = 24;
const MaxPilotMs = 90_000;
const MaxPilotTree = 16_000;
const MaxPageTree = 8_000;
const PictureQuality = 85;
// The picture of a step that goes to the person's own chat. The bot never gets it.
const FrameSize = { side: 960, quality: 70 };
const FrameLimitMs = 3_000;
const MaxFrameBytes = 512 * 1024;
const NoFrame = new Set(["tabs", "handoff", "console", "close"]);
const MarkColors = { line: "#c6613f", edge: "#faf9f5", label: "#b95837" };
const MaxStepName = 40;
// How long a page may take to answer an action before it is read: never changed, still changing, gone quiet.
const SettleLimitMs = 500;
const SettleBusyMs = 250;
const SettleQuietMs = 50;
const NewPageSettleMs = 120;
const PagePollMs = 20;
const NewPageLimitMs = 10_000;
const NewPageStartMs = 1_000;
// A busy page may hold up its answer. Nothing that only asks about it waits longer than this.
const PageReplyMs = 1_000;
const DetachReportMs = 100;
const WatchMs = 15_000;
const StoppedNote = "The person stopped browser access after this action was done. Do not repeat it.";
const LetGoNote = "The page changed before the key or button was let go. Check that it took effect.";
const NewPageNote = "The page changed, so the next step was not sent. It was chosen on the page before.";
const ControlWorld = "DroverChromiumControl";
const InputActions = new Set(["type", "handoff", "key", "click", "doubleClick", "move", "drag", "scroll", "select"]);
// Actions that can bring the page they lead to back with their own answer.
const OpensPage = new Set(["navigate", "back", "forward", "reload"]);
const PageActions = new Set(["activate", "type", "key", "click", "doubleClick", "move", "drag", "scroll", "select", ...OpensPage]);
// Steps that leave the pointer where it is. Its label must not go on naming the step before.
const Quiet = new Set(["read", "screenshot", "network", "activate", "show"]);
const AllowedButtons = new Set(["left", "middle", "right"]);
const SensitiveLabel = /(?:auth|credential|one.?time|otp|passcode|password|secret|token|verification.?code|card.?number|security.?code|cvv|cvc)/i;
const SensitiveFill = /(?:^|\s)(?:current-password|new-password|one-time-code|cc-\S+)(?:\s|$)/i;
const HoldsText = new Set(["input", "textarea", "iframe", "frame", "object", "embed"]);
const TextRoles = new Set(["textbox", "searchbox"]);
const EditableRoles = new Set(["combobox", "searchbox", "spinbutton", "textbox"]);
const AllowedKeys = new Map([
    ["backspace", { key: "Backspace", code: "Backspace", windowsVirtualKeyCode: 8 }],
    ["tab", { key: "Tab", code: "Tab", windowsVirtualKeyCode: 9 }],
    ["enter", { key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 }],
    // No keyboard has Escape on its number pad. That tells the bot's from the person's, which stops access.
    ["escape", { key: "Escape", code: "Escape", windowsVirtualKeyCode: 27, isKeypad: true }],
    ["space", { key: " ", code: "Space", windowsVirtualKeyCode: 32 }],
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
// Per tab, up to when its console may hold what a person typed in private, and on which page. The browser repeats old
// output with its own time when the add-on attaches again and when the person goes back to the page.
const privateMarks = new Map();
const StillPrivate = Number.MAX_SAFE_INTEGER;
const controlContexts = new Map();
// The newest world of the add-on in each tab, also before the page has said that the overlay is in it.
const overlayWorlds = new Map();
const mainFrames = new Map();
// Per tab, what the last read called each control. The label beside the pointer uses it without asking the page.
const controlNames = new Map();
// Actions run one at a time. Teardown runs immediately, including while a Chromium API call is pending.
let session = new AbortController();
let activeSignal;
let inputTarget;
const dialogs = new Set();
const generations = new Map();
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
        await loadPrivate();
        registerListeners();
    })();
    return loaded;
}

// Kept where a reload of the add-on leaves it. The page and its console outlive that.
async function loadPrivate() {
    const stored = (await chromeApi().storage.local.get(PrivateStateKey))?.[PrivateStateKey] ?? {};
    for (const [tab, mark] of Object.entries(stored)) {
        if (await chromeApi().tabs.get(Number(tab)).catch(() => null)) privateMarks.set(Number(tab), mark);
    }
}

async function savePrivate() {
    await chromeApi().storage.local.set({ [PrivateStateKey]: Object.fromEntries(privateMarks) });
}

// Page times have parts of a millisecond, so what was written in this one counts as before.
function privateToNow(tabId) {
    privateMarks.set(tabId, { until: Date.now() + 1 });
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
        dialogs.delete(tabId);
        generations.delete(tabId);
        owners.delete(tabId);
        shared.delete(tabId);
        attached.delete(tabId);
        mainFrames.delete(tabId);
        controlContexts.delete(tabId);
        overlayWorlds.delete(tabId);
        stopTokens.delete(tabId);
        controlNames.delete(tabId);
        consoleEntries.delete(tabId);
        if (privateMarks.delete(tabId)) void savePrivate().catch(() => {});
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

        dialogs.delete(source.tabId);
        detachWaiters.get(source.tabId)?.();
        attached.delete(source.tabId);
        controlContexts.delete(source.tabId);
        overlayWorlds.delete(source.tabId);
        mainFrames.delete(source.tabId);
        stopTokens.delete(source.tabId);
        consoleEntries.delete(source.tabId);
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
        if (method === "Page.javascriptDialogOpening") dialogs.add(source.tabId);
        if (method === "Page.javascriptDialogClosed") dialogs.delete(source.tabId);
        if (method === "Page.frameNavigated" && !parameters.frame?.parentId) {
            consoleEntries.delete(source.tabId);
            if (privateMarks.get(source.tabId)?.until === StillPrivate) {
                privateToNow(source.tabId);
                void savePrivate().catch(() => {});
            }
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
        } else if (method === "Runtime.consoleAPICalled" && recordsConsole(source.tabId, parameters.timestamp)) {
            const parts = (parameters.args ?? []).map(argument => primitive(argument)).filter(Boolean);
            recordConsole(source.tabId, parameters.type ?? "log", parts.join(" "));
        } else if (method === "Log.entryAdded" && recordsConsole(source.tabId, parameters.entry?.timestamp)) {
            recordConsole(source.tabId, parameters.entry?.level ?? "log", parameters.entry?.text ?? "");
        } else if (method === "Runtime.executionContextCreated" && parameters.context?.name === ControlWorld
            && mainFrames.has(source.tabId) && parameters.context.auxData?.frameId === mainFrames.get(source.tabId)) {
            overlayWorlds.set(source.tabId, parameters.context.id);
            void identifyOverlay(source.tabId, parameters.context);
        } else if (method === "Runtime.executionContextDestroyed"
            && controlContexts.get(source.tabId) === parameters.executionContextId) {
            controlContexts.delete(source.tabId);
        } else if (method === "Runtime.executionContextsCleared") {
            controlContexts.delete(source.tabId);
            overlayWorlds.delete(source.tabId);
            generations.set(source.tabId, (generations.get(source.tabId) ?? 0) + 1);
        } else if (method === "Page.frameNavigated" && !parameters.frame?.parentId) {
            generations.set(source.tabId, (generations.get(source.tabId) ?? 0) + 1);
        }
    });
}

function recordsConsole(tabId, at) {
    return !privateMarks.has(tabId) || at > privateMarks.get(tabId).until;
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
    controlNames.delete(tabId);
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

function linkAtPoint(x, y) {
    const keyboard = x === null;
    let element = keyboard ? document.activeElement : document.elementFromPoint(x, y);
    while (element?.shadowRoot) {
        const next = keyboard ? element.shadowRoot.activeElement : element.shadowRoot.elementFromPoint(x, y);
        if (!next || next === element) break;
        element = next;
    }
    return element?.closest("a[href], area[href]")?.href ?? null;
}

async function checkDestination(tabId, origin, x = null, y = null) {
    const link = await evaluateControl(tabId, `(${linkAtPoint})(...${JSON.stringify([x, y])})`);
    if (link.exceptionDetails || link.result?.value != null && !safeUrl(link.result.value, origin)) {
        throw new Error("This link leads to a protected address. No click or key was sent.");
    }
}

// Chromium can defer the acknowledgement of mouse input until a hidden tab draws.
// Request one frame from that same tab and discard the pixels. Never replay input.
async function requestInputFrame(tabId, target, signal) {
    if (signal?.aborted || target !== inputTarget) return;
    const tab = await ensureAccess(tabId, target.owner, target.generation);
    if (signal?.aborted || target !== inputTarget || tab.active || tab.pendingUrl
        || new URL(tab.url).origin !== target.origin) return;
    await command(tabId, "Page.captureScreenshot", {
        format: "jpeg", quality: 1, captureBeyondViewport: false, fromSurface: true,
        clip: { x: 0, y: 0, width: 1, height: 1, scale: 1 },
    });
}

// A hidden page either draws on request (a background tab on a desktop) or not at all
// (the device screen is off). Input waits for a frame and has no deadline, so ask for one
// bounded frame first and send nothing when none arrives.
async function ensureDrawn(tabId) {
    const visibility = await evaluateControl(tabId, "document.visibilityState");
    if (visibility.result?.value !== "hidden") return;
    await command(tabId, "Page.captureScreenshot", {
        format: "jpeg", quality: 1, captureBeyondViewport: false, fromSurface: true,
        clip: { x: 0, y: 0, width: 1, height: 1, scale: 1 },
    }, { deadline: DrawProbeDeadlineMs, late: NotDrawnMessage });
}

async function command(tabId, method, parameters = {}, { deadline = CommandDeadlineMs, late = NotRespondingMessage } = {}) {
    checkAbort(activeSignal);
    const input = method.startsWith("Input.") || method === "DOM.focus";
    if (input && inputTarget) {
        const { owner, generation, origin, sent } = inputTarget;
        try {
            if (parameters.type === "mousePressed" || parameters.type === "keyDown" && parameters.key === "Enter") {
                await checkDestination(tabId, owner.origin, parameters.x, parameters.y);
            }
            const tab = await ensureAccess(tabId, owner, generation);
            if (tab.pendingUrl || new URL(tab.url).origin !== origin) {
                throw new Error("The page changed. Read this tab again.");
            }
        } catch (error) {
            if (!sent) throw error;
            throw new Error(`${error.message} Stopped after ${sent} input event${sent === 1 ? "" : "s"}. Check the page before retrying.`);
        }
        checkAbort(activeSignal);
    }
    if (dialogs.has(tabId)) {
        throw new Error("A page dialog is open. Ask the person to dismiss it before continuing.");
    }
    // A deadline must never release the serial queue while an edit is still in flight.
    const bounded = ["Page.captureScreenshot", "Page.getLayoutMetrics", "Accessibility.getFullAXTree"].includes(method);
    let timer;
    let frameTimer;
    try {
        const pending = chromeApi().debugger.sendCommand(target(tabId), method, parameters);
        if (method === "Input.dispatchMouseEvent" && inputTarget) {
            const current = inputTarget;
            const signal = activeSignal;
            frameTimer = setTimeout(() => {
                void requestInputFrame(tabId, current, signal).catch(() => {});
            }, 100);
        }
        const result = bounded ? await Promise.race([
            pending,
            new Promise((_, reject) => {
                timer = setTimeout(() => reject(new Error(late)), deadline);
            }),
        ]) : await pending;
        if (input && inputTarget) {
            inputTarget.sent++;
            const key = parameters.code ?? parameters.button;
            if (["rawKeyDown", "keyDown", "mousePressed"].includes(parameters.type)) inputTarget.held.add(key);
            if (["keyUp", "mouseReleased"].includes(parameters.type)) inputTarget.held.delete(key);
        }
        return result;
    } catch (error) {
        if (/could not find node|no node with given id|could not compute box model|node is detached|does not have a layout object|does not belong to the document/i.test(error.message)) {
            throw new Error("The element is no longer available. Read the page again for a fresh reference.");
        }
        throw error;
    } finally {
        clearTimeout(frameTimer);
        clearTimeout(timer);
    }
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
        // A page behind a dialog answers nothing until the person has closed it.
        await orAbort(prepare(tabId, bot, stopToken), AbortSignal.timeout(NewPageLimitMs));
    } catch (error) {
        attached.delete(tabId);
        stopTokens.delete(tabId);
        await detach(tabId);
        throw error?.name === "TimeoutError" ? new Error(NotRespondingMessage) : error;
    }
}

// Names the document in the tab. A change of address within it keeps the name.
async function documentId(tabId) {
    return (await command(tabId, "Page.getFrameTree")).frameTree.frame.loaderId;
}

async function prepare(tabId, bot, stopToken) {
    await command(tabId, "Page.enable");
    // The browser repeats what the page has logged so far. After a private entry that may hold what was typed since.
    const mark = privateMarks.get(tabId);
    if (!mark) consoleEntries.delete(tabId);
    else if (mark.until !== StillPrivate || mark.page !== await documentId(tabId)) privateToNow(tabId);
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
    // The world is the one of the session before. What was left there has a Stop that nobody listens to.
    await command(tabId, "Runtime.evaluate", {
        expression: `globalThis.__droverRemove?.(); ${overlaySource(bot, stopToken)}`,
        contextId: isolated.executionContextId,
        returnByValue: true,
    });
}

async function detach(tabId) {
    if (!supportsDebugger()) {
        await releaseMobile(tabId);
        return;
    }
    const contextId = controlContexts.get(tabId) ?? overlayWorlds.get(tabId);
    if (contextId) {
        const removal = chromeApi().debugger.sendCommand(target(tabId), "Runtime.evaluate", {
            contextId, expression: "globalThis.__droverRemove?.()",
        }).catch(() => {});
        // A page behind a dialog, or a frozen one, does this once it goes on, also after the detach.
        if (!dialogs.has(tabId)) await orAbort(removal, AbortSignal.timeout(PageReplyMs)).catch(() => {});
    }
    controlContexts.delete(tabId);
    overlayWorlds.delete(tabId);
    // Nothing tells of a dialog that is closed from here on.
    dialogs.delete(tabId);
    let observed;
    const detached = new Promise(resolve => { observed = resolve; });
    detachWaiters.set(tabId, observed);
    let timeout;
    try {
        await chromeApi().debugger.detach(target(tabId));
        // The tab is free now. Chromium reports only a detach that the add-on did not ask for. This short wait is for
        // a browser that reports every one, so that a late report is not taken for the end of the next session.
        await Promise.race([
            detached,
            new Promise(resolve => { timeout = setTimeout(resolve, DetachReportMs); }),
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
        style.textContent = ":host{all:initial}:host([data-captured]){opacity:0!important;transition:none!important}.p{position:fixed;display:none;width:30px;height:38px;transition:left 140ms ease-out,top 140ms ease-out;transform:translate3d(-2px,-2px,0) rotate(var(--lean,0deg));transform-origin:3px 2px;filter:drop-shadow(0 0 4px rgba(217,119,87,.9)) drop-shadow(0 0 10px rgba(217,119,87,.45)) drop-shadow(0 0 12px #8f7cff);will-change:left,top,transform}.p.rest{transform:translate3d(-2px,-2px,0) rotate(0deg) scale(.8);opacity:.7}.p svg{position:absolute;inset:0;width:30px;height:38px;overflow:visible}.p .under{fill:#111;stroke:#fff;stroke-width:5}.p .over{fill:#c6613f;stroke:#faf9f5;stroke-width:1.5}.n{position:fixed;display:none;max-width:240px;overflow:hidden;padding:3px 8px;border-radius:3px 10px 10px 10px;background:#b95837;color:#fff;box-shadow:0 1px 3px #0003;font:600 12px/16px system-ui,sans-serif;text-overflow:ellipsis;white-space:nowrap}.n.flip{border-radius:10px 3px 10px 10px}.r{position:fixed;width:28px;height:28px;border:3px solid #c6613f;border-radius:50%;background:#c6613f4d;pointer-events:none;animation:ring 650ms ease-out forwards}.s{position:fixed;left:50%;top:0;display:flex;align-items:center;gap:10px;min-height:30px;padding:7px 10px 8px 12px;border-radius:0 0 14px 14px;background:#b95837;color:#fff;box-shadow:0 3px 12px #0006;font:600 13px system-ui,sans-serif;pointer-events:auto;transform:translateX(-50%)}.s{max-width:calc(100vw - 32px)}.s span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.s button{flex-shrink:0;min-height:32px;border:1px solid #fff;border-radius:7px;padding:5px 10px;background:#2b1711;color:#fff;font:700 13px system-ui,sans-serif;cursor:pointer}.s button:focus-visible{outline:3px solid #fff;outline-offset:2px}.c{display:none;background:#fff!important;color:#2b1711!important}.live{position:fixed;width:1px;height:1px;overflow:hidden;clip:rect(1px,1px,1px,1px)}@keyframes ring{from{opacity:.95;transform:translate(-50%,-50%) scale(.22)}to{opacity:0;transform:translate(-50%,-50%) scale(1)}}.p.framed{transition:none;transform:translate3d(-2px,-2px,0);opacity:1}.n.framed{display:block!important}.s.framed{opacity:0}@media(prefers-reduced-motion:reduce){.p{transition:none}.r{display:none}}@media(pointer:coarse){.s button{min-height:44px}}@media(forced-colors:active){.p{filter:none}.n,.s{border:2px solid CanvasText;background:Canvas;color:CanvasText;box-shadow:none}.s button{background:ButtonFace;color:ButtonText}}@media(print){:host{display:none!important}}";
        const pointer = document.createElement("div"); pointer.className = "p rest"; pointer.innerHTML = '<svg viewBox="0 0 30 38" aria-hidden="true"><path class="under" d="M3 2v29l8-8 7 14 7-4-7-13h11z" stroke="#352768" stroke-linejoin="round"/></svg><svg viewBox="0 0 30 38" aria-hidden="true"><path class="over" d="M3 2v29l8-8 7 14 7-4-7-13h11z" stroke-linejoin="round"/></svg>';
        const name = document.createElement("div"); name.className = "n";
        const status = document.createElement("div"); status.className = "s";
        const statusName = document.createElement("span");
        statusName.setAttribute("role", "status"); statusName.setAttribute("aria-live", "polite");
        statusName.textContent = ${JSON.stringify(bot)}+" controls this tab";
        const stop = document.createElement("button"); stop.type = "button"; stop.textContent = "Stop"; stop.setAttribute("aria-label", "Stop browser control");
        const continueButton = document.createElement("button"); continueButton.type = "button"; continueButton.textContent = "Continue"; continueButton.className = "c"; continueButton.setAttribute("aria-label", "Continue browser control after sensitive input");
        const live = document.createElement("div"); live.className = "live"; live.setAttribute("role", "status"); live.setAttribute("aria-live", "polite");
        let finishHandoff, handoffTimer, restTimer, announceTimer, captureTimer, frameTimer, captureUntil=0;
        const stopControl = event => { if (event.isTrusted && (event.type === "click" || event.key === "Escape" && event.location !== KeyboardEvent.DOM_KEY_LOCATION_NUMPAD)) { event.preventDefault(); event.stopImmediatePropagation(); console.debug(${JSON.stringify(stopToken)}); } };
        const containControl = event => { if (event.type === "mousedown") event.preventDefault(); event.stopPropagation(); };
        for (const type of ["pointerdown","mousedown","touchstart","click","dblclick","auxclick","contextmenu"]) status.addEventListener(type, containControl);
        stop.addEventListener("click", stopControl);
        document.addEventListener("keydown", stopControl, true);
        continueButton.addEventListener("click", event => { if (event.isTrusted && finishHandoff) { event.preventDefault(); event.stopImmediatePropagation(); const finish = finishHandoff; finishHandoff = null; clearTimeout(handoffTimer); continueButton.style.display = "none"; statusName.textContent = ${JSON.stringify(bot)}+" controls this tab"; finish(true); } });
        status.append(statusName, continueButton, stop); shadow.append(style, pointer, name, status, live);
        const marks = (${markLayer})(shadow, ${JSON.stringify(MarkColors)});
        const mount = () => {
            const root = document.documentElement;
            if (!root) return;
            if (host.parentNode !== root) root.append(host);
            if (host.getAttribute("style") !== fixedStyle) host.setAttribute("style", fixedStyle);
            host.removeAttribute("hidden");
            host.removeAttribute("inert");
            if (host.hasAttribute("data-captured") && Date.now()>captureUntil) host.removeAttribute("data-captured");
            observer.observe(root, { childList: true });
        };
        const observer = new MutationObserver(mount);
        observer.observe(document, { childList: true });
        observer.observe(host, { attributes: true, attributeFilter: ["style", "hidden", "inert", "data-captured"] });
        mount();
        const announce = text => { clearTimeout(announceTimer); announceTimer=setTimeout(()=>{live.textContent="";requestAnimationFrame(()=>{live.textContent=text;});},300); };
        const ring = (x,y) => { const element=document.createElement("div"); element.className="r"; element.style.left=x+"px"; element.style.top=y+"px"; shadow.append(element); element.addEventListener("animationend",()=>element.remove(),{once:true}); setTimeout(()=>element.remove(),700); };
        let at = { x: 0, y: 0 };
        const label = text => { const {x,y}=at; const shown=pointer.style.display==="block"; name.textContent=text; name.style.display=shown&&text?"block":"none"; name.classList.toggle("flip",x>innerWidth-280); const left=x>innerWidth-280?Math.max(8,x-name.offsetWidth-12):Math.min(x+32,innerWidth-name.offsetWidth-8); name.style.left=Math.max(8,left)+"px"; name.style.top=Math.max(8,Math.min(y+20,innerHeight-name.offsetHeight-8))+"px"; clearTimeout(restTimer); if(shown) restTimer=setTimeout(()=>{pointer.classList.add("rest");name.style.display="none";},1000); };
        globalThis.__droverPointer = (x,y,bot,show,action,lean,does) => { at={x,y}; pointer.style.left=x+"px"; pointer.style.top=y+"px"; pointer.style.setProperty("--lean",Math.max(-9,Math.min(9,Number(lean)||0))+"deg"); pointer.style.display=show?"block":"none"; pointer.classList.toggle("rest",!show); label(does?bot+": "+does:bot); statusName.textContent=bot+" controls this tab"; if(action==="press") ring(x,y); };
        globalThis.__droverSay = does => { if(!finishHandoff) label(does ? ${JSON.stringify(bot)}+": "+does : ""); };
        globalThis.__droverMarks = marks;
        globalThis.__droverFrame = on => { clearTimeout(frameTimer); const shown=on===true&&pointer.style.display==="block"; pointer.classList.toggle("framed",shown); name.classList.toggle("framed",shown&&name.textContent!==""); status.classList.toggle("framed",on===true); if(on===true) frameTimer=setTimeout(()=>globalThis.__droverFrame?.(false),1500); };
        globalThis.__droverHandoff = (x,y) => { marks.clear(); pointer.style.left=x+"px"; pointer.style.top=y+"px"; pointer.style.display="block"; name.style.display="none"; statusName.textContent="Your turn · enter sensitive information"; continueButton.style.display="block"; return new Promise(resolve => { finishHandoff = resolve; handoffTimer=setTimeout(()=>{if(finishHandoff===resolve){finishHandoff=null;continueButton.style.display="none";statusName.textContent=${JSON.stringify(bot)}+" controls this tab";resolve(false);}},${HandoffTimeoutMs}); }); };
        globalThis.__droverCapture = hidden => { clearTimeout(captureTimer); if(hidden===true){captureUntil=Date.now()+1500;host.setAttribute("data-captured","");captureTimer=setTimeout(()=>{captureUntil=0;host.removeAttribute("data-captured");},1500);}else{captureUntil=0;host.removeAttribute("data-captured");} };
        globalThis.__droverHost = host;
        const lifeTimer=setInterval(mount,5000);
        let removed = false;
        const remove = () => { removed = true; finishHandoff?.(false); finishHandoff=null; clearTimeout(handoffTimer); clearTimeout(restTimer); clearTimeout(announceTimer); clearTimeout(captureTimer); clearTimeout(frameTimer); marks.clear(); clearInterval(lifeTimer); observer.disconnect(); stop.removeEventListener("click",stopControl); document.removeEventListener("keydown",stopControl,true); host.remove(); for(const key of ["__droverPointer","__droverHandoff","__droverSay","__droverMarks","__droverFrame","__droverCapture","__droverHost","__droverRemove"]) delete globalThis[key]; };
        addEventListener("pagehide",event=>{if(!event.persisted)remove();}); addEventListener("pageshow",()=>{if(removed)return;globalThis.__droverCapture?.(false);mount();});
        globalThis.__droverRemove = remove;
        announce(${JSON.stringify(bot)}+" started controlling this tab");
    })()`;
}

// The words beside the pointer. A name comes from the last read, so that no step waits for it.
function pointerLabel(tabId, request, owner) {
    const { alone, named } = stepWords(request);
    const name = named ? controlNames.get(tabId)?.get(request.element) : "";
    return { bot: owner.bot, does: name ? `${named} ${name}` : alone };
}

// For a step that does not move the pointer. Nothing waits for it, and a page that cannot show it changes nothing.
function say(tabId, request) {
    void evaluateControl(tabId, `globalThis.__droverSay?.(${JSON.stringify(stepWords(request).alone)})`).catch(() => {});
}

async function showPointer(tabId, x, y, label, show = true, action = "move", lean = 0) {
    const values = [x, y, label.bot, show, action, lean, label.does].map(value => JSON.stringify(value));
    const expression = `globalThis.__droverPointer(${values.join(",")})`;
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
    tab = await ensureAccess(tab.id, owner);
    await attach(tab.id, owner.bot);
    await pageArrived(tab);
    return await ensureAccess(tab.id, owner);
}

// An action can come right after the one that opened a page. Waits a moment until the tab has that page, with the
// add-on's own world in it. A new page is reported several times over, so while one loads the reports must have stopped.
async function pageArrived(tab) {
    if (!supportsDebugger()) return;
    const until = Date.now() + NewPageStartMs;
    let before = tab.pendingUrl || tab.status === "loading" ? undefined : generations.get(tab.id) ?? 0;
    for (;;) {
        const generation = generations.get(tab.id) ?? 0;
        if (!tab.pendingUrl && controlContexts.has(tab.id) && generation === before || Date.now() >= until) return;
        before = generation;
        await waitMilliseconds(PagePollMs, activeSignal);
        tab = await chromeApi().tabs.get(tab.id);
    }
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
    const targetTab = await chromeApi().tabs.get(tabId);
    const candidates = [...owners]
        .filter(([id, value]) => id !== tabId && value.key === owner.key && value.managedGroup)
        .map(([id]) => id);
    let existingGroupId;
    for (const id of candidates) {
        try {
            const tab = await chromeApi().tabs.get(id);
            const current = owners.get(id);
            if (!Number.isInteger(current.groupId) || tab.groupId !== current.groupId) {
                await forget(id);
            } else if (existingGroupId === undefined
                && (targetTab.windowId === undefined || tab.windowId === targetTab.windowId)) {
                existingGroupId = current.groupId;
            }
        } catch {
            owners.delete(id);
        }
    }
    checkAbort(activeSignal);
    const groupId = await chromeApi().tabs.group({
        tabIds: [tabId],
        ...(Number.isInteger(existingGroupId) ? { groupId: existingGroupId } : {}),
    });
    checkAbort(activeSignal);
    if (!Number.isInteger(existingGroupId)) {
        await chromeApi().tabGroups.update(groupId, { title: `Drover: ${owner.bot}`, color: "purple", collapsed: false });
    }
    owners.set(tabId, { ...owner, groupId });
    await save();
}

async function open(request, owner, signal) {
    const url = request.url;
    if (!safeUrl(url, owner.origin)) {
        throw new Error("url must be an ordinary HTTP or HTTPS page away from the DroverHand server.");
    }
    checkAbort(activeSignal);
    // A person may have switched to a different window since the previous action.
    // Open alongside a verified group member, without moving any existing tabs.
    let windowId;
    for (const [id, current] of owners) {
        if (current.key !== owner.key || !current.managedGroup || !Number.isInteger(current.groupId)) continue;
        const member = await chromeApi().tabs.get(id).catch(() => null);
        if (member?.groupId === current.groupId) {
            windowId = member.windowId;
            break;
        }
    }
    checkAbort(signal);
    const created = await chromeApi().tabs.create({ url, active: false, ...(Number.isInteger(windowId) ? { windowId } : {}) });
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

// Run in the isolated top document. Only supplement controls that can lack an AX role.
function customControls() {
    const found = [];
    const nodes = document.querySelectorAll('[onclick], [aria-haspopup], [tabindex], [title], [aria-label]');
    for (const node of nodes) {
        if (found.length >= 80) break;
        if (node.matches('a, button, input, textarea, select, [role], [contenteditable]')
            || node.closest('[hidden], [inert], [aria-hidden="true"]')
            || !node.getClientRects().length) continue;
        const style = getComputedStyle(node);
        if (style.visibility !== "visible" || style.pointerEvents === "none"
            || !(node.hasAttribute("onclick") || node.hasAttribute("aria-haspopup") || style.cursor === "pointer")) continue;
        const name = node.getAttribute("aria-label") || node.title || node.querySelector("svg title")?.textContent
            || (node.childElementCount === 0 && node.textContent) || "Unlabelled control";
        found.push(node, String(name).trim().slice(0, 512));
    }
    return found;
}

// What the add-on itself put on the page.
async function overlayNodes(tabId, contextId, objectGroup) {
    const overlay = new Set();
    const host = await command(tabId, "Runtime.evaluate", {
        contextId, objectGroup, expression: "globalThis.__droverHost",
    });
    if (host.result?.objectId) {
        const { node } = await command(tabId, "DOM.describeNode", {
            objectId: host.result.objectId, depth: -1, pierce: true,
        });
        const visit = item => {
            overlay.add(item.backendNodeId);
            item.shadowRoots?.forEach(visit);
            item.children?.forEach(visit);
        };
        visit(node);
    }
    return overlay;
}

async function pageControls(tabId) {
    const contextId = controlContexts.get(tabId);
    const controls = new Map();
    if (!contextId) throw new Error("The page is changing. Read this tab again once it loads.");
    // A read that was given up may still be on its way, and lets go of its own objects only.
    const objectGroup = `drover-read-${crypto.randomUUID()}`;
    try {
        const overlay = await overlayNodes(tabId, contextId, objectGroup);
        const list = await command(tabId, "Runtime.evaluate", {
            contextId, objectGroup, expression: `(${customControls})()`,
        });
        if (list.result?.objectId) {
            const { result } = await command(tabId, "Runtime.getProperties", {
                objectId: list.result.objectId, ownProperties: true,
            });
            const items = new Map(result.map(entry => [entry.name, entry.value]));
            const found = [];
            for (let i = 0; i < 160 && items.has(String(i)); i += 2) {
                found.push({ objectId: items.get(String(i)).objectId, name: items.get(String(i + 1)).value });
            }
            const described = await Promise.all(found.map(({ objectId }) =>
                command(tabId, "DOM.describeNode", { objectId, depth: 0 })));
            described.forEach(({ node }, index) => {
                if (node.backendNodeId && !sensitiveField(node)) {
                    controls.set(node.backendNodeId, found[index].name);
                }
            });
        }
        return { overlay, controls };
    } finally {
        await command(tabId, "Runtime.releaseObjectGroup", { objectGroup }).catch(() => {});
    }
}

function linkAddress(node, origin) {
    const value = node.properties?.find(property => property.name === "url")?.value?.value;
    if (!value || !safeUrl(value, origin)) return;
    const url = new URL(value);
    const href = url.origin + url.pathname;
    if (href.length <= 512 && redact(href) === href) return href;
}

async function pageTree(tabId, owner, generation, wordless, held) {
    for (let attempt = 0; ; attempt++) {
        await ensureAccess(tabId, owner, generation);
        const { overlay, controls } = await pageControls(tabId);
        const tree = await command(tabId, "Accessibility.getFullAXTree");
        // Inline boxes repeat the parent text and often have no DOM id. Editable
        // descendants can repeat protected values even when their parent is filtered.
        const hidden = new Set();
        const nodes = [];
        for (const node of tree.nodes ?? []) {
            if (isProtected(node) && node.value?.value) held.secret = true;
            if (hidden.has(node.parentId) || overlay.has(node.backendDOMNodeId) || isProtected(node)) {
                if (node.nodeId) hidden.add(node.nodeId);
                continue;
            }
            if (EditableRoles.has(node.role?.value) && node.nodeId) hidden.add(node.nodeId);
            if (!node.ignored && node.role?.value !== "InlineTextBox") nodes.push(node);
        }
        for (const node of nodes) {
            if (interactive(node.role?.value)) controls.delete(node.backendDOMNodeId);
        }
        for (const [backendDOMNodeId, value] of controls) {
            nodes.push({ backendDOMNodeId, role: { value: "button" }, name: { value } });
        }
        // Content that was never there, as in a game, is not waited for.
        if (wordless || nodes.some(node => node.role?.value !== "RootWebArea" &&
            (interactive(node.role?.value) || clean(node.name?.value)))) return nodes;
        if (attempt === 3) {
            held.checked = true;
            throw new Error("No readable page content appeared yet. Wait for the page to load and read this tab again.");
        }
        await new Promise(resolve => setTimeout(resolve, 150 * (attempt + 1)));
    }
}

// `held.secret` is set when a filled field was kept back, and `held.checked` says that this is known.
async function read(tabId, request, owner, generation, wordless = false, held = {}) {
    const nodes = (await pageTree(tabId, owner, generation, wordless, held)).filter(node => !node.ignored && !isProtected(node));
    const fields = nodes.filter(node => node.backendDOMNodeId && EditableRoles.has(node.role?.value));
    const described = await Promise.all(fields.map(node => command(tabId, "DOM.describeNode", {
        backendNodeId: node.backendDOMNodeId, depth: 0, pierce: false,
    })));
    const sensitive = new Set(fields.filter((_, index) => sensitiveField(described[index].node)));
    if ([...sensitive].some(node => node.value?.value)) held.secret = true;
    held.checked = true;
    const find = typeof request.find === "string" ? request.find.trim().toLocaleLowerCase() : "";
    const offset = Number.isInteger(request.offset) && request.offset >= 0 ? request.offset : 0;
    const entries = [];
    const names = new Map();
    controlNames.set(tabId, names);
    for (const node of nodes) {
        if (sensitive.has(node)) {
            continue;
        }
        const role = node.role?.value ?? "";
        const name = clean(node.name?.value);
        if (name && node.backendDOMNodeId && interactive(role)) names.set(`e${node.backendDOMNodeId}`, stepName(name));
        const raw = node.value?.value;
        const value = role === "spinbutton" && Number.isFinite(raw) ? String(raw) : clean(raw);
        if (!name && !value && !interactive(role)) {
            continue;
        }
        const href = role === "link" ? linkAddress(node, owner.origin) : undefined;
        const text = [role, name, value, href].filter(Boolean).join(" ").slice(0, MaxText);
        if (find && !text.toLocaleLowerCase().includes(find)) {
            continue;
        }
        const element = node.backendDOMNodeId && interactive(role)
            ? { ref: `e${node.backendDOMNodeId}`, role, name: name.slice(0, 512), value: value.slice(0, 512), ...(href ? { href } : {}) }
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

function stepName(name) {
    return [...name.replace(/\s+/gu, " ").replace(/\p{C}/gu, "")].slice(0, MaxStepName).join("").trim();
}

function pilotText(value) {
    return String(value ?? "")
        .replace(/\[(?:[cem]\d{1,12}|\d{1,12}|none)\]/giu, match => `(${match.slice(1, -1)})`)
        .replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/gu, " ")
        .trim();
}

function pilotTree(result, limit = MaxPilotTree) {
    const lines = [];
    for (const element of result.elements ?? []) {
        if (!/^[em]\d{1,12}$/u.test(element.ref ?? "")) continue;
        const role = /^[A-Za-z][A-Za-z0-9_-]{0,63}$/u.test(element.role ?? "") ? element.role : "control";
        const value = pilotText(element.value);
        lines.push(`[${element.ref}] ${role} ${JSON.stringify(pilotText(element.name))}${value ? ` value ${JSON.stringify(value)}` : ""}`);
    }
    for (const line of String(result.text ?? "").split("\n")) {
        const text = pilotText(line);
        if (text) lines.push(`text ${JSON.stringify(text)}`);
    }
    const kept = [];
    let length = 0;
    for (const line of lines) {
        const added = line.length + (kept.length ? 1 : 0);
        if (length + added > limit) break;
        kept.push(line);
        length += added;
    }
    return {
        tree: kept.join("\n"),
        truncated: kept.length < lines.length || result.nextOffset !== null && result.nextOffset !== undefined,
    };
}

function pilotName(value) {
    if (typeof value !== "string") return null;
    if (value.startsWith('"') && value.endsWith('"')) {
        try {
            const parsed = JSON.parse(value);
            return typeof parsed === "string" ? parsed : null;
        } catch {
            return null;
        }
    }
    return value;
}

function pilotSteps(value) {
    if (!Array.isArray(value) || value.length > MaxPilotSteps) {
        throw new Error(`steps must hold at most ${MaxPilotSteps} browser actions.`);
    }
    return value.map(step => {
        if (!step || typeof step !== "object" || !["click", "type", "key", "scroll", "wait"].includes(step.do)) {
            throw new Error("Each pilot step must be click, type, key, scroll, or wait.");
        }
        if (step.strokes !== undefined || step.ms !== undefined && step.do !== "wait") {
            throw new Error("This browser does not support touch or held pilot actions.");
        }
        if (step.do === "type" && !pilotHasTarget(step.element) && !pilotHasTarget(step.on)) {
            throw new Error("type needs an element ref or an on target so password fields stay protected.");
        }
        return step;
    });
}

function pilotHasTarget(value) {
    return typeof value === "string" && value.trim() !== "";
}

// A plan step counts wheel increments (1 to 20), and each increment is 100 CSS pixels.
// Older servers already multiplied the increment before sending it; values above 20 stay pixels.
function pilotScrollPixels(step) {
    const amount = step.amount ?? 3;
    if (!Number.isInteger(amount) || amount < 0 || amount > 10_000) {
        throw new Error("amount must be a non-negative whole number of scroll steps or CSS pixels.");
    }
    return amount <= 20 ? amount * 100 : amount;
}

async function pilotRead(tab, owner, signal, generation, wordless = false, held = {}) {
    const current = await ensureAccess(tab.id, owner, generation);
    const result = supportsDebugger()
        ? await read(tab.id, {}, owner, generation, wordless, held)
        : { url: current.url, ...await mobileAction(current, { action: "read" }, owner, signal) };
    if (result?.error) throw new Error(result.error);
    await ensureAccess(tab.id, owner, generation);
    return { result, ...pilotTree(result) };
}

function waitMilliseconds(milliseconds, signal) {
    return new Promise((resolve, reject) => {
        const stopped = () => {
            clearTimeout(timer);
            reject(signal.reason ?? new DOMException("Browser access stopped.", "AbortError"));
        };
        const timer = setTimeout(() => {
            signal.removeEventListener("abort", stopped);
            resolve();
        }, milliseconds);
        signal.addEventListener("abort", stopped, { once: true });
        if (signal.aborted) stopped();
    });
}

// Runs in the page's isolated world before an action. Notes when the page last changed because of it.
function watchPage(limit) {
    globalThis.__droverWatch?.stop();
    const watch = {
        first: 0,
        last: 0,
        // What changed up to now, as when a control was scrolled to or pointed at, answers nothing.
        reset() {
            observer.takeRecords();
            watch.first = watch.last = 0;
        },
    };
    const presses = ["mousedown", "keydown", "beforeinput", "wheel"];
    const mark = () => {
        watch.last = performance.now();
        watch.first ||= watch.last;
    };
    const observer = new MutationObserver(records => {
        if (records.some(record => record.target.id !== "drover-browser-control")) mark();
    });
    const observe = root => {
        observer.observe(root, { subtree: true, childList: true, attributes: true, characterData: true });
        for (const element of root.querySelectorAll("*")) {
            if (element.shadowRoot) observe(element.shadowRoot);
        }
    };
    observe(document);
    for (const type of ["input", "scroll"]) addEventListener(type, mark, { capture: true, passive: true });
    for (const type of presses) addEventListener(type, watch.reset, { capture: true, passive: true });
    watch.stop = () => {
        observer.disconnect();
        for (const type of presses) removeEventListener(type, watch.reset, { capture: true });
        for (const type of ["input", "scroll"]) removeEventListener(type, mark, { capture: true });
        if (globalThis.__droverWatch === watch) delete globalThis.__droverWatch;
    };
    globalThis.__droverWatch = watch;
    // An action that fails or is stopped never comes back to end this.
    setTimeout(watch.stop, limit);
    return { done: true, wordless: !document.body?.innerText?.trim() };
}

// Timers in a background tab run once a second, so the add-on asks and the page only answers.
function pageAnswer(quiet, busy, last) {
    const watch = globalThis.__droverWatch;
    const now = performance.now();
    const settled = Boolean(watch?.first) && (now - watch.last >= quiet || now - watch.first >= busy);
    if (settled || last) watch?.stop();
    return { settled };
}

function pageReady() {
    return { ready: document.readyState !== "loading", watched: Boolean(globalThis.__droverWatch) };
}

async function onPage(tabId, run, ...values) {
    const answer = supportsDebugger()
        ? evaluateControl(tabId, `(${run})(...${JSON.stringify(values)})`).then(value => value.result?.value)
        : mobileCall(tabId, run, values);
    return await orAbort(answer, AbortSignal.timeout(PageReplyMs));
}

// Stops waiting for a reading when the signal says so. Never for input, which must not be left on its way.
function orAbort(reading, signal) {
    return new Promise((resolve, reject) => {
        const stopped = () => reject(signal.reason);
        signal.addEventListener("abort", stopped, { once: true });
        reading.then(resolve, reject).finally(() => signal.removeEventListener("abort", stopped));
        if (signal.aborted) stopped();
    });
}

async function pageMoved(tabId, page) {
    return (generations.get(tabId) ?? 0) !== page.generation
        || Boolean((await chromeApi().tabs.get(tabId)).pendingUrl);
}

// The browser reports a page that went away a moment after use of it starts to fail.
async function pageGone(tabId, page, signal) {
    await waitMilliseconds(PagePollMs, signal);
    return await pageMoved(tabId, page);
}

// Waits only as long as the page needs to answer the last action.
async function settle(tab, signal, page, limit) {
    const until = Date.now() + limit;
    for (;;) {
        await waitMilliseconds(PagePollMs, signal);
        if (await pageMoved(tab.id, page)) return;
        const last = Date.now() >= until;
        const answer = await onPage(tab.id, pageAnswer, SettleQuietMs, SettleBusyMs, last).catch(() => null);
        if (last || answer?.settled || Date.now() >= until) return;
    }
}

// Goes on with the page an action opened, once it can be read. A plan stays on the site it was made for.
// True when the document is the same one, as in an app that only changes its address.
async function followPage(tab, owner, signal, page) {
    const until = pageLimit(page);
    let before;
    for (;;) {
        checkAbort(signal);
        const generation = generations.get(tab.id) ?? 0;
        const current = await ensureAccess(tab.id, owner);
        if (page.origin && new URL(current.pendingUrl || current.url).origin !== page.origin) {
            throw new Error("The page changed to another site. Read this tab before continuing.");
        }
        if (!current.pendingUrl && (!supportsDebugger() || controlContexts.has(tab.id))) {
            const answer = await onPage(tab.id, pageReady).catch(() => null);
            checkAbort(signal);
            // One new page is reported several times over. Go on once the reports have stopped.
            if (answer?.ready && generation === before && (generations.get(tab.id) ?? 0) === generation) {
                page.generation = generation;
                if (inputTarget) inputTarget.generation = generation;
                return answer.watched;
            }
        }
        before = generation;
        if (Date.now() >= until) throw new Error("The page changed and is still loading. Read this tab again.");
        await waitMilliseconds(PagePollMs, signal);
    }
}

// A plan's own deadline comes before the time a new page may take.
function pageLimit(page) {
    return Math.min(Date.now() + NewPageLimitMs, page.deadline ?? Infinity);
}

// The page an action led to. One that opens while it is being read is followed and read instead.
async function pageAfter(tab, owner, signal, page) {
    const until = pageLimit(page);
    for (;;) {
        if (await pageMoved(tab.id, page)) {
            page.wordless = false;
            const watched = await followPage(tab, owner, signal, page);
            if (!watched) await onPage(tab.id, watchPage, WatchMs).catch(() => null);
            await settle(tab, signal, page, watched ? SettleLimitMs : NewPageSettleMs);
            if (Date.now() < until && await pageMoved(tab.id, page)) continue;
        }
        try {
            const left = Math.max(PageReplyMs, (page.deadline ?? Infinity) - Date.now());
            const reading = AbortSignal.any([signal, AbortSignal.timeout(Math.min(NewPageLimitMs, left))]);
            page.held = {};
            return await orAbort(pilotRead(tab, owner, reading, page.generation, page.wordless, page.held), reading)
                .catch(error => { throw error?.name === "TimeoutError" ? new Error(NotRespondingMessage) : error; });
        } catch (error) {
            checkAbort(signal);
            if (Date.now() >= until || !await pageGone(tab.id, page, signal)) throw error;
        }
    }
}

// Whether a step says what to look for before it acts.
function namesPage(step) {
    return [step.on, step.see].some(value => value !== undefined && value !== null);
}

// A step can go on to a page nobody had seen when it was planned only if it says what to look for there, or
// if a step before it found what it looked for there. An element reference or a point belongs to the first page.
function fitsNewPage(step, found) {
    if ([step.element, step.x, step.y].some(value => value !== undefined && value !== null)) return false;
    return step.do === "wait" || found || namesPage(step);
}

// What an ordinary action led to, so that the bot need not ask for it. The action has already happened:
// a page that cannot be read is left out of the answer and never turns it into a failure.
async function pageNow(tab, request, owner, signal, page) {
    const reading = AbortSignal.any([signal, AbortSignal.timeout(NewPageLimitMs)]);
    try {
        return await orAbort(readNow(tab, request, owner, reading, page), reading);
    } catch {
        return {};
    }
}

async function readNow(tab, request, owner, signal, page) {
    const { action } = request;
    if (OpensPage.has(action)) {
        const until = Date.now() + NewPageStartMs;
        while (!await pageMoved(tab.id, page)) {
            if (Date.now() >= until) return {};
            await waitMilliseconds(PagePollMs, signal);
        }
    } else if (InputActions.has(action)) {
        await settle(tab, signal, page, page.wordless ? SettleBusyMs : settleLimit(action));
    }
    const { result } = await pageAfter(tab, owner, signal, page).catch(error => {
        // A new page may have no words at all, and its picture still shows it.
        if (request.picture !== true) throw error;
        return {};
    });
    checkAbort(signal);
    const pictured = request.picture === true && (Number.isInteger(request.x) || !result?.elements?.length);
    const seen = pictured ? await pagePicture(tab, owner, page) : null;
    checkAbort(signal);
    if (!result && !seen) return {};
    const now = result
        ? { title: result.title, url: result.url, ...pilotTree(result, MaxPageTree) }
        : { title: seen.title, url: seen.url, tree: "", truncated: false };
    return seen ? { page: { ...now, picture: seen.size }, picture: seen.data } : { page: now };
}

// A page used by its picture, such as a game or a map, has no words that say what an action did.
async function pagePicture(tab, owner, page) {
    if (!supportsDebugger()) return null;
    try {
        await ensureAccess(tab.id, owner, page.generation);
        // The bot did not ask for this picture, so it never shows what `read` keeps back.
        const { checked, secret } = page.held ?? {};
        if (!checked || secret) return null;
        await ensureDrawn(tab.id);
        if (await orAbort(showsSecret(tab.id), AbortSignal.timeout(PageReplyMs))) return null;
        const { picture: data, width, height, cssWidth, cssHeight } = await screenshot(tab.id);
        const { title, url } = await ensureAccess(tab.id, owner, page.generation);
        return { data, size: { width, height, cssWidth, cssHeight }, title: String(title ?? "").slice(0, 512), url };
    } catch {
        return null;
    }
}

// A picture of the page with the pointer and the marks, for the person's own chat. Null when there is none to send.
// It never waits in the queue of actions, so it never holds one up. The caller ends it when another job comes.
export async function frame(request, result, caller) {
    // `open` answers with the new tab.
    const tabId = result?.tab ?? request.tab;
    if (NoFrame.has(request.action) || !attached.has(tabId) || result?.done === false || result?.stop === "refused") return null;
    const signal = AbortSignal.any([caller, session.signal, AbortSignal.timeout(FrameLimitMs)]);
    try {
        return await orAbort(takeFrame(tabId, ownerOf(request), signal), signal);
    } catch {
        return null;
    }
}

// It shows the page that the step led to, so a link that was clicked can have opened another one by now. That page is
// checked like any other, before and after the picture.
async function takeFrame(tabId, owner, signal) {
    const generation = generations.get(tabId) ?? 0;
    await ensureAccess(tabId, owner);
    await ensureDrawn(tabId);
    await evaluateControl(tabId, `(${watchAdded})()`);
    const nodes = await nodeCount(tabId);
    const rooted = [];
    if (await showsSecret(tabId, true, null, rooted)) return null;
    checkAbort(signal);
    const { picture } = await screenshot(tabId, FrameSize, "__droverFrame", signal);
    checkAbort(signal);
    // A field can have come up while the picture was taken. A shadow root that came up with it is a new node, or came
    // in with one. Without either, the document can be asked alone, which spares a large page a second list of its nodes.
    const added = await evaluateControl(tabId, "globalThis.__droverAdded?.()");
    const same = added.result?.value === false && nodes !== undefined && nodes === await nodeCount(tabId)
        && (rooted.length === 0 || await onlyOwn(tabId, rooted));
    if (same ? await askDocument(tabId, [], true) : await showsSecret(tabId, true)) return null;
    checkAbort(signal);
    await ensureAccess(tabId, owner, generation);
    return picture.length * 3 / 4 <= MaxFrameBytes ? picture : null;
}

// The add-on's pointer and bar are in a closed shadow root of their own.
async function onlyOwn(tabId, nodes) {
    const objectGroup = `drover-own-${crypto.randomUUID()}`;
    try {
        const overlay = await overlayNodes(tabId, controlContexts.get(tabId), objectGroup);
        return nodes.every(node => overlay.has(node));
    } finally {
        await command(tabId, "Runtime.releaseObjectGroup", { objectGroup }).catch(() => {});
    }
}

// Runs in the page's isolated world. Tells whether anything was put into the document since.
function watchAdded() {
    globalThis.__droverAdded?.();
    let added = false;
    const observer = new MutationObserver(() => { added = true; });
    observer.observe(document, { subtree: true, childList: true });
    globalThis.__droverAdded = () => {
        added ||= observer.takeRecords().length > 0;
        observer.disconnect();
        delete globalThis.__droverAdded;
        return added;
    };
}

// Counts the nodes in closed shadow roots as well.
async function nodeCount(tabId) {
    await command(tabId, "Performance.enable");
    const { metrics } = await command(tabId, "Performance.getMetrics");
    return metrics?.find(metric => metric.name === "Nodes")?.value;
}

// Asks the document itself, because what `read` goes by leaves out all that is behind a dialog. A script cannot look
// into a closed shadow root, so the browser hands over what is in one. `rooted` receives all nodes in such roots.
async function showsSecret(tabId, evenEmpty = false, areas = null, rooted = []) {
    if (!controlContexts.get(tabId)) return true;
    // The snapshot is a flat list. The browser cannot send a deep page as a tree.
    const { documents: [top], strings } = await command(tabId, "DOMSnapshot.captureSnapshot", { computedStyles: [] });
    // Names the kind of shadow root that each node is in.
    const { shadowRootType: kinds, nodeName: names, attributes, backendNodeId: ids } = top.nodes;
    const found = kinds.index.filter((_, at) => strings[kinds.value[at]] !== "user-agent");
    for (const node of found) rooted.push(ids[node]);
    const inside = found.filter(node => HoldsText.has(strings[names[node]].toLowerCase())
        || attributes[node].some((text, at, all) => at % 2 === 0 && (strings[text] === "contenteditable"
            || strings[text] === "role" && TextRoles.has(strings[all[at + 1]]))));
    return await askDocument(tabId, inside.map(node => ids[node]), evenEmpty, areas);
}

async function askDocument(tabId, inShadow, evenEmpty, areas = null) {
    const contextId = controlContexts.get(tabId);
    if (!contextId) return true;
    const objectGroup = `drover-picture-${crypto.randomUUID()}`;
    try {
        const found = await Promise.all(inShadow.map(backendNodeId =>
            command(tabId, "DOM.resolveNode", { backendNodeId, executionContextId: contextId, objectGroup })));
        const { result } = await command(tabId, "Runtime.callFunctionOn", {
            executionContextId: contextId, functionDeclaration: String(holdsSecret), returnByValue: true,
            arguments: [{ value: SensitiveLabel.source }, { value: SensitiveFill.source }, { value: evenEmpty },
                { value: areas }, ...found.map(({ object }) => ({ objectId: object.objectId }))],
        });
        return result?.value !== false;
    } finally {
        await command(tabId, "Runtime.releaseObjectGroup", { objectGroup }).catch(() => {});
    }
}

// Whether the page shows a filled protected field, or a frame that may hold one. An empty one can count as well.
// With areas of the view, only what is in one of them counts.
function holdsSecret(labels, fills, evenEmpty, areas, ...inShadow) {
    const label = new RegExp(labels, "iu");
    const fill = new RegExp(fills, "iu");
    const names = field => [
        ...["name", "id", "aria-label", "placeholder", "title"].map(name => field.getAttribute(name)),
        ...[...field.labels ?? []].map(item => item.textContent),
        ...(field.getAttribute("aria-labelledby") ?? "").split(/\s+/u).filter(Boolean)
            .map(id => field.getRootNode().getElementById(id)?.textContent),
    ];
    const secret = field => (evenEmpty || Boolean((field.value ?? field.textContent)?.trim())) && field.type !== "hidden"
        && (field.type === "password" || fill.test(field.getAttribute("autocomplete") ?? "")
            || names(field).some(name => label.test(name ?? "")));
    // Smaller than a letter, or out of view, a frame shows nothing. What is inside one is not looked into: it can
    // keep a field where nothing here finds it. Only its own opacity counts: a dialog is drawn apart from what it is in.
    const shows = frame => {
        const box = frame.getBoundingClientRect();
        const style = getComputedStyle(frame);
        return box.width > 8 && box.height > 8 && box.right > 0 && box.bottom > 0
            && box.left < innerWidth && box.top < innerHeight
            && style.visibility === "visible" && style.opacity !== "0";
    };
    const within = node => {
        const box = node.getBoundingClientRect();
        return !areas || box.width > 0 && box.height > 0 && areas.some(([left, top, right, bottom]) =>
            left < box.right && right >= box.left && top < box.bottom && bottom >= box.top);
    };
    const frames = "iframe, frame, object, embed";
    const fields = "input, textarea, [contenteditable], [role=textbox], [role=searchbox]";
    return [...document.querySelectorAll(`${frames}, ${fields}`), ...inShadow]
        .some(node => within(node) && (node.matches(frames) ? shows(node) : node.matches(fields) && secret(node)));
}

// A page already at its end never answers a scroll.
function settleLimit(action) {
    return action === "scroll" ? SettleBusyMs : SettleLimitMs;
}

async function pilotTarget(tab, step, owner, signal, page, deadline) {
    const hasSee = step.see !== undefined && step.see !== null;
    const hasGone = step.gone !== undefined && step.gone !== null;
    const hasOn = step.on !== undefined && step.on !== null;
    if (!hasSee && !hasGone && !hasOn) {
        return {};
    }
    const waitMs = Number.isInteger(step.waitMs) && step.waitMs >= 0 && step.waitMs <= 30_000 ? step.waitMs : 2_000;
    const until = Math.min(deadline, Date.now() + waitMs);
    do {
        const screen = await pageAfter(tab, owner, signal, page);
        const folded = screen.tree.toLocaleLowerCase();
        const visible = !hasSee || folded.includes(pilotText(step.see).toLocaleLowerCase());
        const gone = !hasGone || !folded.includes(pilotText(step.gone).toLocaleLowerCase());
        const wanted = hasOn ? pilotName(step.on) : null;
        const safeWanted = wanted === null ? null : pilotText(wanted);
        let matches = !hasOn
            ? []
            : (screen.result.elements ?? []).filter(element => pilotText(element.name) === safeWanted);
        if (hasOn && wanted === null) {
            return { stop: "refused", note: "The quoted browser control name is invalid." };
        }
        if (hasOn && matches.length === 0) {
            // The Python pilot can send the whole tree line "role \"name\"" for a step ahead.
            const line = /^([A-Za-z][A-Za-z0-9_-]{0,63}) ("(?:[^"\\]|\\.)*")(?:\s|$)/u.exec(step.on);
            if (line) {
                let name = null;
                try {
                    name = JSON.parse(line[2]);
                } catch {
                    name = null;
                }
                if (typeof name === "string") {
                    const safeName = pilotText(name);
                    matches = (screen.result.elements ?? []).filter(element =>
                        String(element.role).toLocaleLowerCase() === line[1].toLocaleLowerCase()
                        && pilotText(element.name) === safeName);
                }
            }
        }
        if (matches.length > 1) {
            return { stop: "ambiguous", note: `More than one control is named ${JSON.stringify(safeWanted)}.` };
        }
        if (screen.truncated && (hasOn || hasGone || !visible)) {
            return { stop: "ambiguous", note: "The page tree was truncated before the browser pilot could check this step." };
        }
        if (visible && gone && (!hasOn || matches.length === 1)) {
            return { element: matches[0]?.ref };
        }
        if (Date.now() >= until) {
            return { stop: "timeout", note: "The browser pilot wait ended before the page matched the step." };
        }
        await waitMilliseconds(Math.min(80, until - Date.now()), signal);
    } while (Date.now() <= until);
    return { stop: "timeout", note: "The browser pilot wait ended before the page matched the step." };
}

async function pilotFreshTree(tab, owner, signal, page) {
    if (signal?.aborted) return {};
    try {
        const screen = await pageAfter(tab, owner, signal, page);
        if (signal?.aborted) return {};
        return { tree: screen.tree, truncated: screen.truncated };
    } catch {
        return {};
    }
}

async function pilotAction(tab, step, element, owner, signal, generation) {
    const action = step.do === "click" && step.twice ? "doubleClick" : step.do;
    const request = {
        action, element: element ?? step.element, x: step.x, y: step.y, button: step.button,
        text: step.text, keys: action === "key" ? normalizedKeys(step.keys) : step.keys,
        direction: step.direction, amount: action === "scroll" ? pilotScrollPixels(step) : step.amount,
    };
    if (!supportsDebugger()) {
        const result = await mobileAction(await ensureAccess(tab.id, owner, generation), request, owner, signal);
        if (result?.error) throw new Error(result.error);
        return;
    }
    await ensureDrawn(tab.id);
    if (action === "click" || action === "doubleClick") {
        await mouse(tab.id, request, owner, signal, generation);
    } else if (action === "type") {
        await type(tab.id, request, owner, generation);
    } else if (action === "key") {
        await ensureAccess(tab.id, owner, generation);
        await pressKeys(tab.id, request);
    } else if (action === "scroll") {
        await scroll(tab.id, request, owner, generation);
    }
}

async function pilot(tab, request, owner, signal, generation) {
    let ran = 0;
    let sent = 0;
    const page = { generation, origin: new URL(tab.url).origin };
    let found = generation;
    const stopped = async (stop, note, more = {}) =>
        ({ ran, stop, note, ...more, ...(await pilotFreshTree(tab, owner, signal, page)) });
    try {
        const steps = pilotSteps(request.steps);
        const deadline = Date.now() + MaxPilotMs;
        page.deadline = deadline;
        // A server that names no time leaves it to the page. An older one names 0 and reads at once.
        const settleMs = Number.isInteger(request.settleMs) && request.settleMs >= 0 && request.settleMs <= 2_000
            ? request.settleMs : settleLimit(steps.at(-1)?.do);
        const answered = settleMs > 0 && steps.length > 0 && steps.at(-1).do !== "wait";
        for (const step of steps) {
            checkAbort(signal);
            sent = inputTarget?.sent ?? 0;
            if (Date.now() >= deadline) {
                return await stopped("timeout", "The browser pilot reached its 90 second limit.");
            }
            if (await pageMoved(tab.id, page)) await followPage(tab, owner, signal, page);
            const target = await pilotTarget(tab, step, owner, signal, page, deadline);
            if (page.generation !== generation && !fitsNewPage(step, found === page.generation)) {
                return await stopped("timeout", NewPageNote);
            }
            if (target.stop) {
                return await stopped(target.stop, target.note,
                    target.stop === "refused" ? { reason: "needs_person" } : {});
            }
            if (namesPage(step)) found = page.generation;
            checkAbort(signal);
            await ensureAccess(tab.id, owner, page.generation);
            if (step.do === "wait") {
                const ms = Number.isInteger(step.ms) && step.ms >= 0 && step.ms <= 30_000 ? step.ms : 0;
                if (Date.now() + ms > deadline) {
                    return await stopped("timeout", "The browser pilot reached its 90 second limit.");
                }
                if (ms) await waitMilliseconds(ms, signal);
            } else {
                if (answered && ran === steps.length - 1) await onPage(tab.id, watchPage, WatchMs).catch(() => null);
                await pilotAction(tab, step, target.element, owner, signal, page.generation);
            }
            ran++;
        }
        if (answered) await settle(tab, signal, page, settleMs);
        const screen = await pageAfter(tab, owner, signal, page);
        if (request.picture === true && supportsDebugger()) {
            try {
                await ensureDrawn(tab.id);
                const shot = await screenshot(tab.id, request);
                await ensureAccess(tab.id, owner, page.generation);
                checkAbort(signal);
                return { ran, stop: "done", tree: screen.tree, truncated: screen.truncated, ...shot };
            } catch (error) {
                if (error?.name === "AbortError" || signal?.aborted) throw error;
                await ensureAccess(tab.id, owner, page.generation);
                checkAbort(signal);
                return { ran, stop: "done", tree: screen.tree, truncated: screen.truncated };
            }
        }
        checkAbort(signal);
        return { ran, stop: "done", tree: screen.tree, truncated: screen.truncated };
    } catch (error) {
        const note = error instanceof Error ? error.message : "The browser refused the pilot action.";
        if (error?.name === "AbortError" || signal?.aborted) {
            return { ran, stop: "refused", note, reason: "paused" };
        }
        // The page went away before anything of this step was sent. It can be judged again on the new one.
        if (ran < (request.steps?.length ?? 0) && inputTarget?.sent === sent
            && await pageGone(tab.id, page, signal).catch(() => false)) {
            const answer = await stopped("timeout", NewPageNote);
            if (answer.tree !== undefined) return answer;
        }
        return await stopped("refused", note, { reason: "needs_person" });
    }
}

function clean(value) {
    return typeof value === "string" ? value.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/g, " ").trim() : "";
}

function isProtected(node) {
    return (node.properties ?? []).some(property => property.name === "protected" && property.value?.value === true)
        || EditableRoles.has(node.role?.value) && sensitiveLabel(node.name?.value ?? "");
}

function interactive(role) {
    return ["menuitemcheckbox", "menuitemradio", "treeitem", "option", "DisclosureTriangle", "button", "checkbox", "combobox", "link", "listbox", "menuitem", "radio", "searchbox", "slider", "spinbutton", "switch", "tab", "textbox"].includes(role);
}

function backendId(reference) {
    const match = /^e([1-9]\d*)$/.exec(reference ?? "");
    if (!match) {
        throw new Error("element must be a ref returned by read.");
    }
    return Number(match[1]);
}

async function center(tabId, reference, mayScroll = true) {
    const backendNodeId = backendId(reference);
    if (mayScroll) await command(tabId, "DOM.scrollIntoViewIfNeeded", { backendNodeId });
    const box = await command(tabId, "DOM.getBoxModel", { backendNodeId });
    const quad = box.model?.content ?? box.model?.border;
    if (!quad || quad.length !== 8) {
        throw new Error("That element is no longer visible. Read the page again.");
    }
    return { x: (quad[0] + quad[2] + quad[4] + quad[6]) / 4, y: (quad[1] + quad[3] + quad[5] + quad[7]) / 4 };
}

async function point(tabId, request, mayScroll = true) {
    const metrics = await command(tabId, "Page.getLayoutMetrics");
    const viewport = metrics.cssVisualViewport ?? metrics.visualViewport;
    const value = request.element
        ? await center(tabId, request.element, mayScroll)
        : Number.isFinite(request.x) && Number.isFinite(request.y)
            ? { x: request.x, y: request.y }
            : { x: viewport?.clientWidth / 2, y: viewport?.clientHeight / 2 };
    if (!Number.isFinite(value.x) || !Number.isFinite(value.y)) {
        throw new Error("Give an element ref or finite x and y coordinates.");
    }
    if (!viewport || value.x < 0 || value.y < 0 || value.x >= viewport.clientWidth || value.y >= viewport.clientHeight) {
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

async function moveTo(tabId, to, label) {
    await showPointer(tabId, to.x, to.y, label);
    await command(tabId, "Input.dispatchMouseEvent", { type: "mouseMoved", x: to.x, y: to.y, button: "none" });
}

async function dragTo(tabId, from, to, label, button, signal, generation) {
    const motion = await evaluateControl(tabId, "globalThis.matchMedia?.('(prefers-reduced-motion: reduce)').matches === true");
    const reduced = motion.result?.value === true || !(await chromeApi().tabs.get(tabId)).active;
    const deltaX = to.x - from.x;
    const deltaY = to.y - from.y;
    const distance = Math.hypot(deltaX, deltaY);
    const steps = reduced ? 1 : 16;
    const bow = Math.min(distance * 0.1, 30) * (deltaX * 0.8 - deltaY * 0.6 < 0 ? -1 : 1);
    const perpendicularX = distance > 0 ? -deltaY / distance : 0;
    const perpendicularY = distance > 0 ? deltaX / distance : 0;
    let previous = from;
    for (let index = 1; index <= steps; index += 1) {
        checkAbort(signal);
        if ((generations.get(tabId) ?? 0) !== generation) {
            throw new Error("The page changed during pointer movement. Read it again before continuing.");
        }
        const progress = index / steps;
        const eased = progress * progress * progress * (progress * (progress * 6 - 15) + 10);
        const curve = Math.sin(Math.PI * eased) * bow;
        const overshoot = eased > 0.66 ? Math.sin((eased - 0.66) / 0.34 * Math.PI) * Math.min(distance * 0.03, 4) : 0;
        const x = from.x + deltaX * eased + perpendicularX * curve + (distance > 0 ? deltaX / distance * overshoot : 0);
        const y = from.y + deltaY * eased + perpendicularY * curve + (distance > 0 ? deltaY / distance * overshoot : 0);
        const heading = Math.atan2(y - previous.y, x - previous.x) * 180 / Math.PI;
        const lean = reduced ? 0 : Math.tanh((heading - 45) / 45) * 9;
        await showPointer(tabId, x, y, label, true, "move", lean);
        await command(tabId, "Input.dispatchMouseEvent", { type: "mouseMoved", x, y, button });
        previous = { x, y };
        if (!reduced && index < steps) {
            await waitForFrame(signal);
        }
    }
}

async function mouse(tabId, request, owner, signal, generation) {
    const label = pointerLabel(tabId, request, owner);
    const to = await point(tabId, request);
    const button = request.button ?? "left";
    if (!AllowedButtons.has(button)) {
        throw new Error("button must be left, middle, or right.");
    }
    await ensureAccess(tabId, owner, generation);
    if (request.action === "move") {
        // No press follows that would tell the page's answer from the scroll to the target, which the page is told
        // of with its next frame.
        await waitForFrame(signal);
        await ensureDrawn(tabId);
        await evaluateControl(tabId, "globalThis.__droverWatch?.reset()");
        await moveTo(tabId, to, label);
        return { done: true };
    }
    // Avoid hovering an already protected link. Check again at press time in
    // case the page changes the target while the pointer travels.
    await checkDestination(tabId, owner.origin, to.x, to.y);
    if (request.action === "drag") {
        const end = await point(tabId, { x: request.toX, y: request.toY });
        if (!Number.isFinite(end.x) || !Number.isFinite(end.y)) {
            throw new Error("drag needs finite toX and toY coordinates.");
        }
        await moveTo(tabId, to, label);
        await ensureAccess(tabId, owner, generation);
        const landing = await point(tabId, request);
        if (Math.hypot(landing.x - to.x, landing.y - to.y) > 0.5) {
            await moveTo(tabId, landing, label);
        }
        await showPointer(tabId, landing.x, landing.y, label, true, "press");
        const world = controlContexts.get(tabId);
        await command(tabId, "Input.dispatchMouseEvent", { type: "mousePressed", ...landing, button, clickCount: 1 });
        await dragTo(tabId, landing, end, label, button, signal, generation);
        const over = await letGo(tabId, world, "Input.dispatchMouseEvent", { type: "mouseReleased", ...end, button, clickCount: 1 });
        return over ? { done: true } : { done: true, note: LetGoNote };
    }
    await moveTo(tabId, to, label);
    await ensureAccess(tabId, owner, generation);
    const landing = await point(tabId, request);
    if (Math.hypot(landing.x - to.x, landing.y - to.y) > 0.5) {
        await moveTo(tabId, landing, label);
    }
    const count = request.action === "doubleClick" ? 2 : 1;
    for (let clickCount = 1; clickCount <= count; clickCount++) {
        if (clickCount > 1 && await pageMoved(tabId, { generation })) {
            return { done: true, note: "The first click changed the page, so the second was not sent." };
        }
        await ensureAccess(tabId, owner, generation);
        await showPointer(tabId, landing.x, landing.y, label, true, "press");
        const world = controlContexts.get(tabId);
        await command(tabId, "Input.dispatchMouseEvent", { type: "mousePressed", ...landing, button, clickCount });
        if (!await letGo(tabId, world, "Input.dispatchMouseEvent", { type: "mouseReleased", ...landing, button, clickCount })) {
            return { done: true, note: LetGoNote };
        }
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
    await showPointer(tabId, position.x, position.y, pointerLabel(tabId, request, owner));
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
    const tree = await command(tabId, "Accessibility.getFullAXTree");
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
    const contextId = controlContexts.get(tabId);
    if (!Number.isInteger(contextId)) {
        throw new Error("The page control is not ready. Try the handoff again.");
    }
    const page = await documentId(tabId);
    await command(tabId, "DOM.focus", { backendNodeId: chosen.backendDOMNodeId });
    // Without Continue the person may still be typing, so this then lasts until another page is there.
    privateMarks.set(tabId, { until: StillPrivate, page });
    consoleEntries.delete(tabId);
    // This browser may put the add-on to sleep before the person is done.
    await savePrivate();
    const result = await command(tabId, "Runtime.evaluate", {
        expression: `globalThis.__droverHandoff(${JSON.stringify(position.x)},${JSON.stringify(position.y)})`,
        contextId,
        returnByValue: true,
        awaitPromise: true,
    });
    if (result.result?.value !== true) {
        throw new Error("Sensitive input handoff was stopped.");
    }
    privateToNow(tabId);
    await savePrivate().catch(() => {});
    await ensureAccess(tabId, owner, generation);
    return { done: true, userEntered: true };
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
    return SensitiveLabel.test(value);
}

function sensitiveField(node) {
    const attributes = new Map();
    for (let index = 0; index < (node?.attributes?.length ?? 0); index += 2) {
        attributes.set(node.attributes[index].toLocaleLowerCase(), node.attributes[index + 1] ?? "");
    }
    if ((attributes.get("type") ?? "").toLocaleLowerCase() === "password") {
        return true;
    }
    if (SensitiveFill.test(attributes.get("autocomplete") ?? "")) {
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
        const alias = {
            ctrl: "control", ctrl_left: "control", ctrl_right: "control",
            shift_left: "shift", shift_right: "shift", alt_left: "alt", alt_right: "alt",
            esc: "escape", return: "enter", super: "meta", cmd: "meta", command: "meta",
        }[name];
        return alias ?? name;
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

// Ends a press that was delivered. When the press changed the page it is done all the same. The same document
// under a new address still gets the end of it, and a document that replaced it never does. `world` is the page's
// from before the press. False when nothing was let go.
async function letGo(tabId, world, method, parameters) {
    const { owner, generation } = inputTarget;
    try {
        await command(tabId, method, parameters);
        return true;
    } catch (error) {
        checkAbort(activeSignal);
        if (!await pageMoved(tabId, { generation })) throw error;
        const tab = await ensureAccess(tabId, owner);
        // A page too busy to answer is still there. One that went away answers with an error.
        const kept = !tab.pendingUrl && world && controlContexts.get(tabId) === world
            && await onPage(tabId, pageReady).then(() => true, error => error?.name === "TimeoutError");
        if (!kept || controlContexts.get(tabId) !== world) return false;
        inputTarget.generation = generations.get(tabId) ?? 0;
        try {
            await command(tabId, method, parameters);
            return true;
        } finally {
            inputTarget.generation = generation;
        }
    }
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
        say(tabId, request);
        let over = true;
        for (const key of keys) {
            if (key.key === "ArrowDown" || key.key === "ArrowUp") {
                const direction = key.key === "ArrowDown" ? 1 : -1;
                const moved = await evaluateControl(tabId, `(${moveSelection})(${direction})`);
                if (moved.result?.value === true) {
                    if (inputTarget) inputTarget.sent++;
                    continue;
                }
            }
            const world = controlContexts.get(tabId);
            await command(tabId, "Input.dispatchKeyEvent", { type: "keyDown", ...key });
            over = await letGo(tabId, world, "Input.dispatchKeyEvent", { type: "keyUp", ...key });
        }
        return over ? { done: true } : { done: true, note: LetGoNote };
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
    say(tabId, request);
    let bits = 0;
    const held = modifiers.map(name => ModifierKeys.get(name));
    for (const modifier of held) {
        bits |= modifier.bit;
        await command(tabId, "Input.dispatchKeyEvent", { type: "rawKeyDown", ...modifier, modifiers: bits });
    }
    const commands = ordinary[0] === "a" && (bits === 2 || bits === 4) ? ["selectAll"] : [];
    const world = controlContexts.get(tabId);
    await command(tabId, "Input.dispatchKeyEvent", { type: "keyDown", ...chordKey, modifiers: bits, commands });
    let over = await letGo(tabId, world, "Input.dispatchKeyEvent", { type: "keyUp", ...chordKey, modifiers: bits });
    for (const modifier of held.reverse()) {
        bits &= ~modifier.bit;
        over = await letGo(tabId, world, "Input.dispatchKeyEvent", { type: "keyUp", ...modifier, modifiers: bits }) && over;
    }
    return over ? { done: true } : { done: true, note: LetGoNote };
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
    await showPointer(tabId, at.x, at.y, pointerLabel(tabId, request, owner));
    await command(tabId, "Input.dispatchMouseEvent", { type: "mouseWheel", ...at, deltaX: delta[0], deltaY: delta[1] });
    return { done: true };
}

async function select(tabId, request, owner, generation) {
    const backendNodeId = backendId(request.element);
    const text = requiredText(request.text, "text", 512);
    const position = await point(tabId, request);
    await showPointer(tabId, position.x, position.y, pointerLabel(tabId, request, owner));
    const executionContextId = controlContexts.get(tabId);
    if (!executionContextId) throw new Error("The page changed. Read the list again.");
    const resolved = await command(tabId, "DOM.resolveNode", { backendNodeId, executionContextId });
    if (!resolved.object?.objectId) {
        throw new Error("That element is no longer available. Read the page again.");
    }
    const objectId = resolved.object.objectId;
    try {
        await ensureAccess(tabId, owner, generation);
        const result = await command(tabId, "Runtime.callFunctionOn", {
            objectId,
            functionDeclaration: `function(value) {
                if (!(this instanceof HTMLSelectElement) || !this.isConnected || this.matches(":disabled")) return false;
                const option = [...this.options].find(item => !item.matches(":disabled")
                    && (item.value === value || item.text === value));
                if (!option) return false;
                this.selectedIndex = option.index;
                this.dispatchEvent(new Event("input", { bubbles: true }));
                this.dispatchEvent(new Event("change", { bubbles: true }));
                return true;
            }`,
            arguments: [{ value: text }],
            returnByValue: true,
        });
        if (result.result?.value !== true) {
            throw new Error("That option is unavailable in the selected list.");
        }
    } finally {
        await command(tabId, "Runtime.releaseObject", { objectId }).catch(() => {});
    }
    return { done: true };
}

// What a mark at a point goes around. A circle and a box are 56 pixels wide there.
function areaOfPoint({ shape, x, y, toX, toY }) {
    if (toX !== undefined) return [Math.min(x, toX), Math.min(y, toY), Math.max(x, toX), Math.max(y, toY)];
    const room = ["circle", "box"].includes(shape) ? 28 : 0;
    return [x - room, y - room, x + room, y + room];
}

// A mark on a password field would ask a person to fill it in.
async function refuseProtected(tabId, backendNodeId) {
    const { nodes = [] } = await command(tabId, "Accessibility.getPartialAXTree", { backendNodeId, fetchRelatives: false });
    const { node } = await command(tabId, "DOM.describeNode", { backendNodeId, depth: 0, pierce: false });
    const field = nodes.some(item => EditableRoles.has(item.role?.value)) || ["INPUT", "TEXTAREA"].includes(node?.nodeName);
    if (nodes.some(isProtected) || field && sensitiveField(node)) {
        throw new Error("Bots cannot mark a password, sign-in code, or other sensitive field.");
    }
}

// Draws beside the pointer, in the same closed root. It sends nothing to the page.
async function show(tabId, { marks, seconds }, owner, generation) {
    const executionContextId = controlContexts.get(tabId);
    if (!executionContextId) throw new Error("The page control is not ready. Try the action again.");
    const objectGroup = `drover-marks-${crypto.randomUUID()}`;
    // A point was chosen on the page as it stands, so nothing scrolls when one is given.
    const mayScroll = marks.every(mark => mark.element);
    const elements = marks.map(() => ({ value: null }));
    try {
        // The first one is brought into view last, so it is the one that stays there.
        for (let index = marks.length - 1; index >= 0; index--) {
            const mark = marks[index];
            await point(tabId, mark, mayScroll);
            if (mark.toX !== undefined) await point(tabId, { x: mark.toX, y: mark.toY });
            if (!mark.element) continue;
            const { object } = await command(tabId, "DOM.resolveNode", {
                backendNodeId: backendId(mark.element), executionContextId, objectGroup,
            });
            if (!object?.objectId) throw new Error("That element is no longer available. Read the page again.");
            await refuseProtected(tabId, backendId(mark.element));
            elements[index] = { objectId: object.objectId };
        }
        const areas = marks.filter(mark => !mark.element).map(areaOfPoint);
        if (areas.length && await showsSecret(tabId, true, areas)) {
            throw new Error("Bots cannot mark a password, sign-in code, or other sensitive field, or an embedded page.");
        }
        await ensureAccess(tabId, owner, generation);
        const drawn = await command(tabId, "Runtime.callFunctionOn", {
            executionContextId, returnByValue: true,
            functionDeclaration: "function(marks, seconds, ...elements) { return globalThis.__droverMarks.show(marks, seconds, elements); }",
            arguments: [{ value: marks }, { value: seconds }, ...elements],
        });
        if (drawn.result?.value !== true) throw new Error("That element is no longer available. Read the page again.");
    } finally {
        await command(tabId, "Runtime.releaseObjectGroup", { objectGroup }).catch(() => {});
    }
    return { done: true };
}

// `hide` names what the overlay does meanwhile: it goes away for the bot, and only its bar does for the person's chat.
async function screenshot(tabId, options, hide = "__droverCapture", signal) {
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
    if (!(cssWidth > 0 && cssHeight > 0)) {
        throw new Error("The tab has no visible viewport. Restore it and try the screenshot again.");
    }
    const reduced = options !== undefined;
    const side = Number.isInteger(options?.side) && options.side >= 256 && options.side <= 4096 ? options.side : 1024;
    const quality = Number.isInteger(options?.quality) && options.quality >= 1 && options.quality <= 100
        ? options.quality : reduced ? 80 : PictureQuality;
    const outputScale = reduced ? Math.min(1, side / Math.max(cssWidth, cssHeight)) : 1;
    // The clip is measured without the browser's own zoom, unlike everything else about the page.
    const zoom = viewport.zoom ?? 1;
    const contextId = controlContexts.get(tabId);
    let captured;
    const restore = async () => {
        if (contextId && contextId === controlContexts.get(tabId)) {
            await chromeApi().debugger.sendCommand(target(tabId), "Runtime.evaluate", {
                contextId, expression: `globalThis.${hide}(false)`,
            });
        }
    };
    // The next step must not wait for the picture until the page looks as usual again.
    const stopped = () => void restore().catch(() => {});
    try {
        checkAbort(signal);
        signal?.addEventListener("abort", stopped, { once: true });
        await evaluateControl(tabId, `globalThis.${hide}(true)`);
        checkAbort(signal);
        captured = await command(tabId, "Page.captureScreenshot", {
            format: "jpeg",
            quality,
            fromSurface: true,
            captureBeyondViewport: false,
            clip: {
                x: (viewport.pageX ?? 0) * zoom,
                y: (viewport.pageY ?? 0) * zoom,
                width: cssWidth * zoom,
                height: cssHeight * zoom,
                scale: outputScale / devicePixelRatio,
            },
        });
    } finally {
        signal?.removeEventListener("abort", stopped);
        if (!signal?.aborted) await restore();
    }
    if (!captured?.data) {
        throw new Error("The browser returned an empty picture. Try taking the screenshot again.");
    }
    const padding = captured.data.endsWith("==") ? 2 : captured.data.endsWith("=") ? 1 : 0;
    const bytes = Math.floor(captured.data.length * 3 / 4) - padding;
    if (bytes > 4 * 1024 * 1024) {
        throw new Error("The browser picture is over 4 MiB, so it was not sent.");
    }
    return {
        picture: captured.data,
        width: Math.round(cssWidth * outputScale),
        height: Math.round(cssHeight * outputScale),
        cssWidth,
        cssHeight,
        coordinateScale: 1 / outputScale,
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
    if (!Number.isInteger(next?.id)) {
        throw new Error("There is no history entry in that direction.");
    }
    if (!safeUrl(next.url, owner.origin)) {
        throw new Error("That history entry is a protected page or the DroverHand server.");
    }
    await ensureAccess(tabId, owner, generation);
    checkAbort(activeSignal);
    await command(tabId, "Page.navigateToHistoryEntry", { entryId: next.id });
    return { done: true };
}

async function perform(request, owner, signal) {
    if (request.action === "tabs") {
        return await list(owner);
    }
    if (request.action === "open") {
        const opened = await open(request, owner, signal);
        return request.read === true
            ? { ...opened, ...(await pageNow({ id: opened.tab, url: opened.url }, request, owner, signal, { generation: -1 })) }
            : opened;
    }
    const tab = await tabFor(request, owner);
    const generation = generations.get(tab.id) ?? 0;
    checkAbort(signal);
    const shows = request.read === true && PageActions.has(request.action);
    const watch = shows && InputActions.has(request.action) ? await onPage(tab.id, watchPage, WatchMs).catch(() => null) : null;
    const result = await act(tab, request, owner, signal, generation);
    const page = { generation, wordless: watch?.wordless === true };
    return shows ? { ...result, ...(await pageNow(tab, request, owner, signal, page)) } : result;
}

async function act(tab, request, owner, signal, generation) {
    if (request.action === "key") {
        request = { ...request, keys: normalizedKeys(request.keys) };
    }
    if (request.action === "show") {
        request = { ...request, ...requestedMarks(request) };
    }
    if (request.action === "pilot" && supportsDebugger()) {
        inputTarget = { owner, generation, origin: new URL(tab.url).origin, sent: 0, held: new Set() };
    }
    if (InputActions.has(request.action)) {
        inputTarget = { owner, generation, origin: new URL(tab.url).origin, sent: 0, held: new Set() };
    }
    // Access stays in the background unless the person or the sensitive handoff explicitly needs the page.
    if (["activate", "handoff"].includes(request.action) && !tab.active) {
        await chromeApi().tabs.update(tab.id, { active: true });
        tab = await ensureAccess(tab.id, owner, generation);
        checkAbort(signal);
        if (!tab.active) {
            throw new Error("The controlled tab could not be activated. No input was sent.");
        }
    }
    if (!supportsDebugger() && (InputActions.has(request.action)
        || ["read", "console", "network", "handoff", "screenshot", "show"].includes(request.action))) {
        await ensureAccess(tab.id, owner, generation);
        const result = await mobileAction(tab, request, owner, signal);
        if (result?.error) {
            throw new Error(result.error);
        }
        // Input that opens a page is done. Only what was read must still belong to the page it was read from.
        await ensureAccess(tab.id, owner, InputActions.has(request.action) ? undefined : generation);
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
    if (request.action === "screenshot" || InputActions.has(request.action)) {
        await ensureDrawn(tab.id);
    }
    if (supportsDebugger() && Quiet.has(request.action)) say(tab.id, request);
    switch (request.action) {
        case "navigate": return await navigate(tab.id, request, owner);
        case "back":
        case "forward":
        case "reload": return await history(tab.id, request.action, owner, generation);
        case "activate": return { done: true };
        case "close": await chromeApi().tabs.remove(tab.id); return { done: true };
        case "read": {
            const result = await read(tab.id, request, owner, generation);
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
        case "show": return await show(tab.id, request, owner, generation);
        case "pilot": return await pilot(tab, request, owner, signal, generation);
        default: throw new Error("Unknown browser action.");
    }
}

// The answer when the person stops access after an action was done. Called a failure, it would be done again.
export function doneBeforeStop(request, result) {
    if (result?.done !== true && !(request.action === "open" && Number.isInteger(result?.tab))) return null;
    const notes = [result.note, StoppedNote].filter((note, index, all) => note && all.indexOf(note) === index);
    return { done: true, reason: "paused", note: result.reason === "paused" ? result.note : notes.join(" ") };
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
            if (signal?.aborted) {
                if (request.action === "pilot" && Number.isInteger(result?.ran)) {
                    const stopped = { ran: result.ran, stop: "refused", reason: "paused" };
                    if (typeof result.note === "string") stopped.note = result.note;
                    return stopped;
                }
                const done = doneBeforeStop(request, result);
                if (done) return done;
                checkAbort(signal);
            }
            return result;
        } finally {
            // Never send key-up or mouse-up to a replacement document.
            // The browser reports no detach that the add-on asked for, so the next action must know of it.
            if (inputTarget?.held.size && attached.delete(request.tab)) await detach(request.tab);
            inputTarget = undefined;
            activeSignal = undefined;
        }
    }, signal);
}

// A worker that was stopped leaves its debugger on the tab, with a Stop that nobody listens to. The next worker takes
// both away. Without this the tab could not be controlled again, and Pause would not let go of it.
export async function recover() {
    await load();
    if (!supportsDebugger()) return;
    await Promise.all([...owners.keys()].filter(tabId => !attached.has(tabId)).map(async tabId => {
        await orAbort(removeLeftover(tabId), AbortSignal.timeout(PageReplyMs)).catch(() => {});
        await chromeApi().debugger.detach(target(tabId)).catch(() => {});
    }));
}

async function removeLeftover(tabId) {
    const send = (method, parameters) => chromeApi().debugger.sendCommand(target(tabId), method, parameters);
    const { frameTree } = await send("Page.getFrameTree");
    const { executionContextId: contextId } = await send("Page.createIsolatedWorld", {
        frameId: frameTree.frame.id, worldName: ControlWorld,
    });
    await send("Runtime.evaluate", { contextId, expression: "globalThis.__droverRemove?.()" });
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
    await Promise.all(tabs.map(detach));
    // Pending attaches see the cancellation before Page.enable and detach in their catch block.
    await pending;
    consoleEntries.clear();
    controlNames.clear();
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
