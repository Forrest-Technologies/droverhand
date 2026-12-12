// Run the packed extension on a narrow touch viewport with the debugger and tab groups unavailable.
// This is an API-compatibility check in Chromium, not an Android emulator.
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { once } from "node:events";
import { mkdtemp, readFile, writeFile, cp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../../", import.meta.url));
const directory = await mkdtemp(path.join(tmpdir(), "drover-mobile-"));
const addon = path.join(directory, "addon");
const runtime = "tests/Drover.Presentation.Tests/bin/Release/net11.0/.playwright/package/index.mjs";
const { chromium } = await import(process.env.DROVER_PLAYWRIGHT ?? path.join(root, runtime));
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
        <button>Submit sample</button></form><output></output>
        <script>document.querySelector("form").onsubmit = e => {
            e.preventDefault();
            document.querySelector("output").textContent = document.querySelector("#message").value;
            console.log("Sample sent");
        };
        document.querySelector('[type="password"]').addEventListener("input", event => console.log("private " + event.target.value));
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
        executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE ?? chromium.executablePath(),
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
    assert.doesNotMatch(JSON.stringify(read), /Protected value|hidden/u);
    const field = read.elements.find(item => item.role === "textbox");
    const email = read.elements.find(item => item.name === "Email address");
    const allocation = read.elements.find(item => item.role === "spinbutton");
    const market = read.elements.find(item => item.role === "combobox");
    const button = read.elements.find(item => item.role === "button");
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
    assert.equal(await popup.evaluate(async id => (await chrome.tabs.get(id)).active, tab), true);
    await run({ action: "click", element: button.ref });
    assert.equal(await page.locator("output").innerText(), "Hello from the sample");
    const log = await run({ action: "console" });
    assert(log.entries.some(entry => entry.text === "Sample sent"));
    const handoff = run({ action: "handoff", find: "Protected value" });
    await page.waitForFunction(() => window[Symbol.for("droverhand.console")]?.paused === true
        && document.activeElement?.type === "password");
    await page.keyboard.type("person-only-secret");
    await page.touchscreen.tap(235, 29);
    assert.equal((await handoff).userEntered, true);
    assert.equal(JSON.stringify(await run({ action: "console" })).includes("person-only-secret"), false);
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
    assert.equal(await page.evaluate(() => window[Symbol.for("droverhand.console")] === undefined), true);
    await page.locator("#drover-browser-control").waitFor({ state: "detached" });
    await popup.evaluate(() => globalThis.release());
    console.log("Chromium touch and scripting checks passed.");
} finally {
    await context?.close();
    site.close();
    await rm(directory, { recursive: true, force: true });
}
