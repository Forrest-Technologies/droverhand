import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

function fakeChrome(options = {}) {
    const listeners = { removed: [], updated: [], detach: [], event: [] };
    const tabs = new Map([[1, { id: 1, title: "Example", url: "https://example.test/", incognito: false, active: true, groupId: -1, windowId: 1 }]]);
    const calls = [];
    let nextGroupId = 7;
    let loaderId = "document-1";
    let localStored = {};
    let sessionStored = {};
    return {
        calls,
        tabs: {
            onRemoved: {
                addListener: listener => listeners.removed.push(listener),
                removeListener: listener => listeners.removed.splice(listeners.removed.indexOf(listener), 1),
            },
            onUpdated: {
                addListener: listener => listeners.updated.push(listener),
                removeListener: listener => listeners.updated.splice(listeners.updated.indexOf(listener), 1),
            },
            get: async id => {
                if (!tabs.has(id)) throw new Error("No tab");
                return tabs.get(id);
            },
            create: async details => {
                const tab = {
                    id: tabs.size + 1,
                    title: "New",
                    url: options.pendingOpen ? "" : details.url,
                    pendingUrl: options.pendingOpen ? details.url : undefined,
                    status: options.pendingOpen ? "loading" : "complete",
                    incognito: false,
                    active: details.active === true,
                    groupId: -1,
                    windowId: 1,
                };
                tabs.set(tab.id, tab);
                return tab;
            },
            update: async (id, details) => {
                const tab = tabs.get(id);
                Object.assign(tab, details);
                return tab;
            },
            remove: async id => {
                tabs.delete(id);
                for (const listener of listeners.removed) listener(id);
            },
            group: async details => {
                calls.push(["group", details]);
                const groupId = details.groupId ?? nextGroupId++;
                for (const id of details.tabIds) tabs.get(id).groupId = groupId;
                return groupId;
            },
            reload: async id => calls.push(["reload", id]),
            goBack: async id => calls.push(["back", id]),
            goForward: async id => calls.push(["forward", id]),
        },
        tabGroups: { update: async (id, details) => calls.push(["tabGroup", id, details]) },
        storage: {
            local: {
                get: async () => localStored,
                set: async value => { Object.assign(localStored, value); },
            },
            session: {
                get: async () => sessionStored,
                set: async value => { Object.assign(sessionStored, value); },
            },
        },
        // A reload of the add-on empties the session's storage and stops its old code.
        reloadExtension() {
            sessionStored = {};
            for (const kind of Object.values(listeners)) kind.length = 0;
        },
        answerSecret(there) { options.secret = there; },
        debugger: {
            onDetach: { addListener: listener => listeners.detach.push(listener) },
            onEvent: { addListener: listener => listeners.event.push(listener) },
            attach: async source => calls.push(["attach", source]),
            detach: async source => {
                // As in the browser, nothing reports a detach that the add-on asked for.
                calls.push(["detach", source]);
            },
            sendCommand: async (source, method, parameters) => {
                calls.push([method, source, parameters]);
                if (method === "Accessibility.getFullAXTree") {
                    return { nodes: options.nodes ?? [
                        { role: { value: "heading" }, name: { value: "Welcome" } },
                        { role: { value: "button" }, name: { value: "Continue" }, backendDOMNodeId: 19 },
                        { role: { value: "textbox" }, name: { value: "Password" }, value: { value: "secret" }, backendDOMNodeId: 20, properties: [{ name: "protected", value: { value: true } }] },
                        { role: { value: "textbox" }, backendDOMNodeId: 21 },
                    ] };
                }
                if (method === "DOM.resolveNode") return { object: { objectId: "field" } };
                if (parameters?.functionDeclaration?.startsWith("function holdsSecret")) {
                    return { result: { value: options.secret === true } };
                }
                if (method === "Runtime.callFunctionOn") return { result: { value: true } };
                if (method === "DOMSnapshot.captureSnapshot") {
                    const inside = options.shadow ?? [];
                    const shadowRootType = { index: inside.map((_, index) => index), value: inside.map(([kind]) => kind) };
                    const nodes = {
                        shadowRootType, nodeName: inside.map(([, name]) => name),
                        backendNodeId: inside.map(([, , id]) => id), attributes: inside.map(([, , , ...attributes]) => attributes),
                    };
                    return { documents: [{ nodes }], strings: options.strings ?? [] };
                }
                if (method === "Page.getNavigationHistory") return options.history ?? {
                    currentIndex: 1,
                    entries: [{ id: 41, url: "https://example.test/" }, { id: 42, url: "https://example.test/next" }],
                };
                if (method === "Page.getLayoutMetrics") return { cssVisualViewport: { clientWidth: 800, clientHeight: 600 } };
                if (method === "Page.captureScreenshot") return { data: options.screenshot ?? "cG5n" };
                if (method === "DOM.getBoxModel") return { model: { content: [10, 10, 30, 10, 30, 30, 10, 30] } };
                if (method === "Accessibility.getPartialAXTree") return { nodes: [{ role: { value: "textbox" } }] };
                if (method === "DOM.describeNode" && parameters.backendNodeId === 22) return { node: { attributes: ["type", "password"] } };
                if (method === "Page.getFrameTree") return { frameTree: { frame: { id: "frame-1", loaderId } } };
                if (method === "Page.createIsolatedWorld") return { executionContextId: 99 };
                if (method === "Runtime.evaluate" && parameters.expression?.startsWith("globalThis.__droverHandoff(")) {
                    return { result: { value: true } };
                }
                if (method === "Runtime.evaluate" && parameters.expression?.includes('performance.getEntriesByType("resource")')) {
                    return { result: { value: [{
                        initiator: "fetch", durationMs: 12, transferBytes: 256,
                        decodedBytes: 512, status: 200, protocol: "h2",
                    }] } };
                }
                if (method === "Runtime.evaluate" && parameters.expression?.startsWith("(function pageReady")) {
                    return { result: { value: { ready: true, watched: false } } };
                }
                if (method === "Runtime.evaluate" && parameters.expression?.startsWith("(function watchPage")) {
                    return { result: { value: { done: true, wordless: options.wordless === true } } };
                }
                if (method === "Runtime.evaluate" && parameters.expression?.startsWith("(function pageAnswer")) {
                    if (options.busy) return await new Promise(() => {});
                    return { result: { value: { settled: options.settles !== false } } };
                }
                if (method === "Runtime.evaluate" && parameters.expression?.includes("globalThis.devicePixelRatio")) {
                    return { result: { value: 2 } };
                }
                return {};
            },
        },
        emitConsole(tabId, text, timestamp = Date.now()) {
            const args = [{ type: "string", value: text }];
            for (const listener of listeners.event) listener({ tabId }, "Runtime.consoleAPICalled", { type: "log", args, timestamp });
        },
        replacePage() { loaderId = "document-2"; },
        emitNavigated(tabId, url) {
            for (const listener of listeners.event) listener({ tabId }, "Page.frameNavigated", { frame: { id: "frame-1", url } });
        },
        emitDetach(tabId, reason) {
            for (const listener of listeners.detach) listener({ tabId }, reason);
        },
        emitCleared(tabId) {
            for (const listener of listeners.event) listener({ tabId }, "Runtime.executionContextsCleared", {});
        },
        emitDialog(tabId) {
            for (const listener of listeners.event) listener({ tabId }, "Page.javascriptDialogOpening", {});
        },
        emitWorld(tabId, id) {
            const context = { name: "DroverChromiumControl", id, auxData: { frameId: "frame-1" } };
            for (const listener of listeners.event) listener({ tabId }, "Runtime.executionContextCreated", { context });
        },
        emitLoading(tabId) {
            for (const listener of listeners.updated) listener(tabId, { status: "loading" }, tabs.get(tabId));
        },
        emitUpdated(tabId, change, tab = tabs.get(tabId)) {
            for (const listener of listeners.updated) listener(tabId, change, tab);
        },
        emitStop(tabId) {
            const source = calls.findLast(call => call[0] === "Page.addScriptToEvaluateOnNewDocument")?.[2]?.source ?? "";
            const token = /console\.debug\("([^"]+)"\)/u.exec(source)?.[1];
            for (const listener of listeners.event) listener({ tabId }, "Runtime.consoleAPICalled", {
                executionContextId: 99,
                type: "debug",
                args: [{ type: "string", value: token }],
            });
        },
        setGroup(tabId, groupId) {
            tabs.get(tabId).groupId = groupId;
        },
    };
}

function fakeMobileChrome() {
    const mobile = fakeChrome();
    delete mobile.debugger;
    delete mobile.tabGroups;
    delete mobile.tabs.group;
    delete mobile.storage.session;
    mobile.scripting = {
        executeScript: async details => [{
            frameId: 0,
            result: details.func.name === "pageReady" ? { ready: true, watched: false }
                : details.func.name === "pageAnswer" ? { settled: true }
                : details.world === "MAIN" || details.func.name === "watchPage" ? { done: true }
                : { title: "Mobile page", text: "button Continue", elements: [{ ref: "m1", role: "button", name: "Continue" }] },
        }],
    };
    return mobile;
}

const chrome = fakeChrome();
globalThis.chrome = chrome;
const control = await import(`../../src/Drover.Chromium/control.js?test=${Date.now()}`);
const identity = { bot: "Atlas", botId: "bot-1", conversation: "thread-1", run: "run-1", origin: "https://drover.test/" };

test("bot names up to the server limit do not prevent browser discovery", async () => {
    const result = await control.execute({ ...identity, bot: "B".repeat(200), action: "tabs" });
    assert.deepEqual(result.tabs, []);
});

test("an existing tab requires an explicit share and joins a visible group", async () => {
    await assert.rejects(control.execute({ ...identity, action: "read", tab: 1 }), /Share it/);
    await control.share(1, identity.origin);
    const result = await control.execute({ ...identity, action: "read", tab: 1 });
    assert.equal(result.text, "heading Welcome\nbutton Continue\ntextbox");
    assert.deepEqual(result.elements, [
        { ref: "e19", role: "button", name: "Continue", value: "" },
        { ref: "e21", role: "textbox", name: "", value: "" },
    ]);
    assert.deepEqual(result.capabilities, { tabScreenshot: true, nativeInput: true });
    assert(chrome.calls.some(call => call[0] === "group"));
    assert(chrome.calls.some(call => call[0] === "tabGroup" && call[2].title === "Drover: Atlas"));
});

test("another bot cannot take a controlled tab", async () => {
    await assert.rejects(control.execute({ ...identity, botId: "bot-2", action: "read", tab: 1 }), /not controlled by this bot/);
});

test("server pages, browser pages, credentials, and incognito are refused", async () => {
    await assert.rejects(control.execute({ ...identity, action: "navigate", tab: 1, url: "https://drover.test/account" }), /away from/);
    await assert.rejects(control.execute({ ...identity, action: "open", url: "chrome://settings" }), /ordinary HTTP/);
    await assert.rejects(control.execute({ ...identity, action: "open", url: "https://user:pass@example.test/" }), /ordinary HTTP/);
    await assert.rejects(control.execute({ ...identity, action: "open", url: "https://chromewebstore.google.com/detail/example" }), /ordinary HTTP/);
    await assert.rejects(control.execute({ ...identity, action: "open", url: "https://example.test/?access_token=value" }), /ordinary HTTP/);
    await assert.rejects(control.share(1, "http://public.example/"), /origin/);
});

test("a share is bound to the server origin that requested it", async () => {
    await control.release();
    const originChrome = fakeChrome();
    globalThis.chrome = originChrome;
    const originControl = await import(`../../src/Drover.Chromium/control.js?origin=${Date.now()}`);
    await originControl.share(1, identity.origin);
    await assert.rejects(originControl.execute({ ...identity, origin: "https://other-drover.test/", action: "read", tab: 1 }), /Share it/);
    const available = await originControl.execute({ ...identity, action: "tabs" });
    assert.deepEqual(available.tabs, [{ tab: 1, title: "Example", url: "https://example.test/", shared: true }]);
    assert.deepEqual(available.capabilities, { tabScreenshot: true, nativeInput: true });
    globalThis.chrome = chrome;
});

test("screenshots are bounded to their dedicated result", async () => {
    const before = chrome.calls.length;
    const picture = await control.execute({ ...identity, action: "screenshot", tab: 1 });
    assert.deepEqual(picture, {
        picture: "cG5n", width: 800, height: 600,
        cssWidth: 800, cssHeight: 600, coordinateScale: 1,
    });
    const capture = chrome.calls.findLast(call => call[0] === "Page.captureScreenshot");
    assert.deepEqual(capture[2].clip, { x: 0, y: 0, width: 800, height: 600, scale: 0.5 });
    const click = await control.execute({ ...identity, action: "click", tab: 1, element: "e19" });
    assert.deepEqual(click, { done: true });
    assert.equal("picture" in click, false);
    const scroll = chrome.calls.findIndex((call, index) => index >= before && call[0] === "DOM.scrollIntoViewIfNeeded");
    const bounds = chrome.calls.findIndex((call, index) => index >= before && call[0] === "DOM.getBoxModel");
    assert(scroll >= before && scroll < bounds, "measure the target after bringing it into view");
    const moves = chrome.calls.slice(before).filter(call => call[0] === "Input.dispatchMouseEvent" && call[2].type === "mouseMoved");
    assert.deepEqual(moves.map(call => [call[2].x, call[2].y]), [[20, 20]], "a click moves the pointer once, to its target");
});

test("a drag still travels between its two points while the button is held", async () => {
    const before = chrome.calls.length;
    await control.execute({ ...identity, action: "drag", tab: 1, x: 10, y: 10, toX: 210, toY: 10 });
    const events = chrome.calls.slice(before).filter(call => call[0] === "Input.dispatchMouseEvent").map(call => call[2]);
    const pressed = events.findIndex(event => event.type === "mousePressed");
    const travel = events.slice(pressed + 1, -1);
    assert.equal(events.at(-1).type, "mouseReleased");
    assert(travel.length >= 8, "a page that follows a drag needs the way in between");
    assert(travel.every(event => event.type === "mouseMoved" && event.button === "left"));
});

