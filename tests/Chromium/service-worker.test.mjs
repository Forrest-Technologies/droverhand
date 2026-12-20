import assert from "node:assert/strict";
import test from "node:test";
import { randomUUID } from "node:crypto";

function fakeChrome() {
    const stored = {};
    const listeners = { message: [] };
    const chrome = {
        runtime: {
            id: "extension-id",
            getURL: value => `chrome-extension://extension-id/${value}`,
            getManifest: () => ({ version: "1.0.7" }),
            onInstalled: { addListener: () => undefined },
            onStartup: { addListener: () => undefined },
            onMessage: { addListener: listener => listeners.message.push(listener) },
        },
        alarms: {
            create: async () => undefined,
            onAlarm: { addListener: () => undefined },
        },
        storage: {
            local: {
                setAccessLevel: async () => undefined,
                get: async key => {
                    const keys = Array.isArray(key) ? key : [key];
                    return Object.fromEntries(keys.filter(name => name in stored)
                        .map(name => [name, structuredClone(stored[name])]));
                },
                set: async value => {
                    for (const [name, item] of Object.entries(value)) stored[name] = structuredClone(item);
                },
                remove: async key => { delete stored[key]; },
            },
        },
        tabs: {
            onRemoved: { addListener: () => undefined },
            onUpdated: { addListener: () => undefined },
            get: async id => ({ id, url: "https://example.test/", title: "Example" }),
        },
        scripting: { executeScript: async () => [] },
    };
    return {
        chrome,
        stored,
        async popup(message) {
            return await new Promise((resolve, reject) => {
                const timer = setTimeout(() => reject(new Error(`Popup message timed out: ${message.type}`)), 3000);
                const sendResponse = value => {
                    clearTimeout(timer);
                    resolve(value);
                };
                const listener = listeners.message[0];
                if (!listener) {
                    clearTimeout(timer);
                    reject(new Error("The service worker registered no message listener."));
                    return;
                }
                listener(message, { id: chrome.runtime.id, url: "chrome-extension://extension-id/popup.html" }, sendResponse);
            });
        },
    };
}

