import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import fs from "node:fs/promises";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { chromiumExecutable, loadPlaywright } from "./playwright.mjs";

const repository = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const extensionSource = path.resolve(process.env.DROVER_EXTENSION ?? path.join(repository, "src/Drover.Chromium"));
const pictures = path.resolve(process.env.DROVER_CHROMIUM_PICTURES ?? path.join(repository, "artifacts/chromium"));
const { chromium } = await loadPlaywright(repository);
const executable = await chromiumExecutable(chromium);
const profile = await fs.mkdtemp(path.join(os.tmpdir(), "drover-chromium-"));
const extension = path.join(profile, "extension");
const fixture = connectorFixture();
const site = testSite();
let context;
let lastStep = "starting";
const watchdog = setTimeout(() => {
    process.stderr.write(`The Chromium add-on check stopped making progress after: ${lastStep}\n`);
    process.exit(1);
}, 3 * 60 * 1000);
watchdog.unref();

try {
    await Promise.all([fixture.listen(), site.listen()]);
    await prepareExtension(fixture.origin);
    await fs.mkdir(pictures, { recursive: true });
    context = await launch();
    let worker = await extensionWorker(context);
    let popup = await openPopup(context, worker);

    progress("pairing from the popup");
    await pair(popup, fixture.origin);
    await fixture.waitFor(request => request.path === "/api/connector/state" && request.body?.browserEnabled === true);
    assert.equal((await state(popup)).paired, true);

    progress("checking the popup at phone and desktop widths");
    await popup.getByText("Connected", { exact: true }).waitFor();
    await popup.getByText(/Use my browser.*Ask or Allow/u).waitFor();
    await inspectPopup(popup);

    progress("denying the default browser-access request");
    const denied = assert.rejects(
        fixture.run(browserJob("tabs")),
        /did not allow this browser request/u,
    );
    await expectState(popup, value => value.pending?.bot === "Sample bot");
    await popup.getByRole("button", { name: "Don’t allow" }).waitFor();
    assert.equal(await popup.getByRole("button", { name: "Don’t allow" }).evaluate(element => element === document.activeElement), true);
    await popup.getByRole("button", { name: "Don’t allow" }).click();
    await denied;

    progress("approving while the browser notification is still being created");
    await worker.evaluate(() => {
        const create = chrome.notifications.create;
        chrome.notifications.create = () => new Promise(resolve => {
            globalThis.finishNotification = () => {
                chrome.notifications.create = create;
                resolve("sample");
            };
        });
    });
    const allowed = fixture.run(browserJob("tabs"));
    await expectState(popup, value => value.pending?.bot === "Sample bot");
    await popup.getByRole("button", { name: "Allow this conversation" }).click();
    await expectState(popup, value => !value.pending);
    await worker.evaluate(() => globalThis.finishNotification());
    assert.deepEqual((await allowed).result.tabs, []);

    progress("enabling automatic access");
    await popup.getByLabel("When a bot requests access").selectOption("auto");
    await expectState(popup, value => value.mode === "auto");

    progress("recovering after a dropped claim");
    fixture.failNextClaim = true;
    const recovered = await fixture.run(browserJob("tabs"), 40_000);
    assert.deepEqual(recovered.result.tabs, []);
    assert(fixture.failedClaims >= 1, "the fixture did not drop a claim");

    progress("opening and grouping a controlled tab");
    const opened = await fixture.run(browserJob("open", { url: site.origin }));
    const tabId = opened.result.tab;
    assert(Number.isInteger(tabId) && tabId > 0);
    assert.deepEqual(opened.result.capabilities, { tabScreenshot: true, nativeInput: true });
    const group = await worker.evaluate(async id => {
        const tab = await chrome.tabs.get(id);
        return tab.groupId >= 0 ? chrome.tabGroups.get(tab.groupId) : null;
    }, tabId);
    assert.equal(group?.title, "Drover: Sample bot");
    assert.equal(group?.color, "purple");

    progress("keeping a single group while the person switches tabs");
    const second = await fixture.run(browserJob("open", { url: site.origin + "/?second=1" }));
    const grouped = await worker.evaluate(async ids => Promise.all(ids.map(async id => {
        const tab = await chrome.tabs.get(id);
        return tab.groupId;
    })), [tabId, second.result.tab]);
    assert.deepEqual(grouped, [group.id, group.id]);
    await fixture.run(browserJob("close", { tab: second.result.tab }));

    progress("sharing a person's existing grouped tab without changing its group");
    const personPage = await context.newPage();
    await personPage.goto(`${site.origin}/?person=1`);
    const personGroup = await worker.evaluate(async url => {
        const tab = (await chrome.tabs.query({ url }))[0];
        const groupId = await chrome.tabs.group({ tabIds: tab.id });
        await chrome.tabGroups.update(groupId, { title: "Person group", color: "blue" });
        await chrome.tabs.update(tab.id, { active: true });
        return { tabId: tab.id, groupId };
    }, personPage.url());
    await popup.getByRole("button", { name: "Share this tab" }).click();
    await fixture.run(browserJob("read", { tab: personGroup.tabId }));
    const preserved = await worker.evaluate(async id => chrome.tabGroups.get(id), personGroup.groupId);
    assert.equal(preserved.title, "Person group");
    assert.equal(preserved.color, "blue");

    const isActive = id => worker.evaluate(async tab => (await chrome.tabs.get(tab)).active, id);
    progress("reading an agent-friendly accessibility tree in a background tab");
    assert.equal(await isActive(personGroup.tabId), true);
    const read = await fixture.run(browserJob("read", { tab: tabId }));
    assert.deepEqual(read.result.capabilities, { tabScreenshot: true, nativeInput: true });
    assert.match(read.result.text, /heading Browser control sample/u);
    assert.doesNotMatch(read.result.text, /sample secret/u);
    assert.equal(read.result.elements.some(element => element.name === "Password"), false);
    assert.doesNotMatch(read.result.text, /Stop browser control|controls this tab/);
    assert(read.result.elements.some(element => element.name === "More options" && element.ref));
    assert(read.result.elements.some(element => element.role === "link" && element.href === site.origin + "/details/42"));
    assert.doesNotMatch(JSON.stringify(read.result), /query-private/);
    const field = read.result.elements.find(element => element.role === "textbox" && element.name === "Message");
    const submit = read.result.elements.find(element => element.role === "button" && element.name === "Send message");
    assert(field?.ref, "the page text field had no stable accessibility ref");
    assert(submit?.ref, "the page button had no stable accessibility ref");

    assert.equal(await isActive(personGroup.tabId), true, "a read took focus from a person's tab");

    progress("running a fast pilot round trip with a bounded picture");
    const pilotStarted = performance.now();
    const pilot = await fixture.run(browserJob("pilot", {
        tab: tabId,
        steps: [
            { do: "type", element: field.ref, text: "Pilot browser work" },
            { do: "key", keys: ["control", "a"] },
            { do: "type", element: field.ref, text: "Queued browser work" },
        ],
        picture: true,
        side: 640,
        quality: 70,
        settleMs: 0,
    }));
    const pilotMs = performance.now() - pilotStarted;
    assert.equal(pilot.result.ran, 3);
    assert.equal(pilot.result.stop, "done");
    assert.match(pilot.result.tree, /^\[e\d+\] textbox "Message"/mu);
    assert.equal(typeof pilot.picture, "string");
    assert(pilot.picture.length > 100);
    assert(pilot.result.width <= 640 && pilot.result.height <= 640);
    assert(pilot.result.cssWidth >= pilot.result.width);
    assert(pilot.result.cssHeight >= pilot.result.height);
    process.stdout.write(`Pilot round trip: ${Math.round(pilotMs)} ms\n`);
    const pilotPage = context.pages().find(page => page.url() === `${site.origin}/`);
    assert.equal(await pilotPage.getByRole("textbox", { name: "Message" }).inputValue(), "Queued browser work");
    assert.equal(await isActive(personGroup.tabId), true, "the pilot took focus from a person's tab");

    progress("following the page a plan opens, and an address an app changes by itself");
    const planned = (await fixture.run(browserJob("open", { url: `${site.origin}/plan`, read: true }))).result;
    assert.match(planned.page.tree, /^\[e\d+\] link "Orders"/mu);
    const plan = async (...steps) => (await fixture.run(browserJob("pilot", { tab: planned.tab, steps }))).result;
    const crossed = await plan({ do: "click", on: '"Orders"' }, { do: "click", on: '"Export orders"' });
    assert.deepEqual([crossed.ran, crossed.stop], [2, "done"], crossed.note);
    assert.match(crossed.tree, /button "Exported"/u);
    const stale = await plan({ do: "click", on: '"Back to plan"' }, { do: "click", x: 40, y: 40 });
    assert.deepEqual([stale.ran, stale.stop], [1, "timeout"], stale.note);
    assert.match(stale.tree, /link "Orders"/u);
    const routed = await plan({ do: "click", on: '"Settings"' }, { do: "click", on: '"Save settings"' });
    assert.deepEqual([routed.ran, routed.stop], [2, "done"], routed.note);
    assert.match(routed.tree, /button "Saved"/u);

    progress("returning the page an ordinary action led to");
    const back = (await fixture.run(browserJob("navigate", { tab: planned.tab, url: `${site.origin}/plan`, read: true }))).result;
    assert.equal(back.page.url, `${site.origin}/plan`);
    const orders = /^\[(e\d+)\] link "Orders"/mu.exec(back.page.tree)[1];
    const followed = (await fixture.run(browserJob("click", { tab: planned.tab, element: orders, read: true }))).result;
    assert.equal(followed.done, true);
    assert.match(followed.page.tree, /button "Export orders"/u);
    const loaded = /^\[(e\d+)\] button "Load totals"/mu.exec(followed.page.tree)[1];
    const totals = (await fixture.run(browserJob("click", { tab: planned.tab, element: loaded, read: true }))).result;
    assert.match(totals.page.tree, /Totals are ready/u, "the page was read before it had answered");
    progress("using a tab again after a press that opened a page before it was let go");
    for (const [name, request] of [["Leave now", { action: "click" }], ["Find", { action: "key", keys: ["enter"] }]]) {
        const leaving = (await fixture.run(browserJob("navigate", { tab: planned.tab, url: `${site.origin}/leave`, read: true }))).result;
        const element = new RegExp(`^\\[(e\\d+)\\] \\w+ "${name}"`, "mu").exec(leaving.page.tree)[1];
        if (request.keys) await fixture.run(browserJob("click", { tab: planned.tab, element }));
        const left = await fixture.run(browserJob(request.action, { tab: planned.tab, element, ...request, read: true }));
        assert.deepEqual([left.isError, left.result.done], [false, true], `${name}: ${left.result.error}`);
        assert.match(left.result.page.tree, /button "Export orders"/u, name);
        const again = await fixture.run(browserJob("read", { tab: planned.tab }));
        assert.equal(again.isError, false, `${name}: ${again.result.error}`);
        assert.match(again.result.text, /Export orders/u, name);
        const marks = context.pages().find(page => page.url() === `${site.origin}/orders`).locator("#drover-browser-control");
        assert.equal(await marks.count(), 1, `${name}: the page says more than once who controls it`);
    }

    const canvas = { tab: planned.tab, x: 200, y: 200, read: true, picture: true };
    for (const [kind, shown] of [["plain", true], ["label", false], ["labelledby", false], ["shadow", false],
        ["frame", false], ["foreign", false], ["object", false], ["closed", false], ["covered", false], ["modal", false],
        ["behind", false], ["nested", false], ["component", false], ["inert", false], ["raised", false], ["clear", true], ["tiny", true], ["deep", true], ["words", true]]) {
        await fixture.run(browserJob("navigate", { tab: planned.tab, url: `${site.origin}/fields?kind=${kind}` }));
        const point = await fixture.run(browserJob("click", canvas));
        assert.equal(point.result.done, true, kind);
        assert.match(point.result.page.tree, /Order form/u, kind);
        assert.equal(typeof point.picture === "string", shown, `the picture of a page with a ${kind} field`);
        assert.equal("picture" in point.result.page, shown, kind);
    }
    await fixture.run(browserJob("close", { tab: planned.tab }));
    assert.equal(await isActive(personGroup.tabId), true, "following a page took focus from a person's tab");

    progress("typing without taking focus");
    await fixture.run(browserJob("type", { tab: tabId, element: field.ref, text: "Sample browser work" }));
    assert.equal(await isActive(personGroup.tabId), true, "typing took focus");

    const controlledPage = context.pages().find(page => page.url() === `${site.origin}/`);
    assert(controlledPage, "the add-on-opened test tab was not visible to Playwright");
    const details = read.result.elements.find(element => element.role === "link" && element.name === "Details");
    await controlledPage.getByText("Details", { exact: true }).evaluate(link => link.href = "/details?token=private");
    await assert.rejects(fixture.run(browserJob("click", { tab: tabId, element: details.ref })), /protected address/u);
    assert.equal(controlledPage.url(), site.origin + "/");
    const message = controlledPage.getByRole("textbox", { name: "Message" });
    assert.equal(await message.inputValue(), "Sample browser work");
    const press = (...keys) => fixture.run(browserJob("key", { tab: tabId, keys }));
    await press("Backspace", "backspace");
    assert.equal(await message.inputValue(), "Sample browser wo");
    await press("Ctrl", "A");
    assert.deepEqual(await message.evaluate(node => [node.selectionStart, node.selectionEnd]), [0, 17]);
    await fixture.run(browserJob("type", { tab: tabId, element: field.ref, text: "Sample browser work" }));

    progress("replacing numeric fields and using native arrow keys");
    const allocation = read.result.elements.find(element => element.role === "spinbutton");
    assert(allocation?.ref);
    assert.equal(allocation.value, "50");
    assert.equal(read.result.elements.some(element => element.name === "Verification code"), false);
    const number = controlledPage.getByRole("spinbutton", { name: "Allocation" });
    await fixture.run(browserJob("type", { tab: tabId, element: allocation.ref, text: "12.5" }));
    assert.equal(await number.inputValue(), "12.5");
    await press("ArrowDown");
    assert.equal(await number.inputValue(), "11.5");
    await press("up");
    assert.equal(await number.inputValue(), "12.5");

    await assert.rejects(fixture.run(browserJob("type", {
        tab: tabId, element: allocation.ref, text: "invalid",
    })), /not editable/);
    assert.equal(await number.inputValue(), "12.5");
    await controlledPage.getByRole("combobox").focus();
    await press("Down");
    assert.equal(await controlledPage.getByRole("combobox").inputValue(), "Second");
    await press("arrow_up");
    assert.equal(await controlledPage.getByRole("combobox").inputValue(), "First");
    const choice = read.result.elements.find(element => element.role === "combobox");
    assert(choice?.ref);
    await assert.rejects(fixture.run(browserJob("select", { tab: tabId, element: choice.ref, text: "Skip" })), /unavailable/u);
    await fixture.run(browserJob("select", { tab: tabId, element: choice.ref, text: "Second" }));
    assert.equal(await controlledPage.getByRole("combobox").inputValue(), "Second");
    assert.equal(await isActive(personGroup.tabId), true);

    progress("clicking without taking focus");
    await personPage.bringToFront();
    assert.equal(await isActive(tabId), false);
    await fixture.run(browserJob("click", { tab: tabId, element: submit.ref }));
    assert.equal(await isActive(personGroup.tabId), true, "clicking took focus");
    await controlledPage.getByText("Received Sample browser work").waitFor();

    progress("reading console output and a screenshot");
    const consoleResult = await fixture.run(browserJob("console", { tab: tabId }));
    assert(consoleResult.result.entries.some(entry => entry.text.includes("submitted Sample browser work")));
    const screenshot = await fixture.run(browserJob("screenshot", { tab: tabId }));
    assert.equal(typeof screenshot.picture, "string");
    assert(screenshot.picture.length > 100);
    assert.equal("picture" in screenshot.result, false, "the screenshot bytes reached the stored result");
    assert.equal(screenshot.result.width, screenshot.result.cssWidth);
    assert.equal(screenshot.result.height, screenshot.result.cssHeight);
    assert(screenshot.result.cssWidth > 0 && screenshot.result.cssHeight > 0);
    assert.equal(screenshot.result.coordinateScale, 1);

    assert.equal(await isActive(personGroup.tabId), true, "capture took focus");

    progress("reading private network metadata without addresses");
    const network = await fixture.run(browserJob("network", { tab: tabId }));
    assert(Array.isArray(network.result.entries));
    assert.equal(JSON.stringify(network.result).includes(site.origin), false, "network diagnostics exposed an address");

    progress("handing a sensitive field to the person without reading its value");
    // The control uses a closed shadow root. Locate the user's accessible button,
    // then exercise the real pointer hit target even when the tag moves.
    const controlPoint = async name => {
        for (let attempt = 0; attempt < 40; attempt++) {
            const point = await worker.evaluate(async ({ tabId, name }) => {
                const command = (method, params) => chrome.debugger.sendCommand({ tabId }, method, params);
                const { nodes } = await command("Accessibility.getFullAXTree", {});
                const button = nodes.find(node => node.role?.value === "button" && node.name?.value === name);
                if (!button) return null;
                const { model } = await command("DOM.getBoxModel", { backendNodeId: button.backendDOMNodeId });
                return [(model.border[0] + model.border[4]) / 2, (model.border[1] + model.border[5]) / 2];
            }, { tabId, name });
            if (point) return point;
            await controlledPage.waitForTimeout(50);
        }
        throw new Error(`Missing control button ${name}`);
    };
    const privateEntry = fixture.run(browserJob("handoff", { tab: tabId, find: "Password" }));
    const continuePoint = await controlPoint("Continue browser control after sensitive input");
    assert.equal(await isActive(tabId), true, "private handoff needs the controlled tab");
    await controlledPage.keyboard.type("person-only-secret");
    await controlledPage.mouse.click(...continuePoint);
    assert.equal((await privateEntry).result.userEntered, true);
    const afterPrivateEntry = await fixture.run(browserJob("read", { tab: tabId }));
    assert.doesNotMatch(JSON.stringify(afterPrivateEntry.result), /person-only-secret/u);

    progress("preserving the main-frame control through a navigation, child frame and reload");
    const next = site.origin + "/?frame=1";
    await fixture.run(browserJob("navigate", { tab: tabId, url: next }));
    await controlledPage.waitForURL(next);
    await controlledPage.frameLocator("iframe").getByText("Child frame").waitFor();
    const surface = controlledPage.locator("#drover-browser-control");
    await surface.waitFor({ state: "visible", timeout: 3500 });
    assert.equal(await controlledPage.frameLocator("iframe").locator("#drover-browser-control").count(), 0);
    const reloaded = controlledPage.waitForEvent("load");
    await fixture.run(browserJob("reload", { tab: tabId }));
    await reloaded;
    await surface.waitFor({ state: "visible", timeout: 3500 });
    await surface.evaluate(host => {
        host.style.setProperty("opacity", "0", "important");
        host.hidden = true;
        document.body.append(host);
    });
    await controlledPage.waitForFunction(() => {
        const host = document.getElementById("drover-browser-control");
        return host?.parentNode === document.documentElement && !host.hidden && getComputedStyle(host).opacity === "1";
    }, null, { timeout: 3500 });

    progress("showing live bot control in the page");
    await fixture.run(browserJob("move", { tab: tabId, x: 60, y: 110 }));
    const overlay = controlledPage.locator("#drover-browser-control");
    await overlay.waitFor({ state: "attached" });
    const overlayBox = await overlay.boundingBox();
    assert(overlayBox && overlayBox.width >= 300 && overlayBox.height >= 200);
    await controlledPage.screenshot({ path: path.join(pictures, "controlled-page.png") });

    progress("drawing marks that follow their element and that the page cannot reach");
    // Reads the closed root the way only the add-on can.
    const drawn = () => worker.evaluate(async tabId => {
        const { root } = await chrome.debugger.sendCommand({ tabId }, "DOM.getDocument", { depth: -1, pierce: true });
        const found = [];
        const visit = (node, inside) => {
            const pairs = node.attributes ?? [];
            const attributes = {};
            for (let index = 0; index < pairs.length; index += 2) attributes[pairs[index]] = pairs[index + 1];
            const within = inside || attributes.class?.split(" ")[0] === "marks";
            if (within && attributes.class === "line") found.push({ path: attributes.d });
            if (within && attributes.class === "text") found.push({ text: node.children?.[0]?.nodeValue, style: attributes.style });
            for (const child of [...node.shadowRoots ?? [], ...node.children ?? []]) visit(child, within);
        };
        visit(root, false);
        return found;
    }, tabId);
    const drawnUntil = async predicate => {
        for (let attempt = 0; attempt < 40; attempt++) {
            const now = await drawn();
            if (predicate(now)) return now;
            await controlledPage.waitForTimeout(50);
        }
        throw new Error(`The marks are not as expected: ${JSON.stringify(await drawn())}`);
    };
    const mark = (marks, more = {}) => fixture.run(browserJob("show", { tab: tabId, marks, seconds: 30, ...more }));
    await controlledPage.goto(`${site.origin}/`);
    await controlledPage.bringToFront();
    await controlledPage.getByRole("button", { name: "Send message" }).waitFor();
    const seen = (await fixture.run(browserJob("read", { tab: tabId }))).result.elements;
    const send = seen.find(element => element.name === "Send message").ref;
    const sendButton = controlledPage.getByRole("button", { name: "Send message" });
    const start = path => /^M(-?[\d.]+) (-?[\d.]+)/u.exec(path).slice(1).map(Number);
    const corner = async () => {
        const { x, y } = await sendButton.boundingBox();
        return [Math.max(3, x - 6), y - 6];
    };
    const near = (one, other) => one.every((value, index) => Math.abs(value - other[index]) < 1.5);
    const shown = await mark([{ shape: "box", element: send, text: "<b>Press</b> here" }, { shape: "circle", element: send },
        { shape: "arrow", element: send, text: "This one" }, { shape: "label", x: 500, y: 300, text: "Beside a point" },
        { shape: "circle", x: 700, y: 300 }, { shape: "box", x: 800, y: 200, toX: 900, toY: 260 }]);
    assert.deepEqual(shown.result, { done: true });
    const all = await drawn();
    assert.equal(all.filter(item => item.path).length, 5);
    assert.deepEqual(all.filter(item => item.text).map(item => item.text), ["<b>Press</b> here", "This one", "Beside a point"]);
    assert(near(start(all[0].path), await corner()), "a box leaves 6 px around its element");
    assert(all.some(item => item.path && near(start(item.path), [672, 300])), "a circle at a point is 56 px wide");
    assert(all.some(item => item.path?.startsWith("M800 200H900V260H800Z")));
    for (const [scheme, width] of [["dark", 1280], ["light", 360]]) {
        await controlledPage.emulateMedia({ colorScheme: scheme });
        await controlledPage.screenshot({ path: path.join(pictures, `marks-${width}-${scheme}.png`) });
        await controlledPage.setViewportSize({ width: 360, height: 800 });
        await controlledPage.waitForTimeout(100);
    }
    await controlledPage.setViewportSize({ width: 1280, height: 800 });

    await controlledPage.emulateMedia({ forcedColors: "active", reducedMotion: "reduce" });
    await controlledPage.screenshot({ path: path.join(pictures, "marks-forced-colors.png") });
    await controlledPage.emulateMedia({ forcedColors: null, reducedMotion: null });

    const reach = await controlledPage.evaluate(() => {
        const host = document.getElementById("drover-browser-control");
        return { root: host.shadowRoot, text: document.documentElement.textContent.includes("Beside a point"),
            hit: document.elementFromPoint(500, 300)?.id, globals: Object.keys(globalThis).filter(name => name.startsWith("__drover")) };
    });
    assert.deepEqual(reach, { root: null, text: false, hit: reach.hit, globals: [] });
    assert.notEqual(reach.hit, "drover-browser-control", "a mark took the place of the page under it");
    assert.doesNotMatch(JSON.stringify((await fixture.run(browserJob("read", { tab: tabId }))).result), /Press|Beside a point/u);

    await mark([{ shape: "box", element: send }, { shape: "circle", element: send, text: "Stays" }]);
    await controlledPage.evaluate(() => {
        document.body.style.paddingBottom = "3000px";
        document.querySelector("h1").style.marginTop = "90px";
    });
    let place = await corner();
    await drawnUntil(items => near(start(items[0].path), place));
    await controlledPage.evaluate(() => scrollTo(0, 60));
    place = await corner();
    await drawnUntil(items => near(start(items[0].path), place));
    await controlledPage.evaluate(() => { document.querySelector("form button").hidden = true; });
    await drawnUntil(items => /display: none/u.test(items.find(item => item.text).style));
    await controlledPage.evaluate(() => { document.querySelector("form button").hidden = false; });

    await mark([{ shape: "label", x: 200, y: 200, text: "A point" }]);
    assert.equal((await drawn()).length, 1);
    await controlledPage.evaluate(() => scrollTo(0, 0));
    await drawnUntil(items => items.length === 0);
    await mark([{ shape: "box", element: send }]);
    await mark([]);
    assert.deepEqual(await drawn(), []);
    await mark([{ shape: "box", element: send }], { seconds: 1 });
    assert.equal((await drawn()).length, 1);
    await controlledPage.waitForTimeout(900);
    await drawnUntil(items => items.length === 0);
    await mark([{ shape: "box", element: send }]);
    await controlledPage.evaluate(() => history.pushState({}, "", "/?elsewhere=1"));
    await drawnUntil(items => items.length === 0);
    await assert.rejects(mark([{ shape: "label", x: 9, y: 9, text: "Enter your password" }]), /cannot ask for a password/u);
    await controlledPage.goto(`${site.origin}/orders`);
    await assert.rejects(mark([{ shape: "box", element: send }]), /no longer available. Read the page again/u);

    progress("keeping marks out of the bot's picture and in the one for the person's chat");
    const listed = (await fixture.run(browserJob("read", { tab: tabId }))).result.elements;
    const exporting = listed.find(element => element.name === "Export orders").ref;
    const inkOf = (picture, type = "jpeg") => controlledPage.evaluate(async source => {
        const image = new Image();
        image.src = source;
        await image.decode();
        const canvas = new OffscreenCanvas(image.width, image.height).getContext("2d");
        canvas.drawImage(image, 0, 0);
        const { data } = canvas.getImageData(0, 0, image.width, image.height);
        let ink = 0;
        for (let at = 0; at < data.length; at += 4) ink += data[at] > 150 && data[at + 1] < 130 && data[at + 2] < 100;
        return { ink, width: image.width, height: image.height };
    }, `data:image/${type};base64,${picture}`);
    await fixture.run(browserJob("move", { tab: tabId, element: exporting }));
    await mark([{ shape: "circle", element: exporting, text: "Export here" }, { shape: "box", x: 600, y: 300, toX: 800, toY: 500 }]);
    const forBot = await inkOf((await fixture.run(browserJob("screenshot", { tab: tabId }))).picture);
    assert.equal(forBot.ink, 0, "the bot's own picture shows what the add-on draws");
    const steps = fixture.frames.length;
    await fixture.run(browserJob("click", { tab: tabId, element: exporting, frame: true }));
    const { picture: framed } = await fixture.nextFrame(steps);
    await fs.writeFile(path.join(pictures, "frame.jpg"), Buffer.from(framed, "base64"));
    const forChat = await inkOf(framed);
    const shape = await controlledPage.evaluate(() => innerHeight / innerWidth);
    assert.equal(forChat.width, 960);
    assert(Math.abs(forChat.height - 960 * shape) <= 1);
    assert(forChat.ink > 500, "the picture for the chat lacks the pointer or the marks");
    assert.equal(await isActive(tabId), true);
    assert((await controlPoint("Stop browser control")).every(Number.isFinite), "Stop is back after the picture");

    progress("sending no picture of a page with a password field, and one of a tab in the background");
    const sentFrames = fixture.frames.length;
    await controlledPage.evaluate(() => { document.body.insertAdjacentHTML("beforeend", '<input type="password">'); });
    await fixture.run(browserJob("read", { tab: tabId, frame: true }));
    await controlledPage.waitForTimeout(700);
    await controlledPage.evaluate(() => document.querySelector("[type=password]").remove());
    await personPage.bringToFront();
    await worker.evaluate(id => chrome.tabs.update(id, { active: true }), personGroup.tabId);
    assert.equal(fixture.frames.length, sentFrames);
    await fixture.run(browserJob("move", { tab: tabId, x: 300, y: 300, frame: true }));
    const { picture: behind } = await fixture.nextFrame(sentFrames);
    await fs.writeFile(path.join(pictures, "frame-background.jpg"), Buffer.from(behind, "base64"));
    assert((await inkOf(behind)).ink > 100, "the picture of a tab in the background lacks the pointer");
    assert.equal(await isActive(personGroup.tabId), true, "a picture for the chat took focus");
    await controlledPage.goto(next);
    await controlledPage.getByLabel("Password").waitFor();

    progress("stopping control from the visible page control");
    await controlledPage.bringToFront();
    await controlledPage.mouse.click(...await controlPoint("Stop browser control"));
    await expectState(popup, value => value.paused && value.status === "Paused");
    await fixture.waitFor(request => request.path === "/api/connector/state" && request.body?.browserEnabled === false);
    const attachedAfterStop = await worker.evaluate(async id => {
        try {
            await chrome.debugger.sendCommand({ tabId: id }, "Runtime.evaluate", { expression: "1" });
            return true;
        } catch {
            return false;
        }
    }, tabId);
    assert.equal(attachedAfterStop, false, "the visible Stop control left the debugger attached");

    progress("keeping the access mode stable while resume is being saved");
    await delayResumeSave(worker);
    await popup.getByRole("button", { name: "Resume access" }).click();
    await worker.evaluate(() => globalThis.savingResume);
    const modeChange = await popup.evaluate(() => chrome.runtime.sendMessage({ type: "mode", mode: "ask" }));
    await worker.evaluate(() => globalThis.finishResume());
    assert.equal(modeChange.ok, false, "a concurrent mode change was acknowledged while resuming");
    await expectState(popup, value => !value.paused && !value.blocked && value.mode === "auto");

    progress("keeping what a person typed in private out of the console after access starts again");
    await fixture.run(browserJob("read", { tab: tabId }));
    // Neither a place at a password field nor one in an embedded page, which can hold a field that nothing here sees.
    const secretBox = await controlledPage.getByLabel("Password").boundingBox();
    const besideSecret = { x: Math.round(secretBox.x + 5), y: Math.round(secretBox.y + secretBox.height + 10) };
    for (const refused of [{ shape: "circle", ...besideSecret }, { shape: "label", x: 300, y: 300, text: "Here" }]) {
        await assert.rejects(mark([refused]), /cannot mark a password/u);
    }
    await mark([{ shape: "label", x: 500, y: 400, text: "Before the handoff" }]);
    assert.equal((await drawn()).length, 1);
    const secretEntry = fixture.run(browserJob("handoff", { tab: tabId, find: "Password" }));
    const entered = await controlPoint("Continue browser control after sensitive input");
    assert.deepEqual(await drawn(), [], "a mark stayed beside a private entry");
    await controlledPage.keyboard.type("kept-between-us");
    await controlledPage.mouse.click(...entered);
    assert.equal((await secretEntry).result.userEntered, true);
    assert.equal((await popup.evaluate(() => chrome.runtime.sendMessage({ type: "pause" }))).ok, true);
    assert.equal((await popup.evaluate(() => chrome.runtime.sendMessage({ type: "resume" }))).ok, true);
    await expectState(popup, value => !value.paused && !value.blocked && value.mode === "auto");
    const replayed = await fixture.run(browserJob("console", { tab: tabId }));
    assert.doesNotMatch(JSON.stringify(replayed.result), /kept-between-us/u);

    progress("keeping the console closed after a private entry without Continue, until another page is there");
    const pauseAndResume = async (between = async () => {}) => {
        assert.equal((await popup.evaluate(() => chrome.runtime.sendMessage({ type: "pause" }))).ok, true);
        await between();
        assert.equal((await popup.evaluate(() => chrome.runtime.sendMessage({ type: "resume" }))).ok, true);
        await expectState(popup, value => !value.paused && !value.blocked && value.mode === "auto");
    };
    const written = async () => JSON.stringify((await fixture.run(browserJob("console", { tab: tabId }))).result);
    const unfinished = fixture.run(browserJob("handoff", { tab: tabId, find: "Password" })).catch(error => error);
    await controlPoint("Continue browser control after sensitive input");
    await controlledPage.keyboard.type("not-yet-");
    await pauseAndResume(() => unfinished);
    await fixture.run(browserJob("read", { tab: tabId }));
    await controlledPage.getByLabel("Password").pressSequentially("done");
    assert.doesNotMatch(await written(), /typed/u);
    await pauseAndResume(() => controlledPage.reload());
    await fixture.run(browserJob("read", { tab: tabId }));
    await controlledPage.evaluate(() => console.log("the page after it"));
    assert.match(await written(), /the page after it/u);

    progress("taking the mark off a page that showed a dialog when the person paused");
    let dialog;
    const noticed = new Promise(resolve => controlledPage.once("dialog", value => { dialog = value; resolve(); }));
    await controlledPage.evaluate(() => { setTimeout(() => alert("Sample notice"), 0); });
    await noticed;
    await pauseAndResume(async () => {
        await dialog.accept();
        await controlledPage.waitForFunction(() => !document.getElementById("drover-browser-control"), null, { timeout: 3500 });
    });

    progress("showing a tooltip that comes late after pointing at something out of view");
    const pointed = (await fixture.run(browserJob("open", { url: `${site.origin}/pointing`, read: true }))).result;
    const about = /^\[(e\d+)\] button "About"/mu.exec(pointed.page.tree)[1];
    const hint = (await fixture.run(browserJob("move", { tab: pointed.tab, element: about, read: true }))).result;
    assert.match(hint.page.tree, /The late hint/u);
    await fixture.run(browserJob("close", { tab: pointed.tab }));

    progress("reporting a click as done when the person pauses while the page it opened loads");
    const report = (await fixture.run(browserJob("open", { url: `${site.origin}/orders`, read: true }))).result;
    const slow = /^\[(e\d+)\] link "Slow report"/mu.exec(report.page.tree)[1];
    const interrupted = fixture.run(browserJob("click", { tab: report.tab, element: slow, read: true }));
    await site.slow;
    assert.equal((await popup.evaluate(() => chrome.runtime.sendMessage({ type: "pause" }))).ok, true);
    const kept = await interrupted;
    assert.equal(kept.isError, false);
    assert.deepEqual([kept.result.done, kept.result.reason, kept.result.page], [true, "paused", undefined]);
    assert.match(kept.result.note, /Do not repeat/u);
    assert.equal((await popup.evaluate(() => chrome.runtime.sendMessage({ type: "resume" }))).ok, true);
    await expectState(popup, value => !value.paused && !value.blocked && value.mode === "auto");

    progress("taking a picture of a zoomed page in the size it says");
    await worker.evaluate(id => chrome.tabs.setZoom(id, 1.5), tabId);
    await controlledPage.waitForFunction(() => devicePixelRatio === 1.5);
    const zoomed = await fixture.run(browserJob("screenshot", { tab: tabId }));
    const actual = await popup.evaluate(async picture => {
        const image = await createImageBitmap(await (await fetch(`data:image/jpeg;base64,${picture}`)).blob());
        return [image.width, image.height];
    }, zoomed.picture);
    assert.deepEqual(actual, [zoomed.result.width, zoomed.result.height]);
    await worker.evaluate(id => chrome.tabs.setZoom(id, 1), tabId);

    progress("sending the page an Escape of the bot, which does not stop it");
    await controlledPage.evaluate(() => addEventListener("keydown", event => { document.body.dataset.key = event.key; }));
    await fixture.run(browserJob("key", { tab: tabId, keys: ["escape"] }));
    assert.equal(await controlledPage.evaluate(() => document.body.dataset.key), "Escape");
    await fixture.run(browserJob("read", { tab: tabId }));
    assert.equal((await state(popup)).paused, false);

    progress("stopping control with Escape");
    await fixture.run(browserJob("move", { tab: tabId, x: 100, y: 150 }));
    await controlledPage.bringToFront();
    await controlledPage.keyboard.press("Escape");
    await expectState(popup, value => value.paused && value.status === "Paused");

    progress("persisting a block even when an earlier resume is still being saved");
    await delayResumeSave(worker);
    const resuming = popup.evaluate(() => chrome.runtime.sendMessage({ type: "resume" }));
    await worker.evaluate(() => globalThis.savingResume);
    const blocking = popup.evaluate(() => chrome.runtime.sendMessage({ type: "block" }));
    await expectState(popup, value => value.blocked);
    await worker.evaluate(() => globalThis.finishResume());
    assert.equal((await resuming).ok, false);
    assert.equal((await blocking).ok, true);
    const saved = await worker.evaluate(async () => (await chrome.storage.local.get("browserSettings")).browserSettings);
    assert.equal(saved.blocked, true, "a delayed resume overrode a later block in storage");

    progress("blocking access from the popup");
    await popup.getByRole("button", { name: "Resume access" }).click();
    await expectState(popup, value => !value.paused && !value.blocked);
    await popup.getByRole("button", { name: "Block access" }).click();
    await expectState(popup, value => value.blocked && value.status === "Blocked");
    fixture.failNextResume = true;
    const failedResume = await popup.evaluate(() => chrome.runtime.sendMessage({ type: "resume" }));
    assert.equal(failedResume.ok, false);
    assert.equal((await state(popup)).blocked, true);
    assert.equal(fixture.enabled, false, "a failed resume left browser access advertised");
    const claimsBeforeBlock = fixture.claims;
    await new Promise(resolve => setTimeout(resolve, 750));
    assert.equal(fixture.claims, claimsBeforeBlock, "a blocked browser kept claiming work");
    await popup.getByRole("button", { name: "Resume access" }).click();
    await expectState(popup, value => !value.paused && !value.blocked && value.mode === "ask");
    await popup.getByLabel("When a bot requests access").selectOption("auto");
    await expectState(popup, value => value.mode === "auto");

    progress("letting go of a tab whose service worker was stopped");
    const left = (await fixture.run(browserJob("open", { url: `${site.origin}/orders` }))).result.tab;
    const leftPage = context.pages().find(page => page.url() === `${site.origin}/orders`);
    await leftPage.locator("#drover-browser-control").waitFor({ state: "attached" });
    const workers = await context.newCDPSession(popup);
    await workers.send("ServiceWorker.enable");
    await workers.send("ServiceWorker.stopAllWorkers");
    await expectState(popup, value => value.paired && value.status === "Connected");
    await leftPage.locator("#drover-browser-control").waitFor({ state: "detached" });
    // The claim of the stopped worker is still open for a moment too.
    await new Promise(resolve => setTimeout(resolve, 500));
    await fixture.run(browserJob("read", { tab: left }));
    await leftPage.bringToFront();
    await leftPage.keyboard.press("Escape");
    await expectState(popup, value => value.paused);
    await popup.getByRole("button", { name: "Resume access" }).click();
    await expectState(popup, value => !value.paused);

    progress("recovering the persistent connection after a browser restart");
    await popup.close();
    await context.close();
    context = await launch();
    worker = await extensionWorker(context);
    popup = await openPopup(context, worker);
    const afterRestart = await fixture.run(browserJob("tabs"), 12_000);
    assert(Array.isArray(afterRestart.result.tabs));
    assert(fixture.refreshes >= 1, "the restarted service worker did not renew its persisted credential");
    assert.equal((await state(popup)).paired, true);

    progress("removing the server pairing and local credential");
    await popup.getByRole("button", { name: "Disconnect browser" }).click();
    await fixture.waitFor(request => request.method === "DELETE" && request.path === "/api/connector");
    await expectState(popup, value => !value.paired && value.credential === null);
    assert.equal(await worker.evaluate(async () => Boolean((await chrome.storage.local.get("connectorCredential")).connectorCredential)), false);

    process.stdout.write("Chromium add-on browser checks passed.\n");
} finally {
    clearTimeout(watchdog);
    await context?.close().catch(() => undefined);
    await Promise.all([fixture.close(), site.close()]);
    await fs.rm(profile, { recursive: true, force: true });
}