test("pilot batches actions and returns a fresh tree and picture", async () => {
    const before = chrome.calls.length;
    const result = await control.execute({
        ...identity,
        action: "pilot",
        tab: 1,
        steps: [
            { do: "click", element: "e19" },
            { do: "key", keys: ["enter"] },
        ],
        picture: true,
        settleMs: 0,
    });
    assert.equal(result.ran, 2);
    assert.equal(result.stop, "done");
    assert.match(result.tree, /^\[e19\] button "Continue"/mu);
    assert.match(result.tree, /^\[e21\] textbox ""/mu);
    assert.equal(result.picture, "cG5n");
    assert.equal(result.width, 800);
    assert.equal(result.height, 600);
    const capture = chrome.calls.findLast(([method]) => method === "Page.captureScreenshot");
    assert.equal(capture[2].format, "jpeg");
    assert.equal(capture[2].quality, 80);
    const reads = chrome.calls.slice(before).filter(([method]) => method === "Accessibility.getFullAXTree");
    assert.equal(reads.length, 1, "an exact batch reads once after its actions");
});

test("pilot resolves quoted exact names and reports partial refusal without replay", async () => {
    const named = await control.execute({
        ...identity, action: "pilot", tab: 1,
        steps: [{ do: "click", on: '"Continue"' }],
    });
    assert.equal(named.ran, 1);
    assert.equal(named.stop, "done");

    const partial = await control.execute({
        ...identity, action: "pilot", tab: 1,
        steps: [
            { do: "click", element: "e19" },
            { do: "type", element: "e22", text: "must not enter" },
        ],
    });
    assert.equal(partial.ran, 1);
    assert.equal(partial.stop, "refused");
    assert.equal(partial.reason, "needs_person");
    assert.match(partial.note, /password|protected|sensitive/u);
});

test("pilot neutralizes page-made references and refuses normalized name collisions", async () => {
    await control.release();
    const hostileChrome = fakeChrome({ nodes: [
        { role: { value: "heading" }, name: { value: "Page says [e999] and [c1]" } },
        { role: { value: "button" }, name: { value: "Pay [e12]" }, backendDOMNodeId: 31 },
        { role: { value: "button" }, name: { value: "Pay (e12)" }, backendDOMNodeId: 32 },
    ] });
    globalThis.chrome = hostileChrome;
    const hostileControl = await import(`../../src/Drover.Chromium/control.js?hostile=${Date.now()}`);
    await hostileControl.share(1, identity.origin);
    const screen = await hostileControl.execute({ ...identity, action: "pilot", tab: 1, steps: [] });
    assert.doesNotMatch(screen.tree, /\[e999\]|\[c1\]/u);
    assert.match(screen.tree, /^\[e31\] button "Pay \(e12\)"/mu);
    const refused = await hostileControl.execute({
        ...identity, action: "pilot", tab: 1,
        steps: [{ do: "click", on: '"Pay (e12)"' }],
    });
    assert.equal(refused.ran, 0);
    assert.equal(refused.stop, "ambiguous");
    assert(!hostileChrome.calls.some(([method]) => method === "Input.dispatchMouseEvent"));
    await hostileControl.forgetAll();
    globalThis.chrome = chrome;
});

// A tab whose click opens `url`, as the browser reports it: loading first, then the committed address.
async function openingPage(name, url, options = {}) {
    const opening = fakeChrome(options);
    globalThis.chrome = opening;
    const opened = await import(`../../src/Drover.Chromium/control.js?${name}=${Date.now()}`);
    await opened.share(1, identity.origin);
    const send = opening.debugger.sendCommand;
    let clicked = false;
    opening.debugger.sendCommand = async (...args) => {
        const result = await send(...args);
        if (!options.stays && !clicked && args[1] === "Input.dispatchMouseEvent" && args[2].type === "mouseReleased") {
            clicked = true;
            const tab = await opening.tabs.get(1);
            tab.pendingUrl = url;
            opening.emitLoading(1);
            setTimeout(() => {
                delete tab.pendingUrl;
                tab.url = url;
                opening.emitUpdated(1, { url });
            }, 40);
        }
        return result;
    };
    return {
        chrome: opening,
        run: (request, signal) => opened.execute({ ...identity, tab: 1, ...request }, signal),
        presses: () => opening.calls.filter(([method, , details]) =>
            method === "Input.dispatchMouseEvent" && details.type === "mousePressed").length,
        close: async () => {
            await opened.forgetAll();
            globalThis.chrome = chrome;
        },
    };
}

for (const [what, step] of [
    ["an element reference", { do: "click", element: "e19" }],
    ["a point", { do: "click", x: 20, y: 20 }],
    ["a point that waits for words", { do: "click", x: 20, y: 20, see: "Continue" }],
    ["a key", { do: "key", keys: ["enter"] }],
]) {
    test(`pilot never sends ${what} chosen on the page before`, async () => {
        const page = await openingPage("stale", "https://example.test/next");
        const result = await page.run({ action: "pilot", steps: [{ do: "click", element: "e19" }, step] });
        assert.equal(result.ran, 1);
        assert.equal(result.stop, "timeout", "the step can be judged again");
        assert.equal(result.reason, undefined);
        assert.match(result.note, /page changed/u);
        assert.match(result.tree, /^\[e19\] button "Continue"/mu, "the stop brings the page there is now");
        assert.equal(page.presses(), 1);
        assert(!page.chrome.calls.some(([method]) => method === "Input.dispatchKeyEvent"));
        await page.close();
    });
}

test("pilot goes on by name on a page of the same site", async () => {
    const page = await openingPage("follows", "https://example.test/next");
    const result = await page.run({ action: "pilot", steps: [
        { do: "click", element: "e19" },
        { do: "wait", ms: 1 },
        { do: "click", on: '"Continue"' },
    ] });
    assert.deepEqual([result.ran, result.stop], [3, "done"]);
    assert.equal(page.presses(), 2);
    await page.close();
});

test("pilot reads the page its last step opened", async () => {
    const page = await openingPage("last", "https://example.test/next");
    const result = await page.run({ action: "pilot", steps: [{ do: "click", element: "e19" }] });
    assert.deepEqual([result.ran, result.stop], [1, "done"]);
    assert.match(result.tree, /^\[e19\] button "Continue"/mu);
    await page.close();
});

test("pilot does not follow a click to another site", async () => {
    const page = await openingPage("elsewhere", "https://other.test/");
    const result = await page.run({ action: "pilot", steps: [
        { do: "click", element: "e19" },
        { do: "click", on: '"Continue"' },
    ] });
    assert.deepEqual([result.ran, result.stop, result.reason], [1, "refused", "needs_person"]);
    assert.match(result.note, /another site/u);
    assert.equal(result.tree, undefined);
    assert.equal(page.presses(), 1);
    await page.close();
});

for (const [what, steps, ran, stop] of [
    ["a point after a wait", [{ do: "wait", ms: 1 }, { do: "click", x: 20, y: 20 }], 2, "timeout"],
    ["a key after a wait", [{ do: "wait", ms: 1 }, { do: "key", keys: ["enter"] }], 2, "timeout"],
    ["a key after a wait for something to go", [{ do: "wait", gone: "Never present" }, { do: "key", keys: ["enter"] }], 2, "timeout"],
    ["an element reference after a named control", [{ do: "click", on: '"Continue"' }, { do: "click", element: "e19" }], 2, "timeout"],
    ["a point after a named control", [{ do: "click", on: '"Continue"' }, { do: "click", x: 20, y: 20 }], 2, "timeout"],
    ["a key after a named control", [{ do: "click", on: '"Continue"' }, { do: "key", keys: ["tab"] }], 3, "done"],
]) {
    test(`pilot on a page that an earlier step opened: ${what}`, async () => {
        const page = await openingPage("later", "https://example.test/next");
        const result = await page.run({ action: "pilot", steps: [{ do: "click", element: "e19" }, ...steps] });
        assert.deepEqual([result.ran, result.stop], [ran, stop]);
        assert.equal(page.presses(), 1 + steps.filter(step => step.on).length, "nothing chosen on the first page was sent");
        await page.close();
    });
}

test("pilot reads as soon as the page has answered, and only waits so long for one that does not", async () => {
    for (const [settles, settleMs, least, most] of [[true, undefined, 0, 300], [false, 200, 180, 480], [false, 0, 0, 150]]) {
        const page = await openingPage("settles", "https://example.test/next", { settles });
        // A step that opens nothing.
        const started = performance.now();
        const result = await page.run({ action: "pilot", steps: [{ do: "key", keys: ["tab"] }], settleMs });
        const spent = performance.now() - started;
        assert.equal(result.stop, "done");
        assert(spent >= least && spent < most, `settled=${settles}, settleMs=${settleMs}: ${Math.round(spent)} ms`);
        await page.close();
    }
});

test("an ordinary action brings the page it led to only when it is asked for", async () => {
    const page = await openingPage("shows", "https://example.test/next");
    const plain = await page.run({ action: "key", keys: ["tab"] });
    assert.deepEqual(plain, { done: true });
    const shown = await page.run({ action: "click", element: "e19", read: true });
    assert.equal(shown.done, true);
    assert.equal(shown.page.url, "https://example.test/next");
    assert.match(shown.page.tree, /^\[e19\] button "Continue"/mu);
    assert.doesNotMatch(shown.page.tree, /secret/u);
    await page.close();
});

test("input that was delivered is not called a failure when the person stops the reading after it", async () => {
    const page = await openingPage("stopped", "https://example.test/", { settles: false, stays: true });
    const stop = new AbortController();
    const running = page.run({ action: "click", element: "e19", read: true }, stop.signal);
    while (page.presses() === 0) await new Promise(resolve => setTimeout(resolve, 5));
    await new Promise(resolve => setTimeout(resolve, 60));
    stop.abort(new DOMException("Paused.", "AbortError"));
    const result = await running;
    assert.deepEqual([result.done, result.reason, result.page], [true, "paused", undefined]);
    assert.match(result.note, /Do not repeat/u);
    await page.close();
});

for (const [address, ups] of [["https://example.test/found", 1], [null, 0]]) {
    test(`a key that ${address ? "changes the address" : "opens a page"} is done, and only the same page gets its end`, async () => {
        const page = await openingPage("entered", "https://example.test/", { stays: true });
        const send = page.chrome.debugger.sendCommand;
        page.chrome.debugger.sendCommand = async (...args) => {
            const result = await send(...args);
            if (args[2]?.type === "keyDown") {
                const tab = await page.chrome.tabs.get(1);
                if (address) {
                    tab.url = address;
                    page.chrome.emitUpdated(1, { url: address });
                } else {
                    tab.pendingUrl = "https://example.test/next";
                    setTimeout(() => { delete tab.pendingUrl; page.chrome.emitUpdated(1, { url: tab.url }); }, 30);
                }
            }
            return result;
        };
        const result = await page.run({ action: "key", keys: ["enter"], read: true });
        assert.equal(result.done, true);
        assert.equal(/before the key or button was let go/u.test(result.note ?? ""), ups === 0);
        assert.match(result.page.tree, /button "Continue"/u);
        assert.equal(page.chrome.calls.filter(call => call[2]?.type === "keyUp").length, ups);
        await assert.rejects(page.run({ action: "key", keys: ["enter", "tab"] }), /Stopped after [12] input event/u,
            "a key meant for the page before is still refused");
        await page.close();
    });
}

test("a double click whose first click opened a page is done and is not sent again", async () => {
    const page = await openingPage("twice", "https://example.test/next");
    const result = await page.run({ action: "doubleClick", element: "e19", read: true });
    assert.equal(result.done, true);
    assert.match(result.note, /first click changed the page/u);
    assert.equal(result.page.url, "https://example.test/next");
    assert.equal(page.presses(), 1);
    await page.close();
});

test("a page that stops answering ends a plan, and letting go of it does not wait either", async () => {
    const page = await openingPage("frozen", "https://example.test/", { stays: true });
    const send = page.chrome.debugger.sendCommand;
    let frozen = false;
    page.chrome.debugger.sendCommand = async (...args) => {
        if (frozen) return await new Promise(() => {});
        const result = await send(...args);
        frozen = args[2]?.type === "mouseReleased";
        return result;
    };
    // A signal's own timer does not keep Node running.
    const running = setInterval(() => {}, 1_000);
    const timeout = AbortSignal.timeout;
    AbortSignal.timeout = milliseconds => timeout.call(AbortSignal, Math.min(milliseconds, 200));
    try {
        const result = await page.run({ action: "pilot", steps: [{ do: "click", element: "e19" }] });
        assert.deepEqual([result.ran, result.stop, result.tree], [1, "refused", undefined]);
        assert.match(result.note, /did not respond/u);
        await page.close();
    } finally {
        AbortSignal.timeout = timeout;
        clearInterval(running);
    }
});

test("empty screenshot data never reports a successful capture", async t => {
    const page = await openingPage("empty-shot", "", { screenshot: "" });
    t.after(page.close);
    await assert.rejects(page.run({ action: "screenshot" }), /empty picture/u);
});

for (const action of ["back", "forward"]) {
    test(`${action} refuses missing history without requesting navigation`, async t => {
        const history = { currentIndex: 0, entries: [{ id: 1, url: "https://example.test/" }] };
        const page = await openingPage("missing-history", "", { history });
        t.after(page.close);
        await assert.rejects(page.run({ action }), /no history entry/u);
        assert(!page.chrome.calls.some(([method]) => [action, "Page.navigateToHistoryEntry"].includes(method)));
    });

    test(`${action} navigates to the exact history entry inspected`, async t => {
        const entries = [11, 12, 13].map(id => ({ id, url: `https://example.test/${id}` }));
        const page = await openingPage("chosen-history", "", { history: { currentIndex: 1, entries } });
        t.after(page.close);
        assert.equal((await page.run({ action })).done, true);
        const moves = page.chrome.calls.filter(([method]) => method === "Page.navigateToHistoryEntry");
        assert.deepEqual(moves.map(([, , params]) => params.entryId), [action === "back" ? 11 : 13]);
    });
}

