import { ConnectorClient, ConnectorError, permissionOrigins } from "./connector-client.js";
import { approve, decisionMatches, defaultSettings, mayRun, normalizeSettings, validBrowserJob, waitForDecision } from "./consent.js";
import { doneBeforeStop, execute, forgetAll, frame, recover, release, share, setStopHandler } from "./control.js";
import { supportsDebugger } from "./mobile.js";
import { extensionStorage } from "./storage.js";

const POLL_ALARM = "drover-browser-poll";
const HEARTBEAT_MS = 15_000;
const HEARTBEAT_ANSWER_MS = 10_000;
// How long the server keeps a job for this browser after it last heard of it.
const LEASE_MS = 45_000;
// A claim holds a job for 45 seconds. Within these bounds it was given a moment ago, by clocks that nearly agree.
const FRESH_CLAIM_MS = [30_000, 50_000];
const RETRY_MS = 5_000;
const MAX_ATTEMPTED_JOBS = 64;
// No server hands out a job this old again.
const ATTEMPT_KEPT_MS = 24 * 60 * 60 * 1_000;
const RESULT_ATTEMPTS = 2;
const RESULT_RETRY_MS = 200;
const WITHDRAW_GRACE_MS = 2_000;
// Time for a waiting job to arrive first, and for the pointer to land.
const FRAME_DELAY_MS = 150;
const NOTIFICATION = "drover-browser-";
const NO_ACCESS = "This browser no longer has access to your DroverHand server. Choose Allow access to reconnect.";
const POPUP_URL = chrome.runtime.getURL("popup.html");
const client = new ConnectorClient({ storage: extensionStorage });

let settings = defaultSettings();
let initialization = null;
let polling = null;
let pollController = null;
let active = null;
let framing = null;
let status = "Starting";
let retryTimer = null;
let reportedEnabled = null;
let withdrawing = Promise.resolve();
let resuming = false;
let stateReporting = Promise.resolve();
let failedPolls = 0;
let nextWakeDelay = null;
let needsAccess = false;
// What happened to a request while nobody looked. Kept until a person has seen it or another request comes.
let notice = null;

chrome.runtime.onInstalled.addListener(() => void ensureInitialized().then(wake));
chrome.runtime.onStartup.addListener(() => void ensureInitialized().then(wake));
chrome.alarms.onAlarm.addListener((alarm) => {
    if (alarm.name === POLL_ALARM) {
        void wake();
    }
});
chrome.notifications?.onClicked?.addListener((notificationId) => {
    if (notificationId.startsWith(NOTIFICATION)) void showPopup();
});
chrome.permissions?.onAdded?.addListener(() => void ensureInitialized().then(checkAccess).then(() => requestWake(0)));
chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
    if (message?.type === "stop-browser-control" && sender.id === chrome.runtime.id && Number.isInteger(sender.tab?.id)) {
        void ensureInitialized()
            .then(() => stopAccess("Access paused from the controlled page."))
            .then(() => sendResponse({ ok: true }))
            .catch((error) => sendResponse({ ok: false, error: visibleError(error) }));
        return true;
    }
    if (!isPopup(sender)) {
        sendResponse({ ok: false, error: "This message did not come from the DroverHand popup." });
        return false;
    }
    void ensureInitialized()
        .then(() => handlePopup(message))
        .then(sendResponse)
        .catch((error) => sendResponse({ ok: false, error: visibleError(error) }));
    return true;
});

if (typeof setStopHandler === "function") {
    setStopHandler(() => stopAccess("Access paused from the controlled page."));
}

void ensureInitialized().then(wake);

function ensureInitialized() {
    initialization ??= initialize();
    return initialization;
}

// The browser opens no popup while its window is minimized, and older ones open none at all.
async function showPopup() {
    try {
        const { id } = await chrome.windows.getLastFocused();
        await chrome.windows.update(id, { focused: true });
        await chrome.action.openPopup();
    } catch {
        await chrome.runtime.openOptionsPage();
    }
}