function progress(step) {
    lastStep = step;
    process.stdout.write(`${step}\n`);
}

async function delayResumeSave(worker) {
    await worker.evaluate(() => {
        const local = chrome.storage.local;
        const save = local.set.bind(local);
        globalThis.savingResume = new Promise(started => {
            local.set = async value => {
                if (value.browserSettings?.paused === false) {
                    await new Promise(resolve => {
                        globalThis.finishResume = resolve;
                        started();
                    });
                    local.set = save;
                }
                return save(value);
            };
        });
    });
}

async function launch() {
    return await chromium.launchPersistentContext(profile, {
        headless: true,
        executablePath: executable,
        viewport: { width: 1280, height: 800 },
        colorScheme: "dark",
        args: [
            `--disable-extensions-except=${extension}`,
            `--load-extension=${extension}`,
            "--no-first-run",
            "--no-default-browser-check",
        ],
    });
}

async function prepareExtension(origin) {
    await fs.cp(extensionSource, extension, { recursive: true });
    const manifestFile = path.join(extension, "manifest.json");
    const manifest = JSON.parse(await fs.readFile(manifestFile, "utf8"));
    assert.equal(manifest.host_permissions, undefined, "the shipped add-on must ask for its server origin");
    // Headless Chromium cannot show its optional-host permission bubble and may expose the scripting fallback in an
    // extension tab. Pregrant its two declared access shapes in this temporary copy, leaving the artifact unchanged.
    manifest.host_permissions = [`${origin}/*`, "http://*/*", "https://*/*"];
    await fs.writeFile(manifestFile, `${JSON.stringify(manifest)}\n`);
}

