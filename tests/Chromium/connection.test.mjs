import assert from "node:assert/strict";
import test from "node:test";
import { randomUUID } from "node:crypto";
import { ConnectorClient, ConnectorError, checkOrigin, pairingCode, pairingCommand } from "../../src/Drover.Chromium/connector-client.js";
import {
    approvalKey,
    approve,
    decisionMatches,
    defaultSettings,
    mayRun,
    normalizeSettings,
    validBrowserJob,
    waitForDecision,
} from "../../src/Drover.Chromium/consent.js";

test("only HTTPS and loopback HTTP server origins are accepted", () => {
    assert.equal(checkOrigin("https://drover.example/path?ignored=yes"), "https://drover.example");
    assert.equal(checkOrigin("http://127.0.0.1:8080"), "http://127.0.0.1:8080");
    assert.throws(() => checkOrigin("http://drover.example"), ConnectorError);
    assert.throws(() => checkOrigin("https://name:password@drover.example"), ConnectorError);
    assert.throws(() => checkOrigin("javascript:alert(1)"), ConnectorError);
});

test("a pasted pairing command cannot send a code to a different server", () => {
    const origin = "https://drover.example";
    assert.equal(pairingCode(origin, " drover-connector https://drover.example/ ABCD-2345-6789 "), "ABCD-2345-6789");
    assert.throws(() => pairingCode(origin, "drover-connector https://other.example ABCD-2345-6789"), ConnectorError);
    assert.throws(() => pairingCode(origin, "drover-connector https://drover.example A B C"), ConnectorError);
});

test("a pasted pairing command names its server, and a code alone names none", () => {
    assert.deepEqual(pairingCommand(" drover-connector https://drover.example ABCD-2345-6789 "),
        { address: "https://drover.example", code: "ABCD-2345-6789" });
    assert.equal(pairingCommand("ABCD-2345-6789"), null);
    assert.equal(pairingCommand("drover-connector https://drover.example"), null);
});

test("pairing keeps the rotating credential and sends no cookies", async () => {
    const calls = [];
    const storage = memoryStorage();
    const firstRefresh = randomUUID();
    const secondRefresh = randomUUID();
    const fetcher = async (url, options) => {
        calls.push({ url, options });
        if (url.endsWith("/pair")) {
            return json({
                accessToken: randomUUID(),
                expiresIn: 60,
                refreshToken: firstRefresh,
                connectorId: randomUUID(),
                connectorName: "Browser",
                accountName: "Person",
                spaceName: "Space",
            });
        }
        if (url.endsWith("/refresh")) {
            return json({ accessToken: randomUUID(), expiresIn: 600, refreshToken: secondRefresh });
        }
        return new Response(null, { status: 204 });
    };
    const client = new ConnectorClient({ fetcher, storage, now: () => 1_000_000 });

    await client.pair({ origin: "https://drover.example", code: "one-time", name: "Browser", version: "1.0.0" });
    await client.sendState(true);

    assert.equal(storage.value.refreshToken, secondRefresh);
    assert.equal(calls[0].options.credentials, "omit");
    assert.equal(calls[0].options.redirect, "error");
    assert.equal(calls[1].options.credentials, "omit");
    const pair = JSON.parse(calls[0].options.body);
    assert.deepEqual(pair, { code: "ONE-TIME", name: "Browser", platform: "browser", version: "1.0.0" });
    const state = JSON.parse(calls[2].options.body);
    assert.deepEqual(Object.keys(state).sort(), [
        "agents", "allowRoutines", "allowShared", "browserEnabled", "folders", "screen", "version",
    ]);
    assert.deepEqual(state.folders, []);
    assert.deepEqual(state.agents, []);
    assert.equal(state.screen, null);
    assert.equal(state.browserEnabled, true);
    assert.equal(state.allowRoutines, false);
    assert.equal(state.allowShared, false);
});

