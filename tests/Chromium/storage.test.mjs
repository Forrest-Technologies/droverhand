import assert from "node:assert/strict";
import test from "node:test";

function fakeChrome() {
    const stored = {};
    const calls = [];
    let accessLevel = null;
    return {
        stored,
        calls,
        get accessLevel() { return accessLevel; },
        chrome: {
            storage: {
                local: {
                    async setAccessLevel(value) { accessLevel = value.accessLevel; },
                    async get(key) {
                        const keys = Array.isArray(key) ? key : [key];
                        return Object.fromEntries(keys.filter(name => name in stored).map(name => [name, structuredClone(stored[name])]));
                    },
                    async set(value) {
                        calls.push(["set", structuredClone(value)]);
                        for (const [name, item] of Object.entries(value)) stored[name] = structuredClone(item);
                    },
                    async remove(key) {
                        calls.push(["remove", key]);
                        delete stored[key];
                    },
                },
            },
        },
    };
}

test("extension storage protects credentials and serializes settings and job writes", async () => {
    const fake = fakeChrome();
    globalThis.chrome = fake.chrome;
    try {
        const { extensionStorage } = await import(`../../src/Drover.Chromium/storage.js?storage=${Date.now()}`);
        await extensionStorage.protect();
        assert.equal(fake.accessLevel, "TRUSTED_CONTEXTS");

        await extensionStorage.saveCredential({ origin: "https://drover.test", refreshToken: "r1" });
        assert.deepEqual(await extensionStorage.loadCredential(), { origin: "https://drover.test", refreshToken: "r1" });
        await extensionStorage.deleteCredential();
        assert.equal(await extensionStorage.loadCredential(), null);

        let release;
        const held = new Promise(resolve => { release = resolve; });
        const originalSet = fake.chrome.storage.local.set;
        let firstSettingsWrite = true;
        fake.chrome.storage.local.set = async value => {
            if (value.browserSettings && firstSettingsWrite) {
                firstSettingsWrite = false;
                await held;
            }
            return originalSet(value);
        };
        const first = extensionStorage.saveSettings({ paused: true });
        const second = extensionStorage.saveSettings({ paused: false, blocked: true });
        await new Promise(resolve => setImmediate(resolve));
        assert.equal(fake.stored.browserSettings, undefined, "the second settings write waited for the first");
        release();
        await Promise.all([first, second]);
        assert.deepEqual(fake.stored.browserSettings, { paused: false, blocked: true });
        assert.deepEqual(fake.calls.filter(([name, value]) => name === "set" && value.browserSettings)
            .map(([, value]) => value.browserSettings), [{ paused: true }, { paused: false, blocked: true }]);
        fake.chrome.storage.local.set = originalSet;
        await extensionStorage.clearSettings();
        assert.equal(await extensionStorage.loadSettings(), null);

        await extensionStorage.saveAttemptedJobs([{ id: "job-1", claimId: "claim-1" }]);
        assert.deepEqual(await extensionStorage.loadAttemptedJobs(), [{ id: "job-1", claimId: "claim-1" }]);
        await extensionStorage.saveAttemptedJobs([{ id: "job-2", claimId: "claim-2" }]);
        assert.deepEqual(await extensionStorage.loadAttemptedJobs(), [{ id: "job-2", claimId: "claim-2" }]);
        await extensionStorage.clearAttemptedJobs();
        assert.deepEqual(await extensionStorage.loadAttemptedJobs(), []);
        assert.equal((await fake.chrome.storage.local.get("attemptedJobs")).attemptedJobs, undefined);
    } finally {
        delete globalThis.chrome;
    }
});