for (const request of [{ action: "back" }, { action: "navigate", url: "https://example.test/next" },
    { action: "open", tab: undefined, url: "https://example.test/next" }]) {
    test(`${request.action} is not called a failure when the person stops the reading after it`, async () => {
        const page = await openingPage(`stopped-${request.action}`, "https://example.test/", { stays: true });
        const stop = new AbortController();
        const send = page.chrome.debugger.sendCommand;
        page.chrome.debugger.sendCommand = async (...args) => {
            if (args[1] === "Page.navigateToHistoryEntry") {
                page.chrome.emitUpdated(1, { url: "https://example.test/" });
            }
            if (args[1] === "Accessibility.getFullAXTree") {
                stop.abort(new DOMException("Paused.", "AbortError"));
                return await new Promise(() => {});
            }
            return await send(...args);
        };
        const changed = page.chrome.tabs.update;
        page.chrome.tabs.update = async (id, details) => {
            const tab = await changed(id, details);
            if (details.url) page.chrome.emitUpdated(id, details);
            return tab;
        };
        const result = await page.run({ ...request, read: true }, stop.signal);
        assert.deepEqual([result.done, result.reason, result.page], [true, "paused", undefined]);
        assert.match(result.note, /Do not repeat/u);
        await page.close();
    });
}

test("an answer to a stop keeps what was said about the action, however often it is made", () => {
    const click = { action: "click" };
    const once = control.doneBeforeStop(click, { done: true, note: "Only one click was sent.", page: {} });
    assert.match(once.note, /^Only one click was sent\. The person stopped/u);
    assert.deepEqual(control.doneBeforeStop(click, once), once);
    assert.equal(control.doneBeforeStop(click, { error: "No tab" }), null);
    assert.equal(control.doneBeforeStop({ action: "read" }, { tab: 1, text: "Private" }), null);
});

test("a finished touch action stays done when the person stops access while the page answers it", async () => {
    const mobile = fakeMobileChrome();
    globalThis.chrome = mobile;
    try {
        const driver = await import(`../../src/Drover.Chromium/control.js?touch-stop=${Date.now()}`);
        await driver.share(1, identity.origin);
        const stop = new AbortController();
        const inject = mobile.scripting.executeScript;
        mobile.scripting.executeScript = async details => {
            const { action } = details.args?.[2] ?? {};
            if (action === "click") {
                stop.abort(new DOMException("Paused.", "AbortError"));
                return [{ frameId: 0, result: { done: true } }];
            }
            return await inject(details);
        };
        const result = await driver.execute({ ...identity, action: "click", tab: 1, element: "m1" }, stop.signal);
        assert.deepEqual([result.done, result.reason], [true, "paused"]);
        await driver.forgetAll();
    } finally {
        globalThis.chrome = chrome;
    }
});

async function privatePage(name, ends = true) {
    const browser = fakeChrome();
    globalThis.chrome = browser;
    const logged = [];
    const log = text => {
        logged.push([text, Date.now()]);
        browser.emitConsole(1, ...logged.at(-1));
    };
    const send = browser.debugger.sendCommand;
    browser.debugger.sendCommand = async (...args) => {
        // The browser repeats what the page logged before, with its own time, whoever attaches.
        if (args[1] === "Runtime.enable") for (const entry of logged) browser.emitConsole(1, ...entry);
        if (args[2]?.expression?.startsWith("globalThis.__droverHandoff(")) {
            log("typed private words");
            await later();
            return { result: { value: ends } };
        }
        return await send(...args);
    };
    let loads = 0;
    const load = async () => await import(`../../src/Drover.Chromium/control.js?${name}${++loads}=${Date.now()}`);
    return {
        browser, load, log,
        enter: driver => driver.execute({ ...identity, action: "handoff", tab: 1, find: "password" }),
        seen: async driver => (await driver.execute({ ...identity, action: "console", tab: 1 })).entries.map(entry => entry.text),
    };
}

function later() {
    return new Promise(resolve => setTimeout(resolve, 5));
}