async function initialize() {
    await extensionStorage.protect();
    if (compatible()) await recover().catch(() => undefined);
    await stampAttempts();
    settings = normalizeSettings(await extensionStorage.loadSettings());
    await client.load();
    if (!client.paired) {
        status = "Not connected";
        settings = defaultSettings();
        await extensionStorage.clearAttemptedJobs();
        await forgetAll();
    } else if (settings.paused || settings.blocked) {
        status = settings.blocked ? "Blocked" : "Paused";
        if (settings.blocked) await forgetAll();
        else await release();
    }
    await chrome.alarms.create(POLL_ALARM, { periodInMinutes: 0.5 });
}

async function wake() {
    await ensureInitialized();
    if (resuming) return;
    if (!compatible()) {
        status = "Browser tab control is unavailable";
        await reportState(false).catch(() => undefined);
        await updateAction();
        return;
    }
    if (client.paired && (settings.paused || settings.blocked)) {
        await reportState(false).catch(() => undefined);
        await updateAction();
        return;
    }
    if (!client.paired || polling || active) {
        await updateAction();
        return;
    }

    polling = pollOnce();
    try {
        await polling;
    } finally {
        polling = null;
        if (nextWakeDelay !== null) {
            const delay = nextWakeDelay;
            nextWakeDelay = null;
            scheduleWake(delay);
        }
    }
}

async function pollOnce() {
    pollController = new AbortController();
    try {
        if (!await checkAccess()) {
            status = NO_ACCESS;
            return;
        }
        await reportState(true);
        if (settings.paused || settings.blocked || pollController.signal.aborted) {
            return;
        }
        status = "Connected";
        const job = await client.claim(pollController.signal);
        if (settings.paused || settings.blocked || pollController.signal.aborted) return;
        failedPolls = 0;
        if (job) {
            framing?.abort();
            await handleJob(job);
        }
        nextWakeDelay = 0;
    } catch (error) {
        if (error?.name === "AbortError" || pollController.signal.aborted) {
            return;
        }
        if (error instanceof ConnectorError && error.code === "removed") {
            status = error.message;
            settings = defaultSettings();
            await extensionStorage.saveSettings(settings);
            reportedEnabled = null;
            await extensionStorage.clearAttemptedJobs();
            await forgetAll();
        } else {
            status = "Cannot reach the server. Trying again.";
            nextWakeDelay = failedPolls++ === 0 ? 0 : RETRY_MS;
        }
    } finally {
        pollController = null;
        await updateAction();
    }
}

// A person can take this browser's access to its server away in the browser's own settings. Only they can give it back.
async function checkAccess() {
    const origins = client.paired ? permissionOrigins(client.credential.origin) : [];
    needsAccess = client.paired && await chrome.permissions?.contains({ origins }) === false;
    return !needsAccess;
}

async function handleJob(job) {
    if (!validBrowserJob(job)) {
        await refuse(job, "This browser accepts browser jobs only from an attended, private conversation.");
        return;
    }

    const controller = new AbortController();
    const finished = deferred();
    active = {
        job,
        controller,
        finished,
        stopReason: null,
        failure: null,
        terminal: false,
        renewed: Date.now(),
        decision: null,
        notificationId: null,
    };
    let heartbeat = Promise.resolve();
    let attempted = false;
    let executed = false;
    let settled = null;
    let shown = null;
    let asked = false;
    try {
        heartbeat = keepAlive(job, controller);
        let current = freshClaim(job);
        if (!mayRun(settings, job.request)) {
            // A request the server has taken back is not put to the person.
            if (!await keepClaim(job, controller)) return;
            asked = true;
            const allowed = await ask(job.request);
            if (!allowed) {
                await refuse(job, "The person did not allow this browser request.");
                return;
            }
            settings = approve(settings, job.request);
            await extensionStorage.saveSettings(settings);
            current = false;
        }

        if (settings.paused || settings.blocked || !mayRun(settings, job.request)) {
            controller.abort();
            await release();
            return;
        }
        if (!current && !await keepClaim(job, controller)) {
            if (asked) noteExpired(job.request);
            return;
        }
        if (settings.paused || settings.blocked || !mayRun(settings, job.request)) {
            controller.abort();
            return;
        }

        // Record the job before any page action. If the worker or browser stops before delivery,
        // a later claim of the same job fails closed instead of replaying input.
        if (!await markAttempted(job)) {
            await refuse(job, "The browser stopped while this request was running. Read the tab before trying again.");
            return;
        }
        attempted = true;
        status = `${botName(job.request)} is controlling this browser`;
        await updateAction();
        const result = await execute({ ...job.request, origin: client.credential.origin }, controller.signal);
        executed = true;
        if (!active?.terminal) {
            const picture = typeof result?.picture === "string" ? result.picture : null;
            const answer = picture ? { ...result, picture: undefined } : result;
            settled = await deliverResult(job, answer, false, picture);
            if (settled.state === "delivered") shown = answer;
        }
    } catch (error) {
        if (error instanceof ConnectorError && error.code === "removed") {
            throw error;
        }
        if (error?.name === "AbortError" && active?.failure) {
            throw active.failure;
        }
        if (!active?.terminal) {
            if (executed) {
                // Input may already have run. Never replace its result with a synthetic error.
                settled ??= { state: "ambiguous" };
            } else if (error?.name === "AbortError" && active?.stopReason) {
                settled = await deliverResult(job, { error: active.stopReason, reason: "paused" }, true, null);
            } else if (error?.name !== "AbortError") {
                settled = await deliverResult(job, { error: visibleError(error) }, true, null);
            }
        }
    } finally {
        controller.abort();
        await heartbeat.catch(() => undefined);
        try {
            const clearMarker = active?.terminal === true
                || settled?.state === "delivered" || settled?.state === "terminal";
            if (attempted && clearMarker) {
                await finishAttempt(job).catch(() => undefined);
            }
            if (active?.notificationId) {
                await chrome.notifications?.clear?.(active.notificationId).catch(() => undefined);
            }
        } finally {
            active = null;
            if (!settings.paused && !settings.blocked) status = "Connected";
            await updateAction().catch(() => undefined);
            finished.resolve();
        }
    }
    if (shown && job.request.frame === true) void sendFrame(job, shown);
}

