import assert from "node:assert/strict";
import test from "node:test";
import { randomUUID } from "node:crypto";
import { ConnectorClient, ConnectorError, checkOrigin, pairingCode } from "../../src/Drover.Chromium/connector-client.js";
import {
    approve,
    decisionMatches,
    defaultSettings,
    mayRun,
    normalizeSettings,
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
    const state = JSON.parse(calls[2].options.body);
    assert.deepEqual(state.folders, []);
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