test("the fetch implementation is invoked with its required global receiver", async () => {
    const storage = memoryStorage();
    const client = new ConnectorClient({
        storage,
        fetcher: function () {
            assert.equal(this, globalThis);
            return Promise.resolve(json({
                accessToken: randomUUID(),
                expiresIn: 600,
                refreshToken: randomUUID(),
                connectorId: randomUUID(),
                connectorName: "Browser",
                accountName: "Person",
                spaceName: "Space",
            }));
        },
    });
    await client.pair({ origin: "https://drover.example", code: "one-time", name: "Browser", version: "1.0.0" });
});

test("a refused refresh forgets the credential", async () => {
    const storage = memoryStorage({
        origin: "https://drover.example",
        refreshToken: randomUUID(),
        connectorId: randomUUID(),
    });
    const client = new ConnectorClient({ fetcher: async () => new Response(null, { status: 401 }), storage });
    await client.load();

    await assert.rejects(() => client.claim(), (error) => error instanceof ConnectorError && error.code === "removed");
    assert.equal(client.paired, false);
    assert.equal(storage.value, null);
});

test("a stale refresh cannot overwrite a new pairing", async () => {
    const storage = memoryStorage({
        origin: "https://old.example",
        refreshToken: randomUUID(),
        connectorId: randomUUID(),
        connectorName: "Old browser",
    });
    let finishRefresh;
    const fetcher = (url) => {
        if (url === "https://old.example/api/connector/refresh") {
            return new Promise((resolve) => { finishRefresh = resolve; });
        }
        return Promise.resolve(json({
            accessToken: randomUUID(),
            expiresIn: 600,
            refreshToken: randomUUID(),
            connectorId: randomUUID(),
            connectorName: "New browser",
            accountName: "Person",
            spaceName: "Space",
        }));
    };
    const client = new ConnectorClient({ fetcher, storage });
    await client.load();
    const staleClaim = client.claim();
    await new Promise((resolve) => setImmediate(resolve));
    await client.pair({ origin: "https://new.example", code: "new", name: "New browser", version: "1.0.0" });
    finishRefresh(json({ accessToken: randomUUID(), expiresIn: 600, refreshToken: randomUUID() }));

    await assert.rejects(staleClaim, (error) => error instanceof ConnectorError && error.code === "changed");
    assert.equal(storage.value.origin, "https://new.example");
    assert.equal(storage.value.connectorName, "New browser");
});

for (const replace of [false, true]) {
    test(`a delayed refresh body cannot undo ${replace ? "a replacement pairing" : "a disconnect"}`, async () => {
        const storage = memoryStorage({ origin: "https://old.example", refreshToken: randomUUID() });
        const started = Promise.withResolvers();
        const body = Promise.withResolvers();
        const token = () => ({ accessToken: randomUUID(), expiresIn: 600, refreshToken: randomUUID() });
        const client = new ConnectorClient({
            storage,
            fetcher: async url => {
                if (url.endsWith("/refresh")) {
                    return { ok: true, status: 200, json() { started.resolve(); return body.promise; } };
                }
                if (url.endsWith("/pair")) return json({ ...token(), connectorName: "New browser" });
                return new Response(null, { status: 204 });
            },
        });
        await client.load();
        const pending = client.claim();
        await started.promise;
        await client.forget();
        if (replace) {
            await client.pair({ origin: "https://new.example", code: "new", name: "New browser", version: "1.0.1" });
        }
        body.resolve(token());
        await assert.rejects(pending, error => error.code === "changed");
        assert.equal(client.credential?.origin, replace ? "https://new.example" : undefined);
        assert.equal(storage.value?.origin, client.credential?.origin);
    });
}

