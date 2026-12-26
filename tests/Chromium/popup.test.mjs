import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { actionWords } from "../../src/Drover.Chromium/consent.js";

const html = await readFile(new URL("../../src/Drover.Chromium/popup.html", import.meta.url), "utf8");
const settle = () => new Promise(resolve => setTimeout(resolve, 5));
const unpaired = { paired: false, compatible: true, paused: false, blocked: false, status: "Not connected", pending: null };
const connected = {
    paired: true, compatible: true, mode: "ask", paused: false, blocked: false, resuming: false, needsAccess: false,
    notice: null, status: "Connected", pending: null, controlling: false,
    credential: { origin: "https://drover.test", connectorName: "Browser", accountName: "Person", spaceName: "Space" },
};
let opened = 0;

// The popup's own script over the ids of its page, in the toolbar or in a tab.
async function openPopup(t, { inTab = false, state = unpaired, granted = false, answer = true } = {}) {
    const elements = [...html.matchAll(/<(\w+) id="([\w-]+)"([^>]*)>/gu)].map(([, , id, rest]) => ({
        id, hidden: /\bhidden\b/u.test(rest), value: "", textContent: "", listeners: {},
        addEventListener(type, listener) { this.listeners[type] = listener; },
        focus() {},
    }));
    const page = Object.fromEntries(elements.map(element => [element.id, element]));
    const calls = [];
    const popup = {
        page, calls, state,
        press: (id, type = "click") => page[id].listeners[type]({ preventDefault() {} }),
        async show(next) {
            popup.state = next;
            globalThis.document.listeners.visibilitychange();
            await settle();
        },
    };
    globalThis.document = {
        hidden: false, listeners: {}, querySelectorAll: () => elements,
        addEventListener(type, listener) { this.listeners[type] = listener; },
    };
    globalThis.window = { addEventListener() {}, close: () => calls.push(["close"]) };
    globalThis.chrome = {
        debugger: { attach: async () => undefined, sendCommand: async () => undefined },
        permissions: {
            contains: async () => granted,
            request: async ({ origins }) => { calls.push(["request", origins]); return answer; },
            remove: async () => calls.push(["remove"]),
        },
        runtime: {
            getManifest: () => ({ version: "1.0.11" }),
            getURL: path => `chrome-extension://extension-id/${path}`,
            openOptionsPage: async () => calls.push(["setup"]),
            sendMessage: async message => {
                if (message.type !== "state") calls.push(["message", message]);
                if (message.type === "pair") popup.state = connected;
                return { ok: true, state: popup.state };
            },
        },
        tabs: { getCurrent: async () => inTab ? { id: 1 } : undefined, create: async () => undefined },
    };
    t.mock.method(globalThis, "setInterval", () => 0);
    t.after(() => {
        for (const name of ["chrome", "document", "window"]) delete globalThis[name];
    });
    await import(`../../src/Drover.Chromium/popup.js?popup=${opened += 1}`);
    await settle();
    return popup;
}

test("the toolbar popup hands pairing to a tab, because the browser closes it at the site access question", async t => {
    const { page, calls, press } = await openPopup(t);
    assert.deepEqual([page["pair-panel"].hidden, page["pair-start"].hidden, page["pair-steps"].hidden], [false, false, true]);
    press("open-setup");
    await settle();
    assert.deepEqual(calls, [["setup"], ["close"]]);
});

test("setup in a tab asks for site access and pairs with what was typed", async t => {
    const { page, calls, press } = await openPopup(t, { inTab: true });
    assert.deepEqual([page["pair-start"].hidden, page["pair-steps"].hidden], [true, false]);
    page["pair-code"].value = "drover-connector https://drover.test ABCD-EFGH-JKLM";
    press("pair-code", "input");
    assert.equal(page.origin.value, "https://drover.test");
    page["browser-name"].value = "Browser";
    press("pair-form", "submit");
    await settle();
    assert.deepEqual(calls, [
        ["request", ["https://drover.test/*"]],
        ["message", {
            type: "pair", origin: "https://drover.test", name: "Browser",
            code: "drover-connector https://drover.test ABCD-EFGH-JKLM",
        }],
    ]);
    assert.equal(page["pair-code"].value, "");
    assert.equal(page["pair-panel"].hidden, true);
});

test("a pasted command leaves an address the person typed", async t => {
    const { page, press } = await openPopup(t, { inTab: true });
    page.origin.value = "https://typed.test";
    page["pair-code"].value = "drover-connector https://drover.test ABCD-EFGH-JKLM";
    press("pair-code", "input");
    assert.equal(page.origin.value, "https://typed.test");
});

test("Allow access asks the browser within the press, and shows only while access is missing", async t => {
    const popup = await openPopup(t, { state: { ...connected, needsAccess: true }, answer: false });
    const { page, calls, press } = popup;
    assert.equal(page["allow-access"].hidden, false);
    assert.equal(page["state-badge"].textContent, "Needs access");
    assert.equal(page["share-tab"].disabled, true);
    press("allow-access");
    assert.deepEqual(calls, [["request", ["https://drover.test/*"]]], "nothing is waited for before the question");
    await settle();
    assert.match(page.error.textContent, /Allow access to this DroverHand server/u);
    await popup.show(connected);
    assert.equal(page["allow-access"].hidden, true);
    assert.equal(page["share-tab"].disabled, false);
});

test("the sentence about an expired request stays while the popup is open, until another request comes", async t => {
    const sentence = "The request from Sample bot expired. Ask the bot to try again.";
    const popup = await openPopup(t, { state: { ...connected, notice: sentence } });
    const { notice } = popup.page;
    assert.deepEqual([notice.hidden, notice.textContent], [false, sentence]);
    await popup.show(connected);
    assert.deepEqual([notice.hidden, notice.textContent], [false, sentence]);
    await popup.show({ ...connected, pending: { bot: "Sample bot", action: "doubleClick", jobId: "j", nonce: "n" } });
    assert.equal(notice.hidden, true);
    assert.equal(popup.page["request-action"].textContent, "double-click on a page");
    await popup.show(connected);
    assert.equal(notice.hidden, true);
});

test("a request card says each action in words", () => {
    const actions = ["tabs", "open", "activate", "navigate", "back", "forward", "reload", "close", "read", "screenshot",
        "click", "doubleClick", "move", "drag", "type", "key", "scroll", "select", "handoff", "console", "network",
        "show", "pilot"];
    for (const action of actions) assert.notEqual(actionWords(action), actionWords("something new"), action);
    assert.equal(actionWords("something new"), "use this browser");
});
