const MAX_APPROVALS = 100;

export function approvalKey(request) {
    if (!request || typeof request.botId !== "string" || typeof request.conversation !== "string") {
        return null;
    }
    return `${request.botId}:${request.conversation}`;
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
    return value && typeof value.key === "string" && value.key.length <= 200
        && typeof value.bot === "string" && Number.isFinite(value.updatedAt);
}

function cleanBot(value) {
    const bot = typeof value === "string" ? value.replace(/[\u0000-\u001f\u007f]/gu, " ").replace(/\s+/gu, " ").trim() : "";
    return bot.slice(0, 80) || "A bot";
}