// Runs beside the next claim and gives way to the job it brings.
async function sendFrame(job, result) {
    if (settings.paused || settings.blocked) return;
    const controller = new AbortController();
    framing = controller;
    const { signal } = controller;
    try {
        await delay(FRAME_DELAY_MS, signal);
        const picture = await frame({ ...job.request, origin: client.credential.origin }, result, signal);
        if (picture && !signal.aborted) await client.sendFrame(job, picture, signal);
    } catch {
        // The person's chat goes on without this picture.
    } finally {
        if (framing === controller) framing = null;
    }
}

// The claim was the server's permission, given after the same checks as a heartbeat. Ask again only when it may be
// old: the person took time to answer, or this browser slept with the reply. A clock that is off asks again too.
function freshClaim(job) {
    const left = Date.parse(job.leaseExpiresAt) - Date.now();
    return left >= FRESH_CLAIM_MS[0] && left <= FRESH_CLAIM_MS[1];
}

async function deliverResult(job, result, isError, picture) {
    for (let attempt = 1; attempt <= RESULT_ATTEMPTS; attempt++) {
        let outcome;
        try {
            // Withdrawal also fences a retry scheduled before the person pressed Stop.
            // Only a progress acknowledgement may cross that boundary.
            if (active?.terminal) return { state: "terminal" };
            if (active?.controller.signal.aborted) {
                if (!active.stopReason) return { state: "ambiguous" };
                const stopped = job.request.action === "pilot" && Number.isInteger(result?.ran)
                    ? { ran: result.ran, stop: "refused", reason: "paused" }
                    : doneBeforeStop(job.request, result) ?? { reason: "paused", error: active.stopReason };
                outcome = await client.resultOutcome(job, stopped, "error" in stopped, null);
            } else {
                outcome = await client.resultOutcome(job, result, isError, picture, active?.controller.signal);
            }
        } catch (error) {
            if (error instanceof ConnectorError && error.code === "removed") {
                throw error;
            }
            if (error instanceof ConnectorError && error.code === "changed") {
                return { state: "ambiguous" };
            }
            if (attempt < RESULT_ATTEMPTS) {
                await pause(RESULT_RETRY_MS);
                continue;
            }
            return { state: "ambiguous" };
        }
        if (outcome.state === "retryable" && attempt < RESULT_ATTEMPTS) {
            await pause(RESULT_RETRY_MS);
            continue;
        }
        return outcome.state === "retryable" ? { state: "ambiguous", status: outcome.status } : outcome;
    }
    return { state: "ambiguous" };
}

function pause(milliseconds) {
    return new Promise(resolve => setTimeout(resolve, milliseconds));
}