async function extensionWorker(browserContext) {
    let worker = browserContext.serviceWorkers().find(candidate => candidate.url().startsWith("chrome-extension://"));
    worker ??= await browserContext.waitForEvent("serviceworker", {
        predicate: candidate => candidate.url().startsWith("chrome-extension://"),
        timeout: 15_000,
    });
    return worker;
}

async function openPopup(browserContext, worker) {
    const extensionId = new URL(worker.url()).host;
    const popupUrl = `chrome-extension://${extensionId}/popup.html`;
    const popup = await browserContext.newPage();
    popup.on("pageerror", error => process.stderr.write(`Popup error: ${error.message}\n`));
    popup.on("console", message => {
        if (message.type() === "error") {
            process.stderr.write(`Popup console: ${message.text()}\n`);
        }
    });
    await popup.goto(popupUrl);
    await popup.getByRole("heading", { name: "DroverHand Browser" }).waitFor();
    return popup;
}

async function pair(popup, origin) {
    await expectState(popup, value => !value.paired);
    await popup.locator("#pair-panel:not([hidden])").waitFor();
    await popup.getByLabel("Server address").fill(origin);
    await popup.getByLabel("One-time code").fill("SAMP-LECO-DE12");
    await popup.getByLabel("Browser name").fill("Sample Chromium");
    assert.equal(await popup.evaluate(value => chrome.permissions.contains({ origins: [`${value}/*`] }), origin), true);
    await popup.getByRole("button", { name: "Connect browser" }).click();
    await Promise.race([
        expectState(popup, value => value.paired && value.status === "Connected"),
        popup.locator("#error:not([hidden])").waitFor().then(async () => {
            throw new Error(await popup.locator("#error").innerText());
        }),
    ]);
}