test("a lost refresh reply retries the old token, saves the replacement before using access, and confirms rotation", async () => {
    const storage = memoryStorage({ origin: "https://drover.example", refreshToken: "R0", connectorId: "c1" });
    const server = pythonRotationServer({ initialRefresh: "R0", initialAccess: "A0" });
    let loseResponse = true;
    let claimToken = null;
    let storedAtClaim = null;
    const fetcher = async (url, options) => {
        if (url.endsWith("/refresh")) {
            const body = JSON.parse(options.body);
            const response = server.refresh(body.refreshToken);
            if (loseResponse) {
                loseResponse = false;
                throw new Error("connection reset after the server rotated");
            }
            return response;
        }
        if (url.endsWith("/jobs/claim")) {
            claimToken = options.headers.authorization.slice(7);
            storedAtClaim = storage.value.refreshToken;
            return server.authorized(claimToken) ? new Response(null, { status: 204 }) : new Response(null, { status: 401 });
        }
        return new Response(null, { status: 204 });
    };
    const client = new ConnectorClient({ fetcher, storage });
    await client.load();

    await assert.rejects(client.claim());
    assert.equal(client.paired, true, "a network failure after rotation must not forget the credential");
    assert.equal(storage.value.refreshToken, "R0");
    assert.equal(server.stamp, 1, "the server rotated even though its reply was lost");

    assert.equal(await client.claim(), null);
    assert.equal(server.stamp, 1, "retrying the old refresh before access was used did not rotate again");
    assert.equal(server.confirmed, true);
    assert.notEqual(storage.value.refreshToken, "R0");
    assert.equal(storedAtClaim, storage.value.refreshToken, "the replacement refresh token was stored before using the new access token");
    assert.equal(claimToken.startsWith("A1-"), true);
});

test("a confirmed previous refresh token is rejected and the client forgets its credential", async () => {
    const storage = memoryStorage({ origin: "https://drover.example", refreshToken: "R0", connectorId: "c1" });
    const server = pythonRotationServer({ initialRefresh: "R0", initialAccess: "A0" });
    const first = server.refresh("R0");
    assert.equal(server.refresh("R0").status, 200, "the retry window is open before the new access token is used");
    const issued = await first.json();
    assert.equal(server.authorized(issued.accessToken), true);
    assert.equal(server.confirmed, true);
    assert.equal(server.refresh("R0").status, 401, "reuse after confirmation revokes the credential");
    assert.equal(server.refresh(issued.refreshToken).status, 401);
});

test("a stale retry token gets 401 and the client forgets it", async () => {
    const storage = memoryStorage({ origin: "https://drover.example", refreshToken: "R-old", connectorId: "c1" });
    const server = pythonRotationServer({ initialRefresh: "R-current", initialAccess: "A-current", confirmed: true });
    const client = new ConnectorClient({
        storage,
        fetcher: async (url, options) => url.endsWith("/refresh")
            ? server.refresh(JSON.parse(options.body).refreshToken)
            : new Response(null, { status: 204 }),
    });
    await client.load();
    await assert.rejects(client.claim(), (error) => error instanceof ConnectorError && error.code === "removed");
    assert.equal(client.paired, false);
    assert.equal(storage.value, null);
});

test("a temporary refresh failure keeps the credential for the next retry", async () => {
    const storage = memoryStorage({ origin: "https://drover.example", refreshToken: "R0", connectorId: "c1" });
    let refreshCalls = 0;
    const client = new ConnectorClient({
        storage,
        fetcher: async (url) => {
            if (url.endsWith("/refresh")) {
                refreshCalls += 1;
                if (refreshCalls === 1) return new Response(null, { status: 503 });
                return json({ accessToken: "A1", refreshToken: "R1", expiresIn: 600 });
            }
            return new Response(null, { status: 204 });
        },
    });
    await client.load();
    await assert.rejects(client.claim(), (error) => error instanceof ConnectorError && error.code === "network");
    assert.equal(client.paired, true);
    assert.equal(storage.value.refreshToken, "R0");
    assert.equal(await client.claim(), null);
    assert.equal(refreshCalls, 2);
    assert.equal(storage.value.refreshToken, "R1");
});