async function markAttempted(job) {
    const now = Date.now();
    const jobs = (await extensionStorage.loadAttemptedJobs()).filter(item => !(now - item?.at > ATTEMPT_KEPT_MS));
    if (jobs.some(item => item?.id === job.id)) {
        return false;
    }
    // Never evict an ambiguous attempt. A restarted worker or lost reply could otherwise replay input.
    if (jobs.length >= MAX_ATTEMPTED_JOBS) {
        throw new Error("Too many interrupted jobs. Try again tomorrow, or disconnect and pair this browser again.");
    }
    await extensionStorage.saveAttemptedJobs([...jobs, { id: job.id, at: now }]);
    return true;
}

// Earlier versions kept no time.
async function stampAttempts() {
    const jobs = await extensionStorage.loadAttemptedJobs();
    if (jobs.every(item => item?.at)) return;
    await extensionStorage.saveAttemptedJobs(jobs.map(item => ({ at: Date.now(), ...item })));
}

async function finishAttempt(job) {
    const jobs = await extensionStorage.loadAttemptedJobs();
    const next = jobs.filter(item => item?.id !== job.id);
    if (next.length === jobs.length) {
        return;
    }
    if (next.length === 0) {
        await extensionStorage.clearAttemptedJobs();
    } else {
        await extensionStorage.saveAttemptedJobs(next);
    }
}

async function ask(request) {
    status = `${botName(request)} requests browser access`;
    notice = null;
    active.notificationId = `${NOTIFICATION}${active.job.id}`;
    const decision = { ...deferred(), nonce: crypto.randomUUID(), jobId: active.job.id };
    active.decision = decision;
    await updateAction();
    await chrome.notifications?.create?.(active.notificationId, {
        type: "basic",
        iconUrl: "icon128.png",
        title: "Browser access requested",
        message: `${botName(request)} asks to control shared tabs. Open DroverHand Browser to allow or deny it.`,
        priority: 2,
        requireInteraction: true,
    }).catch(() => undefined);
    try {
        return await waitForDecision(decision, active.controller.signal);
    } catch (error) {
        // Without a reason the server took the request back, or it was lost with the connection.
        if (!active.stopReason) noteExpired(request);
        throw error;
    }
}

function noteExpired(request) {
    notice = `The request from ${botName(request)} expired. Ask the bot to try again.`;
}

// Tells the server that this browser still has the job. False when the job is over, and then nothing of it goes on.
async function keepClaim(job, controller) {
    if (await renewClaim(job, controller.signal)) return true;
    controller.abort();
    await release();
    return false;
}

// An answer that got lost is asked for again as long as the server still keeps the job for this browser.
async function renewClaim(job, signal) {
    const current = active;
    for (;;) {
        const asked = Date.now();
        let failure;
        try {
            const outcome = await client.heartbeatOutcome(
                job, AbortSignal.any([signal, AbortSignal.timeout(HEARTBEAT_ANSWER_MS)]));
            if (outcome.state === "continue") {
                current.renewed = asked;
                return true;
            }
            if (outcome.state === "cancelled" || outcome.state === "terminal") {
                current.terminal = true;
                return false;
            }
            failure = new ConnectorError(`The server refused this browser job heartbeat (${outcome.status}).`, "network");
            failure.final = outcome.state === "failed";
        } catch (error) {
            if (signal.aborted || error instanceof ConnectorError && error.code !== "network") throw error;
            failure = error;
        }
        if (failure.final || Date.now() + RETRY_MS >= current.renewed + LEASE_MS) {
            current.failure = failure;
            return false;
        }
        await delay(RETRY_MS, signal);
    }
}

async function keepAlive(job, controller) {
    try {
        do {
            await delay(HEARTBEAT_MS, controller.signal);
        } while (await keepClaim(job, controller));
    } catch (error) {
        if (error?.name !== "AbortError") {
            if (active?.job.id === job.id) {
                active.failure = error;
            }
            controller.abort();
            await release();
        }
    }
}

async function refuse(job, sentence) {
    try {
        return await client.result(job, { error: sentence }, true);
    } catch {
        return false;
    }
}

function stopAccess(reason, block = false) {
    // Cancel locally at once. Resume also waits for debugger teardown and withdrawal of outstanding jobs.
    withdrawing = withdraw(reason, block);
    return withdrawing;
}

