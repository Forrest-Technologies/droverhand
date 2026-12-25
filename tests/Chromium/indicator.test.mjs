import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const source = await readFile(new URL("../../src/Drover.Chromium/control.js", import.meta.url), "utf8");
const overlay = source.slice(source.indexOf("function overlaySource"), source.indexOf("async function tabFor"));
const movement = source.slice(source.indexOf("async function dragTo"), source.indexOf("async function requireEditableField"));
const arrival = source.slice(source.indexOf("async function moveTo"), source.indexOf("async function dragTo"));

test("the control surface remains accessible and resists page interference", () => {
    assert.match(overlay, /attachShadow\(\{mode:"closed"\}\)/u);
    assert.match(overlay, /aria-label", "Stop browser control"/u);
    assert.match(overlay, /aria-label", "Continue browser control after sensitive input"/u);
    assert.match(overlay, /attributeFilter: \["style", "hidden", "inert", "data-captured"\]/u);
    assert.match(overlay, /host\.parentNode !== root/u);
    assert.doesNotMatch(overlay, /host\.setAttribute\("aria-hidden"/u);
});

test("capture hiding is bounded and keeps the surface mounted", () => {
    assert.match(overlay, /globalThis\.__droverCapture = hidden/u);
    assert.match(overlay, /captureUntil=Date\.now\(\)\+1500/u);
    assert.match(overlay, /host\.setAttribute\("data-captured",""\)/u);
    assert.match(overlay, /host\.removeAttribute\("data-captured"\)/u);
    assert.match(overlay, /:host\(\[data-captured\]\)\{opacity:0!important;transition:none!important\}/u);
});

test("indicator lifetime survives cached-page restoration and cleans globals", () => {
    assert.match(overlay, /setInterval\(mount,5000\)/u);
    assert.match(overlay, /pagehide",event=>\{if\(!event\.persisted\)remove\(\);\}/u);
    assert.match(overlay, /pageshow",\(\)=>\{if\(removed\)return;globalThis\.__droverCapture\?\.\(false\);mount\(\);\}/u);
    assert.match(overlay, /"__droverCapture","__droverHost","__droverRemove"/u);
    assert.doesNotMatch(overlay, /beforeunload/u);
});

test("the pointer glides to a click in one move and renders before native input", () => {
    const visible = arrival.indexOf("await showPointer(tabId, to.x, to.y");
    const native = arrival.indexOf('await command(tabId, "Input.dispatchMouseEvent", { type: "mouseMoved"');
    assert(visible >= 0 && visible < native);
    assert.equal(arrival.split("Input.dispatchMouseEvent").length, 2);
    assert.match(overlay, /transition:left 140ms ease-out,top 140ms ease-out/u);
    assert.match(overlay, /prefers-reduced-motion[^}]*\{[^@]*transition:none/u);
});

test("pointer motion with a held button is curved and renders before native input", () => {
    assert.match(movement, /const steps = reduced \? 1 : 16/u);
    assert.match(movement, /Math\.sin\(Math\.PI \* eased\) \* bow/u);
    assert.match(movement, /Math\.min\(distance \* 0\.03, 4\)/u);
    const visible = movement.indexOf("await showPointer(tabId, x, y");
    const native = movement.indexOf('await command(tabId, "Input.dispatchMouseEvent", { type: "mouseMoved"');
    assert(visible >= 0 && visible < native);
    assert.match(movement, /"press"/u);
    assert.match(movement, /const landing = await point\(tabId, request\)/u);
});

test("marks share the pointer's closed root and follow motion, print and color settings", async () => {
    const mobile = await readFile(new URL("../../src/Drover.Chromium/mobile.js", import.meta.url), "utf8");
    const marks = mobile.slice(mobile.indexOf("export function markLayer"));
    assert.match(overlay, /\$\{markLayer\}\)\(shadow, /u);
    assert.match(mobile, /__droverMarkLayer\(shadow, /u);
    assert.match(marks, /words\.textContent = mark\.text/u);
    assert.doesNotMatch(marks, /innerHTML|insertAdjacentHTML/u);
    assert.match(marks, /prefers-reduced-motion:reduce\)\{\.marks\{transition:none\}/u);
    assert.match(marks, /forced-colors:active\)\{\.marks \.edge\{stroke:Canvas\}\.marks \.line\{stroke:CanvasText\}/u);
    assert.match(marks, /@media print\{\.marks\{display:none\}\}/u);
    assert.match(overlay, /prefers-reduced-motion:reduce\)\{\.p\{transition:none\}\.r\{display:none\}\}/u);
    assert.match(overlay, /const remove = [^\n]*marks\.clear\(\)/u);
    assert.match(overlay, /__droverHandoff = \(x,y\) => \{ marks\.clear\(\)/u);
});