async function inspectPopup(popup) {
    for (const scheme of ["dark", "light"]) {
        await popup.emulateMedia({ colorScheme: scheme });
        for (const width of [360, 720]) {
            await popup.setViewportSize({ width, height: 720 });
            assert.equal(await popup.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth), true);
            await popup.screenshot({ path: path.join(pictures, `popup-${width}-${scheme}.png`), fullPage: true });
        }
    }
    await popup.emulateMedia({ colorScheme: "dark" });
}

async function state(popup) {
    const response = await sendPopup(popup, { type: "state" });
    return response.state;
}

async function expectState(popup, predicate, timeout = 5_000) {
    const until = Date.now() + timeout;
    do {
        const value = await state(popup);
        if (predicate(value)) {
            return value;
        }
        await new Promise(resolve => setTimeout(resolve, 50));
    } while (Date.now() < until);
    assert.fail(`The popup did not reach the expected state. Last state: ${JSON.stringify(await state(popup))}`);
}

async function sendPopup(popup, message) {
    const response = await popup.evaluate(value => chrome.runtime.sendMessage(value), message);
    assert.equal(response?.ok, true, response?.error ?? "the popup message failed");
    return response;
}

function browserJob(action, values = {}) {
    return {
        bot: "Sample bot",
        botId: "sample-bot",
        conversation: "sample-conversation",
        run: "sample-run",
        action,
        ...values,
    };
}