test("what the page logged during a private entry stays out of the console, also after the add-on slept or was reloaded", async () => {
    try {
        const { browser, load, log, enter, seen } = await privatePage("entry");
        const first = await load();
        await first.share(1, identity.origin);
        log("before");
        assert.deepEqual(await seen(first), ["before"], "an ordinary page keeps its earlier output");
        await first.release();
        assert.deepEqual(await seen(first), ["before"], "output that comes again is not listed twice");
        await enter(first);
        assert.deepEqual(await seen(first), []);
        await first.release();
        const second = await load();
        assert.deepEqual(await seen(second), []);
        await later();
        log("later output");
        assert.deepEqual(await seen(second), ["later output"]);
        await second.release();
        browser.reloadExtension();
        const third = await load();
        await third.share(1, identity.origin);
        assert.deepEqual(await seen(third), []);
        // The person goes back to the page, and the browser repeats what it logged there.
        browser.emitNavigated(1, "https://example.test/next");
        browser.emitConsole(1, "typed private words", Date.now() - 1_000);
        await later();
        log("next page");
        assert.deepEqual(await seen(third), ["next page"]);
        await third.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("a private entry that ended without Continue keeps the console closed until another page is there", async () => {
    try {
        const { browser, load, log, enter, seen } = await privatePage("unfinished", false);
        const driver = await load();
        await driver.share(1, identity.origin);
        await assert.rejects(enter(driver), /handoff was stopped/u);
        await later();
        log("still typing");
        assert.deepEqual(await seen(driver), []);
        await driver.release();
        log("and typing");
        assert.deepEqual(await seen(driver), []);
        // The add-on is reloaded while the person types.
        browser.reloadExtension();
        const second = await load();
        await second.share(1, identity.origin);
        await later();
        log("and on");
        assert.deepEqual(await seen(second), []);
        browser.emitNavigated(1, "https://example.test/next");
        await later();
        log("next page");
        assert.deepEqual(await seen(second), ["next page"]);

        await assert.rejects(enter(second), /handoff was stopped/u);
        await second.release();
        // No one tells of a page that is replaced while access is paused.
        browser.replacePage();
        await second.execute({ ...identity, action: "read", tab: 1 });
        await later();
        log("page of its own");
        assert.deepEqual(await seen(second), ["page of its own"]);
        await second.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("a private entry the person was never asked for leaves the console open", async () => {
    try {
        const { browser, load, log, enter, seen } = await privatePage("unasked");
        const driver = await load();
        await driver.share(1, identity.origin);
        const send = browser.debugger.sendCommand;
        browser.debugger.sendCommand = async (...args) => {
            if (args[1] === "DOM.focus") throw new Error("Element is not focusable");
            return await send(...args);
        };
        await assert.rejects(enter(driver), /not focusable/u);
        log("still here");
        assert.deepEqual(await seen(driver), ["still here"]);
        await driver.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("a dialog that was open when access stopped does not lock the tab for good", async () => {
    const browser = fakeChrome();
    globalThis.chrome = browser;
    try {
        const driver = await import(`../../src/Drover.Chromium/control.js?dialog=${Date.now()}`);
        await driver.share(1, identity.origin);
        await driver.execute({ ...identity, action: "read", tab: 1 });
        browser.emitDialog(1);
        await assert.rejects(driver.execute({ ...identity, action: "read", tab: 1 }), /dialog is open/u);
        const send = browser.debugger.sendCommand;
        browser.debugger.sendCommand = async (...args) => {
            const result = await send(...args);
            // A page behind a dialog answers once the person has closed it.
            return args[2]?.expression === "globalThis.__droverRemove?.()" ? await new Promise(() => {}) : result;
        };
        const started = performance.now();
        await driver.release();
        assert(performance.now() - started < 800, "stopping waited for the page behind the dialog");
        const [removed, detached] = [call => call[2]?.expression === "globalThis.__droverRemove?.()", call => call[0] === "detach"]
            .map(wanted => browser.calls.findIndex(wanted));
        assert(removed !== -1 && removed < detached, "the page was left with the mark of a bot that has stopped");
        assert.match((await driver.execute({ ...identity, action: "read", tab: 1 })).text, /Continue/u);
        browser.debugger.sendCommand = send;
        await driver.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("a page that never answers cannot hold an attach up", async t => {
    const browser = fakeChrome();
    globalThis.chrome = browser;
    const timeout = AbortSignal.timeout;
    const limits = [];
    t.mock.method(AbortSignal, "timeout", ms => {
        limits.push(ms);
        return timeout.call(AbortSignal, ms / 100);
    });
    // A signal's own timer does not keep Node running.
    const running = setInterval(() => {}, 1_000);
    const send = browser.debugger.sendCommand;
    browser.debugger.sendCommand = async (...args) => {
        const result = await send(...args);
        return args[1] === "Accessibility.enable" ? await new Promise(() => {}) : result;
    };
    try {
        const driver = await import(`../../src/Drover.Chromium/control.js?frozen=${Date.now()}`);
        await driver.share(1, identity.origin);
        await assert.rejects(driver.execute({ ...identity, action: "read", tab: 1 }), /did not respond/u);
        assert.equal(limits[0], 10_000);
        assert.equal(browser.calls.filter(([method]) => method === "detach").length, 1);
        browser.debugger.sendCommand = send;
        assert.match((await driver.execute({ ...identity, action: "read", tab: 1 })).text, /Continue/u);
        await driver.release();
    } finally {
        clearInterval(running);
        globalThis.chrome = chrome;
    }
});

test("a page that replaced the pressed one is never sent the release, and the tab can be used again", async () => {
    const page = await openingPage("replaced", "https://example.test/", { stays: true });
    const send = page.chrome.debugger.sendCommand;
    page.chrome.debugger.sendCommand = async (...args) => {
        if (args[2]?.expression?.startsWith("window === window.top")) return { result: { value: true } };
        const result = await send(...args);
        if (args[2]?.type === "mousePressed") {
            // The new page is there at once, so only its own world tells it from the one before.
            page.chrome.emitUpdated(1, { url: "https://example.test/" });
            page.chrome.emitWorld(1, 100);
            await new Promise(resolve => setTimeout(resolve, 5));
        }
        return result;
    };
    const result = await page.run({ action: "click", element: "e19" });
    assert.equal(result.done, true);
    assert.match(result.note, /before the key or button was let go/u);
    assert(!page.chrome.calls.some(call => call[2]?.type === "mouseReleased"));
    const attaches = () => page.chrome.calls.filter(([method]) => method === "attach").length;
    const before = attaches();
    assert.match((await page.run({ action: "read" })).text, /Continue/u);
    assert.equal(attaches(), before + 1);
    await page.close();
});

test("a chord that changes the address lets every key go", async () => {
    const page = await openingPage("chord", "https://example.test/", { stays: true });
    const send = page.chrome.debugger.sendCommand;
    page.chrome.debugger.sendCommand = async (...args) => {
        const result = await send(...args);
        if (args[2]?.type === "keyDown") page.chrome.emitUpdated(1, { url: "https://example.test/#sent" });
        return result;
    };
    assert.equal((await page.run({ action: "key", keys: ["control", "enter"] })).done, true);
    const ends = page.chrome.calls.filter(call => call[2]?.type === "keyUp").map(call => call[2].key);
    assert.deepEqual(ends, ["Enter", "Control"]);
    await page.close();
});

test("a chord says so when the page changed before its last key was let go", async () => {
    const page = await openingPage("held", "https://example.test/", { stays: true });
    const send = page.chrome.debugger.sendCommand;
    page.chrome.debugger.sendCommand = async (...args) => {
        if (args[2]?.expression?.startsWith("window === window.top")) return { result: { value: true } };
        const result = await send(...args);
        if (args[2]?.type === "keyUp" && args[2].key === "Enter") {
            page.chrome.emitUpdated(1, { url: "https://example.test/" });
            page.chrome.emitWorld(1, 100);
            await later();
        }
        return result;
    };
    const result = await page.run({ action: "key", keys: ["control", "enter"] });
    assert.equal(result.done, true);
    assert.match(result.note, /before the key or button was let go/u);
    await page.close();
});

test("a page too busy to answer cannot hold an action up", async () => {
    const page = await openingPage("busy", "https://example.test/", { busy: true, stays: true });
    // A signal's own timer does not keep Node running.
    const running = setInterval(() => {}, 1_000);
    const started = performance.now();
    const result = await page.run({ action: "click", element: "e19", read: true });
    assert.equal(result.done, true);
    assert.match(result.page.tree, /button "Continue"/u);
    assert(performance.now() - started < 3_000);
    clearInterval(running);
    await page.close();
});

test("a picture nobody asked for never shows a filled protected field", async () => {
    const nodes = [{ role: { value: "button" }, name: { value: "Continue" }, backendDOMNodeId: 19 }];
    const page = await openingPage("secret", "https://example.test/", { secret: true, stays: true, nodes });
    const result = await page.run({ action: "click", x: 20, y: 20, read: true, picture: true });
    assert.equal(result.done, true);
    assert.doesNotMatch(result.page.tree, /secret/u);
    assert.equal("picture" in result || "picture" in result.page, false);
    await page.close();

    // A script cannot open a closed root, so what may hold text in one is handed to the check.
    const rooted = await openingPage("rooted", "https://example.test/", {
        stays: true, nodes, strings: ["open", "closed", "user-agent", "INPUT", "#text", "DIV", "IFRAME", "role", "class", "textbox", "button"],
        shadow: [[0, 3, 30], [1, 6, 31], [1, 4, 32], [1, 5, 33, 8, 10, 7, 9], [1, 5, 34, 8, 7], [2, 3, 35], [1, 5, 36, 7, 10]],
    });
    assert.equal(typeof (await rooted.run({ action: "click", x: 20, y: 20, read: true, picture: true })).picture, "string");
    const check = rooted.chrome.calls.findLast(call => call[2]?.functionDeclaration?.startsWith("function holdsSecret"));
    assert.deepEqual(check[2].arguments.slice(4), Array(3).fill({ objectId: "field" }));
    const handed = rooted.chrome.calls.filter(call => call[0] === "DOM.resolveNode" && call[2].objectGroup?.startsWith("drover-picture-"));
    assert.deepEqual(handed.map(call => call[2].backendNodeId), [30, 31, 33]);
    await rooted.close();

    // The page cannot always tell. What `read` keeps back counts by itself.
    const kept = await openingPage("kept", "https://example.test/", { stays: true });
    const covered = await kept.run({ action: "click", x: 20, y: 20, read: true, picture: true });
    assert.equal(covered.done, true);
    assert.equal("picture" in covered || "picture" in covered.page, false);
    await kept.close();
});

test("a page used by its picture answers with the next one, and only when it is asked for", async () => {
    const page = await openingPage("pictured", "https://example.test/", { nodes: [], wordless: true, stays: true });
    const point = { action: "click", x: 20, y: 20, read: true };
    const blind = await page.run(point);
    assert.deepEqual([blind.done, blind.page.tree], [true, ""]);
    assert.equal("picture" in blind || "picture" in blind.page, false);
    const size = { width: 800, height: 600, cssWidth: 800, cssHeight: 600 };
    // A point is a place in a picture. A key is not, but this page has no control to go by.
    for (const action of [point, { action: "key", keys: ["ArrowUp"], read: true }]) {
        const seen = await page.run({ ...action, picture: true });
        assert.equal(seen.done, true);
        assert.equal(seen.picture, "cG5n");
        assert.deepEqual(seen.page.picture, size);
    }
    const capture = page.chrome.calls.findLast(call => call[0] === "Page.captureScreenshot");
    assert.deepEqual([capture[2].format, capture[2].quality], ["jpeg", 85]);
    await page.close();

    const opened = await openingPage("wordless", "https://example.test/next", { nodes: [] });
    const next = await opened.run({ ...point, picture: true });
    assert.deepEqual([next.page.url, next.page.tree, next.picture], ["https://example.test/next", "", "cG5n"]);
    await opened.close();

    const named = await openingPage("named", "https://example.test/");
    const words = await named.run({ action: "key", keys: ["tab"], read: true, picture: true });
    assert.match(words.page.tree, /button "Continue"/u);
    assert.equal("picture" in words, false, "a page with named controls needs no picture");
    await named.close();
});

test("a picture that cannot be taken leaves the action and its page as they are", async () => {
    const page = await openingPage("unpictured", "https://example.test/", { nodes: [], wordless: true, stays: true });
    const send = page.chrome.debugger.sendCommand;
    page.chrome.debugger.sendCommand = async (...args) => {
        if (args[1] === "Page.captureScreenshot" && args[2].quality !== 1) throw new Error("No surface");
        return await send(...args);
    };
    const result = await page.run({ action: "click", x: 20, y: 20, read: true, picture: true });
    assert.equal(result.done, true);
    assert.equal(result.page.url, "https://example.test/");
    assert.equal("picture" in result || "picture" in result.page, false);
    await page.close();
});

test("a page that cannot be read never turns a delivered action into a failure", async () => {
    const page = await openingPage("unread", "https://example.test/next");
    const send = page.chrome.debugger.sendCommand;
    page.chrome.debugger.sendCommand = async (...args) => {
        if (args[1] === "Accessibility.getFullAXTree") throw new Error("The tree is unavailable.");
        return await send(...args);
    };
    assert.deepEqual(await page.run({ action: "key", keys: ["tab"], read: true }), { done: true });
    // What was not read may hold something private, so no picture of it comes unasked either.
    assert.deepEqual(await page.run({ action: "click", x: 20, y: 20, read: true, picture: true }), { done: true });
    await page.close();
});

test("pilot does not infer a unique or missing control from a truncated tree", async () => {
    await control.release();
    const nodes = Array.from({ length: 101 }, (_, index) => ({
        role: { value: "button" }, name: { value: `Item ${index}` }, backendDOMNodeId: index + 1,
    }));
    const longChrome = fakeChrome({ nodes });
    globalThis.chrome = longChrome;
    const longControl = await import(`../../src/Drover.Chromium/control.js?long=${Date.now()}`);
    await longControl.share(1, identity.origin);
    const named = await longControl.execute({
        ...identity, action: "pilot", tab: 1,
        steps: [{ do: "click", on: '"Item 0"' }],
    });
    assert.equal(named.ran, 0);
    assert.equal(named.stop, "ambiguous");
    const absent = await longControl.execute({
        ...identity, action: "pilot", tab: 1,
        steps: [{ do: "wait", gone: "Never present" }],
    });
    assert.equal(absent.ran, 0);
    assert.equal(absent.stop, "ambiguous");
    assert(!longChrome.calls.some(([method]) => method === "Input.dispatchMouseEvent"));
    await longControl.forgetAll();
    globalThis.chrome = chrome;
});

test("the visible pointer is a highlighted arrow", async () => {
    await control.execute({ ...identity, action: "move", tab: 1, x: 80, y: 90 });
    const source = chrome.calls.findLast(call => call[0] === "Page.addScriptToEvaluateOnNewDocument")?.[2]?.source ?? "";
    assert.match(source, /<svg viewBox="0 0 30 38"/u);
    assert.match(source, /stroke="#352768"/u);
    assert.match(source, /drop-shadow\(0 0 12px #8f7cff\)/u);
    assert.doesNotMatch(source, /clip-path/u);
    assert.match(source, /setTimeout\(\(\)=>/u);
    assert.match(source, /300000/u);
});

test("a screenshot over 4 MiB is refused", async () => {
    await control.release();
    const largeChrome = fakeChrome({ screenshot: "A".repeat(5_592_408) });
    globalThis.chrome = largeChrome;
    const largeControl = await import(`../../src/Drover.Chromium/control.js?large=${Date.now()}`);
    await largeControl.share(1, identity.origin);
    await assert.rejects(largeControl.execute({ ...identity, action: "screenshot", tab: 1 }), /over 4 MiB/);
    await largeControl.forgetAll();
    globalThis.chrome = chrome;
});

test("release promptly cancels a tab still opening", async () => {
    await control.release();
    const pendingChrome = fakeChrome({ pendingOpen: true });
    globalThis.chrome = pendingChrome;
    const pendingControl = await import(`../../src/Drover.Chromium/control.js?pending=${Date.now()}`);
    const opening = pendingControl.execute({ ...identity, action: "open", url: "https://opening.test/" });
    await new Promise(resolve => setImmediate(resolve));
    await pendingControl.release();
    await assert.rejects(opening, /stopped/);
    globalThis.chrome = chrome;
});

test("console output is bounded and redacts common secrets", async () => {
    await control.execute({ ...identity, action: "read", tab: 1 });
    chrome.emitConsole(1, "token=secret-value");
    const result = await control.execute({ ...identity, action: "console", tab: 1 });
    assert.deepEqual(result.entries, [{ level: "log", text: "token=[redacted]" }]);
    chrome.emitConsole(1, "Authorization: Bearer secret-value");
    const authorization = await control.execute({ ...identity, action: "console", tab: 1, offset: 1 });
    assert.deepEqual(authorization.entries, [{ level: "log", text: "authorization=[redacted]" }]);
});

test("network diagnostics contain bounded metadata without request addresses", async () => {
    const result = await control.execute({ ...identity, action: "network", tab: 1 });
    assert.deepEqual(result.entries, [{
        initiator: "fetch", durationMs: 12, transferBytes: 256,
        decodedBytes: 512, status: 200, protocol: "h2",
    }]);
    assert.equal(JSON.stringify(result).includes("http"), false);
});

test("sensitive input handoff focuses a protected field without receiving its value", async () => {
    const result = await control.execute({ ...identity, action: "handoff", tab: 1, find: "password" });
    assert.deepEqual(result, { done: true, userEntered: true });
    assert(chrome.calls.some(call => call[0] === "DOM.focus" && call[2].backendNodeId === 20));
    assert.equal(chrome.calls.some(call => call[0] === "Input.insertText" && call[2].text), false);
});

test("console capture is suspended for the entire sensitive input handoff", async () => {
    const browser = fakeChrome();
    globalThis.chrome = browser;
    try {
        let finish;
        const send = browser.debugger.sendCommand;
        browser.debugger.sendCommand = async (...args) => {
            if (args[1] === "Runtime.evaluate" && args[2].expression?.startsWith("globalThis.__droverHandoff(")) {
                return await new Promise(resolve => { finish = () => resolve({ result: { value: true } }); });
            }
            return await send(...args);
        };
        const driver = await import(`../../src/Drover.Chromium/control.js?handoff=${Date.now()}`);
        await driver.share(1, identity.origin);
        const pending = driver.execute({ ...identity, action: "handoff", tab: 1, find: "password" });
        while (!finish) await new Promise(resolve => setImmediate(resolve));
        browser.emitConsole(1, "password=person-entered-value");
        finish();
        await pending;
        assert.deepEqual((await driver.execute({ ...identity, action: "console", tab: 1 })).entries, []);
        await driver.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("typing requires a known non-password element", async () => {
    await assert.rejects(control.execute({ ...identity, action: "type", tab: 1, text: "hello" }), /needs an element/);
    const result = await control.execute({ ...identity, action: "type", tab: 1, element: "e19", text: "hello" });
    assert.deepEqual(result, { done: true });
    await control.execute({ ...identity, action: "type", tab: 1, element: "e21", text: "  keep me  " });
    assert(chrome.calls.some(call => call[0] === "Input.insertText" && call[2].text === "  keep me  "));
    await assert.rejects(control.execute({ ...identity, action: "type", tab: 1, element: "e22", text: "no" }), /sensitive field/);
});

test("read paging advances text and elements together", async () => {
    const result = await control.execute({ ...identity, action: "read", tab: 1, offset: 1 });
    assert.equal(result.text, "button Continue\ntextbox");
    assert.equal(result.elements[0].ref, "e19");
});

test("scroll defaults to the viewport center and 500 pixels", async () => {
    await control.execute({ ...identity, action: "scroll", tab: 1, direction: "down" });
    const wheel = chrome.calls.findLast(call => call[0] === "Input.dispatchMouseEvent" && call[2].type === "mouseWheel");
    assert.deepEqual({ x: wheel[2].x, y: wheel[2].y, deltaY: wheel[2].deltaY }, { x: 400, y: 300, deltaY: 500 });
});

test("safe modifier chords dispatch through the controlled page", async () => {
    const result = await control.execute({ ...identity, action: "key", tab: 1, keys: ["control", "a"] });
    assert.deepEqual(result, { done: true });
    assert(chrome.calls.some(call => call[0] === "Input.dispatchKeyEvent" && call[2].code === "KeyA" && call[2].modifiers === 2));
    await control.execute({ ...identity, action: "key", tab: 1, keys: ["Ctrl", "3"] });
    assert(chrome.calls.some(([method, , event]) => method === "Input.dispatchKeyEvent"
        && event.code === "Digit3" && event.windowsVirtualKeyCode === 51 && event.modifiers === 2));
    for (const key of ["c", "v", "x"]) {
        await assert.rejects(control.execute({ ...identity, action: "key", tab: 1, keys: ["ctrl", key] }), /Clipboard/);
    }
});

test("sharing preserves an existing user tab group", async () => {
    await control.release();
    const otherChrome = fakeChrome();
    otherChrome.tabs.get = async () => ({ id: 8, title: "Grouped", url: "https://grouped.test/", incognito: false, groupId: 42 });
    globalThis.chrome = otherChrome;
    const otherControl = await import(`../../src/Drover.Chromium/control.js?group=${Date.now()}`);
    await otherControl.share(8, identity.origin);
    await otherControl.execute({ ...identity, action: "read", tab: 8 });
    assert.equal(otherChrome.calls.some(call => call[0] === "group"), false);
    globalThis.chrome = chrome;
});

test("one session group survives new tabs, user tab switches, and connector recovery", async () => {
    await control.release();
    const browser = fakeChrome();
    globalThis.chrome = browser;
    try {
        const firstDriver = await import(`../../src/Drover.Chromium/control.js?stable-group=${Date.now()}`);
        const first = await firstDriver.execute({ ...identity, action: "open", url: "https://first.test/" });
        const second = await firstDriver.execute({ ...identity, action: "open", url: "https://second.test/" });
        assert.equal((await browser.tabs.get(first.tab)).active, false);
        assert.equal((await browser.tabs.get(second.tab)).active, false);
        assert.deepEqual(browser.calls.filter(([method]) => method === "group").map(([, details]) => details), [
            { tabIds: [first.tab] },
            { tabIds: [second.tab], groupId: 7 },
        ]);
        assert.equal(browser.calls.filter(([method]) => method === "tabGroup").length, 1);

        await firstDriver.release();
        const recoveredDriver = await import(`../../src/Drover.Chromium/control.js?recovered-group=${Date.now()}`);
        const recovered = await recoveredDriver.execute({ ...identity, action: "open", url: "https://recovered.test/" });
        const selected = await browser.tabs.create({ url: "https://selected.test/", active: true });
        await recoveredDriver.share(selected.id, identity.origin);
        await recoveredDriver.execute({ ...identity, action: "read", tab: selected.id });

        const groups = browser.calls.filter(([method]) => method === "group").map(([, details]) => details);
        assert.deepEqual(groups.at(-2), { tabIds: [recovered.tab], groupId: 7 });
        assert.deepEqual(groups.at(-1), { tabIds: [selected.id], groupId: 7 });
        assert.equal(browser.calls.filter(([method]) => method === "tabGroup").length, 1);
        await recoveredDriver.forgetAll();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("a tab dragged out of its managed group loses access and is not regrouped", async () => {
    await control.release();
    const groupChrome = fakeChrome();
    globalThis.chrome = groupChrome;
    const groupControl = await import(`../../src/Drover.Chromium/control.js?dragged=${Date.now()}`);
    await groupControl.share(1, identity.origin);
    await groupControl.execute({ ...identity, action: "read", tab: 1 });
    groupChrome.setGroup(1, -1);
    await assert.rejects(groupControl.execute({ ...identity, action: "read", tab: 1 }), /left its Drover control group/);
    await groupControl.execute({ ...identity, action: "open", url: "https://new.test/" });
    const latest = groupChrome.calls.filter(call => call[0] === "group").at(-1);
    assert.deepEqual(latest[1].tabIds, [2]);
    await groupControl.forgetAll();
    globalThis.chrome = chrome;
});

test("mobile Chromium keeps strict ownership without a tab-groups API", async () => {
    await control.release();
    const mobileChrome = fakeMobileChrome();
    globalThis.chrome = mobileChrome;
    const mobileControl = await import(`../../src/Drover.Chromium/control.js?mobile=${Date.now()}`);
    await mobileControl.share(1, identity.origin);
    const result = await mobileControl.execute({ ...identity, action: "read", tab: 1 });
    assert.equal(result.text, "button Continue");
    assert.equal(result.url, "https://example.test/");
    assert.deepEqual(result.capabilities, { tabScreenshot: false, nativeInput: false });
    assert.equal(mobileChrome.calls.some(call => call[0] === "group"), false);
    const pilot = await mobileControl.execute({
        ...identity, action: "pilot", tab: 1,
        steps: [{ do: "click", element: "m1" }], picture: true, settleMs: 0,
    });
    assert.equal(pilot.ran, 1);
    assert.equal(pilot.stop, "done");
    assert.match(pilot.tree, /^\[m1\] button "Continue"/mu);
    assert.equal("picture" in pilot, false);
    const clicked = await mobileControl.execute({ ...identity, action: "click", tab: 1, element: "m1", read: true, picture: true });
    assert.deepEqual([clicked.page.url, clicked.page.tree.split("\n")[0], "picture" in clicked], ["https://example.test/", '[m1] button "Continue"', false]);
    const opened = await mobileControl.execute({ ...identity, action: "open", url: "https://new.test/", read: true });
    assert.equal(opened.page.url, "https://new.test/");
    await mobileChrome.tabs.update(1, { url: "https://drover.test/private" });
    await assert.rejects(mobileControl.execute({ ...identity, action: "read", tab: 1 }), /ordinary web tabs/);
    await mobileControl.forgetAll();
    globalThis.chrome = chrome;
});

test("release detaches every controlled tab and clears pending shares", async () => {
    await control.forgetAll();
    await control.share(1, identity.origin);
    await control.release();
    await assert.rejects(control.execute({ ...identity, action: "read", tab: 1 }), /Share it/);

    await control.share(1, identity.origin);
    await control.execute({ ...identity, action: "read", tab: 1 });
    const start = chrome.calls.length;
    await control.release();
    const detached = chrome.calls.slice(start).filter(([method]) => method === "detach");
    assert.deepEqual(detached.map(([, source]) => source.tabId), [1]);
});

test("trusted Stop binding notifies the coordinator and releases control", async () => {
    await control.execute({ ...identity, action: "read", tab: 1 });
    let stopped = 0;
    const start = chrome.calls.length;
    let release;
    control.setStopHandler(() => {
        stopped += 1;
        release = control.release();
        return release;
    });
    try {
        chrome.emitStop(1);
        await release;
        assert.equal(stopped, 1);
        assert(chrome.calls.slice(start).some(call => call[0] === "detach"));
    } finally {
        control.setStopHandler(undefined);
    }
});

test("a debugger attach finishing after release is detached before it can inspect the page", async () => {
    const pending = fakeChrome();
    globalThis.chrome = pending;
    try {
        let complete;
        pending.debugger.attach = () => new Promise(resolve => { complete = resolve; });
        const driver = await import(`../../src/Drover.Chromium/control.js?attaching=${Date.now()}`);
        await driver.share(1, identity.origin);
        const read = driver.execute({ ...identity, action: "read", tab: 1 });
        await new Promise(resolve => setImmediate(resolve));
        assert.equal(typeof complete, "function");
        const stopped = driver.release();
        complete();
        await assert.rejects(read, /stopped/);
        await stopped;
        assert(pending.calls.some(([method]) => method === "detach"));
        assert(!pending.calls.some(([method]) => method === "Page.enable"));
    } finally {
        globalThis.chrome = chrome;
    }
});

test("revocation during focus never dispatches text", async () => {
    const browser = fakeChrome();
    globalThis.chrome = browser;
    try {
        const revoked = new AbortController();
        const send = browser.debugger.sendCommand;
        browser.debugger.sendCommand = async (...args) => {
            const result = await send(...args);
            if (args[1] === "DOM.focus") revoked.abort();
            return result;
        };
        const driver = await import(`../../src/Drover.Chromium/control.js?focus=${Date.now()}`);
        await driver.share(1, identity.origin);
        await assert.rejects(driver.execute({
            ...identity, action: "type", element: "e21", tab: 1, text: "cancelled",
        }, revoked.signal), { name: "AbortError" });
        assert(browser.calls.some(([method]) => method === "DOM.focus"));
        assert(!browser.calls.some(([method]) => method === "Input.insertText"));
        await driver.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("a field marked sensitive during selection never receives replacement text", async () => {
    const browser = fakeChrome();
    globalThis.chrome = browser;
    try {
        const driver = await import(`../../src/Drover.Chromium/control.js?sensitivity=${Date.now()}`);
        await driver.share(1, identity.origin);
        const send = browser.debugger.sendCommand;
        let selected = false;
        browser.debugger.sendCommand = async (...args) => {
            const result = await send(...args);
            if (args[1] === "Runtime.callFunctionOn") selected = true;
            if (selected && args[1] === "DOM.describeNode") {
                return { node: { attributes: ["autocomplete", "one-time-code"] } };
            }
            return result;
        };
        await assert.rejects(driver.execute({
            ...identity, action: "type", element: "e21", tab: 1, text: "cancelled",
        }), /sensitive/u);
        assert(!browser.calls.some(([method]) => method === "Input.insertText"));
        await driver.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("leaving the control group during selection prevents replacement", async () => {
    const browser = fakeChrome();
    globalThis.chrome = browser;
    try {
        const driver = await import(`../../src/Drover.Chromium/control.js?selection=${Date.now()}`);
        await driver.share(1, identity.origin);
        const send = browser.debugger.sendCommand;
        browser.debugger.sendCommand = async (...args) => {
            const result = await send(...args);
            if (args[1] === "Runtime.callFunctionOn") browser.setGroup(1, -1);
            return result;
        };
        await assert.rejects(driver.execute({
            ...identity, action: "type", element: "e21", tab: 1, text: "cancelled",
        }), /left its Drover control group/u);
        assert(!browser.calls.some(([method]) => method === "Input.insertText"));
        await driver.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("background input does not take over the person's active tab", async () => {
    const browser = fakeChrome();
    globalThis.chrome = browser;
    try {
        const driver = await import(`../../src/Drover.Chromium/control.js?background-input=${Date.now()}`);
        await browser.tabs.update(1, { active: false });
        await driver.share(1, identity.origin);
        await driver.execute({ ...identity, action: "read", tab: 1 });
        assert.equal((await browser.tabs.get(1)).active, false);
        const update = browser.tabs.update;
        browser.tabs.update = async (id, details) => {
            assert.notDeepEqual(details, { active: true });
            return update(id, details);
        };
        await driver.execute({ ...identity, action: "click", tab: 1, x: 20, y: 20 });
        assert(browser.calls.some(([method]) => method.startsWith("Input.")));
        browser.tabs.update = update;
        await driver.execute({ ...identity, action: "activate", tab: 1 });
        assert.equal((await browser.tabs.get(1)).active, true);
        await driver.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("sensitive handoff activates the tab and rechecks its group before focusing", async () => {
    const browser = fakeChrome();
    globalThis.chrome = browser;
    try {
        const driver = await import(`../../src/Drover.Chromium/control.js?handoff-activation=${Date.now()}`);
        await browser.tabs.update(1, { active: false });
        await driver.share(1, identity.origin);
        await driver.execute({ ...identity, action: "read", tab: 1 });
        const update = browser.tabs.update;
        browser.tabs.update = async (id, details) => {
            assert.deepEqual(details, { active: true });
            browser.setGroup(id, -1);
            return await update(id, details);
        };
        await assert.rejects(driver.execute({
            ...identity, action: "handoff", tab: 1, find: "password",
        }), /left its Drover control group/u);
        assert(!browser.calls.some(([method]) => method === "DOM.focus"));
        await driver.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("a second same-frame context without an overlay cannot redirect pointer updates or Stop", async () => {
    const browser = fakeChrome();
    globalThis.chrome = browser;
    try {
        const driver = await import(`../../src/Drover.Chromium/control.js?duplicate=${Date.now()}`);
        await driver.share(1, identity.origin);
        await driver.execute({ ...identity, action: "read", tab: 1 });
        browser.emitWorld(1, 101);
        await new Promise(resolve => setImmediate(resolve));
        await driver.execute({ ...identity, action: "move", tab: 1, x: 410, y: 301 });
        const pointer = browser.calls.findLast(([method, , params]) => method === "Runtime.evaluate"
            && params.expression.startsWith("globalThis.__droverPointer("));
        assert.equal(pointer[2].contextId, 99);
        let stopped = false;
        driver.setStopHandler(() => { stopped = true; });
        browser.emitStop(1);
        assert(stopped);
        await driver.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("a fresh read waits through an empty tree and omits protected descendants", async () => {
    const browser = fakeChrome();
    globalThis.chrome = browser;
    try {
        const driver = await import("../../src/Drover.Chromium/control.js?late-tree");
        await driver.share(1, identity.origin);
        const send = browser.debugger.sendCommand;
        let reads = 0;
        browser.debugger.sendCommand = async (...args) => {
            if (args[1] !== "Accessibility.getFullAXTree") return send(...args);
            if (++reads === 1) return { nodes: [{ role: { value: "RootWebArea" }, name: { value: "Loading" } }] };
            return { nodes: [
                { nodeId: "1", backendDOMNodeId: 42, role: { value: "textbox" }, name: { value: "One-time code" } },
                { nodeId: "2", parentId: "1", role: { value: "StaticText" }, name: { value: "private" } },
                { nodeId: "3", backendDOMNodeId: 43, role: { value: "button" }, name: { value: "Ready" } },
            ] };
        };
        const result = await driver.execute({ ...identity, action: "read", tab: 1 });
        assert.equal(reads, 2);
        assert.equal(result.text, "button Ready");
        assert.equal(result.elements[0].ref, "e43");
        await driver.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("a navigation between key events stops the rest of the chord", async () => {
    const browser = fakeChrome();
    globalThis.chrome = browser;
    try {
        const driver = await import("../../src/Drover.Chromium/control.js?mid-chord");
        await driver.share(1, identity.origin);
        const send = browser.debugger.sendCommand;
        browser.debugger.sendCommand = async (...args) => {
            const result = await send(...args);
            if (args[1] === "Input.dispatchKeyEvent") await browser.tabs.update(1, { url: "https://other.test/" });
            return result;
        };
        await assert.rejects(driver.execute({ ...identity, action: "key", tab: 1, keys: ["Ctrl", "a"] }),
            /Stopped after 1 input event/u);
        assert.equal(browser.calls.filter(([method]) => method === "Input.dispatchKeyEvent").length, 1);
        assert(browser.calls.some(([method]) => method === "detach"), "an interrupted chord left its debugger attached");
        await driver.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("a failed screenshot restores the visible control", async () => {
    const browser = fakeChrome();
    globalThis.chrome = browser;
    try {
        const driver = await import("../../src/Drover.Chromium/control.js?capture");
        await driver.share(1, identity.origin);
        const send = browser.debugger.sendCommand;
        browser.debugger.sendCommand = async (...args) => {
            if (args[1] === "Page.captureScreenshot") throw new Error("No surface");
            return send(...args);
        };
        await assert.rejects(driver.execute({ ...identity, action: "screenshot", tab: 1 }), /No surface/u);
        assert.deepEqual(browser.calls.filter(([method]) => method === "Runtime.evaluate")
            .map(([, , params]) => params.expression).filter(value => value.startsWith("globalThis.__droverCapture(")),
        ["globalThis.__droverCapture(true)", "globalThis.__droverCapture(false)"]);
        await driver.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("a protected background link is refused before any pointer movement", async () => {
    const browser = fakeChrome();
    globalThis.chrome = browser;
    try {
        const driver = await import("../../src/Drover.Chromium/control.js?early-link");
        await browser.tabs.update(1, { active: false });
        await driver.share(1, identity.origin);
        const send = browser.debugger.sendCommand;
        browser.debugger.sendCommand = async (...args) => {
            if (args[1] === "Runtime.evaluate" && args[2].expression.includes("function linkAtPoint")) {
                return { result: { value: "https://example.test/?token=private" } };
            }
            return send(...args);
        };
        await assert.rejects(driver.execute({ ...identity, action: "click", tab: 1, element: "e19" }), /protected address/u);
        assert.equal(browser.calls.filter(([method]) => method === "Input.dispatchMouseEvent").length, 0);
        await driver.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("a deferred background pointer gets a draw without replaying the click or activating the tab", async () => {
    const browser = fakeChrome();
    globalThis.chrome = browser;
    try {
        const driver = await import("../../src/Drover.Chromium/control.js?deferred-pointer");
        await browser.tabs.update(1, { active: false });
        await driver.share(1, identity.origin);
        const send = browser.debugger.sendCommand;
        let draw;
        browser.debugger.sendCommand = async (...args) => {
            const result = await send(...args);
            if (args[1] === "Input.dispatchMouseEvent" && args[2].type === "mouseMoved") {
                await new Promise((resolve, reject) => {
                    const timer = setTimeout(() => reject(new Error("No frame requested for deferred input")), 1000);
                    draw = () => { clearTimeout(timer); resolve(); };
                });
            }
            if (args[1] === "Page.captureScreenshot") {
                assert.equal(args[0].tabId, 1);
                draw();
            }
            return result;
        };
        const result = await driver.execute({ ...identity, action: "click", tab: 1, x: 20, y: 20 });
        assert.deepEqual(result, { done: true });
        assert.deepEqual(browser.calls.filter(([method]) => method === "Input.dispatchMouseEvent")
            .map(([, , params]) => params.type), ["mouseMoved", "mousePressed", "mouseReleased"]);
        assert.equal((await browser.tabs.get(1)).active, false);
        await driver.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("a link that becomes protected during hover is checked again before press", async () => {
    const browser = fakeChrome();
    globalThis.chrome = browser;
    try {
        const driver = await import("../../src/Drover.Chromium/control.js?hover-link");
        await browser.tabs.update(1, { active: false });
        await driver.share(1, identity.origin);
        const send = browser.debugger.sendCommand;
        let hovered = false;
        browser.debugger.sendCommand = async (...args) => {
            if (args[1] === "Runtime.evaluate" && args[2].expression.includes("function linkAtPoint")) {
                return { result: { value: hovered ? "https://example.test/?token=private" : "https://example.test/" } };
            }
            if (args[1] === "Input.dispatchMouseEvent" && args[2].type === "mouseMoved") hovered = true;
            return send(...args);
        };
        await assert.rejects(driver.execute({ ...identity, action: "click", tab: 1, element: "e19" }), /protected address/u);
        assert.equal(hovered, true);
        assert(!browser.calls.some(([method, , params]) => method === "Input.dispatchMouseEvent" && params.type === "mousePressed"));
        await driver.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("a page that cannot draw refuses screenshots and input without sending any", async () => {
    const browser = fakeChrome();
    globalThis.chrome = browser;
    try {
        const driver = await import(`../../src/Drover.Chromium/control.js?screen-off=${Date.now()}`);
        await driver.share(1, identity.origin);
        const send = browser.debugger.sendCommand;
        browser.debugger.sendCommand = async (...args) => {
            if (args[1] === "Runtime.evaluate" && args[2].expression === "document.visibilityState") {
                return { result: { value: "hidden" } };
            }
            if (args[1] === "Page.captureScreenshot") {
                browser.calls.push([args[1], args[0], args[2]]);
                return await new Promise(() => {});
            }
            return send(...args);
        };
        await assert.rejects(driver.execute({ ...identity, action: "click", tab: 1, x: 20, y: 20 }), /screen is off.*No input was sent/su);
        await assert.rejects(driver.execute({ ...identity, action: "screenshot", tab: 1 }), /screen is off/u);
        assert.equal(browser.calls.filter(([method]) => method.startsWith("Input.")).length, 0);
        assert(!browser.calls.some(([method, , params]) => method === "Runtime.evaluate"
            && params.expression === "globalThis.__droverCapture(true)"));
        const read = await driver.execute({ ...identity, action: "read", tab: 1 });
        assert.match(read.text, /Welcome/u);
        await driver.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("a hidden page that draws on request still takes input", async () => {
    const browser = fakeChrome();
    globalThis.chrome = browser;
    try {
        const driver = await import(`../../src/Drover.Chromium/control.js?hidden-draws=${Date.now()}`);
        await browser.tabs.update(1, { active: false });
        await driver.share(1, identity.origin);
        const send = browser.debugger.sendCommand;
        browser.debugger.sendCommand = async (...args) => {
            if (args[1] === "Runtime.evaluate" && args[2].expression === "document.visibilityState") {
                return { result: { value: "hidden" } };
            }
            return send(...args);
        };
        const result = await driver.execute({ ...identity, action: "click", tab: 1, x: 20, y: 20 });
        assert.deepEqual(result, { done: true });
        const probe = browser.calls.findIndex(([method]) => method === "Page.captureScreenshot");
        const input = browser.calls.findIndex(([method]) => method.startsWith("Input."));
        assert(probe >= 0 && probe < input, "probe for a frame before the first input event");
        await driver.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("restricted pages, incognito and credential addresses are refused on every navigation path", async () => {
    const browser = fakeChrome();
    globalThis.chrome = browser;
    try {
        const driver = await import(`../../src/Drover.Chromium/control.js?restricted=${Date.now()}`);
        await driver.share(1, identity.origin);
        await driver.execute({ ...identity, action: "read", tab: 1 });
        for (const url of [
            "chrome://settings",
            "https://drover.test/account",
            "https://user:pass@example.test/",
            "https://chromewebstore.google.com/detail/example",
            "https://example.test/?token=private",
        ]) {
            await assert.rejects(driver.execute({ ...identity, action: "navigate", tab: 1, url }), /ordinary HTTP/);
        }
        browser.emitUpdated(1, { url: "chrome://settings" });
        await new Promise(resolve => setImmediate(resolve));
        await assert.rejects(driver.execute({ ...identity, action: "read", tab: 1 }), /Share it/);
        assert(browser.calls.some(([method]) => method === "detach"));
        await driver.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("sharing refuses restricted and incognito tabs", async () => {
    const browser = fakeChrome();
    globalThis.chrome = browser;
    try {
        const driver = await import(`../../src/Drover.Chromium/control.js?share-restricted=${Date.now()}`);
        const tab = await browser.tabs.get(1);
        tab.url = "chrome://settings";
        await assert.rejects(driver.share(1, identity.origin), /ordinary web tabs/);
        tab.url = "https://example.test/";
        tab.incognito = true;
        await assert.rejects(driver.share(1, identity.origin), /ordinary web tabs/);
        await driver.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("pilot scroll steps use 100 CSS pixels per increment with legacy pixel compatibility", async () => {
    const browser = fakeChrome();
    globalThis.chrome = browser;
    try {
        const driver = await import(`../../src/Drover.Chromium/control.js?pilot-scroll=${Date.now()}`);
        await driver.share(1, identity.origin);
        const result = await driver.execute({
            ...identity, action: "pilot", tab: 1, settleMs: 0,
            steps: [
                { do: "scroll", direction: "down", amount: 3 },
                { do: "scroll", direction: "up", amount: 20, x: 100, y: 100 },
                { do: "scroll", direction: "down", amount: 300 },
            ],
        });
        assert.equal(result.ran, 3);
        assert.equal(result.stop, "done");
        const wheels = browser.calls.filter(([method, , params]) =>
            method === "Input.dispatchMouseEvent" && params.type === "mouseWheel").map(([, , params]) => params);
        assert.deepEqual(wheels.map(wheel => wheel.deltaY), [300, -2000, 300]);
        await driver.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("pilot accepts current Python step shapes including null on and key aliases", async () => {
    const browser = fakeChrome();
    globalThis.chrome = browser;
    try {
        const driver = await import(`../../src/Drover.Chromium/control.js?pilot-python=${Date.now()}`);
        await driver.share(1, identity.origin);
        const result = await driver.execute({
            ...identity, action: "pilot", tab: 1, settleMs: 0,
            steps: [
                { do: "type", element: "e21", on: null, text: "Ada" },
                { do: "key", keys: ["esc"] },
                { do: "key", keys: ["return"] },
                { do: "key", keys: ["space"] },
                { do: "click", element: "e19", button: "left" },
                { do: "click", on: 'button "Continue"', button: "left", waitMs: 800 },
            ],
        });
        assert.equal(result.ran, 6);
        assert.equal(result.stop, "done");
        assert(browser.calls.some(([method, , params]) => method === "Input.insertText" && params.text === "Ada"));
        const keyDowns = browser.calls.filter(([method, , params]) =>
            method === "Input.dispatchKeyEvent" && params.type === "keyDown").map(([, , params]) => params.code);
        assert.deepEqual(keyDowns, ["Escape", "Enter", "Space"]);
        await driver.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("an aborted pilot batch preserves the confirmed step and sends no later input", async () => {
    const browser = fakeChrome();
    globalThis.chrome = browser;
    try {
        const driver = await import(`../../src/Drover.Chromium/control.js?pilot-stop=${Date.now()}`);
        await driver.share(1, identity.origin);
        const controller = new AbortController();
        const send = browser.debugger.sendCommand;
        let releases = 0;
        browser.debugger.sendCommand = async (...args) => {
            const result = await send(...args);
            if (args[1] === "Input.dispatchMouseEvent" && args[2].type === "mouseReleased" && ++releases === 1) {
                controller.abort(new DOMException("Browser access stopped.", "AbortError"));
            }
            return result;
        };
        const result = await driver.execute({
            ...identity, action: "pilot", tab: 1, settleMs: 0,
            steps: [{ do: "click", element: "e19" }, { do: "click", element: "e19" }],
        }, controller.signal);
        assert.equal(result.ran, 1);
        assert.equal(result.stop, "refused");
        assert.equal(result.reason, "paused");
        assert.equal("tree" in result, false);
        assert.equal("picture" in result, false);
        assert.equal(browser.calls.filter(([method, , params]) =>
            method === "Input.dispatchMouseEvent" && params.type === "mousePressed").length, 1);
        assert.equal(browser.calls.filter(([method]) => method === "Accessibility.getFullAXTree").length, 0,
            "an aborted pilot must not read the page again");
        await driver.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("a withdrawn pilot keeps its confirmed step count without page text or later input", async () => {
    const browser = fakeChrome();
    globalThis.chrome = browser;
    try {
        const driver = await import(`../../src/Drover.Chromium/control.js?pilot-withdraw=${Date.now()}`);
        await driver.share(1, identity.origin);
        const send = browser.debugger.sendCommand;
        let withdrawn = false;
        browser.debugger.sendCommand = async (...args) => {
            const result = await send(...args);
            if (!withdrawn && args[1] === "Input.dispatchMouseEvent" && args[2].type === "mouseReleased") {
                withdrawn = true;
                browser.setGroup(1, -1);
            }
            return result;
        };
        const result = await driver.execute({
            ...identity, action: "pilot", tab: 1, settleMs: 0,
            steps: [{ do: "click", element: "e19" }, { do: "click", element: "e19" }],
        });
        assert.equal(result.ran, 1);
        assert.equal(result.stop, "refused");
        assert.equal(result.reason, "needs_person");
        assert.match(result.note, /left its Drover control group/u);
        assert.equal("tree" in result, false);
        assert.equal(JSON.stringify(result).includes("secret"), false);
        assert.equal(browser.calls.filter(([method, , params]) =>
            method === "Input.dispatchMouseEvent" && params.type === "mousePressed").length, 1);
        assert.equal(browser.calls.filter(([method]) => method === "Accessibility.getFullAXTree").length, 0,
            "a withdrawn pilot must not read the page again");
        await driver.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("a session release during a pilot preserves the confirmed count without page data", async () => {
    const browser = fakeChrome();
    globalThis.chrome = browser;
    try {
        const driver = await import(`../../src/Drover.Chromium/control.js?pilot-release=${Date.now()}`);
        await driver.share(1, identity.origin);
        const send = browser.debugger.sendCommand;
        let released;
        browser.debugger.sendCommand = async (...args) => {
            const result = await send(...args);
            if (!released && args[1] === "Input.dispatchMouseEvent" && args[2].type === "mouseReleased") {
                released = driver.release();
            }
            return result;
        };
        const result = await driver.execute({
            ...identity, action: "pilot", tab: 1, settleMs: 0,
            steps: [{ do: "click", element: "e19" }, { do: "click", element: "e19" }],
        });
        assert.equal(result.ran, 1);
        assert.equal(result.stop, "refused");
        assert.equal(result.reason, "paused");
        assert.equal("tree" in result, false);
        assert.equal("picture" in result, false);
        assert.equal(browser.calls.filter(([method, , params]) =>
            method === "Input.dispatchMouseEvent" && params.type === "mousePressed").length, 1);
        assert.equal(browser.calls.filter(([method]) => method === "Accessibility.getFullAXTree").length, 0,
            "a released pilot must not read the page again");
        await released;
    } finally {
        globalThis.chrome = chrome;
    }
});

test("pilot preserves the text tree when an optional screenshot fails after the read", async () => {
    const browser = fakeChrome();
    globalThis.chrome = browser;
    try {
        const driver = await import(`../../src/Drover.Chromium/control.js?pilot-picture-fail=${Date.now()}`);
        await driver.share(1, identity.origin);
        const send = browser.debugger.sendCommand;
        browser.debugger.sendCommand = async (...args) => {
            if (args[1] === "Page.captureScreenshot") throw new Error("No surface");
            return send(...args);
        };
        const result = await driver.execute({
            ...identity, action: "pilot", tab: 1, picture: true, settleMs: 0,
            steps: [{ do: "click", element: "e19" }],
        });
        assert.equal(result.ran, 1);
        assert.equal(result.stop, "done");
        assert.match(result.tree, /^\[e19\] button "Continue"/mu);
        assert.equal(result.truncated, false);
        assert.equal("picture" in result, false);
        assert(browser.calls.some(([method, , params]) => method === "Runtime.evaluate"
            && params.expression === "globalThis.__droverCapture(false)"));
        await driver.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("pilot returns a fresh filtered tree for an authorized partial stop", async () => {
    const browser = fakeChrome();
    globalThis.chrome = browser;
    try {
        const driver = await import(`../../src/Drover.Chromium/control.js?pilot-partial-tree=${Date.now()}`);
        await driver.share(1, identity.origin);
        const result = await driver.execute({
            ...identity, action: "pilot", tab: 1, settleMs: 0,
            steps: [
                { do: "click", element: "e19" },
                { do: "type", element: "e22", text: "must not enter" },
            ],
        });
        assert.equal(result.ran, 1);
        assert.equal(result.stop, "refused");
        assert.equal(result.reason, "needs_person");
        assert.match(result.note, /password|protected|sensitive/u);
        assert.equal(typeof result.tree, "string");
        assert.match(result.tree, /^\[e19\] button "Continue"/mu);
        assert.equal(result.tree.includes("secret"), false);
        assert.equal(result.truncated, false);
        assert.equal(browser.calls.filter(([method]) => method === "Accessibility.getFullAXTree").length, 1,
            "a partial stop reads the page once after it stops");
        assert.equal(browser.calls.filter(([method, , params]) =>
            method === "Input.insertText" && params.text === "must not enter").length, 0);
        await driver.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("pilot refuses a type step without element or on before any queued click", async () => {
    const browser = fakeChrome();
    globalThis.chrome = browser;
    try {
        const driver = await import(`../../src/Drover.Chromium/control.js?pilot-invalid-type=${Date.now()}`);
        await driver.share(1, identity.origin);
        for (const typeStep of [
            { do: "type", text: "must not enter" },
            { do: "type", on: null, text: "must not enter" },
        ]) {
            const before = browser.calls.length;
            const result = await driver.execute({
                ...identity, action: "pilot", tab: 1, settleMs: 0,
                steps: [{ do: "click", element: "e19" }, typeStep],
            });
            assert.equal(result.ran, 0);
            assert.equal(result.stop, "refused");
            assert.equal(result.reason, "needs_person");
            assert.match(result.note, /type needs an element ref or an on target/u);
            assert.equal(browser.calls.slice(before).filter(([method]) => method.startsWith("Input.")).length, 0);
        }
        await driver.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("arbitrary evaluation and unknown actions are refused", async () => {
    const browser = fakeChrome();
    globalThis.chrome = browser;
    try {
        const driver = await import(`../../src/Drover.Chromium/control.js?unknown=${Date.now()}`);
        await driver.share(1, identity.origin);
        const before = browser.calls.length;
        await assert.rejects(driver.execute({ ...identity, action: "eval", tab: 1, script: "1+1" }), /Unknown browser action/);
        assert.equal(browser.calls.slice(before).some(([method, , params]) =>
            method === "Runtime.evaluate" && String(params?.expression ?? "").includes("1+1")), false);
        await driver.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

const evaluated = (browser, start) => browser.calls.filter(([method, , params]) =>
    method === "Runtime.evaluate" && params.expression.startsWith(start)).map(call => call[2].expression);

async function sharedDriver(name, options) {
    const browser = fakeChrome(options);
    globalThis.chrome = browser;
    const driver = await import(`../../src/Drover.Chromium/control.js?${name}=${Date.now()}`);
    await driver.share(1, identity.origin);
    return {
        browser, driver,
        run: request => driver.execute({ ...identity, tab: 1, ...request }),
        async close() {
            await driver.release();
            globalThis.chrome = chrome;
        },
    };
}

test("marks are refused unless every part of them is as agreed", async () => {
    const { requestedMarks } = await import("../../src/Drover.Chromium/mobile.js");
    const circle = { shape: "circle", element: "e19" };
    assert.deepEqual(requestedMarks({ marks: [] }), { marks: [], seconds: 10 });
    assert.deepEqual(requestedMarks({ marks: [{ ...circle, x: null, text: null }], seconds: 60 }), { marks: [circle], seconds: 60 });
    assert.deepEqual(requestedMarks({ marks: [{ shape: "box", x: 1, y: 2, toX: 3, toY: 4 }] }).marks, [{ shape: "box", x: 1, y: 2, toX: 3, toY: 4 }]);
    assert.equal(requestedMarks({ marks: [{ shape: "label", x: 1, y: 2, text: "\u{1f469}\u200d\u{1f467} <b>here</b>" }] }).marks[0].text, "\u{1f469}\u200d\u{1f467} <b>here</b>");
    assert.equal(requestedMarks({ marks: Array(8).fill(circle) }).marks.length, 8);
    for (const marks of [undefined, null, {}, Array(9).fill(circle)]) {
        assert.throws(() => requestedMarks({ marks }), /marks must hold from 0 to 8 marks/u);
    }
    for (const seconds of [0, 61, 1.5, "10"]) {
        assert.throws(() => requestedMarks({ marks: [], seconds }), /seconds must be a whole number from 1 to 60/u);
    }
    for (const [mark, reason] of [
        [null, /must be a circle, box, arrow, or label/u],
        [{ shape: "star", x: 1, y: 1 }, /must be a circle, box, arrow, or label/u],
        [{ shape: "box" }, /element ref or whole x and y/u],
        [{ shape: "box", x: 1 }, /element ref or whole x and y/u],
        [{ shape: "box", x: 1.5, y: 2 }, /element ref or whole x and y/u],
        [{ shape: "box", x: "1", y: 2 }, /element ref or whole x and y/u],
        [{ shape: "box", element: 19 }, /ref returned by read/u],
        [{ shape: "box", element: "" }, /ref returned by read/u],
        [{ ...circle, x: 1, y: 2 }, /not both/u],
        [{ ...circle, toX: 1, toY: 2 }, /not both/u],
        [{ shape: "arrow", x: 1, y: 2, toX: 3, toY: 4 }, /Only a circle or a box/u],
        [{ shape: "circle", x: 1, y: 2, toX: 3 }, /whole toX and toY/u],
        [{ shape: "label", x: 1, y: 2 }, /A label needs text/u],
        ...["", " ", "a".repeat(81), "two\nlines", "a\u2028b", "a\u202eb", "pass\u200bword", 7].map(text =>
            [{ ...circle, text }, /one line of 1 to 80 printable characters/u]),
    ]) {
        assert.throws(() => requestedMarks({ marks: [mark] }), reason, JSON.stringify(mark));
    }
});

test("a mark cannot ask for a password or a code", async () => {
    const { requestedMarks } = await import("../../src/Drover.Chromium/mobile.js");
    const texts = JSON.parse(await readFile(new URL("../../contracts/connectors/marks.json", import.meta.url), "utf8"));
    const labels = (...said) => requestedMarks({ marks: said.map(text => ({ shape: "label", x: 1, y: 2, text })) });
    for (const said of [...texts.refused.map(text => [text]), ...texts.refusedTogether]) {
        assert.throws(() => labels(...said), /^Error: A mark cannot ask for a password or a code\.$/u, String(said));
    }
    for (const text of texts.hidden) assert.throws(() => labels(text), /one line of 1 to 80 printable characters/u, text);
    for (const text of texts.allowed) assert.equal(labels(text).marks[0].text, text);
    for (const said of texts.allowedTogether) assert.deepEqual(labels(...said).marks.map(mark => mark.text), said);
});

test("marks are drawn at the elements a click would use, and only while those are there", async () => {
    const { browser, driver, run, close } = await sharedDriver("marks");
    await run({ action: "read" });
    const start = browser.calls.length;
    const marks = [{ shape: "circle", element: "e19", text: "Save" }, { shape: "box", element: "e21" }];
    assert.deepEqual(await run({ action: "show", marks, seconds: 5 }), { done: true });
    const sent = browser.calls.slice(start);
    const drawn = sent.find(call => call[0] === "Runtime.callFunctionOn")[2];
    assert.equal(drawn.executionContextId, 99);
    assert.deepEqual(drawn.arguments, [{ value: marks }, { value: 5 }, { objectId: "field" }, { objectId: "field" }]);
    assert.deepEqual(sent.filter(call => call[0] === "DOM.scrollIntoViewIfNeeded").map(call => call[2].backendNodeId), [21, 19]);
    assert.equal(sent.some(call => call[0].startsWith("Input.") || call[0] === "DOM.focus"), false, "a mark acts on nothing");

    // Scrolling to an element would move what a point was chosen on.
    const mixed = browser.calls.length;
    await run({ action: "show", marks: [{ shape: "box", element: "e19" }, { shape: "arrow", x: 40, y: 50 }] });
    assert.equal(browser.calls.slice(mixed).some(call => call[0] === "DOM.scrollIntoViewIfNeeded"), false);

    await run({ action: "show", marks: [] });
    assert.deepEqual(browser.calls.findLast(call => call[0] === "Runtime.callFunctionOn")[2].arguments, [{ value: [] }, { value: 10 }]);
    await assert.rejects(run({ action: "show", marks: [{ shape: "box", x: 800, y: 1 }] }), /outside the visible page/u);
    await assert.rejects(run({ action: "show", marks: [{ shape: "box", x: 1, y: 1, toX: 1, toY: 600 }] }), /outside the visible page/u);
    await assert.rejects(run({ action: "show", marks: [{ shape: "box", element: "m1" }] }), /ref returned by read/u);
    const field = browser.calls.length;
    await assert.rejects(run({ action: "show", marks: [{ shape: "circle", element: "e22" }] }), /cannot mark a password/u);
    assert.equal(browser.calls.slice(field).some(call => call[0] === "Runtime.callFunctionOn"), false);

    // A point has no element, so the page itself is asked what is there.
    browser.answerSecret(true);
    await assert.rejects(run({ action: "show", marks: [{ shape: "circle", x: 40, y: 50 }, { shape: "box", x: 9, y: 8, toX: 3, toY: 4 }] }), /cannot mark a password/u);
    const asked = browser.calls.findLast(call => call[2]?.functionDeclaration?.startsWith("function holdsSecret"))[2];
    assert.deepEqual(asked.arguments.slice(2), [{ value: true }, { value: [[12, 22, 68, 78], [3, 4, 9, 8]] }]);
    assert.equal(browser.calls.at(-1)[2].functionDeclaration?.includes("__droverMarks"), undefined);
    browser.answerSecret(false);

    const send = browser.debugger.sendCommand;
    browser.debugger.sendCommand = async (...args) => {
        if (args[1] === "DOM.getBoxModel") throw new Error("Could not find node with given id");
        return await send(...args);
    };
    await assert.rejects(run({ action: "show", marks }), /no longer available. Read the page again/u);
    browser.debugger.sendCommand = async (...args) => {
        if (args[1] === "DOM.getBoxModel") browser.emitLoading(1);
        return await send(...args);
    };
    const before = browser.calls.length;
    await assert.rejects(run({ action: "show", marks }), /page changed/u);
    assert.equal(browser.calls.slice(before).some(call => call[0] === "Runtime.callFunctionOn"), false);
    browser.debugger.sendCommand = send;
    await assert.rejects(driver.execute({ ...identity, botId: "bot-2", tab: 1, action: "show", marks }), /not controlled by this bot/u);
    await close();
});

test("the label beside the pointer says what the bot does and never what it types", async () => {
    const { browser, run, close } = await sharedDriver("words", { nodes: [
        { role: { value: "button" }, name: { value: "Save\u202e  the\nvery long name of this one button here" }, backendDOMNodeId: 19 },
        { role: { value: "textbox" }, name: { value: "Message" }, backendDOMNodeId: 21 },
    ] });
    const words = () => JSON.parse(`[${evaluated(browser, "globalThis.__droverPointer(").at(-1).slice("globalThis.__droverPointer(".length, -1)}]`).at(-1);
    const said = () => evaluated(browser, "globalThis.__droverSay").at(-1);
    await run({ action: "click", element: "e19" });
    assert.equal(words(), "Click", "a name nobody has read is not asked for");
    await run({ action: "read" });
    assert.match(said(), /"Read the page"/u);
    const start = browser.calls.length;
    await run({ action: "click", element: "e19" });
    assert.equal(words(), "Click Save the very long name of this one butt");
    assert.equal(browser.calls.slice(start).some(call => call[0].startsWith("Accessibility.")), false);
    await run({ action: "click", element: "e19", button: "right" });
    assert.match(words(), /^Right-click Save/u);
    await run({ action: "doubleClick", x: 20, y: 20 });
    assert.equal(words(), "Double-click");
    await run({ action: "scroll", direction: "down" });
    assert.equal(words(), "Scroll down");
    await run({ action: "type", element: "e21", text: "private words" });
    assert.equal(words(), "Type");
    await run({ action: "select", element: "e21", text: "private choice" });
    assert.equal(words(), "Choose Message");
    await run({ action: "key", keys: ["ctrl", "s"] });
    assert.match(said(), /"Press ctrl\+s"/u);
    await run({ action: "show", marks: [] });
    assert.match(said(), /\(""\)/u, "the label does not go on naming an earlier step");
    const labels = [...evaluated(browser, "globalThis.__droverPointer("), ...evaluated(browser, "globalThis.__droverSay")];
    assert.doesNotMatch(labels.join(), /private/u);
    await close();
});

test("a key is sent without waiting for the label of its step", async () => {
    const { browser, run, close } = await sharedDriver("unheard");
    await run({ action: "read" });
    const send = browser.debugger.sendCommand;
    browser.debugger.sendCommand = async (...args) => args[2]?.expression?.startsWith("globalThis.__droverSay")
        ? await new Promise(() => {}) : await send(...args);
    assert.deepEqual(await run({ action: "key", keys: ["tab"] }), { done: true });
    browser.debugger.sendCommand = send;
    await close();
});

test("the picture for the person's chat keeps the pointer and the marks, and the bot's never does", async () => {
    const { browser, driver, run, close } = await sharedDriver("frame");
    const send = browser.debugger.sendCommand;
    let visibility = "visible";
    browser.debugger.sendCommand = async (...args) => args[2]?.expression === "document.visibilityState"
        ? { result: { value: visibility } } : await send(...args);
    const click = { ...identity, tab: 1, action: "click", x: 20, y: 20, frame: true };
    const take = (request = click, result = { done: true }, signal = new AbortController().signal) => driver.frame(request, result, signal);
    assert.equal(await take(), null, "a tab nobody controls has no picture");
    await run({ action: "read" });

    assert.equal(await take(), "cG5n");
    assert.deepEqual(evaluated(browser, "globalThis.__droverFrame"), ["globalThis.__droverFrame(true)", "globalThis.__droverFrame(false)"]);
    assert.deepEqual(evaluated(browser, "globalThis.__droverCapture"), []);
    const capture = browser.calls.findLast(call => call[0] === "Page.captureScreenshot")[2];
    assert.deepEqual([capture.format, capture.quality, capture.clip.width], ["jpeg", 70, 800]);
    const check = browser.calls.findLast(call => call[2]?.functionDeclaration?.startsWith("function holdsSecret"));
    assert.equal(check[2].arguments[2].value, true, "an empty password field keeps the picture back as well");

    // A plan hands its request on to the picture it takes for the bot.
    const plan = await run({ action: "pilot", steps: [], picture: true, frame: true });
    assert.equal(plan.picture, "cG5n");
    assert.equal(evaluated(browser, "globalThis.__droverCapture(true)").length, 1);
    assert.equal(evaluated(browser, "globalThis.__droverFrame(true)").length, 1);

    const pictures = () => browser.calls.filter(call => call[0] === "Page.captureScreenshot").length;
    const before = pictures();
    for (const action of ["tabs", "handoff", "console", "close"]) assert.equal(await take({ ...click, action }), null, action);
    assert.equal(await take(click, { done: false, note: "Refused." }), null);
    assert.equal(await take(click, { ran: 0, stop: "refused" }), null);
    assert.equal(await take(click, { done: true }, AbortSignal.abort()), null);
    assert.equal(pictures(), before);
    visibility = "hidden";
    await browser.tabs.update(1, { active: false });
    assert.equal(await take(), "cG5n", "a tab in the background is shown as well");
    assert.equal((await browser.tabs.get(1)).active, false, "and is left there");
    const drawing = browser.debugger.sendCommand;
    browser.debugger.sendCommand = async (...args) => {
        if (args[1] === "Page.captureScreenshot") throw new Error("This page is not drawn.");
        return await drawing(...args);
    };
    assert.equal(await take(), null, "a page that is not drawn has no picture");
    browser.debugger.sendCommand = drawing;
    await driver.release();
    assert.equal(await take(), null);
    browser.debugger.sendCommand = send;
    await close();
});

test("no picture for the chat is taken of a page with a protected field, or once another page opens", async () => {
    const { browser, driver, run, close } = await sharedDriver("kept-frame", { secret: true });
    const send = browser.debugger.sendCommand;
    const visible = async (...args) => args[2]?.expression === "document.visibilityState"
        ? { result: { value: "visible" } } : await send(...args);
    browser.debugger.sendCommand = visible;
    await run({ action: "read" });
    const request = { ...identity, tab: 1, action: "read", frame: true };
    assert.equal(await driver.frame(request, {}, new AbortController().signal), null);
    assert.equal(browser.calls.some(call => call[0] === "Page.captureScreenshot"), false);
    await close();

    const other = await sharedDriver("moved-frame");
    const sendOther = other.browser.debugger.sendCommand;
    await other.run({ action: "read" });
    other.browser.debugger.sendCommand = async (...args) => {
        if (args[2]?.expression === "document.visibilityState") return { result: { value: "visible" } };
        if (args[1] === "Page.captureScreenshot") other.browser.emitLoading(1);
        return await sendOther(...args);
    };
    assert.equal(await other.driver.frame(request, {}, new AbortController().signal), null);
    await other.close();
});

test("a field that comes up while the chat picture is taken keeps the picture back", async () => {
    const options = {};
    const { browser, driver, run, close } = await sharedDriver("late-secret", options);
    await run({ action: "read" });
    const send = browser.debugger.sendCommand;
    let captured = false;
    browser.debugger.sendCommand = async (...args) => {
        if (args[2]?.expression === "document.visibilityState") return { result: { value: "visible" } };
        if (args[1] === "Page.captureScreenshot") captured = true;
        if (args[2]?.functionDeclaration?.startsWith("function holdsSecret")) return { result: { value: captured } };
        return await send(...args);
    };
    const request = { ...identity, tab: 1, action: "read", frame: true };
    assert.equal(await driver.frame(request, {}, new AbortController().signal), null);
    assert.equal(captured, true);
    browser.debugger.sendCommand = send;
    await close();
});

test("the chat picture of a tab that was opened is of the new tab", async () => {
    const { browser, driver, run, close } = await sharedDriver("opened-frame");
    await run({ action: "read" });
    const request = { ...identity, tab: 1, action: "open", frame: true };
    const before = browser.calls.length;
    // Tab 2 is not controlled, so there is no picture, and tab 1 does not stand in for it.
    assert.equal(await driver.frame(request, { tab: 2 }, new AbortController().signal), null);
    assert.equal(browser.calls.length, before);
    await close();
});

test("the label never repeats a letter that is typed as a key, or words that are no keys", async () => {
    const { stepWords } = await import("../../src/Drover.Chromium/mobile.js");
    const said = keys => stepWords({ action: "key", keys }).alone;
    for (const keys of [["shift", "h"], ["h"], ["hunter2"], ["control", "hunter2"], [], "enter", undefined, [7]]) {
        assert.equal(said(keys), "Press a key", String(keys));
    }
    assert.equal(said(["control", "shift", "t"]), "Press ctrl+shift+t");
    assert.equal(said(["tab", "enter"]), "Press tab, enter");

    const { browser, run, close } = await sharedDriver("refused-key");
    await run({ action: "read" });
    const spoken = evaluated(browser, "globalThis.__droverSay").length;
    await assert.rejects(run({ action: "key", keys: ["control", "v"] }));
    assert.equal(evaluated(browser, "globalThis.__droverSay").length, spoken, "a refused key is not announced");
    await close();
});

test("a next action is not held up by a picture that is still being taken", async () => {
    const { browser, driver, run, close } = await sharedDriver("busy-frame");
    await run({ action: "read" });
    const send = browser.debugger.sendCommand;
    let taking;
    let finish;
    const started = new Promise(resolve => { taking = resolve; });
    browser.debugger.sendCommand = async (...args) => {
        if (args[2]?.expression === "document.visibilityState") return { result: { value: "visible" } };
        if (args[1] === "Page.captureScreenshot") {
            taking();
            return await new Promise(resolve => { finish = () => resolve({ data: "cG5n" }); });
        }
        return await send(...args);
    };
    const other = new AbortController();
    const picture = driver.frame({ ...identity, tab: 1, action: "read" }, {}, other.signal);
    await started;
    assert.deepEqual(await run({ action: "key", keys: ["tab"] }), { done: true });
    assert.equal(evaluated(browser, "globalThis.__droverFrame(false)").length, 0);
    other.abort();
    assert.equal(await picture, null);
    // The page looks as usual again before the browser is done with the picture.
    assert.equal(evaluated(browser, "globalThis.__droverFrame(false)").length, 1);
    finish();
    browser.debugger.sendCommand = send;
    await close();
});

test("the bot's Escape is told from the person's, which stops access", async () => {
    const { browser, run, close } = await sharedDriver("escape");
    await run({ action: "key", keys: ["escape"] });
    const keys = browser.calls.filter(([method]) => method === "Input.dispatchKeyEvent").map(call => call[2]);
    assert.deepEqual(keys.map(({ type, key, isKeypad }) => [type, key, isKeypad]), [["keyDown", "Escape", true], ["keyUp", "Escape", true]]);
    const { source } = browser.calls.find(([method]) => method === "Page.addScriptToEvaluateOnNewDocument")[2];
    const stopping = /const stopControl = (event => \{.*\});\n/u.exec(source)[1];
    const said = [];
    const stop = new Function("console", "KeyboardEvent", `return ${stopping}`)(
        { debug: token => said.push(token) }, { DOM_KEY_LOCATION_NUMPAD: 3 });
    const press = { type: "keydown", key: "Escape", isTrusted: true, preventDefault() {}, stopImmediatePropagation() {} };
    stop({ ...press, location: 3 });
    assert.equal(said.length, 0, "the bot's own key stopped it");
    stop({ ...press, location: 0 });
    assert.equal(said.length, 1, "the person's key did not stop the bot");
    await close();
});

test("a tab shared again after the person ended its debugger gets a Stop that works", async () => {
    const { browser, driver, run, close } = await sharedDriver("ended");
    await run({ action: "read" });
    browser.emitDetach(1, "canceled_by_user");
    await assert.rejects(run({ action: "read" }), /Share it/u);
    await driver.share(1, identity.origin);
    await run({ action: "read" });
    const [placed] = evaluated(browser, "globalThis.__droverRemove?.(); (() => {").slice(-1);
    const token = source => /console\.debug\("([^"]+)"\)/u.exec(source)[1];
    const scripts = browser.calls.filter(([method]) => method === "Page.addScriptToEvaluateOnNewDocument").map(call => token(call[2].source));
    assert.equal(token(placed), scripts.at(-1));
    assert.notEqual(scripts.at(-1), scripts[0]);
    await close();
});

test("a picture of a zoomed page has the size it says", async () => {
    const { browser, run, close } = await sharedDriver("zoomed");
    const send = browser.debugger.sendCommand;
    browser.debugger.sendCommand = async (...args) => args[1] === "Page.getLayoutMetrics"
        ? { cssVisualViewport: { clientWidth: 400, clientHeight: 300, pageX: 10, pageY: 20, zoom: 1.5 } } : await send(...args);
    const { width, height, cssWidth } = await run({ action: "screenshot" });
    const { clip } = browser.calls.findLast(([method]) => method === "Page.captureScreenshot")[2];
    assert.deepEqual(clip, { x: 15, y: 30, width: 600, height: 450, scale: 0.5 });
    assert.deepEqual([width, height, cssWidth], [400, 300, 400]);
    await close();
});

test("an action right after a page opened waits for the add-on's part of that page", async () => {
    const { browser, run, close } = await sharedDriver("early");
    const send = browser.debugger.sendCommand;
    browser.debugger.sendCommand = async (...args) => args[2]?.expression?.startsWith("window === window.top")
        ? { result: { value: true } } : await send(...args);
    await run({ action: "read" });
    browser.emitCleared(1);
    setTimeout(() => browser.emitWorld(1, 100), 60);
    assert.match((await run({ action: "read" })).text, /Continue/u);

    // The page an earlier action asked for is still on its way, and the tab still has the one before.
    const { get } = browser.tabs;
    let pending = true;
    browser.tabs.get = async id => ({ ...await get(id), ...(pending ? { pendingUrl: "https://example.com/next" } : {}) });
    setTimeout(() => {
        pending = false;
        browser.emitCleared(1);
        browser.emitWorld(1, 101);
    }, 60);
    assert.match((await run({ action: "read" })).text, /Continue/u);
    assert.equal(pending, false, "the action did not wait for the page");
    await close();
});

test("a new worker takes the debugger of a stopped one off its tab", async () => {
    const { browser, run } = await sharedDriver("stopped-worker");
    let held = false;
    const { attach, detach, sendCommand } = browser.debugger;
    browser.debugger.attach = async source => {
        if (held) throw new Error("Another debugger is already attached to the tab with id: 1.");
        held = true;
        return await attach(source);
    };
    browser.debugger.detach = async source => {
        held = false;
        return await detach(source);
    };
    try {
        await run({ action: "read" });
        const next = await import(`../../src/Drover.Chromium/control.js?next-worker=${Date.now()}`);
        const before = browser.calls.length;
        // The page may be behind a dialog. That must not keep the worker from starting.
        browser.debugger.sendCommand = async (...args) => {
            const result = await sendCommand(...args);
            return args[2]?.expression === "globalThis.__droverRemove?.()" ? await new Promise(() => {}) : result;
        };
        const running = setInterval(() => {}, 1_000);
        const started = performance.now();
        await next.recover();
        clearInterval(running);
        assert(performance.now() - started < 2_000);
        const [removed, detached] = [call => call[2]?.expression === "globalThis.__droverRemove?.()", call => call[0] === "detach"]
            .map(wanted => browser.calls.findIndex((call, index) => index >= before && wanted(call)));
        assert(removed !== -1 && removed < detached, "the page kept the mark of a worker that is gone");
        browser.debugger.sendCommand = sendCommand;
        assert.match((await next.execute({ ...identity, action: "read", tab: 1 })).text, /Continue/u);
        await next.recover();
        assert.equal(held, true, "a tab this worker controls was let go");
        await next.release();
    } finally {
        globalThis.chrome = chrome;
    }
});

test("the second check of a chat picture lists the nodes again only when the page can hold new ones", async () => {
    const options = {};
    const { browser, driver, run, close } = await sharedDriver("one-list", options);
    const send = browser.debugger.sendCommand;
    let nodes = [500, 500];
    let added = false;
    browser.debugger.sendCommand = async (...args) => {
        const { expression } = args[2] ?? {};
        if (args[1] === "Performance.getMetrics") return { metrics: [{ name: "Nodes", value: nodes.shift() }] };
        if (expression === "document.visibilityState") return { result: { value: "visible" } };
        if (expression === "globalThis.__droverAdded?.()") return { result: { value: added } };
        if (expression === "globalThis.__droverHost") return { result: { objectId: "own" } };
        if (args[2]?.objectId === "own") return { node: { backendNodeId: 40, shadowRoots: [{ backendNodeId: 41, children: [{ backendNodeId: 42 }] }] } };
        return await send(...args);
    };
    await run({ action: "read" });
    options.shadow = [[0, 1, 41], [0, 1, 42]];
    options.strings = ["closed", "P"];
    const lists = async () => {
        const before = browser.calls.length;
        assert.equal(await driver.frame({ ...identity, tab: 1, action: "read" }, {}, new AbortController().signal), "cG5n");
        const made = browser.calls.slice(before);
        assert.equal(made.filter(call => call[2]?.functionDeclaration?.startsWith("function holdsSecret")).length, 2);
        return made.filter(([method]) => method === "DOMSnapshot.captureSnapshot").length;
    };
    assert.equal(await lists(), 1, "nothing changed");
    nodes = [500, 505];
    assert.equal(await lists(), 2, "a closed root was added to an element that was there");
    nodes = [500, 500];
    added = true;
    assert.equal(await lists(), 2, "an element was put into the page");
    added = false;
    nodes = [500, 500];
    options.shadow = [[0, 1, 41], [0, 1, 30]];
    assert.equal(await lists(), 2, "a root was there before");
    nodes = [];
    options.shadow = [];
    assert.equal(await lists(), 2, "the browser does not count its nodes");
    browser.debugger.sendCommand = send;
    await close();
});

test("a page that never answers a touch action lets the next one go on", async t => {
    const mobile = fakeMobileChrome();
    globalThis.chrome = mobile;
    const wait = globalThis.setTimeout;
    const answer = mobile.scripting.executeScript;
    const asked = [];
    let sleeping = true;
    mobile.scripting.executeScript = async details => {
        if (details.func.name === "webPage") asked.push(details.args[2]);
        return sleeping && details.args?.[2]?.action === "scroll" ? await new Promise(() => {}) : await answer(details);
    };
    try {
        const driver = await import(`../../src/Drover.Chromium/control.js?asleep=${Date.now()}`);
        await driver.share(1, identity.origin);
        await driver.execute({ ...identity, action: "read", tab: 1 });
        const limits = [];
        t.mock.method(globalThis, "setTimeout", (run, ms, ...more) => {
            limits.push(ms);
            return wait(run, ms / 100, ...more);
        });
        const scrolling = assert.rejects(driver.execute({ ...identity, action: "scroll", tab: 1, direction: "down" }), /did not respond/u);
        const reading = driver.execute({ ...identity, action: "read", tab: 1 });
        await scrolling;
        assert(limits.includes(15_000));
        assert.equal((await reading).text, "button Continue");
        const { until } = asked.find(input => input.action === "scroll");
        assert(until > Date.now() && until <= Date.now() + 15_000, "a page that wakes up later would still scroll");
        sleeping = false;
        await driver.release();
    } finally {
        globalThis.chrome = chrome;
    }
});
