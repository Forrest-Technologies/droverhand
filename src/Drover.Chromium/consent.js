const MAX_APPROVALS = 100;

export function approvalKey(request) {
    if (!request || typeof request.botId !== "string" || typeof request.conversation !== "string") {
        return null;
    }
    const botId = request.botId.trim();
    const conversation = request.conversation.trim();
    if (!botId || !conversation || botId.length > 128 || conversation.length > 128) {
        return null;
    }
    return `${botId}:${conversation}`;
}

// What a request card says after "asks to".
const ActionWords = new Map([
    ["tabs", "see the tabs it can use"],
    ["open", "open a tab"],
    ["activate", "bring a tab to the front"],
    ["navigate", "open a page in a tab"],
    ["back", "go back a page"],
    ["forward", "go forward a page"],
    ["reload", "reload a page"],
    ["close", "close a tab"],
    ["read", "read a page"],
    ["screenshot", "take a picture of a page"],
    ["click", "click on a page"],
    ["doubleClick", "double-click on a page"],
    ["move", "point at something on a page"],
    ["drag", "drag something on a page"],
    ["type", "type into a page"],
    ["key", "press keys on a page"],
    ["scroll", "scroll a page"],
    ["select", "choose from a list on a page"],
    ["handoff", "let you fill in a private field"],
    ["console", "read the console messages of a page"],
    ["network", "see what a page has loaded"],
    ["show", "point things out on a page"],
    ["pilot", "take several steps on a page"],
]);

export function actionWords(action) {
    return ActionWords.get(action) ?? "use this browser";
}

export function validBrowserJob(job) {
    const request = job?.request;
    return Boolean(job && typeof job.id === "string" && job.id
        && typeof job.claimId === "string" && job.claimId
        && job.kind === "browser" && job.unattended === false && job.shared === false
        && request && typeof request === "object" && approvalKey(request));
}

export function mayRun(settings, request) {
    if (settings.paused || settings.blocked) {
        return false;
    }
    if (settings.mode === "auto") {
        return true;
    }
    const key = approvalKey(request);
    return Boolean(key && settings.approvals.some((approval) => approval.key === key));
}

export function approve(settings, request, now = Date.now()) {
    const key = approvalKey(request);
    if (!key) {
        throw new Error("The browser request does not identify its bot and conversation.");
    }
    const next = settings.approvals.filter((approval) => approval.key !== key);
    next.push({ key, bot: cleanBot(request.bot), updatedAt: now });
    return { ...settings, approvals: next.slice(-MAX_APPROVALS) };
}

export function defaultSettings() {
    return { mode: "ask", paused: false, blocked: false, approvals: [] };
}

export function decisionMatches(pending, message) {
    return Boolean(pending && message && pending.jobId === message.jobId && pending.nonce === message.nonce);
}

export function waitForDecision(pending, signal) {
    if (signal.aborted) {
        return Promise.reject(new DOMException("Stopped", "AbortError"));
    }
    const stopped = new Promise((_, reject) => signal.addEventListener(
        "abort",
        () => reject(new DOMException("Stopped", "AbortError")),
        { once: true }));
    return Promise.race([pending.promise, stopped]);
}

export function normalizeSettings(value) {
    const defaults = defaultSettings();
    if (!value || typeof value !== "object") {
        return defaults;
    }
    return {
        mode: value.mode === "auto" ? "auto" : "ask",
        paused: value.paused === true,
        blocked: value.blocked === true,
        approvals: Array.isArray(value.approvals)
            ? value.approvals.filter(validApproval).slice(-MAX_APPROVALS)
            : [],
    };
}

function validApproval(value) {
    return value && typeof value.key === "string" && value.key.length > 0 && value.key.length <= 300
        && typeof value.bot === "string" && Number.isFinite(value.updatedAt);
}

function cleanBot(value) {
    const bot = typeof value === "string" ? value.replace(/[\u0000-\u001f\u007f]/gu, " ").replace(/\s+/gu, " ").trim() : "";
    return bot.slice(0, 80) || "A bot";
}