function connectorFixture() {
    const accessToken = () => `sample-access-${randomUUID()}`;
    let currentAccess = accessToken();
    let server;
    let origin;
    let stopped = false;
    const requests = [];
    const jobs = [];
    const completed = new Map();
    const waiters = new Set();
    const fixture = {
        claims: 0,
        failedClaims: 0,
        refreshes: 0,
        failNextClaim: false,
        frames: [],
        async nextFrame(count) {
            for (let attempt = 0; attempt < 60; attempt++) {
                if (fixture.frames.length > count) return fixture.frames[count];
                await new Promise(resolve => setTimeout(resolve, 50));
            }
            throw new Error("No picture for the chat arrived.");
        },
        get origin() { return origin; },
        async listen() {
            server = http.createServer((request, response) => void handle(request, response));
            await listen(server);
            origin = `http://127.0.0.1:${server.address().port}`;
        },
        async close() {
            stopped = true;
            endClaims();
            await close(server);
        },
        async run(request, timeout = 5_000) {
            const id = randomUUID();
            const job = {
                id,
                claimId: randomUUID(),
                kind: "browser",
                request,
                unattended: false,
                shared: false,
                leaseExpiresAt: new Date(Date.now() + 45_000).toISOString(),
            };
            const result = new Promise((resolve, reject) => {
                const timer = setTimeout(() => {
                    const heartbeats = requests.filter(item => item.path === `/api/connector/jobs/${id}/heartbeat`).length;
                    const phase = jobs.includes(job) ? "awaiting claim" : `claimed with ${heartbeats} heartbeats`;
                    reject(new Error(`Browser job ${request.action} did not finish within ${timeout} ms (${phase}).`));
                }, timeout);
                completed.set(id, value => {
                    clearTimeout(timer);
                    if (value.isError) {
                        reject(new Error(value.result?.error ?? `Browser job ${request.action} failed.`));
                    } else {
                        resolve(value);
                    }
                });
            });
            jobs.push(job);
            wakeClaim();
            return await result;
        },
        async waitFor(predicate, timeout = 5_000) {
            const found = requests.find(predicate);
            if (found) {
                return found;
            }
            return await new Promise((resolve, reject) => {
                const timer = setTimeout(() => reject(new Error("The connector request did not arrive.")), timeout);
                const check = request => {
                    if (!predicate(request)) {
                        return;
                    }
                    clearTimeout(timer);
                    fixture.onRequest.delete(check);
                    resolve(request);
                };
                fixture.onRequest.add(check);
            });
        },
        onRequest: new Set(),
    };

    async function handle(request, response) {
        const url = new URL(request.url, origin);
        const body = await readBody(request);
        const seen = { method: request.method, path: url.pathname, body };
        requests.push(seen);
        for (const observer of fixture.onRequest) {
            observer(seen);
        }

        if (url.pathname === "/api/connector/pair" && request.method === "POST") {
            assert.deepEqual(Object.keys(body).sort(), ["code", "name", "platform", "version"]);
            assert.equal(body.code, "SAMP-LECO-DE12");
            assert.equal(body.platform, "browser");
            fixture.platform = body.platform;
            json(response, 200, tokenResponse());
            return;
        }
        if (url.pathname === "/api/connector/refresh" && request.method === "POST") {
            assert.deepEqual(Object.keys(body), ["refreshToken"]);
            fixture.refreshes += 1;
            json(response, 200, tokenResponse());
            return;
        }
        if (request.headers.authorization !== `Bearer ${currentAccess}`) {
            response.writeHead(401).end();
            return;
        }
        if (url.pathname === "/api/connector/state" && request.method === "PUT") {
            assert.deepEqual(Object.keys(body).sort(), [
                "agents", "allowRoutines", "allowShared", "browserEnabled", "folders", "screen", "version",
            ]);
            const browser = fixture.platform === "browser";
            if ((browser && (body.folders.length || body.agents.length || body.screen !== null
                || body.allowRoutines || body.allowShared)) || (!browser && body.browserEnabled)) {
                response.writeHead(400).end();
                return;
            }
            fixture.enabled = body.browserEnabled;
            // Chromium keeps a claim open at the server that the add-on has given up. It would take the next job with it.
            if (!fixture.enabled) endClaims();
            if (fixture.enabled && fixture.failNextResume) {
                fixture.failNextResume = false;
                response.writeHead(503).end();
                return;
            }
            response.writeHead(204).end();
            return;
        }
        if (url.pathname === "/api/connector/jobs/claim" && request.method === "POST") {
            fixture.claims += 1;
            if (fixture.failNextClaim) {
                fixture.failNextClaim = false;
                fixture.failedClaims += 1;
                response.writeHead(503).end();
                return;
            }
            if (jobs.length > 0) {
                json(response, 200, jobs.shift());
                return;
            }
            waiters.add(response);
            const timer = setTimeout(() => {
                if (waiters.delete(response) && !response.writableEnded) {
                    response.writeHead(204).end();
                }
            }, 250);
            response.on("close", () => {
                clearTimeout(timer);
                waiters.delete(response);
            });
            return;
        }
        const heartbeat = url.pathname.match(/^\/api\/connector\/jobs\/([^/]+)\/heartbeat$/u);
        if (heartbeat && request.method === "POST") {
            json(response, 200, { cancel: false });
            return;
        }
        const result = url.pathname.match(/^\/api\/connector\/jobs\/([^/]+)\/result$/u);
        if (result && request.method === "POST") {
            const settle = completed.get(result[1]);
            completed.delete(result[1]);
            response.writeHead(204).end();
            settle?.({ result: body.result, isError: body.isError, picture: body.picture });
            return;
        }
        if (/^\/api\/connector\/jobs\/[^/]+\/frame$/u.test(url.pathname) && request.method === "POST") {
            fixture.frames.push(body);
            response.writeHead(204).end();
            return;
        }
        if (url.pathname === "/api/connector" && request.method === "DELETE") {
            response.writeHead(204).end();
            return;
        }
        response.writeHead(404).end();
    }

    function tokenResponse() {
        currentAccess = accessToken();
        return {
            accessToken: currentAccess,
            refreshToken: `sample-refresh-${randomUUID()}`,
            expiresIn: 3600,
            connectorId: randomUUID(),
            connectorName: "Sample Chromium",
            accountName: "Sample person",
            spaceName: "Sample space",
        };
    }

    function endClaims() {
        for (const response of waiters) response.writeHead(204).end();
        waiters.clear();
    }

    function wakeClaim() {
        const response = waiters.values().next().value;
        if (!response || response.writableEnded) {
            return;
        }
        waiters.delete(response);
        if (fixture.failNextClaim) {
            fixture.failNextClaim = false;
            fixture.failedClaims += 1;
            response.writeHead(503).end();
            return;
        }
        json(response, 200, jobs.shift());
    }

    return fixture;
}