test("concurrent requests share one refresh and never use an unsaved access token", async () => {
    const storage = memoryStorage({ origin: "https://drover.example", refreshToken: "R0", connectorId: "c1" });
    const body = Promise.withResolvers();
    let refreshCalls = 0;
    let claimCalls = 0;
    const tokensAtClaim = [];
    const client = new ConnectorClient({
        storage,
        fetcher: async (url, options) => {
            if (url.endsWith("/refresh")) {
                refreshCalls += 1;
                return { ok: true, status: 200, json: () => body.promise };
            }
            claimCalls += 1;
            tokensAtClaim.push([options.headers.authorization, storage.value.refreshToken]);
            return new Response(null, { status: 204 });
        },
    });
    await client.load();
    const first = client.claim();
    const second = client.claim();
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(refreshCalls, 1);
    body.resolve(jsonBody({ accessToken: "A1", refreshToken: "R1", expiresIn: 600 }));
    assert.deepEqual(await Promise.all([first, second]), [null, null]);
    assert.equal(claimCalls, 2);
    assert.deepEqual(tokensAtClaim, [["Bearer A1", "R1"], ["Bearer A1", "R1"]]);
});

test("a failed credential write does not activate the new access token", async () => {
    const storage = memoryStorage({ origin: "https://drover.example", refreshToken: "R0", connectorId: "c1" });
    const server = pythonRotationServer({ initialRefresh: "R0", initialAccess: "A0" });
    let failSave = true;
    const save = storage.saveCredential.bind(storage);
    storage.saveCredential = async value => {
        if (failSave) {
            failSave = false;
            throw new Error("storage full");
        }
        await save(value);
    };
    const usedAccess = [];
    const client = new ConnectorClient({
        storage,
        fetcher: async (url, options) => {
            if (url.endsWith("/refresh")) return server.refresh(JSON.parse(options.body).refreshToken);
            usedAccess.push(options.headers.authorization.slice(7));
            return server.authorized(usedAccess.at(-1)) ? new Response(null, { status: 204 }) : new Response(null, { status: 401 });
        },
    });
    await client.load();
    await assert.rejects(client.claim(), /storage full/);
    assert.equal(usedAccess.length, 0, "no request used the access token whose refresh token was not saved");
    assert.equal(storage.value.refreshToken, "R0");
    assert.equal(await client.claim(), null);
    assert.equal(usedAccess.length, 1);
    assert.equal(storage.value.refreshToken.startsWith("R1-"), true);
});

test("heartbeat, result and disconnect match the server wire contract", async () => {
    const calls = [];
    const storage = memoryStorage({ origin: "https://drover.example", refreshToken: "R0", connectorId: "c1" });
    const client = new ConnectorClient({
        storage,
        fetcher: async (url, options) => {
            calls.push({ url, options, body: options.body ? JSON.parse(options.body) : null });
            if (url.endsWith("/refresh")) return json({ accessToken: "A1", refreshToken: "R1", expiresIn: 600 });
            if (url.endsWith("/heartbeat")) return json({ cancel: false });
            return new Response(null, { status: 204 });
        },
    });
    await client.load();
    const job = { id: "job-1", claimId: "claim-1" };
    assert.deepEqual(await client.heartbeatOutcome(job), { state: "continue" });
    assert.equal(await client.result(job, { tree: "ok" }, false, "cG5n"), true);
    await client.disconnect();
    assert.deepEqual(calls[1].body, { claimId: "claim-1" });
    assert.deepEqual(calls[2].body, { claimId: "claim-1", result: { tree: "ok" }, isError: false, picture: "cG5n" });
    assert.equal(calls[3].url, "https://drover.example/api/connector");
    assert.equal(calls[3].options.method, "DELETE");
    assert.equal(client.paired, false);
    assert.equal(storage.value, null);
});

