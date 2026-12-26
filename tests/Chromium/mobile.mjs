// Run the packed extension on a narrow touch viewport with the debugger and tab groups unavailable.
// This is an API-compatibility check in Chromium, not an Android emulator.
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { once } from "node:events";
import { mkdtemp, readFile, writeFile, cp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { chromiumExecutable, loadPlaywright } from "./playwright.mjs";

const root = fileURLToPath(new URL("../../", import.meta.url));
const directory = await mkdtemp(path.join(tmpdir(), "drover-mobile-"));
const addon = path.join(directory, "addon");
const { chromium } = await loadPlaywright(root);
const executable = await chromiumExecutable(chromium);
const site = createServer((_, response) => {
    response.setHeader("Content-Type", "text/html");
    response.end(`<!doctype html><meta name="viewport" content="width=device-width">
        <h1>Sample mobile form</h1>
        <form><label>Sample message<input id="message"></label>
        <label>Email address<input id="email" type="email"></label>
        <label>Fund allocation<input id="allocation" type="number" value="30"></label>
        <label>Market<select id="market"><option>ADA</option><optgroup label="Unavailable" disabled><option>ETH</option></optgroup>
        <option>BTC</option></select></label>
        <input type="password" aria-label="Protected value" value="hidden">
        <input style="-webkit-text-security:disc" aria-label="Masked entry" value="css-hidden-value">
        <button>Submit sample</button></form><output></output>
        <a href="/bot-detail/182562?access_token=must-not-leak#private">APY</a>
        <div style="display:contents"><span onclick="this.dataset.open='true'" title="More options">⋮</span></div>
        <sample-panel></sample-panel>
        <script>document.querySelector("form").onsubmit = e => {
            e.preventDefault();
            document.querySelector("output").textContent = document.querySelector("#message").value;
            console.log("Sample sent");
        };
        document.querySelector('[type="password"]').addEventListener("input", event => console.log("private " + event.target.value));
        const panel = document.querySelector("sample-panel").attachShadow({ mode: "open" });
        panel.innerHTML = '<h2>Shadow portfolio</h2><span id="shadow-label">Open strategy</span>'
            + '<button aria-labelledby="shadow-label">ignored fallback</button>'
            + '<label>Shadow note<input></label>';
        panel.querySelector("button").onclick = () => document.querySelector("output").textContent = "shadow clicked";
        </script>`);
});
let context;
try {
    await cp(process.env.DROVER_EXTENSION ?? path.join(root, "src/Drover.Chromium"), addon, { recursive: true });
    const manifest = JSON.parse(await readFile(path.join(addon, "manifest.json"), "utf8"));
    assert(manifest.permissions.includes("scripting"));
    assert(manifest.optional_host_permissions.includes("http://*/*"));
    manifest.permissions = manifest.permissions.filter(name => !["debugger", "tabGroups"].includes(name));
    manifest.host_permissions = ["http://127.0.0.1/*"];
    await writeFile(path.join(addon, "manifest.json"), JSON.stringify(manifest));
    site.listen(0, "127.0.0.1");
    await once(site, "listening");
    const url = `http://127.0.0.1:${site.address().port}/`;
    context = await chromium.launchPersistentContext(path.join(directory, "profile"), {
        executablePath: executable,
        headless: true, viewport: { width: 360, height: 740 }, hasTouch: true,
        args: [`--disable-extensions-except=${addon}`, `--load-extension=${addon}`],
    });
    context.setDefaultTimeout(8000);
    const worker = context.serviceWorkers()[0] ?? await context.waitForEvent("serviceworker");
    const origin = new URL(worker.url()).host;
    const popup = await context.newPage();
    await popup.goto(`chrome-extension://${origin}/popup.html`);
    await popup.getByLabel("Server address").waitFor();
    const page = await context.newPage();
    await page.goto(url);
    const tab = await popup.evaluate(async url => {
        const { supportsDebugger } = await import("./mobile.js");
        if (supportsDebugger()) throw new Error("The compatibility test must run without the debugger.");
        const { share, execute, release } = await import("./control.js");
        const target = (await chrome.tabs.query({})).find(tab => tab.url === url);
        const identity = { bot: "Sample bot", botId: "sample", run: "one", conversation: "sample",
            origin: "https://drover.example" };
        await share(target.id, identity.origin);
        globalThis.action = input => execute({ ...identity, tab: target.id, ...input }, new AbortController().signal);
        globalThis.release = release;
        return target.id;
    }, url);
    const run = input => popup.evaluate(input => globalThis.action(input), input);
    const read = await run({ action: "read" });
    assert.equal(read.tab, tab);
    assert.deepEqual(read.capabilities, { tabScreenshot: false, nativeInput: false });
    assert.match(read.text, /Sample mobile form/u);
    assert.match(read.text, /Shadow portfolio/u);
    assert.doesNotMatch(read.text, /Stop · Sample bot|controls this tab/u);
    assert.doesNotMatch(JSON.stringify(read), /Protected value|Masked entry|hidden/u);
    const field = read.elements.find(item => item.role === "textbox");
    const email = read.elements.find(item => item.name === "Email address");
    const allocation = read.elements.find(item => item.role === "spinbutton");
    const market = read.elements.find(item => item.role === "combobox");
    const button = read.elements.find(item => item.role === "button");
    const shadowButton = read.elements.find(item => item.name === "Open strategy");
    const shadowField = read.elements.find(item => item.name === "Shadow note");
    const link = read.elements.find(item => item.role === "link");
    assert(shadowButton?.ref, "the open shadow-root button had no ref");
    assert(shadowField?.ref, "the open shadow-root field had no ref");
    assert.equal(link?.href, `${url}bot-detail/182562`);
    assert.doesNotMatch(JSON.stringify(link), /access_token|must-not-leak|private/u);
    const pilotStarted = performance.now();
    const pilot = await run({
        action: "pilot",
        steps: [
            { do: "type", element: field.ref, text: "Pilot mobile work" },
            { do: "key", keys: ["control", "a"] },
            { do: "type", element: field.ref, text: "Queued mobile work" },
        ],
        picture: true,
        settleMs: 0,
    });
    assert.equal(pilot.ran, 3);
    assert.equal(pilot.stop, "done");
    assert.match(pilot.tree, /^\[m\d+\] textbox "Sample message"/mu);
    assert.equal("picture" in pilot, false);
    assert.equal(await page.locator("#message").inputValue(), "Queued mobile work");
    process.stdout.write(`Chromium touch pilot round trip: ${Math.round(performance.now() - pilotStarted)} ms\n`);
    await assert.rejects(run({ action: "click", element: link.ref }), /protected address/u);
    assert.equal(page.url(), url);
    const menu = read.elements.find(item => item.name === "More options");
    assert(menu?.ref);
    await run({ action: "click", element: menu.ref });
    assert.equal(await page.locator('[title="More options"]').getAttribute("data-open"), "true");
    const repeatedRead = await run({ action: "read" });
    assert.equal(repeatedRead.elements.find(item => item.name === "Open strategy")?.ref, shadowButton.ref);
    await popup.bringToFront();
    assert.equal(await popup.evaluate(async id => (await chrome.tabs.get(id)).active, tab), false);
    await run({ action: "type", element: field.ref, text: "Hello from the sample" });
    await run({ action: "type", element: field.ref, text: "Replacement text" });
    assert.equal(await page.locator("#message").inputValue(), "Replacement text");
    await run({ action: "key", keys: ["control", "a"] });
    await run({ action: "key", keys: ["backspace"] });
    assert.equal(await page.locator("#message").inputValue(), "");
    await run({ action: "type", element: field.ref, text: "Hello from the sample" });
    await run({ action: "type", element: email.ref, text: "sample@example.test" });
    assert.equal(await page.locator("#email").inputValue(), "sample@example.test");
    await run({ action: "type", element: shadowField.ref, text: "visible in a web component" });
    assert.equal(await page.locator("sample-panel").evaluate(node => node.shadowRoot.querySelector("input").value),
        "visible in a web component");
    await run({ action: "key", keys: ["control", "a"] });
    await run({ action: "key", keys: ["backspace"] });
    assert.equal(await page.locator("sample-panel").evaluate(node => node.shadowRoot.querySelector("input").value), "");
    await run({ action: "type", element: allocation.ref, text: "40" });
    assert.equal(await page.locator("#allocation").inputValue(), "40");
    await assert.rejects(run({ action: "type", element: allocation.ref, text: "invalid" }), /valid number/u);
    assert.equal(await page.locator("#allocation").inputValue(), "40");
    await run({ action: "click", element: market.ref });
    await run({ action: "key", keys: ["arrow_down"] });
    assert.equal(await page.locator("#market").inputValue(), "BTC");
    await run({ action: "key", keys: ["arrow_up"] });
    assert.equal(await page.locator("#market").inputValue(), "ADA");
    await page.locator("#message").evaluate(node => node.setAttribute("aria-label", "Secret token"));
    await assert.rejects(run({ action: "type", element: field.ref, text: "must not enter" }), /protected/u);
    assert.equal(await page.locator("#message").inputValue(), "Hello from the sample");
    await page.locator("#message").evaluate(node => node.setAttribute("aria-label", "Author name"));
    await run({ action: "type", element: field.ref, text: "Author value" });
    assert.equal(await page.locator("#message").inputValue(), "Author value");
    await page.locator("#message").evaluate(node => node.addEventListener("beforeinput", () => {
        node.setAttribute("aria-label", "Secret token");
    }, { once: true }));
    await assert.rejects(run({ action: "type", element: field.ref, text: "must not enter" }), /changed/u);
    assert.equal(await page.locator("#message").inputValue(), "Author value");
    await page.locator("#message").evaluate(node => node.setAttribute("aria-label", "Author name"));
    await page.locator("#message").evaluate(node => { node.readOnly = true; });
    await assert.rejects(run({ action: "key", keys: ["backspace"] }), /stopped|changed|unavailable/u);
    assert.equal(await page.locator("#message").inputValue(), "Author value");
    await page.locator("#message").evaluate(node => { node.readOnly = false; });
    await run({ action: "key", keys: ["control", "a"] });
    await page.locator("#message").evaluate(node => node.addEventListener("beforeinput", () => {
        node.readOnly = true;
    }, { once: true }));
    await assert.rejects(run({ action: "key", keys: ["backspace"] }), /changed/u);
    assert.equal(await page.locator("#message").inputValue(), "Author value");
    await page.locator("#message").evaluate(node => { node.readOnly = false; });
    await run({ action: "type", element: field.ref, text: "Hello from the sample" });
    await page.locator("#message").evaluate(node => node.setAttribute("aria-label", "Sample message"));
    assert.equal(await popup.evaluate(async id => (await chrome.tabs.get(id)).active, tab), false);
    await run({ action: "click", element: button.ref });
    assert.equal(await page.locator("output").innerText(), "Hello from the sample");
    await run({ action: "click", element: shadowButton.ref });
    assert.equal(await page.locator("output").innerText(), "shadow clicked");
    await page.locator("sample-panel").evaluate(node => node.shadowRoot.querySelector("button").remove());
    await assert.rejects(run({ action: "click", element: shadowButton.ref }), /current element references/u);
    const log = await run({ action: "console" });
    assert(log.entries.some(entry => entry.text === "Sample sent"));
    const handoff = run({ action: "handoff", find: "Protected value" });
    await page.waitForFunction(() => window[Symbol.for("droverhand.console")]?.paused === true
        && document.activeElement?.type === "password");
    await page.keyboard.type("person-only-secret");
    await page.touchscreen.tap(235, 29);
    assert.equal((await handoff).userEntered, true);
    assert.equal(JSON.stringify(await run({ action: "console" })).includes("person-only-secret"), false);
    await assert.rejects(run({ action: "handoff", find: "No such field" }), /No matching sensitive field/u);
    await page.evaluate(() => console.log("nobody was asked"));
    assert.match(JSON.stringify(await run({ action: "console" })), /nobody was asked/u);
    await page.evaluate(() => {
        const region = document.createElement("section");
        region.append("x".repeat(9_000));
        for (let index = 0; index < 120; index += 1) {
            const button = document.createElement("button");
            button.textContent = `Page item ${index}`;
            region.append(button);
        }
        document.body.append(region);
    });
    const firstPage = await run({ action: "read" });
    assert.equal(firstPage.text.length, 8_000);
    assert.equal(firstPage.elements.length, 100);
    assert.equal(firstPage.nextOffset, 100);
    const secondPage = await run({ action: "read", offset: firstPage.nextOffset });
    assert(secondPage.elements.length < 100);
    await assert.rejects(run({ action: "screenshot" }), /tab-specific screenshots/u);
    const pictured = async () => (await page.screenshot()).toString("base64");
    const marked = secondPage.elements[0].ref;
    await assert.rejects(run({ action: "show", marks: [{ shape: "box", element: "m1" }] }), /current element references/u);
    await assert.rejects(run({ action: "show", marks: [{ shape: "box", x: 360, y: 10 }] }), /outside the visible page/u);
    await assert.rejects(run({ action: "show", marks: [{ shape: "label", x: 1, y: 1, text: "Type the PIN" }] }), /password or a code/u);
    assert.deepEqual(await run({ action: "show", marks: [{ shape: "circle", element: marked, text: "This one" }] }), { done: true, tab });
    const withMarks = await pictured();
    if (process.env.DROVER_CHROMIUM_PICTURES) {
        await writeFile(path.join(process.env.DROVER_CHROMIUM_PICTURES, "mobile-marks.png"), Buffer.from(withMarks, "base64"));
    }
    assert.doesNotMatch((await run({ action: "read" })).text, /This one/u);
    // A field that is hidden from a screen reader can still be seen. A very deep page is no obstacle.
    await page.evaluate(() => {
        const form = document.createElement("div");
        form.id = "sample-form";
        form.setAttribute("aria-hidden", "true");
        form.style.cssText = "position:fixed;left:40px;top:200px;z-index:9";
        form.innerHTML = '<input type="password" style="width:120px;height:30px">';
        let deep = form;
        for (let level = 0; level < 5000; level++) deep = deep.appendChild(document.createElement("i"));
        document.body.append(form);
    });
    await assert.rejects(run({ action: "show", marks: [{ shape: "arrow", x: 60, y: 210 }] }), /protected or unavailable/u);
    await run({ action: "show", marks: [{ shape: "arrow", x: 60, y: 400 }] });
    await page.evaluate(() => document.getElementById("sample-form").remove());
    await run({ action: "show", marks: [{ shape: "circle", element: marked, text: "This one" }] });
    assert.equal(await page.evaluate(() => document.getElementById("drover-browser-control").shadowRoot), null);
    await run({ action: "show", marks: [] });
    assert.notEqual(await pictured(), withMarks, "an empty list left the marks on the page");
    await page.locator("#drover-browser-control").waitFor({ state: "attached" });
    await page.evaluate(() => {
        const host = document.getElementById("drover-browser-control");
        host.hidden = true;
        host.style.display = "none";
        host.remove();
    });
    await page.locator("#drover-browser-control").waitFor({ state: "visible" });
    const stopped = assert.rejects(run({ action: "handoff", find: "Protected value" }), /stopped|abort/i);
    await page.waitForFunction(() => window[Symbol.for("droverhand.console")]?.paused === true
        && document.activeElement?.type === "password");
    await page.touchscreen.tap(330, 29);
    await stopped;
    await page.locator("#drover-browser-control").waitFor({ state: "detached" });
    // Without Continue the person may still be typing.
    await run({ action: "read" });
    await page.locator('[type="password"]').pressSequentially("still-typing");
    assert.deepEqual((await run({ action: "console" })).entries, []);
    // Asking for another field that is not there does not open it.
    await assert.rejects(run({ action: "handoff", find: "No such field" }), /No matching sensitive field/u);
    await page.locator('[type="password"]').pressSequentially("-on");
    assert.deepEqual((await run({ action: "console" })).entries, []);
    const again = run({ action: "handoff", find: "Protected value" });
    await page.waitForFunction(() => document.activeElement?.type === "password");
    await page.locator("#drover-browser-control").waitFor({ state: "attached" });
    await page.touchscreen.tap(235, 29);
    assert.equal((await again).userEntered, true);
    await page.evaluate(() => console.log("open again"));
    assert.deepEqual((await run({ action: "console" })).entries.map(entry => entry.text), ["open again"]);
    await page.evaluate(() => {
        document.body.replaceChildren();
        setTimeout(() => { document.body.innerHTML = "<button>Late content</button>"; }, 250);
    });
    const late = await run({ action: "read" });
    assert.equal(late.elements[0].name, "Late content");
    assert.doesNotMatch(late.text, /Stop|controls this tab/u);
    // The button is out of view, so reaching it scrolls the page. That is not the page's answer.
    await page.evaluate(() => {
        document.body.innerHTML = '<div style="height:3000px">Far</div><button>Load totals</button><p></p>';
        document.querySelector("button").onclick = () => setTimeout(() => {
            document.querySelector("p").textContent = "Totals are ready";
        }, 150);
    });
    const far = (await run({ action: "read" })).elements.find(element => element.name === "Load totals");
    const totals = await run({ action: "click", element: far.ref, read: true });
    assert.equal(totals.done, true);
    assert.match(totals.page.tree, /Totals are ready/u, "the page was read before it had answered");
    // A page that names itself after signing in shows ordinary words. Its fields keep the stricter rule.
    await page.evaluate(() => {
        document.body.innerHTML = '<main id="auth-root"><h1>Welcome back</h1><button id="password-tab">Use a password</button>'
            + '<input id="auth-code" value="must-not-leak"></main>';
    });
    const signIn = JSON.stringify(await run({ action: "read" }));
    assert.match(signIn, /Welcome back.*Use a password/u);
    assert.doesNotMatch(signIn, /must-not-leak|auth-code/u);
    // A tab that is not drawn runs no animation frames.
    await page.evaluate(() => { document.body.innerHTML = '<div style="height:3000px">Far</div>'; });
    await popup.evaluate(id => chrome.scripting.executeScript({
        target: { tabId: id }, func: () => { globalThis.requestAnimationFrame = () => 0; },
    }), tab);
    await run({ action: "scroll", direction: "down" });
    assert.notEqual(await page.evaluate(() => scrollY), 0);
    await popup.evaluate(() => globalThis.release());
    console.log("Chromium touch and scripting checks passed.");
} finally {
    await context?.close();
    site.close();
    await rm(directory, { recursive: true, force: true });
}