function pythonServer() {
    let nextStamp = 1;
    let currentStamp = 0;
    let previousStamp = null;
    let refreshConfirmed = false;
    let sequence = 0;
    const refreshTokens = new Map();
    const accessTokens = new Map();
    const requests = [];
    const jobs = [];
    const waiters = [];
    const completed = new Map();

    const issue = stamp => {
        sequence += 1;
        const accessToken = `A${stamp}-${sequence}`;
        const refreshToken = `R${stamp}-${sequence}`;
        accessTokens.set(accessToken, stamp);
        refreshTokens.set(refreshToken, stamp);
        return { accessToken, refreshToken, expiresIn: 600 };
    };
    const response = (value, status = 200) => new Response(JSON.stringify(value), {
        status, headers: { "content-type": "application/json" },
    });
    const empty = status => new Response(null, { status });
    const tokens = stamp => ({
        tokenType: "Bearer", ...issue(stamp), connectorId: "c1", connectorName: "Browser",
        accountName: "Person", spaceName: "Space",
    });
    const authorized = headers => {
        const value = headers?.authorization ?? headers?.Authorization;
        if (typeof value !== "string" || !value.startsWith("Bearer ")) return false;
        const stamp = accessTokens.get(value.slice(7));
        if (stamp === undefined || stamp !== currentStamp) return false;
        if (!refreshConfirmed) refreshConfirmed = true;
        return true;
    };
    const wakeClaim = () => {
        while (jobs.length > 0 && waiters.length > 0) {
            waiters.shift().resolve(response(jobs.shift()));
        }
    };
    const longPoll = signal => new Promise((resolve, reject) => {
        const waiter = { resolve, reject };
        const abort = () => {
            const at = waiters.indexOf(waiter);
            if (at >= 0) waiters.splice(at, 1);
            reject(new DOMException("Aborted", "AbortError"));
        };
        if (signal?.aborted) {
            abort();
            return;
        }
        signal?.addEventListener("abort", abort, { once: true });
        waiter.resolve = value => {
            signal?.removeEventListener("abort", abort);
            resolve(value);
        };
        waiters.push(waiter);
    });
    const fixture = {
        requests,
        async fetch(input, options = {}) {
            const url = new URL(String(input));
            const path = url.pathname;
            const body = options.body ? JSON.parse(options.body) : null;
            const headers = options.headers ?? {};
            requests.push({ method: options.method ?? "GET", path, body, headers });
            if (path === "/api/connector/pair") {
                assert.equal(options.credentials, "omit");
                assert.equal(options.redirect, "error");
                assert.deepEqual(body, { code: "ABCD-EFGH-JKLM", name: "Browser", platform: "browser", version: "1.0.7" });
                currentStamp = nextStamp++;
                previousStamp = null;
                refreshConfirmed = false;
                return response(tokens(currentStamp));
            }
            if (path === "/api/connector/refresh") {
                const stamp = refreshTokens.get(body?.refreshToken);
                if (stamp === undefined) return empty(401);
                let target;
                if (currentStamp === stamp) {
                    previousStamp = currentStamp;
                    currentStamp = nextStamp++;
                    refreshConfirmed = false;
                    target = currentStamp;
                } else if (previousStamp === stamp && !refreshConfirmed) {
                    target = currentStamp;
                } else {
                    currentStamp = nextStamp++;
                    previousStamp = null;
                    refreshConfirmed = true;
                    return empty(401);
                }
                return response({ ...tokens(target), tokenType: "Bearer" });
            }
            if (!authorized(headers)) return empty(401);
            if (path === "/api/connector/state" && options.method === "PUT") {
                assert.deepEqual(Object.keys(body).sort(), [
                    "agents", "allowRoutines", "allowShared", "browserEnabled", "folders", "screen", "version",
                ]);
                fixture.enabled = body.browserEnabled;
                return empty(204);
            }
            if (path === "/api/connector/jobs/claim" && options.method === "POST") {
                if (jobs.length > 0) return response(jobs.shift());
                return await longPoll(options.signal);
            }
            const heartbeat = /^\/api\/connector\/jobs\/([^/]+)\/heartbeat$/u.exec(path);
            if (heartbeat && options.method === "POST") {
                assert.equal(typeof body.claimId, "string");
                return response({ cancel: false });
            }
            const result = /^\/api\/connector\/jobs\/([^/]+)\/result$/u.exec(path);
            if (result && options.method === "POST") {
                assert.deepEqual(Object.keys(body).sort(), ["claimId", "isError", "picture", "result"]);
                const settle = completed.get(result[1]);
                completed.delete(result[1]);
                if (settle) settle(body);
                return empty(204);
            }
            if (path === "/api/connector" && options.method === "DELETE") return empty(204);
            return empty(404);
        },
        expireAccessTokens() {
            accessTokens.clear();
        },
        run(request, { id = randomUUID(), unattended = false, shared = false } = {}) {
            const job = {
                id, claimId: randomUUID(), kind: "browser", request, unattended, shared,
                leaseExpiresAt: new Date(Date.now() + 45_000).toISOString(),
            };
            const answer = new Promise((resolve, reject) => {
                const timer = setTimeout(() => reject(new Error(`Job ${request.action} did not finish`)), 3000);
                completed.set(id, body => {
                    clearTimeout(timer);
                    resolve({ id, job, ...body });
                });
            });
            jobs.push(job);
            wakeClaim();
            return answer;
        },
    };
    return fixture;
}

const waitUntil = async (predicate, timeout = 3000) => {
    const until = Date.now() + timeout;
    do {
        if (await predicate()) return;
        await new Promise(resolve => setTimeout(resolve, 10));
    } while (Date.now() < until);
    throw new Error("The condition was not met in time.");
};