async function withdraw(reason, block) {
    settings = block ? { ...defaultSettings(), paused: true, blocked: true } : { ...settings, paused: true };
    const current = active;
    if (current) {
        current.stopReason = reason;
        current.decision?.resolve(false);
        current.decision = null;
        current.controller.abort();
    }
    framing?.abort();
    pollController?.abort();
    clearTimeout(retryTimer);
    nextWakeDelay = null;
    status = "Stopping";
    await extensionStorage.saveSettings(settings);
    const locallyStopped = block ? forgetAll() : release();
    // The server ends unfinished browser jobs when browserEnabled becomes false.
    // Give the active job a bounded chance to deliver its confirmed result first.
    if (current) await waitForSettlement(current);
    const withdrawn = reportState(false).catch(() => undefined);
    await Promise.all([locallyStopped, withdrawn]);
    status = settings.blocked ? "Blocked" : "Paused";
    await updateAction();
    await withdrawn;
}

async function waitForSettlement(current) {
    let timer;
    try {
        await Promise.race([
            current.finished.promise,
            new Promise(resolve => { timer = setTimeout(resolve, WITHDRAW_GRACE_MS); }),
        ]);
    } finally {
        clearTimeout(timer);
    }
}

async function resumeAccess() {
    if (!compatible()) throw new Error("This browser does not expose tab control to add-ons.");
    const stopped = withdrawing;
    const checkStop = () => {
        if (stopped !== withdrawing) throw new Error("Browser access changed while it was resuming.");
    };
    await stopped;
    checkStop();
    if (!client.paired) throw new Error("Pair this browser again to resume access.");
    if (!await checkAccess()) throw new Error(NO_ACCESS);
    // An offline pause has to withdraw old jobs before this browser can start polling again.
    await reportState(false);
    checkStop();
    try {
        await reportState(true);
        checkStop();
        const resumed = { ...settings, paused: false, blocked: false };
        await extensionStorage.saveSettings(resumed);
        checkStop();
        settings = resumed;
    } catch (error) {
        // The server may have applied a change even if its reply never reached us.
        if (stopped === withdrawing) await reportState(false).catch(() => undefined);
        throw error;
    }
    status = "Connected";
    requestWake(0);
}

async function handlePopup(message) {
    if (!message || typeof message.type !== "string") {
        throw new Error("The popup message was invalid.");
    }
    if (message.type === "state") {
        const state = publicState();
        if (notice) {
            notice = null;
            await updateAction();
        }
        return { ok: true, state };
    }
    if (message.type === "pair") {
        if (!compatible()) {
            throw new Error("This browser does not expose tab control to add-ons.");
        }
        if (client.paired) {
            throw new Error("This browser is already paired.");
        }
        await extensionStorage.clearAttemptedJobs();
        await forgetAll();
        const credential = await client.pair({
            origin: message.origin,
            code: String(message.code ?? ""),
            name: String(message.name ?? ""),
            version: chrome.runtime.getManifest().version,
        });
        settings = defaultSettings();
        await extensionStorage.saveSettings(settings);
        reportedEnabled = null;
        // Pairing has already succeeded. A deployment between pair and state must not lose server access.
        status = "Connecting";
        requestWake(0);
        return { ok: true, state: publicState(), credential };
    }
    if (message.type === "mode") {
        if (resuming) throw new Error("Wait for browser access to resume, then change its mode.");
        if (!client.paired || settings.blocked) throw new Error("Resume browser access before changing its mode.");
        const mode = message.mode === "auto" ? "auto" : "ask";
        if (settings.mode === "auto" && mode === "ask" && active) {
            active.stopReason = "The person changed browser access to ask first.";
            active.decision?.resolve(false);
            active.decision = null;
            active.controller.abort();
            await release();
        }
        settings = { ...settings, mode, approvals: [] };
        await extensionStorage.saveSettings(settings);
        return { ok: true, state: publicState() };
    }
    if (message.type === "pause") {
        await stopAccess("The person paused browser access.");
        return { ok: true, state: publicState() };
    }
    if (message.type === "resume") {
        if (resuming) throw new Error("Browser access is already resuming.");
        resuming = true;
        try {
            await resumeAccess();
            return { ok: true, state: publicState() };
        } finally {
            resuming = false;
        }
    }
    if (message.type === "block") {
        await stopAccess("The person blocked browser access.", true);
        return { ok: true, state: publicState() };
    }
    if (message.type === "decide") {
        if (!decisionMatches(active?.decision, message)) {
            throw new Error("There is no browser request waiting for an answer.");
        }
        const decision = active.decision;
        active.decision = null;
        decision.resolve(message.allow === true);
        return { ok: true, state: publicState() };
    }
    if (message.type === "share") {
        if (!client.paired || settings.paused || settings.blocked) {
            throw new Error("Connect and allow access before sharing a tab.");
        }
        await share(Number(message.tabId), client.credential.origin);
        return { ok: true, state: publicState() };
    }
    if (message.type === "disconnect") {
        await stopAccess("The person disconnected this browser.");
        const origin = client.credential?.origin;
        const removed = await client.disconnect().then(() => true, () => false);
        await extensionStorage.clearAttemptedJobs();
        await forgetAll();
        await extensionStorage.clearSettings();
        notice = null;
        settings = defaultSettings();
        status = "Not connected";
        await updateAction();
        return { ok: true, state: publicState(), origin, removed };
    }
    throw new Error("The popup message was not recognized.");
}