test("result and heartbeat outcomes distinguish delivery from terminal cancellation and retryable failures", async () => {
    const storage = memoryStorage({ origin: "https://drover.example", refreshToken: "R0", connectorId: "c1" });
    const heartbeats = [
        json({ cancel: false }),
        json({ cancel: true }),
        new Response(null, { status: 410 }),
        ...[404, 503, 429, 400].map(status => new Response(null, { status })),
        json({ cancel: false }),
    ];
    const results = [
        new Response(null, { status: 204 }),
        new Response(null, { status: 410 }),
        new Response(null, { status: 409 }),
        new Response(null, { status: 503 }),
        new Response(null, { status: 400 }),
        new Response(null, { status: 410 }),
    ];
    const client = new ConnectorClient({
        storage,
        fetcher: async (url) => {
            if (url.endsWith("/refresh")) return json({ accessToken: "A1", refreshToken: "R1", expiresIn: 600 });
            if (url.endsWith("/heartbeat")) return heartbeats.shift();
            if (url.endsWith("/result")) return results.shift();
            return json({});
        },
    });
    await client.load();
    const job = { id: "job-1", claimId: "claim-1" };

    assert.deepEqual(await client.heartbeatOutcome(job), { state: "continue" });
    assert.deepEqual(await client.heartbeatOutcome(job), { state: "cancelled" });
    assert.deepEqual(await client.heartbeatOutcome(job), { state: "terminal", status: 410 });
    assert.deepEqual(await client.heartbeatOutcome(job), { state: "terminal", status: 404 });
    assert.deepEqual(await client.heartbeatOutcome(job), { state: "retryable", status: 503 });
    assert.deepEqual(await client.heartbeatOutcome(job), { state: "retryable", status: 429 });
    assert.deepEqual(await client.heartbeatOutcome(job), { state: "failed", status: 400 });
    assert.deepEqual(await client.heartbeatOutcome(job), { state: "continue" });

    assert.deepEqual(await client.resultOutcome(job, { ok: true }), { state: "delivered", status: 204 });
    assert.deepEqual(await client.resultOutcome(job, { ok: true }), { state: "terminal", status: 410 });
    assert.deepEqual(await client.resultOutcome(job, { ok: true }), { state: "terminal", status: 409 });
    assert.deepEqual(await client.resultOutcome(job, { ok: true }), { state: "retryable", status: 503 });
    assert.deepEqual(await client.resultOutcome(job, { ok: true }), { state: "refused", status: 400 });
    assert.equal(await client.result(job, { ok: true }), false);
});

test("approval is scoped to one bot and conversation and bounded", () => {
    let settings = defaultSettings();
    const request = { bot: "Atlas", botId: randomUUID(), conversation: randomUUID() };
    settings = approve(settings, request, 1);
    assert.equal(mayRun(settings, request), true);
    assert.equal(mayRun(settings, { ...request, conversation: randomUUID() }), false);
    assert.equal(mayRun({ ...settings, paused: true }, request), false);
    assert.equal(mayRun({ ...settings, mode: "auto", approvals: [] }, request), true);

    for (let index = 0; index < 110; index++) {
        settings = approve(settings, { bot: "Bot", botId: randomUUID(), conversation: randomUUID() }, index + 2);
    }
    assert.equal(settings.approvals.length, 100);
    assert.deepEqual(normalizeSettings({ ...settings, approvals: [...settings.approvals, { bad: true }] }).approvals, settings.approvals);
});

test("approval keys and browser jobs require a bounded bot and conversation identity", () => {
    assert.equal(approvalKey({ botId: " bot-1 ", conversation: "thread-1" }), "bot-1:thread-1");
    assert.equal(approvalKey({ botId: "", conversation: "thread-1" }), null);
    assert.equal(approvalKey({ botId: "bot-1", conversation: "   " }), null);
    assert.equal(approvalKey({ botId: "b".repeat(129), conversation: "thread-1" }), null);
    assert.equal(approvalKey({ botId: "bot-1" }), null);

    const request = { bot: "Atlas", botId: "bot-1", conversation: "thread-1", run: "run-1", action: "tabs" };
    const job = { id: "job-1", claimId: "claim-1", kind: "browser", unattended: false, shared: false, request };
    assert.equal(validBrowserJob(job), true);
    assert.equal(validBrowserJob({ ...job, unattended: true }), false, "a routine cannot use a browser");
    assert.equal(validBrowserJob({ ...job, shared: true }), false, "a shared conversation cannot use a browser");
    assert.equal(validBrowserJob({ ...job, kind: "screen_look" }), false);
    assert.equal(validBrowserJob({ ...job, request: { ...request, botId: "" } }), false);
    assert.equal(validBrowserJob({ ...job, request: { ...request, conversation: null } }), false);
    assert.equal(validBrowserJob({ ...job, claimId: "" }), false);
    assert.equal(validBrowserJob(null), false);
});