function testSite() {
    let server;
    let origin;
    const planPages = {
        "/plan": `<main><a href="/orders">Orders</a> <button onclick="history.pushState({}, '', '/settings'); setTimeout(() => {
            document.querySelector('main').innerHTML = '<button onclick=&quot;this.textContent=\\'Saved\\'&quot;>Save settings</button>'; }, 30)">Settings</button></main>`,
        "/orders": `<main><a href="/plan">Back to plan</a> <button onclick="this.textContent='Exported'">Export orders</button>
            <button onmouseover="this.dataset.over = 'yes'"
                onclick="setTimeout(() => { this.nextElementSibling.textContent = 'Totals are ready'; }, 150)">Load totals</button><p></p>
            <a href="/slow">Slow report</a></main>`,
        "/pointing": `<main><div style="height: 3000px">Far</div><button onmouseenter="setTimeout(() => {
            document.querySelector('p').textContent = 'The late hint'; }, 150)">About</button><p></p></main>`,
        "/leave": `<main><button onmousedown="location.href='/orders'">Leave now</button>
            <input aria-label="Find" onkeydown="if (event.key === 'Enter') location.href = '/orders'"></main>`,
    };
    const code = '<input value="sample 123">';
    const fields = {
        plain: `<label>Color ${code}</label>`,
        label: `<label>Security code ${code}</label>`,
        labelledby: `<b id="what">Card number</b><input aria-labelledby="what" value="sample 123">`,
        shadow: `<div id="host"></div><script>document.querySelector("#host").attachShadow({ mode: "closed" }).innerHTML
            = '<label>Security code ${code}</label>';</script>`,
        frame: `<iframe srcdoc='<label>Security code ${code}</label>'></iframe>`,
    };
    let reached;
    const slow = new Promise(resolve => { reached = resolve; });
    return {
        get origin() { return origin; },
        slow,
        async listen() {
            server = http.createServer((request, response) => {
                const address = new URL(request.url, origin);
                if (address.pathname === "/slow") {
                    reached();
                    setTimeout(() => response.writeHead(200, { "content-type": "text/html" }).end("<p>Report</p>"), 3_000);
                    return;
                }
                if (address.pathname === "/fields") {
                    const kind = address.searchParams.get("kind");
                    const foreign = `http://localhost:${server.address().port}/fields?kind=label`;
                    const field = {
                        ...fields,
                        foreign: `<iframe src="${foreign}"></iframe>`,
                        object: `<object data="${foreign}" type="text/html" width="300" height="150"></object>`,
                        closed: `<div id="host"></div><script>document.querySelector("#host").attachShadow({ mode: "closed" })
                            .innerHTML = '<iframe src="${foreign}"></iframe>';</script>`,
                    };
                    // A dialog takes the page behind it out of what the browser lists, but not out of the document.
                    field.modal = `<iframe style="width: 1px; height: 1px" srcdoc="Nothing"></iframe>
                        <dialog><p>Order form</p>${field.closed}</dialog><script>document.querySelector("dialog").showModal();</script>`;
                    field.behind = `${fields.shadow}<dialog><p>Order form</p></dialog><script>document.querySelector("dialog").showModal();</script>`;
                    // An open root in a closed one, and one of a component that only shows words.
                    const nested = inside => `<div id="host"></div><script>{ const outer = document.querySelector("#host")
                        .attachShadow({ mode: "closed" }); outer.innerHTML = "<b></b><div></div>"; outer.querySelector("div")
                        .attachShadow({ mode: "open" }).innerHTML = '${inside}'; }</script>`;
                    field.nested = nested(fields.label);
                    field.words = nested("<p>Nothing to fill in</p>");
                    field.component = `<div id="host"></div><script>document.querySelector("#host").attachShadow({ mode: "open" })
                        .innerHTML = '${fields.label}';</script>`;
                    field.inert = `<div aria-hidden="true">${field.closed}</div>`;
                    // A dialog is drawn apart from what it is in, so it shows here.
                    field.raised = `<div style="opacity: 0"><dialog><p>Order form</p>${fields.frame}</dialog></div>
                        <script>document.querySelector("dialog").showModal();</script>`;
                    // The browser cannot send a page as deep as this as a tree.
                    field.deep = `${"<div>".repeat(300)}${fields.plain}${"</div>".repeat(300)}`;
                    // Frames that show nothing keep nothing back.
                    field.clear = `<iframe style="opacity: 0" srcdoc="Nothing"></iframe>`;
                    field.tiny = `<iframe style="width: 1px; height: 1px" srcdoc="Nothing"></iframe>`;
                    field.covered = `<iframe hidden srcdoc="Nothing"></iframe>${field.closed}`;
                    response.writeHead(200, { "content-type": "text/html; charset=utf-8" }).end(
                        `<!doctype html><html lang="en"><title>Fields</title><body><h1>Order form</h1>${field[kind]}</body></html>`);
                    return;
                }
                const planPage = planPages[new URL(request.url, origin).pathname];
                if (planPage) {
                    setTimeout(() => response.writeHead(200, { "content-type": "text/html; charset=utf-8" }).end(
                        `<!doctype html><html lang="en"><meta charset="utf-8"><title>Plan sample</title><body>${planPage}</body></html>`), 60);
                    return;
                }
                if (new URL(request.url, origin).pathname !== "/") {
                    response.writeHead(404).end();
                    return;
                }
                response.writeHead(200, {
                    "content-type": "text/html; charset=utf-8",
                    "cache-control": "no-store",
                }).end(`<!doctype html>
                    <html lang="en"><meta charset="utf-8"><title>Browser control sample</title>
                    <body><main><h1>Browser control sample</h1>
                    <a href="/details/42?tracking=query-private#card">Details</a>
                    ${"<section>".repeat(24)}<div onclick="this.dataset.open='yes'" title="More options">⋮</div>${"</section>".repeat(24)}
                    <form><label>Message <input name="message" value="old message" autocomplete="off"></label>
                    <label>Allocation <input type="number" step="any" value="50"></label>
                    <select aria-label="Choice"><option>First</option><option disabled>Skip</option><option>Second</option></select>
                    <label>Verification code <input type="number" autocomplete="one-time-code"></label>
                    <label>Password <input name="password" type="password" value="sample secret"></label>
                    <button type="submit">Send message</button></form><p id="result"></p></main>
                    ${new URL(request.url, origin).searchParams.has("frame") ? '<iframe srcdoc="<p>Child frame</p>"></iframe>' : ""}
                    <script>document.querySelector("form").addEventListener("submit", event => {
                        event.preventDefault();
                        const value = new FormData(event.currentTarget).get("message");
                        document.querySelector("#result").textContent = "Received " + value;
                        console.log("submitted " + value);
                    });
                    document.querySelector('[name="password"]').addEventListener("input", event => {
                        console.log("typed " + event.target.value);
                    });</script></body></html>`);
            });
            await listen(server);
            origin = `http://127.0.0.1:${server.address().port}`;
        },
        async close() { await close(server); },
    };
}

async function readBody(request) {
    const chunks = [];
    for await (const chunk of request) {
        chunks.push(chunk);
    }
    if (chunks.length === 0) {
        return null;
    }
    return JSON.parse(Buffer.concat(chunks).toString("utf8"));
}

function json(response, status, value) {
    const body = JSON.stringify(value);
    response.writeHead(status, { "content-type": "application/json", "content-length": Buffer.byteLength(body) }).end(body);
}

async function listen(server) {
    await new Promise((resolve, reject) => {
        server.once("error", reject);
        server.listen(0, "127.0.0.1", resolve);
    });
}

async function close(server) {
    if (!server?.listening) {
        return;
    }
    await new Promise(resolve => server.close(resolve));
}