function publicState() {
    const credential = client.credential;
    return {
        paired: client.paired,
        compatible: compatible(),
        credential,
        mode: settings.mode,
        paused: settings.paused,
        resuming,
        blocked: settings.blocked,
        needsAccess: client.paired && needsAccess,
        notice,
        status,
        pending: active?.decision ? {
            bot: botName(active.job.request),
            action: String(active.job.request.action ?? "use this browser").slice(0, 80),
            jobId: active.decision.jobId,
            nonce: active.decision.nonce,
        } : null,
        controlling: Boolean(active && !active.decision),
    };
}

async function updateAction() {
    if (!chrome.action) {
        return;
    }
    const waiting = Boolean(active?.decision);
    const unseen = notice || client.paired && needsAccess;
    await chrome.action.setBadgeText?.({
        text: waiting ? "1" : active ? "ON" : settings.blocked ? "×" : settings.paused ? "Ⅱ" : unseen ? "!" : "",
    });
    await chrome.action.setBadgeBackgroundColor?.({ color: waiting || unseen ? "#F5B84B" : active ? "#43B581" : "#936DFF" });
    await chrome.action.setTitle?.({ title: `DroverHand Browser: ${notice ?? status}` });
}

function botName(request) {
    const name = typeof request?.bot === "string"
        ? request.bot.replace(/[\u0000-\u001f\u007f]/gu, " ").replace(/\s+/gu, " ").trim()
        : "";
    return name.slice(0, 80) || "A bot";
}

function isPopup(sender) {
    return sender.id === chrome.runtime.id && sender.url === POPUP_URL;
}

function compatible() {
    return Boolean(chrome.tabs && (supportsDebugger() || typeof chrome.scripting?.executeScript === "function"));
}

function scheduleWake(milliseconds) {
    clearTimeout(retryTimer);
    retryTimer = setTimeout(() => void wake(), milliseconds);
}

function requestWake(milliseconds) {
    if (polling) {
        nextWakeDelay = nextWakeDelay === null ? milliseconds : Math.min(nextWakeDelay, milliseconds);
    } else {
        scheduleWake(milliseconds);
    }
}

function delay(milliseconds, signal) {
    return new Promise((resolve, reject) => {
        const timeout = setTimeout(resolve, milliseconds);
        signal.addEventListener("abort", () => {
            clearTimeout(timeout);
            reject(new DOMException("Stopped", "AbortError"));
        }, { once: true });
    });
}

function reportState(enabled) {
    const before = stateReporting.catch(() => undefined);
    stateReporting = before.then(async () => {
        if (reportedEnabled === enabled || !client.paired) {
            return;
        }
        // A dropped response can hide a successful state change. Retry even if the next request reverses it.
        reportedEnabled = null;
        await client.sendState(enabled);
        reportedEnabled = enabled;
    });
    return stateReporting;
}

function deferred() {
    let resolve;
    const promise = new Promise((done) => { resolve = done; });
    return { promise, resolve };
}

function visibleError(error) {
    return typeof error?.message === "string" && error.message ? error.message : "The browser request failed.";
}