test("blocking or pausing always stops automatic access and malformed approvals are dropped", () => {
    const request = { bot: "Atlas", botId: "bot-1", conversation: "thread-1" };
    assert.equal(mayRun({ ...defaultSettings(), mode: "auto", blocked: true }, request), false);
    assert.equal(mayRun({ ...defaultSettings(), mode: "auto", paused: true }, request), false);
    assert.deepEqual(normalizeSettings({
        mode: "auto",
        paused: false,
        blocked: false,
        approvals: [
            { key: "bot-1:thread-1", bot: "Atlas", updatedAt: 1 },
            { key: "", bot: "Empty", updatedAt: 2 },
            { key: "x".repeat(301), bot: "Long", updatedAt: 3 },
            { key: "bot-2:thread-2", bot: "No time", updatedAt: "now" },
        ],
    }).approvals, [{ key: "bot-1:thread-1", bot: "Atlas", updatedAt: 1 }]);
});

test("a stale popup cannot answer a newer request", () => {
    const pending = { jobId: randomUUID(), nonce: randomUUID() };
    assert.equal(decisionMatches(pending, pending), true);
    assert.equal(decisionMatches(pending, { ...pending, jobId: randomUUID() }), false);
    assert.equal(decisionMatches(pending, { ...pending, nonce: randomUUID() }), false);
});

test("heartbeat cancellation wins a pending local decision", async () => {
    const controller = new AbortController();
    let resolve;
    const pending = { promise: new Promise((done) => { resolve = done; }) };
    const waiting = waitForDecision(pending, controller.signal);
    controller.abort();
    resolve(true);
    await assert.rejects(waiting, (error) => error.name === "AbortError");
});

function memoryStorage(initial = null) {
    return {
        value: initial,
        async loadCredential() { return this.value; },
        async saveCredential(value) { this.value = structuredClone(value); },
        async deleteCredential() { this.value = null; },
    };
}

function json(value, status = 200) {
    return new Response(JSON.stringify(value), {
        status,
        headers: { "content-type": "application/json" },
    });
}

function jsonBody(value) {
    return { ...value };
}

// Mirrors backend/drover/connectors/auth.py: a refresh rotates the stamp, the previous refresh
// retries until the new access token is used, and reuse after confirmation revokes credentials.
function pythonRotationServer({ initialRefresh, initialAccess, confirmed = false }) {
    let nextStamp = 1;
    let previousStamp = null;
    let currentStamp = 0;
    let refreshConfirmed = confirmed;
    let sequence = 0;
    const refreshTokens = new Map([[initialRefresh, 0]]);
    const accessTokens = new Map([[initialAccess, 0]]);
    const issue = (identityStamp) => {
        sequence += 1;
        const accessToken = `A${identityStamp}-${sequence}`;
        const refreshToken = `R${identityStamp}-${sequence}`;
        accessTokens.set(accessToken, identityStamp);
        refreshTokens.set(refreshToken, identityStamp);
        return { accessToken, refreshToken, expiresIn: 600 };
    };
    return {
        get stamp() { return currentStamp; },
        get confirmed() { return refreshConfirmed; },
        refresh(refreshToken) {
            const identityStamp = refreshTokens.get(refreshToken);
            if (identityStamp === undefined) return new Response(null, { status: 401 });
            if (currentStamp === identityStamp) {
                previousStamp = currentStamp;
                currentStamp = nextStamp++;
                refreshConfirmed = false;
                return json(issue(currentStamp));
            }
            if (previousStamp === identityStamp && !refreshConfirmed) {
                return json(issue(currentStamp));
            }
            currentStamp = nextStamp++;
            previousStamp = null;
            refreshConfirmed = true;
            return new Response(null, { status: 401 });
        },
        authorized(accessToken) {
            const identityStamp = accessTokens.get(accessToken);
            if (identityStamp === undefined || identityStamp !== currentStamp) return false;
            if (!refreshConfirmed) refreshConfirmed = true;
            return true;
        },
    };
}
