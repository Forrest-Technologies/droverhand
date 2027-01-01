import assert from "node:assert/strict";
import test from "node:test";
import { randomUUID } from "node:crypto";

// Some tests let the add-on's clock run faster. The tests themselves keep to this one.
const { setTimeout, clearTimeout } = globalThis;

function fakeChrome() {
    const stored = {};
    const listeners = { message: [] };
    const chrome = {
        runtime: {
            id: "extension-id",
            getURL: value => `chrome-extension://extension-id/${value}`,
            getManifest: () => ({ version: "1.0.11" }),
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
            get: async id => ({ id, url: "https://example.test/", title: "Example", active: true }),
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
    const resultPlans = new Map();
    const heartbeatPlans = new Map();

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
        withdrawn: new Set(),
        heartbeats(id) {
            return requests.filter(item => item.path === `/api/connector/jobs/${id}/heartbeat`).length;
        },
        async fetch(input, options = {}) {
            const url = new URL(String(input));
            const path = url.pathname;
            const body = options.body ? JSON.parse(options.body) : null;
            const headers = options.headers ?? {};
            requests.push({ method: options.method ?? "GET", path, body, headers });
            if (path === "/api/connector/pair") {
                assert.equal(options.credentials, "omit");
                assert.equal(options.redirect, "error");
                assert.deepEqual(body, { code: "ABCD-EFGH-JKLM", name: "Browser", platform: "browser", version: "1.0.11" });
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
                const plan = heartbeatPlans.get(heartbeat[1]) ?? [];
                const behavior = plan.length > 1 ? plan.shift() : plan[0];
                if (behavior === "throw") throw new TypeError("Failed to fetch");
                if (behavior && behavior !== 200) return empty(behavior);
                return response({ cancel: fixture.withdrawn.has(heartbeat[1]) });
            }
            const result = /^\/api\/connector\/jobs\/([^/]+)\/result$/u.exec(path);
            if (result && options.method === "POST") {
                assert.deepEqual(Object.keys(body).sort(), ["claimId", "isError", "picture", "result"]);
                const behavior = resultPlans.get(result[1])?.shift();
                if (behavior === "throw") {
                    throw new Error("The result connection was reset.");
                }
                if (typeof behavior === "number" && behavior !== 204) {
                    return empty(behavior);
                }
                const settle = completed.get(result[1]);
                completed.delete(result[1]);
                if (settle) settle(body);
                return empty(204);
            }
            const frame = /^\/api\/connector\/jobs\/([^/]+)\/frame$/u.exec(path);
            if (frame && options.method === "POST") {
                assert.deepEqual(Object.keys(body).sort(), ["claimId", "picture"]);
                return empty(fixture.frameStatus);
            }
            if (path === "/api/connector" && options.method === "DELETE") return empty(204);
            return empty(404);
        },
        frameStatus: 204,
        frames(id) {
            return requests.filter(item => item.path === `/api/connector/jobs/${id}/frame`);
        },
        expireAccessTokens() {
            accessTokens.clear();
        },
        planResult(id, behaviors) {
            resultPlans.set(id, [...behaviors]);
        },
        // The last one goes on for good.
        planHeartbeats(id, behaviors) {
            heartbeatPlans.set(id, [...behaviors]);
        },
        makeJob(request, { id = randomUUID(), unattended = false, shared = false, lease = 45_000 } = {}) {
            return {
                id, claimId: randomUUID(), kind: "browser", request, unattended, shared,
                leaseExpiresAt: new Date(Date.now() + lease).toISOString(),
            };
        },
        queue(request, options = {}) {
            const job = fixture.makeJob(request, options);
            jobs.push(job);
            wakeClaim();
            return job;
        },
        run(request, options = {}) {
            const job = fixture.makeJob(request, options);
            const answer = new Promise((resolve, reject) => {
                const timer = setTimeout(() => reject(new Error(`Job ${request.action} did not finish`)), 3000);
                completed.set(job.id, body => {
                    clearTimeout(timer);
                    resolve({ id: job.id, job, ...body });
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
    const until = performance.now() + timeout;
    do {
        if (await predicate()) return;
        await new Promise(resolve => setTimeout(resolve, 10));
    } while (performance.now() < until);
    throw new Error("The condition was not met in time.");
};

const nativeFetch = globalThis.fetch;
let workerSequence = 0;

async function connectedBrowser(prepare = () => undefined) {
    const browser = fakeChrome();
    prepare(browser);
    const server = pythonServer();
    globalThis.chrome = browser.chrome;
    globalThis.fetch = server.fetch;
    workerSequence += 1;
    await import(`../../src/Drover.Chromium/service-worker.js?worker=${Date.now()}-${workerSequence}`);
    const paired = await browser.popup({
        type: "pair", origin: "https://drover.test", name: "Browser", code: "ABCD-EFGH-JKLM",
    });
    assert.equal(paired.ok, true);
    await waitUntil(() => server.enabled === true);
    return { browser, server };
}

async function disconnect(browser) {
    const disconnected = await browser.popup({ type: "disconnect" });
    assert.equal(disconnected.ok, true);
}

async function cleanup(browser) {
    await browser.popup({ type: "disconnect" }).catch(() => undefined);
    delete globalThis.chrome;
    globalThis.fetch = nativeFetch;
}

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

test("a job just claimed runs without asking the server again", async () => {
    const { browser, server } = await connectedBrowser();
    try {
        assert.equal((await browser.popup({ type: "mode", mode: "auto" })).ok, true);
        const request = { bot: "Sample bot", botId: "bot-1", conversation: "thread-1", run: "run-1", action: "tabs" };
        const fresh = await server.run(request);
        assert.equal(fresh.isError, false);
        assert.equal(server.heartbeats(fresh.id), 0);

        // A reply that waited while the browser slept, and a clock far from the server's.
        for (const lease of [5_000, 600_000]) {
            const checked = await server.run(request, { lease });
            assert.equal(checked.isError, false);
            assert.equal(server.heartbeats(checked.id), 1, `a lease of ${lease} ms is checked`);
        }
    } finally {
        await cleanup(browser);
    }
});

test("a job withdrawn while its claim grew old or the person decided never runs", async () => {
    const { browser, server } = await connectedBrowser();
    try {
        const request = { bot: "Sample bot", botId: "bot-1", conversation: "thread-1", run: "run-1", action: "tabs" };
        const results = id => server.requests.filter(item => item.path === `/api/connector/jobs/${id}/result`).length;
        const pending = async () => (await browser.popup({ type: "state" })).state.pending;

        server.queue(request, { id: "job-asked" });
        await waitUntil(async () => (await pending())?.jobId === "job-asked");
        server.withdrawn.add("job-asked");
        const { nonce } = await pending();
        await browser.popup({ type: "decide", allow: true, jobId: "job-asked", nonce });
        await waitUntil(async () => server.heartbeats("job-asked") === 2 && !(await browser.popup({ type: "state" })).state.controlling);

        assert.equal((await browser.popup({ type: "mode", mode: "auto" })).ok, true);
        server.withdrawn.add("job-old");
        server.queue(request, { id: "job-old", lease: 1_000 });
        await waitUntil(async () => server.heartbeats("job-old") === 1 && !(await browser.popup({ type: "state" })).state.controlling);

        assert.deepEqual([results("job-asked"), results("job-old")], [0, 0]);
        assert.equal(browser.stored.attemptedJobs, undefined, "neither job was started");
    } finally {
        await cleanup(browser);
    }
});

test("pausing a running pilot delivers confirmed progress before withdrawing browser state", async () => {
    const { browser, server } = await connectedBrowser();
    try {
        assert.equal((await browser.popup({ type: "mode", mode: "auto" })).ok, true);
        assert.equal((await browser.popup({ type: "share", tabId: 1 })).ok, true);
        const jobId = "job-pause";
        const job = server.run({
            bot: "Sample bot", botId: "bot-1", conversation: "thread-1", run: "run-pause",
            action: "pilot", tab: 1, settleMs: 0,
            steps: [{ do: "wait", ms: 20 }, { do: "wait", ms: 2000 }],
        }, { id: jobId });
        await waitUntil(() => browser.stored.attemptedJobs?.some(item => item.id === jobId));
        await new Promise(resolve => setTimeout(resolve, 80));

        const paused = await browser.popup({ type: "pause" });
        assert.equal(paused.ok, true);
        const stopped = await job;
        assert.equal(stopped.isError, false);
        assert.equal(stopped.result.ran, 1);
        assert.equal(stopped.result.stop, "refused");
        assert.equal(stopped.result.reason, "paused");
        assert.equal(stopped.result.error, undefined);
        await waitUntil(() => browser.stored.attemptedJobs === undefined);
        await waitUntil(() => server.enabled === false);

        const resultIndex = server.requests.findIndex(item =>
            item.method === "POST" && item.path === `/api/connector/jobs/${jobId}/result`);
        const withdrawalIndex = server.requests.findIndex(item =>
            item.method === "PUT" && item.path === "/api/connector/state" && item.body?.browserEnabled === false);
        assert(resultIndex >= 0 && withdrawalIndex > resultIndex,
            "the paused result reached the server before browserEnabled was withdrawn");
    } finally {
        await cleanup(browser);
    }
});

test("pausing after an action was done reports it as done, without its page", async () => {
    const { browser, server } = await connectedBrowser();
    try {
        await browser.popup({ type: "mode", mode: "auto" });
        await browser.popup({ type: "share", tabId: 1 });
        const id = "job-pause-after-click";
        server.planResult(id, ["throw", 204]);
        const job = server.run({
            bot: "Sample bot", botId: "bot-1", conversation: "thread-1", run: "run-click",
            action: "activate", tab: 1,
        }, { id });
        const posts = () => server.requests.filter(item => item.path === `/api/connector/jobs/${id}/result`);
        await waitUntil(() => posts().length === 1);
        assert.equal(posts()[0].body.result.done, true);
        await browser.popup({ type: "pause" });
        const last = await job;
        assert.equal(last.isError, false);
        assert.deepEqual([last.result.done, last.result.reason], [true, "paused"]);
        assert.match(last.result.note, /Do not repeat/u);
        assert.deepEqual([last.result.error, last.result.page, last.picture], [undefined, undefined, null]);
    } finally {
        await cleanup(browser);
    }
});

test("a failed result POST retries the identical result and keeps the marker only while ambiguous", async () => {
    const { browser, server } = await connectedBrowser();
    try {
        assert.equal((await browser.popup({ type: "mode", mode: "auto" })).ok, true);
        const retryId = "job-retry";
        server.planResult(retryId, ["throw", 204]);
        const retried = await server.run({
            bot: "Sample bot", botId: "bot-1", conversation: "thread-1", run: "run-retry", action: "tabs",
        }, { id: retryId });
        assert.equal(retried.isError, false);
        assert.deepEqual(retried.result.tabs, []);
        const retryBodies = server.requests
            .filter(item => item.method === "POST" && item.path === `/api/connector/jobs/${retryId}/result`)
            .map(item => item.body);
        assert.equal(retryBodies.length, 2);
        assert.deepEqual(retryBodies[0], retryBodies[1]);
        assert.equal(retryBodies[0].isError, false);
        assert.deepEqual(retryBodies[0].result.tabs, []);
        await waitUntil(() => browser.stored.attemptedJobs === undefined);

        const ambiguousId = "job-ambiguous";
        server.planResult(ambiguousId, ["throw", "throw"]);
        server.queue({
            bot: "Sample bot", botId: "bot-1", conversation: "thread-1", run: "run-ambiguous", action: "tabs",
        }, { id: ambiguousId });
        const ambiguousPath = `/api/connector/jobs/${ambiguousId}/result`;
        await waitUntil(() => server.requests.filter(item =>
            item.method === "POST" && item.path === ambiguousPath).length === 2);
        await waitUntil(() => browser.stored.attemptedJobs?.some(item => item.id === ambiguousId));
        const ambiguousBodies = server.requests
            .filter(item => item.method === "POST" && item.path === ambiguousPath)
            .map(item => item.body);
        assert.equal(ambiguousBodies.length, 2);
        assert.deepEqual(ambiguousBodies[0], ambiguousBodies[1]);
        assert.equal(ambiguousBodies.every(body => body.isError === false && Array.isArray(body.result.tabs)), true,
            "a successful execution is never replaced by a synthetic error saying nothing ran");
        await new Promise(resolve => setTimeout(resolve, 150));
        assert.equal(server.requests.filter(item =>
            item.method === "POST" && item.path === ambiguousPath).length, 2);
        assert.equal(browser.stored.attemptedJobs.some(item => item.id === ambiguousId), true,
            "an ambiguous result keeps the replay marker");

        const next = await server.run({
            bot: "Sample bot", botId: "bot-1", conversation: "thread-1", run: "run-next", action: "tabs",
        }, { id: "job-after-ambiguous" });
        assert.equal(next.isError, false);
        await disconnect(browser);
        assert.equal(browser.stored.attemptedJobs, undefined);
    } finally {
        await cleanup(browser);
    }
});

test("terminal 410 results clear replay markers so cancelled jobs do not fill the limit", async () => {
    const { browser, server } = await connectedBrowser();
    try {
        assert.equal((await browser.popup({ type: "mode", mode: "auto" })).ok, true);
        const ids = Array.from({ length: 64 }, (_, index) => `cancelled-${index}`);
        for (const id of ids) {
            server.planResult(id, [410]);
            server.queue({
                bot: "Sample bot", botId: "bot-1", conversation: "thread-1", run: `run-${id}`, action: "tabs",
            }, { id });
        }
        const resultPath = id => `/api/connector/jobs/${id}/result`;
        await waitUntil(() => ids.every(id => server.requests.some(item =>
            item.method === "POST" && item.path === resultPath(id))), 10_000);
        await waitUntil(() => browser.stored.attemptedJobs === undefined);
        const results = server.requests.filter(item =>
            item.method === "POST" && ids.some(id => item.path === resultPath(id)));
        assert.equal(results.length, 64);
        assert.equal(results.every(item => item.body.isError === false && Array.isArray(item.body.result.tabs)), true);

        const final = await server.run({
            bot: "Sample bot", botId: "bot-1", conversation: "thread-1", run: "run-final", action: "tabs",
        }, { id: "job-after-cancelled" });
        assert.equal(final.isError, false);
        assert.deepEqual(final.result.tabs, []);
        await waitUntil(() => browser.stored.attemptedJobs === undefined);
    } finally {
        await cleanup(browser);
    }
});

test("withdrawal during retry drops tab contents and sends only the confirmed pilot prefix", async () => {
    const { browser, server } = await connectedBrowser();
    try {
        await browser.popup({ type: "mode", mode: "auto" });
        await browser.popup({ type: "share", tabId: 1 });
        const id = "job-stop-during-retry";
        server.planResult(id, ["throw", 204]);
        const job = server.run({
            bot: "Sample bot", botId: "bot-1", conversation: "thread-1", run: "run-stop",
            action: "pilot", tab: 1, settleMs: 0, steps: [{ do: "wait", ms: 10 }],
        }, { id });
        const posts = () => server.requests.filter(item => item.path === `/api/connector/jobs/${id}/result`);
        await waitUntil(() => posts().length === 1);
        const first = posts()[0].body.result;
        assert.equal(first.ran, 1);
        await browser.popup({ type: "pause" });
        const last = await job;
        assert.deepEqual(last.result, { ran: 1, stop: "refused", reason: "paused" });
        assert.equal(last.picture, null);
        assert.equal(posts().length, 2);
    } finally {
        await cleanup(browser);
    }
});

// The parts of the debugger that a read and a picture of a tab need.
function addDebugger(browser, options = {}) {
    const answers = {
        "Accessibility.getFullAXTree": () => ({ nodes: [{ role: { value: "button" }, name: { value: "Continue" }, backendDOMNodeId: 19 }] }),
        "DOMSnapshot.captureSnapshot": () => ({
            documents: [{ nodes: { shadowRootType: { index: [], value: [] }, nodeName: [], attributes: [], backendNodeId: [] } }], strings: [],
        }),
        "Runtime.callFunctionOn": () => ({ result: { value: options.secret === true } }),
        "Page.getLayoutMetrics": () => ({ cssVisualViewport: { clientWidth: 1920, clientHeight: 1080 } }),
        "Page.captureScreenshot": () => { options.captures = (options.captures ?? 0) + 1; return { data: "cGljdHVyZQ==" }; },
        "Page.getFrameTree": () => ({ frameTree: { frame: { id: "frame-1", loaderId: "document-1" } } }),
        "Page.createIsolatedWorld": () => ({ executionContextId: 99 }),
        "Runtime.evaluate": ({ expression }) => expression === "document.visibilityState" ? { result: { value: "visible" } } : {},
    };
    browser.chrome.debugger = {
        onDetach: { addListener: () => undefined },
        onEvent: { addListener: () => undefined },
        attach: async () => undefined,
        detach: async () => undefined,
        sendCommand: async (_, method, parameters) => answers[method]?.(parameters) ?? {},
    };
    return options;
}

const reading = { bot: "Sample bot", botId: "bot-1", conversation: "thread-1", run: "run-1", action: "read", tab: 1, frame: true };

async function readingBrowser(options) {
    const connected = await connectedBrowser(chrome => addDebugger(chrome, options));
    await connected.browser.popup({ type: "mode", mode: "auto" });
    assert.equal((await connected.browser.popup({ type: "share", tabId: 1 })).ok, true);
    return connected;
}

const quiet = () => new Promise(resolve => setTimeout(resolve, 400));

test("a picture for the chat follows the result, once, whatever the server says to it", async () => {
    const { browser, server } = await readingBrowser({});
    try {
        server.frameStatus = 500;
        const read = await server.run(reading, { id: "job-shown" });
        assert.equal(read.isError, false);
        assert.equal(read.picture, null, "the bot is not given the picture");
        await waitUntil(() => server.frames("job-shown").length === 1);
        assert.deepEqual(server.frames("job-shown")[0].body, { claimId: read.job.claimId, picture: "cGljdHVyZQ==" });
        const paths = server.requests.map(item => item.path);
        const claimed = paths.lastIndexOf("/api/connector/jobs/claim");
        assert(paths.indexOf("/api/connector/jobs/job-shown/result") < claimed);
        assert(claimed < paths.indexOf("/api/connector/jobs/job-shown/frame"), "the next job is asked for first");
        await quiet();
        assert.equal(server.frames("job-shown").length, 1);
        assert.equal((await browser.popup({ type: "state" })).state.paired, true);

        await server.run({ ...reading, frame: undefined }, { id: "job-unasked" });
        await server.run({ ...reading, tab: 1, action: "nonsense" }, { id: "job-failed" });
        await quiet();
        assert.deepEqual([server.frames("job-unasked"), server.frames("job-failed")], [[], []]);
    } finally {
        await cleanup(browser);
    }
});

test("a server that refuses the picture for the chat does not cost this browser its pairing", async () => {
    const { browser, server } = await readingBrowser({});
    try {
        server.frameStatus = 401;
        const refreshes = () => server.requests.filter(item => item.path === "/api/connector/refresh").length;
        const before = refreshes();
        await server.run(reading, { id: "job-unauthorized" });
        await waitUntil(() => server.frames("job-unauthorized").length === 1);
        await quiet();
        assert.equal(server.frames("job-unauthorized").length, 1);
        assert.equal(refreshes(), before);
        assert.equal((await browser.popup({ type: "state" })).state.paired, true);
        assert.equal((await server.run(reading, { id: "job-after" })).isError, false);
    } finally {
        await cleanup(browser);
    }
});

test("a picture for the chat gives way to a job that waits, and to a pause", async () => {
    const options = {};
    const { browser, server } = await readingBrowser(options);
    try {
        const first = server.run(reading, { id: "job-first" });
        const second = server.run(reading, { id: "job-second" });
        await Promise.all([first, second]);
        await waitUntil(() => server.frames("job-second").length === 1);
        assert.deepEqual(server.frames("job-first"), []);
        assert.equal(options.captures, 1);

        await server.run(reading, { id: "job-paused" });
        await browser.popup({ type: "pause" });
        await quiet();
        assert.deepEqual(server.frames("job-paused"), []);
        assert.equal(options.captures, 1);
    } finally {
        await cleanup(browser);
    }
});

test("a page with a protected field is never sent to the chat", async () => {
    const options = { secret: true };
    const { browser, server } = await readingBrowser(options);
    try {
        await server.run(reading, { id: "job-secret" });
        await quiet();
        assert.deepEqual([server.frames("job-secret"), options.captures], [[], undefined]);
    } finally {
        await cleanup(browser);
    }
});

// The add-on's own waits pass a hundred times faster, and its clock with them.
function hurry(t) {
    const start = Date.now();
    const now = Date.now;
    t.mock.method(globalThis, "setTimeout", (run, ms, ...more) => setTimeout(run, ms / 100, ...more));
    t.mock.method(Date, "now", () => start + (now() - start) * 100);
}

const asking = { bot: "Sample bot", botId: "bot-1", conversation: "thread-1", run: "run-1", action: "tabs" };
const stateOf = async browser => (await browser.popup({ type: "state" })).state;

test("a lost heartbeat costs neither the waiting request nor the shared tabs", async t => {
    const { browser, server } = await connectedBrowser();
    try {
        await browser.popup({ type: "share", tabId: 1 });
        hurry(t);
        server.planHeartbeats("job-blip", [502, "throw", 429, 200]);
        const job = server.run(asking, { id: "job-blip" });
        await waitUntil(() => server.heartbeats("job-blip") >= 5);
        const { pending } = await stateOf(browser);
        assert.equal(pending?.jobId, "job-blip");
        await browser.popup({ type: "decide", allow: true, jobId: pending.jobId, nonce: pending.nonce });
        const { isError, result } = await job;
        assert.deepEqual([isError, result.tabs.map(tab => tab.tab)], [false, [1]]);
    } finally {
        t.mock.restoreAll();
        await cleanup(browser);
    }
});

test("heartbeats that never arrive end the job when the server has given it up", async t => {
    const { browser, server } = await connectedBrowser();
    try {
        hurry(t);
        server.planHeartbeats("job-lost", [200, 503]);
        server.queue(asking, { id: "job-lost" });
        await waitUntil(async () => (await stateOf(browser)).pending);
        await waitUntil(async () => !(await stateOf(browser)).pending);
        const asked = server.heartbeats("job-lost");
        assert(asked >= 3 && asked <= 24, `${asked} heartbeats for one claim of 45 seconds`);
    } finally {
        t.mock.restoreAll();
        await cleanup(browser);
    }
});

test("a pause while a heartbeat is asked for again is still reported as a pause", async t => {
    const { browser, server } = await connectedBrowser();
    try {
        server.planHeartbeats("job-paused-blip", [502]);
        const job = server.run(asking, { id: "job-paused-blip" });
        await waitUntil(() => server.heartbeats("job-paused-blip") === 1);
        await browser.popup({ type: "pause" });
        assert.deepEqual((await job).result, { reason: "paused", error: "The person paused browser access." });
    } finally {
        await cleanup(browser);
    }
});

test("a request the server ended leaves a sentence until it was read or another request comes", async t => {
    const { browser, server } = await connectedBrowser();
    const badges = [];
    browser.chrome.action = { setBadgeText: async ({ text }) => badges.push(text) };
    try {
        hurry(t);
        for (const status of [404, 409, 410]) {
            const id = `job-gone-${status}`;
            server.planHeartbeats(id, [200, status]);
            server.queue(asking, { id });
            await waitUntil(() => badges.at(-1) === "!");
            assert.equal(server.heartbeats(id), 2, "a definite answer is not asked for again");
            const { notice, pending } = await stateOf(browser);
            assert.deepEqual([notice, pending], ["The request from Sample bot expired. Ask the bot to try again.", null]);
            assert.equal((await stateOf(browser)).notice, null);
            assert.equal(badges.at(-1), "");
        }

        server.planHeartbeats("job-unread", [200, 410]);
        server.queue(asking, { id: "job-unread" });
        await waitUntil(() => badges.at(-1) === "!");
        server.queue(asking, { id: "job-new" });
        await waitUntil(() => badges.at(-1) === "1");
        const { notice, pending } = await stateOf(browser);
        assert.deepEqual([notice, pending.jobId], [null, "job-new"]);

        // Allowed a moment too late.
        server.planHeartbeats("job-new", [410]);
        await browser.popup({ type: "decide", allow: true, jobId: pending.jobId, nonce: pending.nonce });
        await waitUntil(async () => (await stateOf(browser)).notice?.includes("expired"));

        server.queue({ ...asking, conversation: "thread-2" }, { id: "job-denied" });
        await waitUntil(() => badges.at(-1) === "1");
        await browser.popup({ type: "pause" });
        assert.equal((await stateOf(browser)).notice, null, "the person ended this one");
    } finally {
        t.mock.restoreAll();
        await cleanup(browser);
    }
});

test("disconnect clears an unread expired request from the toolbar and popup", async t => {
    const { browser, server } = await connectedBrowser();
    let badge, title;
    browser.chrome.action = {
        setBadgeText: async value => { badge = value.text; },
        setTitle: async value => { title = value.title; },
    };
    try {
        hurry(t);
        server.planHeartbeats("job-unread", [200, 410]);
        server.queue(asking, { id: "job-unread" });
        await waitUntil(() => badge === "!");
        await disconnect(browser);
        assert.deepEqual([badge, title, (await stateOf(browser)).notice],
            ["", "DroverHand Browser: Not connected", null]);
    } finally {
        t.mock.restoreAll();
        await cleanup(browser);
    }
});

test("a browser whose site access was taken away says so, stops asking the server and goes on once it is back", async () => {
    let granted = true;
    let added;
    const { browser, server } = await connectedBrowser(({ chrome }) => {
        chrome.permissions = {
            contains: async ({ origins }) => {
                assert.deepEqual(origins, ["https://drover.test/*"]);
                return granted;
            },
            onAdded: { addListener: listener => { added = listener; } },
        };
    });
    const requests = () => server.requests.length;
    try {
        assert.equal((await stateOf(browser)).needsAccess, false);
        granted = false;
        await browser.popup({ type: "pause" });
        const resumed = await browser.popup({ type: "resume" });
        assert.equal(resumed.ok, false);
        assert.match(resumed.error, /Choose Allow access/u);
        assert.equal((await stateOf(browser)).needsAccess, true);

        granted = true;
        added();
        await waitUntil(async () => !(await stateOf(browser)).needsAccess);
        assert.equal((await browser.popup({ type: "resume" })).ok, true);
        const claims = () => server.requests.filter(item => item.path.endsWith("/claim")).length;
        const claimed = claims();
        await waitUntil(() => claims() > claimed);

        granted = false;
        // The claim that waited comes back, and the next one is not sent.
        await server.run(asking, { unattended: true });
        await waitUntil(async () => (await stateOf(browser)).needsAccess);
        const { status } = await stateOf(browser);
        assert.match(status, /no longer has access to your DroverHand server/u);
        const before = requests();
        await new Promise(resolve => setTimeout(resolve, 100));
        assert.equal(requests(), before);

        granted = true;
        added();
        await waitUntil(async () => (await stateOf(browser)).status === "Connected");
        await server.run(asking, { unattended: true });
    } finally {
        granted = true;
        await cleanup(browser);
    }
});

test("a press on the notification opens the popup, or the page of the add-on where no popup can open", async () => {
    const opened = [];
    let popup = async () => opened.push("popup");
    let clicked;
    const { browser } = await connectedBrowser(({ chrome }) => {
        chrome.notifications = { onClicked: { addListener: listener => { clicked = listener; } } };
        chrome.action = { openPopup: () => popup() };
        chrome.runtime.openOptionsPage = async () => opened.push("page");
        chrome.windows = {
            getLastFocused: async () => ({ id: 5 }),
            update: async (id, details) => opened.push([id, details]),
        };
    });
    try {
        clicked("another-notification");
        clicked("drover-browser-job-1");
        await waitUntil(() => opened.length === 2);
        const shown = [5, { focused: true }];
        assert.deepEqual(opened, [shown, "popup"], "no popup opens while the window is minimized");
        for (const none of [async () => { throw new Error("Could not find an active browser window."); }, undefined]) {
            opened.length = 0;
            popup = none;
            clicked("drover-browser-job-1");
            await waitUntil(() => opened.length === 2);
            assert.deepEqual(opened, [shown, "page"]);
        }
    } finally {
        await cleanup(browser);
    }
});

test("interrupted jobs are forgotten after a day, and ones without a time from now on", async () => {
    const { browser, server } = await connectedBrowser();
    try {
        await browser.popup({ type: "mode", mode: "auto" });
        const hour = 60 * 60 * 1_000;
        const old = Array.from({ length: 64 }, (_, index) => ({ id: `old-${index}`, at: Date.now() - 25 * hour }));
        const recent = { id: "recent", at: Date.now() - 23 * hour };
        browser.stored.attemptedJobs = [...old.slice(1), recent];
        assert.equal((await server.run(asking, { id: "job-after-a-day" })).isError, false);
        await waitUntil(() => browser.stored.attemptedJobs?.length === 1);
        assert.deepEqual(browser.stored.attemptedJobs, [recent]);
        assert.equal((await server.run(asking, { id: "recent" })).isError, true, "a job of yesterday still runs only once");

        await browser.popup({ type: "pause" });
        browser.stored.attemptedJobs = [{ id: "unstamped" }, recent];
        const before = Date.now();
        await import(`../../src/Drover.Chromium/service-worker.js?worker=${Date.now()}-restarted`);
        await waitUntil(() => browser.stored.attemptedJobs[0].at >= before);
        assert.deepEqual(browser.stored.attemptedJobs.map(item => item.id), ["unstamped", "recent"]);
        assert.deepEqual(browser.stored.attemptedJobs[1], recent);
    } finally {
        await cleanup(browser);
    }
});