test("the service worker pairs, asks consent, refuses restricted jobs, fails closed on replay and stops", async () => {
    const browser = fakeChrome();
    const server = pythonServer();
    globalThis.chrome = browser.chrome;
    globalThis.fetch = server.fetch;
    try {
        await import(`../../src/Drover.Chromium/service-worker.js?worker=${Date.now()}`);
        assert.deepEqual((await browser.popup({ type: "state" })).state.paired, false);
        const paired = await browser.popup({
            type: "pair", origin: "https://drover.test", name: "Browser", code: "ABCD-EFGH-JKLM",
        });
        assert.equal(paired.ok, true);
        await waitUntil(() => server.enabled === true);
        const pairRequest = server.requests.find(item => item.path === "/api/connector/pair");
        assert.equal(pairRequest.body.platform, "browser");
        assert.equal(browser.stored.connectorCredential.origin, "https://drover.test");
        assert.equal(browser.stored.connectorCredential.refreshToken.startsWith("R"), true);

        const unauthorized = await server.run({
            bot: "Sample bot", botId: "bot-1", conversation: "thread-1", run: "run-1", action: "tabs",
        }, { unattended: true });
        assert.equal(unauthorized.isError, true);
        assert.match(unauthorized.result.error, /attended, private conversation/u);

        const first = server.run({
            bot: "Sample bot", botId: "bot-1", conversation: "thread-1", run: "run-1", action: "tabs",
        });
        await waitUntil(async () => (await browser.popup({ type: "state" })).state.pending?.bot === "Sample bot");
        let state = (await browser.popup({ type: "state" })).state;
        assert.equal(state.pending.action, "tabs");
        const decided = await browser.popup({
            type: "decide", allow: true, jobId: state.pending.jobId, nonce: state.pending.nonce,
        });
        assert.equal(decided.ok, true);
        const allowed = await first;
        assert.equal(allowed.isError, false);
        assert.deepEqual(allowed.result.tabs, []);
        assert.equal(browser.stored.browserSettings.mode, "ask");
        assert.equal(browser.stored.browserSettings.approvals.length, 1);
        assert.equal(browser.stored.browserSettings.approvals[0].key, "bot-1:thread-1");
        await waitUntil(() => browser.stored.attemptedJobs === undefined);
        assert.equal(browser.stored.attemptedJobs, undefined, "a delivered job leaves no replay marker");

        const second = await server.run({
            bot: "Sample bot", botId: "bot-1", conversation: "thread-1", run: "run-2", action: "tabs",
        });
        assert.deepEqual(second.result.tabs, []);
        assert.equal(browser.stored.browserSettings.approvals.length, 1);

        const shared = await server.run({
            bot: "Sample bot", botId: "bot-2", conversation: "thread-2", run: "run-3", action: "tabs",
        }, { shared: true });
        assert.equal(shared.isError, true);
        assert.match(shared.result.error, /attended, private conversation/u);

        const missingIdentity = await server.run({ bot: "Sample bot", action: "tabs" });
        assert.equal(missingIdentity.isError, true);
        assert.match(missingIdentity.result.error, /attended, private conversation/u);

        await waitUntil(async () => (await browser.popup({ type: "state" })).state.pending === null);

        browser.stored.attemptedJobs = [{ id: "job-replay", claimId: "old-claim" }];
        const replay = await server.run({
            bot: "Sample bot", botId: "bot-1", conversation: "thread-1", run: "run-4", action: "tabs",
        }, { id: "job-replay" });
        assert.equal(replay.isError, true);
        assert.match(replay.result.error, /stopped while this request was running/u);
        assert.equal(browser.stored.attemptedJobs.some(item => item.id === "job-replay"), true,
            "a replayed job id stays refused");

        const unresolved = Array.from({ length: 64 }, (_, index) => ({ id: `lost-${index}` }));
        browser.stored.attemptedJobs = structuredClone(unresolved);
        const full = await server.run({
            bot: "Sample bot", botId: "bot-1", conversation: "thread-1", run: "run-full", action: "tabs",
        });
        assert.equal(full.isError, true);
        assert.deepEqual(browser.stored.attemptedJobs, unresolved, "never evict an unconfirmed input");
        browser.stored.attemptedJobs = [];

        const pausedJob = server.run({
            bot: "Other bot", botId: "bot-2", conversation: "thread-2", run: "run-5", action: "tabs",
        });
        await waitUntil(async () => (await browser.popup({ type: "state" })).state.pending?.bot === "Other bot");
        const paused = await browser.popup({ type: "pause" });
        assert.equal(paused.ok, true);
        assert.equal(paused.state.paused, true);
        const stopped = await pausedJob;
        assert.equal(stopped.isError, true);
        await waitUntil(() => server.enabled === false);
        assert.equal(browser.stored.browserSettings.paused, true);

        const resumed = await browser.popup({ type: "resume" });
        assert.equal(resumed.ok, true);
        assert.equal(resumed.state.paused, false);
        await waitUntil(() => server.enabled === true);

        server.expireAccessTokens();
        const refreshed = await server.run({
            bot: "Sample bot", botId: "bot-1", conversation: "thread-1", run: "run-6", action: "tabs",
        });
        assert.equal(refreshed.isError, false);
        assert.deepEqual(refreshed.result.tabs, []);
        assert(server.requests.some(item => item.path === "/api/connector/refresh"));

        const disconnected = await browser.popup({ type: "disconnect" });
        assert.equal(disconnected.ok, true);
        assert.equal(disconnected.removed, true);
        assert.equal(disconnected.state.paired, false);
        assert.equal(browser.stored.connectorCredential, undefined);
        assert.equal(browser.stored.browserSettings, undefined);
        assert(server.requests.some(item => item.method === "DELETE" && item.path === "/api/connector"));
        await new Promise(resolve => setTimeout(resolve, 20));
    } finally {
        delete globalThis.chrome;
    }
});
