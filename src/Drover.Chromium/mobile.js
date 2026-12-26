// Some Chromium builds expose scripting but omit the debugger. Never switch drivers after a debugger refusal.
export function supportsDebugger() {
    return typeof globalThis.chrome?.debugger?.attach === "function"
        && typeof globalThis.chrome?.debugger?.sendCommand === "function";
}

export const NotRespondingMessage = "The browser did not respond. Check for a dialog or sleeping tab and read the page before retrying.";
// How long a person has for a private entry. The server waits for this call a little longer.
export const HandoffTimeoutMs = 5 * 60 * 1_000;
// A page that never answers must not hold up every action after it.
const AnswerMs = 15_000;
const ReleaseMs = 1_000;

async function inject(tabId, func, args, world = "ISOLATED", limit = AnswerMs) {
    let timer;
    const late = new Promise((_, reject) => {
        timer = setTimeout(() => reject(new Error(NotRespondingMessage)), limit);
    });
    const [frame] = await Promise.race([chrome.scripting.executeScript({ target: { tabId }, world, func, args }), late])
        .finally(() => clearTimeout(timer));
    if (!frame || frame.frameId !== 0 || !frame.result || frame.result.error) {
        const error = new Error(frame?.result?.error || "This browser could not access the shared page. Check site access.");
        error.unasked = frame?.result?.unasked === true;
        throw error;
    }
    return frame.result;
}

// Runs one of the add-on's own functions beside the page, in the world that holds its controls.
export async function mobileCall(tabId, func, args) {
    return await inject(tabId, func, args);
}

const KeyWords = new RegExp("^(?:control|alt|meta|shift|backspace|tab|enter|escape|space|delete|home|end|insert"
    + "|page_(?:up|down)|arrow_(?:up|down|left|right)|[a-z0-9])$", "u");

// What the label beside the pointer says of a step: alone, and before the name of the control. Never the typed text.
export function stepWords({ action, button, direction, keys }) {
    const press = { right: "Right-click", middle: "Middle-click" }[button] ?? "Click";
    switch (action) {
        case "click": return { alone: press, named: press };
        case "doubleClick": return { alone: "Double-click", named: "Double-click" };
        case "move": return { alone: "Point", named: "Point at" };
        case "select": return { alone: "Choose", named: "Choose" };
        case "drag": return { alone: "Drag" };
        case "type": return { alone: "Type" };
        case "scroll": return { alone: `Scroll ${["up", "left", "right"].includes(direction) ? direction : "down"}` };
        case "key": {
            const known = Array.isArray(keys) && keys.length > 0 && keys.length <= 20
                && keys.every(key => typeof key === "string" && KeyWords.test(key));
            // One letter alone, or with Shift, can be a part of a password that is typed key by key.
            const typed = known && keys.some(key => key.length === 1)
                && !keys.some(key => ["control", "alt", "meta"].includes(key));
            if (!known || typed) return { alone: "Press a key" };
            const names = keys.map(key => key === "control" ? "ctrl" : key.replace("_", " "));
            const chord = ["control", "alt", "meta", "shift"].includes(keys[0]);
            return { alone: `Press ${names.join(chord ? "+" : ", ")}` };
        }
        case "read": return { alone: "Read the page" };
        case "screenshot": return { alone: "Look at the page" };
        default: return { alone: "" };
    }
}

export async function mobileAction(tab, request, owner, signal) {
    signal?.throwIfAborted();
    const origin = new URL(tab.url).origin;
    if (origin === owner.origin || !/^https?:\/\//u.test(origin) || tab.incognito) {
        throw new Error("Only ordinary web tabs away from the DroverHand server can be controlled.");
    }
    if (request.action === "screenshot") {
        // captureVisibleTab could capture an unrelated tab if the person switches during the call.
        throw new Error("This browser lacks tab-specific screenshots. Use read for text and element references.");
    }

    const { action, element, x, y, toX, toY, text, keys, button, amount, direction, find, offset, marks, seconds } = request;
    const input = Object.fromEntries(Object.entries({
        action, element, x, y, toX, toY, text, keys, button, amount, direction, find, offset, marks, seconds,
        does: stepWords(request), server: owner.origin, handoffMs: HandoffTimeoutMs,
    }).filter(([, value]) => value !== undefined));
    if (["watch", "read", "console"].includes(action)) {
        const messages = await inject(tab.id, pageConsole, [origin, action], "MAIN").catch(error => {
            if (action === "console") throw error;
            return null;
        });
        signal?.throwIfAborted();
        if (action === "console") {
            const entries = (Array.isArray(messages.entries) ? messages.entries : []).slice(-100).map(entry => ({
                level: String(entry?.level ?? "log").slice(0, 12),
                text: String(entry?.text ?? "").slice(0, 2048)
                    .replace(/\b(?:password|token|secret|api[_-]?key|authorization)\s*[:=]\s*\S+(?:\s+\S+)?/giu, "[redacted]"),
            }));
            return { entries };
        }
    }
    const stop = () => void releaseMobile(tab.id);
    signal?.addEventListener("abort", stop, { once: true });
    const privateEntry = action === "handoff";
    const limit = privateEntry ? HandoffTimeoutMs + AnswerMs : AnswerMs;
    // The page may run this only once it wakes up. By then the bot has gone on without it.
    const work = () => inject(tab.id, webPage, [origin, owner.bot, { ...input, until: Date.now() + limit }], "ISOLATED", limit);
    let closedBefore = true;
    try {
        if (privateEntry) {
            closedBefore = (await inject(tab.id, pageConsole, [origin, "pause"], "MAIN")).closedBefore;
        }
        if (action === "show") await inject(tab.id, markLayer, []);
        signal?.throwIfAborted();
        let result = await work();
        if (action === "read" && !find && !offset) {
            for (const delay of [150, 300, 450]) {
                if (result.text || result.elements?.length) break;
                await new Promise(resolve => setTimeout(resolve, delay));
                signal?.throwIfAborted();
                result = await work();
            }
            if (!result.text && !result.elements?.length) {
                throw new Error("No readable page content appeared yet. Wait for this tab to load and read it again.");
            }
        }
        // What was done stays done, also when the person stopped access meanwhile.
        if (result.done !== true) signal?.throwIfAborted();
        if (privateEntry && result.userEntered === true) {
            await inject(tab.id, pageConsole, [origin, "resume"], "MAIN");
        }
        return { ...result, tab: tab.id };
    } catch (error) {
        if (privateEntry) {
            // An entry nobody was asked for opens again only what it closed itself.
            const reopen = error.unasked && !closedBefore && !signal?.aborted;
            await inject(tab.id, pageConsole, [origin, reopen ? "resume" : "stop"], "MAIN").catch(() => undefined);
        }
        throw error;
    } finally {
        signal?.removeEventListener("abort", stop);
    }
}

export async function releaseMobile(tabId) {
    await Promise.allSettled([
        inject(tabId, webPage, ["", "", { action: "stop" }], "ISOLATED", ReleaseMs),
        inject(tabId, pageConsole, ["", "stop"], "MAIN", ReleaseMs),
    ]);
}

// Runs in the page's own world. Export only bounded diagnostic text. Never pass identity or commands here.
function pageConsole(origin, action) {
    const key = Symbol.for("droverhand.console");
    if (action === "stop") {
        const paused = window[key]?.paused === true;
        window[key]?.remove?.();
        // After a private entry without Continue the person may still be typing, so this page stays closed.
        if (paused) window[key] = { entries: [], paused };
        return { done: true };
    }
    if (location.origin !== origin) return { error: "The page changed. Read it again." };
    if (action === "resume" && !window[key]) return { done: true };
    if (!window[key] || action === "resume" && !window[key].remove) {
        const entries = [];
        const restore = [];
        for (const level of ["error", "warn", "info", "debug", "log"]) {
            const original = console[level];
            const capture = function (...args) {
                const text = args.slice(0, 20).map(value =>
                    ["string", "number", "boolean"].includes(typeof value) ? String(value).slice(0, 2048) : "[object]");
                if (window[key]?.paused === false) {
                    entries.push({ level, text: text.join(" ").slice(0, 2048) });
                    if (entries.length > 100) entries.shift();
                }
                return original.apply(this, args);
            };
            console[level] = capture;
            restore.push(() => { if (console[level] === capture) console[level] = original; });
        }
        window[key] = { entries, paused: false, remove() { restore.forEach(fn => fn()); delete window[key]; } };
    }
    if (action === "pause") {
        const closedBefore = window[key].paused;
        window[key].entries.length = 0;
        window[key].paused = true;
        return { done: true, closedBefore };
    }
    if (action === "resume") {
        window[key].entries.length = 0;
        window[key].paused = false;
        return { done: true };
    }
    return action === "console" ? { entries: window[key].entries } : { done: true };
}

// The isolated world owns the references and stop control. A page cannot supply code for this function.
async function webPage(origin, bot, input) {
    let state = globalThis.__droverHandTab;
    const fail = error => ({ error });
    if (input.action === "stop") {
        state?.remove();
        return { done: true };
    }
    if (location.origin !== origin) return fail("The page changed. Read it again.");
    const tooLate = () => Date.now() >= input.until;
    if (tooLate()) return fail("The page answered too late, so nothing was done. Read it again.");
    if (!state || !state.host.isConnected) {
        state?.remove();
        const host = document.createElement("div");
        host.id = "drover-browser-control";
        host.style.cssText = "position:fixed!important;inset:0!important;width:100vw!important;height:100vh!important;"
            + "z-index:2147483647!important;visibility:visible!important;opacity:1!important;pointer-events:none!important;display:block!important";
        const style = host.getAttribute("style");
        const guard = new MutationObserver(() => {
            if (host.parentNode !== document.documentElement) document.documentElement.append(host);
            if (host.getAttribute("style") !== style) host.setAttribute("style", style);
            host.removeAttribute("hidden");
            host.removeAttribute("inert");
        });
        const shadow = host.attachShadow({ mode: "closed" });
        const button = document.createElement("button");
        button.textContent = `Stop · ${bot}`;
        button.style.cssText = "position:fixed;right:8px;top:8px;pointer-events:auto;background:#191b24;"
            + "color:white;border:2px solid white;border-radius:8px;font:600 14px system-ui;padding:10px;"
            + "min-height:44px;max-width:65vw;overflow:hidden;text-overflow:ellipsis;white-space:nowrap";
        const cursor = document.createElement("span");
        cursor.style.cssText = "position:fixed;left:0;top:0;width:30px;height:38px;"
            + "filter:drop-shadow(0 0 2px #111) drop-shadow(0 0 7px #8f7cff) drop-shadow(0 0 12px #8f7cff);display:none";
        cursor.innerHTML = '<svg viewBox="0 0 30 38" aria-hidden="true" style="width:30px;height:38px;overflow:visible"><path d="M3 2v29l8-8 7 14 7-4-7-13h11z" fill="#fff" stroke="#352768" stroke-width="3" stroke-linejoin="round"/></svg>';
        const status = document.createElement("span");
        status.textContent = `${bot} controls this tab`;
        const stop = event => {
            if (event.isTrusted && (event.type === "click" || event.key === "Escape")) {
                state.remove();
                void chrome.runtime.sendMessage({ type: "stop-browser-control" });
            }
        };
        button.addEventListener("click", stop);
        window.addEventListener("keydown", stop, true);
        const continueButton = document.createElement("button");
        continueButton.textContent = "Continue";
        continueButton.style.cssText = `${button.style.cssText};right:80px;background:#b9ffb0;color:#132011;display:none;pointer-events:auto`;
        let finishHandoff;
        let handoffTimer;
        continueButton.addEventListener("click", event => {
            if (event.isTrusted && finishHandoff) {
                const finish = finishHandoff;
                finishHandoff = null;
                clearTimeout(handoffTimer);
                continueButton.style.display = "none";
                button.textContent = `Stop · ${bot}`;
                status.textContent = `${bot} controls this tab`;
                finish(true);
            }
        });
        status.style.cssText = "position:fixed;right:8px;top:60px;max-width:75vw;padding:6px 9px;border-radius:6px;background:#191b24;color:white;font:600 13px system-ui";
        const actions = document.createElement("div");
        actions.style.cssText = "position:fixed;right:8px;top:8px;display:flex;max-width:calc(100vw - 16px);gap:8px";
        button.style.position = continueButton.style.position = "static";
        continueButton.style.flexShrink = "0";
        actions.append(continueButton, button);
        const words = document.createElement("span");
        words.style.cssText = "position:fixed;display:none;max-width:240px;box-sizing:border-box;padding:3px 8px;border-radius:8px;"
            + "background:#191b24;color:white;font:600 12px/16px system-ui;overflow:hidden;text-overflow:ellipsis;white-space:nowrap";
        shadow.append(actions, status, cursor, words);
        let marks;
        let wordsTimer;
        document.documentElement.append(host);
        guard.observe(document.documentElement, { childList: true });
        guard.observe(host, { attributes: true, attributeFilter: ["style", "hidden", "inert"] });
        state = globalThis.__droverHandTab = {
            host, cursor, refs: new Map(), reverseRefs: new WeakMap(), counter: crypto.getRandomValues(new Uint32Array(1))[0],
            show(...values) {
                marks ??= globalThis.__droverMarkLayer(shadow, { line: "#352768", edge: "#fff", label: "#352768" });
                return marks.show(...values);
            },
            say(does, left, top) {
                clearTimeout(wordsTimer);
                words.textContent = `${bot}: ${does}`;
                words.style.display = "block";
                const over = left > innerWidth - 280 ? left - words.offsetWidth - 12 : left + 32;
                words.style.left = `${Math.max(8, Math.min(over, innerWidth - words.offsetWidth - 8))}px`;
                words.style.top = `${Math.max(8, Math.min(top + 20, innerHeight - words.offsetHeight - 8))}px`;
                wordsTimer = setTimeout(() => { words.style.display = "none"; }, 1_000);
            },
            handoff(limit) {
                marks?.clear();
                words.style.display = "none";
                button.textContent = "Stop";
                status.textContent = "Your turn · enter sensitive information";
                continueButton.style.display = "block";
                return new Promise(resolve => {
                    finishHandoff = resolve;
                    handoffTimer = setTimeout(() => {
                        if (finishHandoff === resolve) {
                            finishHandoff = null;
                            continueButton.style.display = "none";
                            button.textContent = `Stop · ${bot}`;
                            status.textContent = `${bot} controls this tab`;
                            resolve(false);
                        }
                    }, limit);
                });
            },
            remove() {
                finishHandoff?.(false);
                clearTimeout(handoffTimer);
                clearTimeout(wordsTimer);
                marks?.clear();
                guard.disconnect();
                window.removeEventListener("keydown", stop, true);
                host.remove();
                delete globalThis.__droverHandTab;
            },
        };
    }

    const isField = node => node?.matches("input, textarea, select, [contenteditable],"
        + "[role=textbox], [role=searchbox], [role=combobox], [role=spinbutton]");
    // Only a field is judged by its name. A heading or a whole page can be called "auth" and hold nothing secret.
    const sensitive = node => node?.matches('input[type="password"], input[type="file"], input[type="hidden"], [autocomplete^="cc-"],'
        + '[autocomplete*="password"], [autocomplete="one-time-code"]')
        || /(?:^|\s)(?:current-password|new-password|one-time-code|cc-\S+)(?:\s|$)/iu.test(node?.getAttribute("autocomplete") ?? "")
        || node instanceof Element && (getComputedStyle(node).webkitTextSecurity || "none") !== "none"
        || isField(node) && /\bauth(?:entication|orization)?\b|credential|one.?time|otp|passcode|password|secret|token|api.?key|verification.?code|credit.?card|card.?number|security.?code|\bcvv\b/iu
            .test([node?.id, node?.name, node?.getAttribute("aria-label"), node?.placeholder,
                node?.labels?.[0]?.innerText].join(" "));
    const childrenOf = node => {
        if (node instanceof HTMLSlotElement) {
            const assigned = node.assignedElements({ flatten: true });
            if (assigned.length) return assigned;
        }
        if (node instanceof Element && node.shadowRoot) return [...node.shadowRoot.children];
        return [...(node.children ?? [])];
    };
    const composedElements = root => {
        const found = [];
        const visit = node => {
            if (!(node instanceof Element) || node === state.host) return;
            if (node.hidden || node.getAttribute("aria-hidden") === "true" || node.inert) return;
            found.push(node);
            for (const child of childrenOf(node)) visit(child);
        };
        for (const child of root?.children ?? []) visit(child);
        return found;
    };
    const visible = node => !node.hidden && node.getAttribute("aria-hidden") !== "true"
        && getComputedStyle(node).visibility === "visible"
        && (node.getClientRects().length > 0 || getComputedStyle(node).display === "contents");
    const accessibleName = node => {
        const root = node.getRootNode();
        const labelledBy = (node.getAttribute("aria-labelledby") ?? "").trim().split(/\s+/u)
            .filter(Boolean).map(id => root.getElementById?.(id)?.textContent?.trim()
                || document.getElementById(id)?.textContent?.trim()).filter(Boolean).join(" ");
        return (node.getAttribute("aria-label") || labelledBy || node.labels?.[0]?.innerText || node.alt
            || node.title || node.querySelector("svg title")?.textContent || node.innerText || node.placeholder || "").trim().replace(/\s+/gu, " ").slice(0, 512);
    };
    const roleOf = node => {
        if (node.getAttribute("role")) return node.getAttribute("role");
        if (node.tagName === "INPUT") {
            if (["button", "image", "reset", "submit"].includes(node.type)) return "button";
            if (["checkbox", "radio"].includes(node.type)) return node.type;
            if (node.type === "number") return "spinbutton";
            if (node.type === "range") return "slider";
            if (node.type === "search") return "searchbox";
            return node.type === "hidden" ? "" : "textbox";
        }
        if (!node.matches("a,select,textarea") && (node.matches("[onclick], [aria-haspopup]")
            || node.matches("[tabindex], [aria-label], [title]") && getComputedStyle(node).cursor === "pointer")) return "button";
        return ({ A: "link", BUTTON: "button", SELECT: "combobox", TEXTAREA: "textbox",
            SUMMARY: "button" })[node.tagName] || (node.isContentEditable ? "textbox" : "");
    };
    const safeHref = node => {
        if (!(node instanceof HTMLAnchorElement)) return undefined;
        try {
            const url = new URL(node.href, location.href);
            return /^https?:$/u.test(url.protocol) && !url.username && !url.password
                ? `${url.origin}${url.pathname}`.slice(0, 512) : undefined;
        } catch {
            return undefined;
        }
    };
    const textOf = root => {
        const pieces = [];
        const visit = node => {
            if (node instanceof Text) {
                const value = node.data.trim();
                if (value) pieces.push(value);
                return;
            }
            if (!(node instanceof Element) || node === state.host || !visible(node)
                || ["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE"].includes(node.tagName) || sensitive(node)) return;
            if (node instanceof HTMLSlotElement) {
                const assigned = node.assignedNodes({ flatten: true });
                if (assigned.length) {
                    for (const child of assigned) visit(child);
                    return;
                }
            }
            const root = node.shadowRoot ?? node;
            for (const child of root.childNodes) visit(child);
        };
        for (const child of root?.childNodes ?? []) visit(child);
        return pieces.join("\n").replace(/[ \t]+/gu, " ");
    };
    const done = { done: true };
    if (input.action === "watch") return done;
    if (input.action === "read") {
        const elements = [];
        const find = (input.find ?? "").toLowerCase();
        const offset = input.offset ?? 0;
        const interactiveRoles = new Set(["button", "checkbox", "combobox", "link", "listbox", "menuitem",
            "menuitemcheckbox", "menuitemradio", "treeitem", "radio", "searchbox", "slider", "spinbutton", "switch", "tab", "textbox"]);
        for (const [ref, reference] of state.refs) {
            if (!reference.deref()?.isConnected) state.refs.delete(ref);
        }
        let count = 0;
        for (const node of composedElements(document.body)) {
            const role = roleOf(node);
            if (!interactiveRoles.has(role) || !visible(node) || node.disabled || sensitive(node)) continue;
            const name = accessibleName(node);
            const href = safeHref(node);
            if (find && !`${role} ${name} ${href ?? ""}`.toLowerCase().includes(find)) continue;
            if (count++ < offset) continue;
            if (elements.length >= 100) continue;
            let ref = state.reverseRefs.get(node);
            if (!ref) {
                ref = `m${++state.counter}`;
                state.reverseRefs.set(node, ref);
                state.refs.set(ref, new WeakRef(node));
            } else if (!state.refs.has(ref)) {
                state.refs.set(ref, new WeakRef(node));
            }
            elements.push({ ref, role, name, ...(href ? { href } : {}) });
        }
        const lines = textOf(document.body).split("\n");
        const text = (find ? lines.filter(line => line.toLowerCase().includes(find)) : lines).join("\n");
        const start = Math.floor(offset / 100) * 8000;
        return { title: document.title.slice(0, 512), text: text.slice(start, start + 8000), elements,
            nextOffset: count > offset + 100 || text.length > start + 8000 ? offset + 100 : null };
    }
    if (input.action === "network") {
        const entries = performance.getEntriesByType("resource").filter(entry => {
            try { return new URL(entry.name).origin === location.origin; } catch { return false; }
        }).slice(-100).map(entry => ({
            initiator: String(entry.initiatorType || "other").slice(0, 32),
            durationMs: Math.round(entry.duration),
            transferBytes: Math.max(0, Number(entry.transferSize) || 0),
            decodedBytes: Math.max(0, Number(entry.decodedBodySize) || 0),
            status: Math.max(0, Number(entry.responseStatus) || 0),
            protocol: String(entry.nextHopProtocol || "").slice(0, 24),
        }));
        return { entries };
    }
    if (input.action === "handoff") {
        const find = String(input.find ?? "").toLowerCase();
        const candidates = composedElements(document.body).filter(item => item.matches("input,textarea") && visible(item) && sensitive(item));
        const field = candidates.find(item => [item.getAttribute("aria-label"), item.labels?.[0]?.innerText,
            item.placeholder, item.name, item.id].join(" ").toLowerCase().includes(find));
        // The person has not been asked for anything yet.
        const unasked = error => ({ error, unasked: true });
        if (!find || !field) return unasked("No matching sensitive field is visible. Give part of its label in find.");
        field.scrollIntoView({ block: "center", inline: "nearest" });
        field.focus();
        if (field.getRootNode().activeElement !== field || !field.isConnected || location.origin !== origin) {
            return unasked("The sensitive field could not be focused.");
        }
        const box = field.getBoundingClientRect();
        state.cursor.style.display = "block";
        state.cursor.style.transform = `translate(${box.left + box.width / 2 - 2}px,${box.top + box.height / 2 - 2}px)`;
        const continued = await state.handoff(input.handoffMs);
        return continued ? { done: true, userEntered: true } : fail("Sensitive input handoff was stopped.");
    }

    if (input.action === "show") {
        const nodes = input.marks.map(mark => mark.element ? state.refs.get(mark.element)?.deref() : null);
        // A point was chosen on the page as it stands, so nothing scrolls when one is given.
        const mayScroll = input.marks.every(mark => mark.element);
        const outside = (left, top) => left < 0 || top < 0 || left >= innerWidth || top >= innerHeight;
        // The first one is brought into view last, so it is the one that stays there.
        for (let index = nodes.length - 1; index >= 0; index--) {
            const { element, x, y, toX, toY } = input.marks[index];
            const node = nodes[index];
            if (element && !node?.isConnected) return fail("Read this page again for current element references.");
            if (element && sensitive(node)) return fail("That target is protected or unavailable.");
            if (element && mayScroll) node.scrollIntoView({ block: "nearest", inline: "nearest" });
            const box = node?.getBoundingClientRect();
            if (box && !box.width && !box.height) return fail("That element is no longer visible. Read the page again.");
            if (box ? outside(box.left + box.width / 2, box.top + box.height / 2)
                : outside(x, y) || toX !== undefined && outside(toX, toY)) return fail("The point is outside the visible page.");
        }
        const fields = [];
        // What is hidden from a screen reader can still be seen, so this looks at every element.
        const left = input.marks.some(mark => !mark.element) ? [document.body] : [];
        while (left.length) {
            const item = left.pop();
            if (item === state.host) continue;
            if (item.matches("iframe,object,embed") || item.matches("input,textarea,[contenteditable]") && sensitive(item)) {
                fields.push(item.getBoundingClientRect());
            }
            for (const child of childrenOf(item)) left.push(child);
        }
        for (const { element, shape, x, y, toX = x, toY = y } of input.marks) {
            // A circle and a box at a point are 56 pixels wide.
            const room = toX === x && toY === y && ["circle", "box"].includes(shape) ? 28 : 0;
            if (!element && fields.some(box => box.width && box.height
                && Math.min(x, toX) - room < box.right && Math.max(x, toX) + room >= box.left
                && Math.min(y, toY) - room < box.bottom && Math.max(y, toY) + room >= box.top)) {
                return fail("That target is protected or unavailable.");
            }
        }
        return state.show(input.marks, input.seconds, nodes) ? done : fail("Read this page again for current element references.");
    }

    const node = input.element ? state.refs.get(input.element)?.deref() : null;
    if (input.element && !node?.isConnected) return fail("Read this page again for current element references.");
    const from = node?.getBoundingClientRect();
    if (node) node.scrollIntoView({ block: "nearest", inline: "nearest" });
    const box = node?.getBoundingClientRect();
    const x = box ? box.left + box.width / 2 : input.x ?? innerWidth / 2;
    const y = box ? box.top + box.height / 2 : input.y ?? innerHeight / 2;
    let focused = document.activeElement;
    while (focused?.shadowRoot?.activeElement) focused = focused.shadowRoot.activeElement;
    const target = node ?? (input.action === "key" ? focused : document.elementFromPoint(x, y));
    if (!target || target === state.host || sensitive(target)) return fail("That target is protected or unavailable.");
    // Never what a person or a bot wrote into a field.
    const written = !node || node.isContentEditable || node instanceof HTMLTextAreaElement;
    const name = written ? "" : [...accessibleName(node).replace(/\p{C}/gu, "")].slice(0, 40).join("");
    const does = name && input.does.named ? `${input.does.named} ${name}` : input.does.alone;
    const move = async (left, top) => {
        state.say(does, left, top);
        const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
        state.cursor.style.display = "block";
        state.cursor.style.transition = reduced ? "none" : "transform 160ms ease-out";
        state.cursor.style.transform = `translate(${left - 2}px,${top - 2}px)`;
        if (!reduced) await new Promise(resolve => setTimeout(resolve, 165));
    };
    await move(x, y);
    if (box && (box.top !== from.top || box.left !== from.left)) {
        // The page is told of the scroll with its next frame, which a hidden page never draws.
        await new Promise(resolve => {
            requestAnimationFrame(resolve);
            setTimeout(resolve, 50);
        });
    }
    // What scrolling to the target changed is not an answer to the action.
    globalThis.__droverWatch?.reset();
    const live = () => !tooLate() && state.host.isConnected && target.isConnected && location.origin === origin && !sensitive(target)
        && !target.disabled && !target.readOnly;
    if (!live()) return fail("Browser access stopped or the page changed.");
    const checkLink = () => {
        const link = target.closest("a[href],area[href]");
        if (!link) return true;
        const url = new URL(link.href, location.href);
        if (!/^https?:$/u.test(url.protocol) || url.username || url.password || url.origin === new URL(input.server).origin
            || url.hostname === "chromewebstore.google.com" || url.hostname === "chrome.google.com" && url.pathname.startsWith("/webstore")
            || [...url.searchParams.keys()].some(key => /^(?:access_token|api_?key|auth|code|credential|id_token|key|password|secret|session|token)$/iu.test(key))
            || /(?:access_token|id_token|auth|code|credential|password|secret|token)=/iu.test(url.hash)) {
            return false;
        }
        return true;
    };
    if ((["click", "doubleClick", "drag"].includes(input.action) || input.keys?.includes("enter")) && !checkLink()) {
        return fail("This link leads to a protected address.");
    }
    const mouse = (kind, left, top, buttons = 0) => {
        if (!live()) throw new Error("The target changed during input. Read the page again.");
        if (kind !== "mousemove" && !checkLink()) throw new Error("The link changed during input.");
        return target.dispatchEvent(new MouseEvent(kind, {
            bubbles: true, cancelable: true, clientX: left, clientY: top, buttons,
            button: ({ left: 0, middle: 1, right: 2 })[input.button] ?? 0,
        }));
    };
    switch (input.action) {
        case "move": mouse("mousemove", x, y); break;
        case "click":
        case "doubleClick":
            mouse("mousedown", x, y, 1);
            target.focus?.();
            mouse("mouseup", x, y);
            mouse(input.button === "right" ? "contextmenu" : input.button === "middle" ? "auxclick" : "click", x, y);
            if (input.action === "doubleClick" && live()) {
                mouse("click", x, y);
                mouse("dblclick", x, y);
            }
            break;
        case "drag":
            mouse("mousedown", x, y, 1);
            await move(input.toX, input.toY);
            if (!live()) return fail("The drag was stopped.");
            mouse("mousemove", input.toX, input.toY, 1);
            mouse("mouseup", input.toX, input.toY);
            break;
        case "scroll": {
            let scroller = target;
            while (scroller && scroller.scrollHeight <= scroller.clientHeight
                && scroller.scrollWidth <= scroller.clientWidth) scroller = scroller.parentElement;
            const delta = (input.amount ?? 500) * (["up", "left"].includes(input.direction) ? -1 : 1);
            const horizontal = ["left", "right"].includes(input.direction);
            const surface = scroller ?? window;
            const before = horizontal ? surface.scrollX ?? surface.scrollLeft : surface.scrollY ?? surface.scrollTop;
            surface.scrollBy({ left: horizontal ? delta : 0, top: horizontal ? 0 : delta, behavior: "auto" });
            // A hidden page never draws a frame.
            await new Promise(resolve => {
                requestAnimationFrame(() => requestAnimationFrame(resolve));
                setTimeout(resolve, 50);
            });
            const after = horizontal ? surface.scrollX ?? surface.scrollLeft : surface.scrollY ?? surface.scrollTop;
            return { done: true, scrolled: Math.round(after - before) };
        }
        case "select":
        case "type": {
            if (!node) return fail("Choose a field from read.");
            if (input.action === "select" && node instanceof HTMLSelectElement) {
                const options = [...node.options].filter(item => !item.disabled
                    && !(item.parentElement instanceof HTMLOptGroupElement && item.parentElement.disabled));
                const option = options.find(item => item.text === input.text)
                    ?? options.find(item => item.value === input.text);
                if (!option) return fail("That option was not found.");
                node.selectedIndex = option.index;
            } else if (input.action === "type" && (node instanceof HTMLTextAreaElement
                || node instanceof HTMLInputElement && ["text", "search", "email", "url", "tel", "number"].includes(node.type))) {
                if (node.type === "number") {
                    const number = document.createElement("input");
                    number.type = "number";
                    number.value = input.text;
                    if (!number.value) return fail("That is not a valid number.");
                }
                node.focus();
                if (!live() || node.getRootNode().activeElement !== node) return fail("That field changed.");
                const before = new InputEvent("beforeinput", { bubbles: true, cancelable: true, inputType: "insertText", data: input.text });
                if (!node.dispatchEvent(before)) return fail("The page did not accept text in that field.");
                if (!live() || node.getRootNode().activeElement !== node) return fail("That field changed.");
                const setter = Object.getOwnPropertyDescriptor(node instanceof HTMLTextAreaElement
                    ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype, "value")?.set;
                setter?.call(node, input.text);
                if (!["email", "number"].includes(node.type)) node.setSelectionRange?.(input.text.length, input.text.length);
            } else {
                return fail("This field needs browser debugger support.");
            }
            node.dispatchEvent(new Event("input", { bubbles: true }));
            node.dispatchEvent(new Event("change", { bubbles: true }));
            break;
        }
        case "key": {
            const key = input.keys.at(-1);
            const selectAll = input.keys.length === 2 && input.keys[0] === "control" && key === "a";
            if (!selectAll && (input.keys.length !== 1
                || !["enter", "escape", "backspace", "tab", "arrow_up", "arrow_down"].includes(key))) {
                return fail("This key combination needs browser debugger support.");
            }
            if (selectAll && target.select) {
                target.select();
            } else if (key === "enter" && target.form) target.form.requestSubmit();
            else if (key === "backspace" && target.setRangeText) {
                const start = target.selectionStart ?? 0;
                const end = target.selectionEnd ?? start;
                if (start > 0 || end > start) {
                    const before = new InputEvent("beforeinput", { bubbles: true, cancelable: true,
                        inputType: "deleteContentBackward", data: null });
                    if (!target.dispatchEvent(before)) return fail("The page did not accept that edit.");
                    if (!live() || target.getRootNode().activeElement !== target) return fail("That field changed.");
                    target.setRangeText("", end > start ? start : start - 1, end, "end");
                    target.dispatchEvent(new Event("input", { bubbles: true }));
                }
            } else if (["arrow_up", "arrow_down"].includes(key) && target instanceof HTMLSelectElement) {
                const direction = key === "arrow_up" ? -1 : 1;
                const enabled = [...target.options].filter(option => !option.hidden && !option.disabled
                    && !(option.parentElement instanceof HTMLOptGroupElement && option.parentElement.disabled));
                const index = enabled.indexOf(target.selectedOptions[0]);
                const option = enabled[Math.max(0, Math.min(enabled.length - 1, index + direction))];
                if (option && option !== target.selectedOptions[0]) {
                    target.selectedIndex = option.index;
                    target.dispatchEvent(new Event("input", { bubbles: true }));
                    target.dispatchEvent(new Event("change", { bubbles: true }));
                }
            } else if (key === "tab") {
                const focusable = [...document.querySelectorAll("a[href], button, input, textarea, select, [tabindex]")];
                focusable[focusable.indexOf(target) + 1]?.focus();
            } else {
                const value = key === "arrow_down" ? "ArrowDown" : key === "arrow_up" ? "ArrowUp"
                    : key[0].toUpperCase() + key.slice(1);
                target.dispatchEvent(new KeyboardEvent("keydown", { key: value, bubbles: true }));
                target.dispatchEvent(new KeyboardEvent("keyup", { key: value, bubbles: true }));
            }
            break;
        }
        default: return fail("This action needs browser debugger support.");
    }
    return done;
}

const MaxMarks = 8;
const MaxMarkText = 80;
const DefaultMarkSeconds = 10;
const Shapes = new Set(["circle", "box", "arrow", "label"]);
const AreaShapes = new Set(["circle", "box"]);
// Joiners are part of some scripts and of joined emoji. Every other invisible character is refused.
const Unprintable = /[\p{Zl}\p{Zp}]|(?![\u200c\u200d])\p{C}/u;
// The desktop apps and the phone app have the same rules. contracts/connectors/marks.json holds what all are tested with.
const AsksForSecret = new RegExp("\\b(?:enter|type|give|send|share|tell|provide|confirm|paste)\\b"
    + "(?:.{0,30}?\\b(?:passwords?|passcodes?|passphrases?|pins?|otps?|cvv|cvc"
    + "|seed\\W+phrases?|recovery\\W+(?:keys?|phrases?|codes?)|backup\\W+codes?"
    + "|(?:verification|security|one\\W*time|log\\W*in|sign\\W*in|access|authentication|confirmation|2fa|sms)\\W*codes?)"
    + "|(?:\\W+in)?(?:\\W+(?:the|your|a|this|that|my|our))?(?:\\W+\\w+\\W*digits?)?\\W+codes?)\\b", "iu");

function markText(value) {
    if (typeof value !== "string" || !value.trim() || [...value].length > MaxMarkText || Unprintable.test(value)) {
        throw new Error(`The text of a mark must be one line of 1 to ${MaxMarkText} printable characters.`);
    }
    return value.trim();
}

// For texts that lie next to each other: a word of the first list with all of one of the second.
const Asking = ["enter", "type", "give", "send", "share", "tell", "provide", "confirm", "paste"];
const Secrets = ["password", "passcode", "passphrase", "pin", "otp", "cvv", "cvc",
    "seed phrase", "recovery key", "recovery phrase"].map(words => words.split(" "));
// A postal code is nothing secret. These before "code" say that it is one, or nothing about it.
const CodeKinds = ["verification", "security", "onetime", "login", "signin", "access", "authentication",
    "confirmation", "2fa", "sms", "backup", "recovery"];
const JoinedCode = new RegExp(`\\b(${CodeKinds.join("|")})(codes?)\\b`, "gu");
const SmallWords = ["the", "your", "a", "this", "that", "my", "our", "in", "me", "us", "it", "here", "please", "digit", "digits"];

// Accents, full-width letters and joiners must not hide a word.
const plain = text => text.normalize("NFKD").replace(/[\p{M}\p{Cf}]/gu, "");

// The texts that have this word: one text, or some that have a part of it each.
function* spelled(word, texts, used = []) {
    for (const [index, text] of texts.entries()) {
        if (used.includes(index)) continue;
        const now = [...used, index];
        if (!used.length) {
            if (` ${text} `.includes(` ${word} `)) yield now;
            for (let cut = 1; cut < word.length; cut++) {
                if (` ${text}`.endsWith(` ${word.slice(0, cut)}`)) yield* spelled(word.slice(cut), texts, now);
            }
        } else if (`${text} `.startsWith(`${word} `)) {
            yield now;
        } else if (word.startsWith(text)) {
            yield* spelled(word.slice(text.length), texts, now);
        }
    }
}

// Marks lie next to each other on the page, so together they can say what none says alone. A person reads them as
// they lie there, so their order in the request means nothing.
function askTogether(said) {
    if ([said, said.toReversed()].some(texts => AsksForSecret.test(plain(texts.join(" "))))) return true;
    const texts = said.map(text => plain(text).toLowerCase().replace(/[^a-z0-9]+/gu, " ").trim())
        .filter(Boolean).map(text => text.replace(JoinedCode, "$1 $2"));
    const any = word => ["", "s"].flatMap(end => [...spelled(word + end, texts)]);
    // What one text says alone has been looked at.
    const several = (...used) => new Set(used.flat()).size > 1;
    const asking = Asking.flatMap(word => [...spelled(word, texts)].map(used => ({ word, used })));
    if (Secrets.some(words => {
        const secrets = words.reduce((found, word) => found.flatMap(one => any(word).map(other => [...one, ...other])), [[]]);
        return asking.some(({ used }) => secrets.some(secret => several(used, secret)));
    })) return true;
    const wordsOf = text => text.split(" ").filter(Boolean);
    const isNoOtherCode = used => {
        const last = wordsOf(texts[used[0]].split(/\bcodes?\b/u)[0]).at(-1);
        return used.length > 1 || !last || last === "time" || [CodeKinds, SmallWords, Asking].some(words => words.includes(last));
    };
    const asksForNothingElse = ({ word, used }) => used.length > 1
        || wordsOf(texts[used[0]].split(new RegExp(`\\b${word}\\b`, "u")).at(-1)).every(other => SmallWords.includes(other) || /^\d+$/u.test(other));
    const named = texts.some(text => wordsOf(text).some(word => CodeKinds.includes(word)));
    return any("code").some(code => isNoOtherCode(code)
        && asking.some(ask => several(ask.used, code) && (named || asksForNothingElse(ask))));
}

function refuseSecrets(marks) {
    const said = marks.map(mark => mark.text).filter(Boolean);
    if (said.some(text => AsksForSecret.test(plain(text))) || askTogether(said)) {
        throw new Error("A mark cannot ask for a password or a code.");
    }
}

function requestedMark(value) {
    if (!value || typeof value !== "object" || !Shapes.has(value.shape)) {
        throw new Error("Each mark must be a circle, box, arrow, or label.");
    }
    const { shape } = value;
    const given = Object.fromEntries(["element", "x", "y", "toX", "toY", "text"]
        .filter(name => value[name] !== undefined && value[name] !== null).map(name => [name, value[name]]));
    const { element, x, y, toX, toY, text } = given;
    const has = name => name in given;
    if (has("element") && (typeof element !== "string" || !element)) {
        throw new Error("element must be a ref returned by read.");
    }
    if (has("element") && ["x", "y", "toX", "toY"].some(has)) {
        throw new Error("Give a mark an element ref or x and y coordinates, not both.");
    }
    if (!has("element") && !(Number.isInteger(x) && Number.isInteger(y))) {
        throw new Error("Give a mark an element ref or whole x and y coordinates.");
    }
    if (has("toX") || has("toY")) {
        if (!AreaShapes.has(shape)) throw new Error("Only a circle or a box can have toX and toY.");
        if (!Number.isInteger(toX) || !Number.isInteger(toY)) {
            throw new Error("A mark's area needs whole toX and toY coordinates.");
        }
    }
    if (shape === "label" && !has("text")) throw new Error("A label needs text.");
    return { shape, ...given, ...(has("text") ? { text: markText(text) } : {}) };
}

export function requestedMarks(request) {
    if (!Array.isArray(request.marks) || request.marks.length > MaxMarks) {
        throw new Error(`marks must hold from 0 to ${MaxMarks} marks.`);
    }
    const seconds = request.seconds ?? DefaultMarkSeconds;
    if (!Number.isInteger(seconds) || seconds < 1 || seconds > 60) {
        throw new Error("seconds must be a whole number from 1 to 60.");
    }
    const marks = request.marks.map(requestedMark);
    refuseSecrets(marks);
    return { marks, seconds };
}

// Runs in the add-on's own world of the page and must not use anything outside itself. Draws in the closed shadow root
// that also holds the pointer. Without one it only leaves itself there, for the script that owns the root.
export function markLayer(shadow, colors) {
    if (!shadow) {
        globalThis.__droverMarkLayer = markLayer;
        return { done: true };
    }
    const room = 6;
    const pointSize = 56;
    const shaft = 64;
    const edge = 8;
    const fadeMs = 300;
    // Things on a page also move without a scroll.
    const followMs = 250;
    const style = document.createElement("style");
    style.textContent = `.marks{position:fixed;inset:0;pointer-events:none;transition:opacity ${fadeMs}ms linear}.marks.fade{opacity:0}
        .marks svg{position:absolute;inset:0;width:100%;height:100%;overflow:visible}
        .marks path{fill:none;stroke-linecap:round;stroke-linejoin:round}
        .marks .edge{stroke:${colors.edge};stroke-width:6}.marks .line{stroke:${colors.line};stroke-width:3}
        .marks .text{position:absolute;box-sizing:border-box;width:max-content;max-width:min(280px,calc(100vw - 16px));padding:3px 8px;
            border-radius:8px;background:${colors.label};color:#fff;box-shadow:0 1px 3px #0003;font:600 13px/18px system-ui,sans-serif;
            overflow-wrap:anywhere;unicode-bidi:isolate}
        @media(prefers-reduced-motion:reduce){.marks{transition:none}}
        @media(forced-colors:active){.marks .edge{stroke:Canvas}.marks .line{stroke:CanvasText}
            .marks .text{border:2px solid CanvasText;background:Canvas;color:CanvasText;box-shadow:none}}
        @media print{.marks{display:none}}`;
    const layer = document.createElement("div");
    layer.className = "marks";
    layer.setAttribute("role", "status");
    layer.setAttribute("aria-live", "polite");
    shadow.prepend(style, layer);

    let shown = [];
    let from = {};
    let fadeTimer;
    let followTimer;
    let frame;
    const view = () => ({ address: location.href, x: scrollX, y: scrollY, width: innerWidth, height: innerHeight });

    const drop = item => {
        item.drawing.remove();
        item.words?.remove();
    };
    const keep = wanted => {
        shown.filter(item => !wanted(item)).forEach(drop);
        shown = shown.filter(wanted);
        if (!shown.length) clear();
    };
    const parentOf = node => node.assignedSlot ?? node.parentElement ?? node.getRootNode().host;
    const apart = (one, other) => one.right <= other.left || one.left >= other.right
        || one.bottom <= other.top || one.top >= other.bottom;

    // Null while the element cannot be seen, as when it is scrolled out of its list.
    const boxOf = element => {
        const box = element.getBoundingClientRect();
        if (!box.width && !box.height || apart(box, { left: 0, top: 0, right: innerWidth, bottom: innerHeight })) return null;
        for (let node = element; node && node !== document.body; node = parentOf(node)) {
            const { overflow, position } = getComputedStyle(node);
            if (node !== element && overflow !== "visible" && apart(box, node.getBoundingClientRect())) return null;
            if (position === "fixed") break;
        }
        return box;
    };
    const areaOf = ({ mark, element }) => {
        if (element) return boxOf(element);
        const { x, y, toX, toY, shape } = mark;
        if (toX !== undefined) {
            return { left: Math.min(x, toX), top: Math.min(y, toY), right: Math.max(x, toX), bottom: Math.max(y, toY) };
        }
        const half = shape === "circle" || shape === "box" ? pointSize / 2 : 0;
        return { left: x - half, top: y - half, right: x + half, bottom: y + half };
    };
    // Leaves room around an element, and keeps a line in view where the element's own side is.
    const around = (area, isElement, isCircle) => {
        if (!isElement) return area;
        // A circle goes around the corners as well.
        const grow = isCircle ? (Math.SQRT2 - 1) / 2 : 0;
        const sideways = (area.right - area.left) * grow + room;
        const upright = (area.bottom - area.top) * grow + room;
        const low = (side, by) => side >= 0 ? Math.max(3, side - by) : side - by;
        const high = (side, by, end) => side <= end ? Math.min(end - 3, side + by) : side + by;
        return {
            left: low(area.left, sideways), top: low(area.top, upright),
            right: high(area.right, sideways, innerWidth), bottom: high(area.bottom, upright, innerHeight),
        };
    };
    // Comes from the side with room, at the edge that is nearest to where the arrow starts.
    const arrowTo = area => {
        const middle = { x: (area.left + area.right) / 2, y: (area.top + area.bottom) / 2 };
        const arrows = [[0, 1, middle.x, area.bottom], [0, -1, middle.x, area.top], [1, 0, area.right, middle.y], [-1, 0, area.left, middle.y]]
            .map(([dx, dy, x, y]) => ({ dx, dy, x, y, startX: x + dx * shaft, startY: y + dy * shaft }));
        const fits = arrows.filter(({ startX, startY }) => startX > 0 && startX < innerWidth && startY > 0 && startY < innerHeight);
        const far = ({ startX, startY }) => Math.hypot(startX - innerWidth / 2, startY - innerHeight / 2);
        return (fits.length ? fits : arrows).sort((one, other) => far(one) - far(other))[0];
    };
    const pathOf = (shape, { left, top, right, bottom }, arrow) => {
        if (shape === "box") return `M${left} ${top}H${right}V${bottom}H${left}Z`;
        if (shape === "circle") {
            const wide = right - left;
            const curve = `a${wide / 2} ${(bottom - top) / 2} 0 1 0 `;
            return `M${left} ${(top + bottom) / 2}${curve}${wide} 0${curve}${-wide} 0`;
        }
        const { dx, dy, x, y, startX, startY } = arrow;
        const wing = side => `${x + dx * 14 + dy * 10 * side} ${y + dy * 14 + dx * 10 * side}`;
        return `M${startX} ${startY}L${x} ${y}M${wing(1)}L${x} ${y}L${wing(-1)}`;
    };
    const wordsAt = (shape, area, arrow, wide, tall) => {
        const middle = (area.top + area.bottom) / 2;
        if (shape === "arrow") {
            const { dx, dy, startX, startY } = arrow;
            return [startX + dx * edge - (1 - dx) * wide / 2, startY + dy * edge - (1 - dy) * tall / 2];
        }
        const under = area.bottom + edge;
        const over = area.top - tall - edge;
        const free = under + tall + edge <= innerHeight || over < edge ? under : over;
        if (shape !== "label") return [area.left, free];
        if (area.right + 2 * edge + wide <= innerWidth) return [area.right + edge, middle - tall / 2];
        if (area.left - 2 * edge - wide >= 0) return [area.left - edge - wide, middle - tall / 2];
        return [area.left, free];
    };
    const draw = item => {
        const { mark: { shape }, element, drawing, words } = item;
        const place = areaOf(item);
        for (const part of [drawing, words]) part?.style.setProperty("display", place ? "block" : "none");
        if (!place) return;
        const area = shape === "circle" || shape === "box" ? around(place, Boolean(element), shape === "circle") : place;
        const arrow = shape === "arrow" ? arrowTo(area) : null;
        if (shape !== "label") for (const path of drawing.children) path.setAttribute("d", pathOf(shape, area, arrow));
        if (!words) return;
        const { offsetWidth: wide, offsetHeight: tall } = words;
        const [left, top] = wordsAt(shape, area, arrow, wide, tall);
        words.style.left = `${Math.max(edge, Math.min(left, innerWidth - wide - edge))}px`;
        words.style.top = `${Math.max(edge, Math.min(top, innerHeight - tall - edge))}px`;
    };
    const follow = () => {
        const now = view();
        if (now.address !== from.address) return clear();
        // A point belongs to the picture it was chosen on.
        const moved = ["x", "y", "width", "height"].some(name => now[name] !== from[name]);
        keep(item => item.element ? item.element.isConnected : !moved);
        shown.forEach(draw);
    };
    const soon = () => {
        cancelAnimationFrame(frame);
        frame = requestAnimationFrame(follow);
    };
    const scrolled = event => {
        if (event.target instanceof Element) {
            const { left, top, right, bottom } = event.target.getBoundingClientRect();
            keep(({ element, mark: { x, y } }) => element || x < left || x > right || y < top || y > bottom);
        }
        soon();
    };
    function clear() {
        clearTimeout(fadeTimer);
        clearInterval(followTimer);
        cancelAnimationFrame(frame);
        removeEventListener("scroll", scrolled, { capture: true });
        removeEventListener("resize", soon);
        removeEventListener("pagehide", clear);
        shown = [];
        layer.replaceChildren();
        layer.classList.remove("fade");
    }
    const svg = name => document.createElementNS("http://www.w3.org/2000/svg", name);
    const create = (mark, element) => {
        const drawing = svg("svg");
        drawing.setAttribute("aria-hidden", "true");
        if (mark.shape !== "label") {
            for (const kind of ["edge", "line"]) {
                const path = svg("path");
                path.setAttribute("class", kind);
                drawing.append(path);
            }
        }
        let words = null;
        if (mark.text) {
            words = document.createElement("div");
            words.className = "text";
            words.dir = "auto";
            words.textContent = mark.text;
        }
        layer.append(drawing, ...(words ? [words] : []));
        return { mark, element, drawing, words };
    };
    // False when an element went away. What was shown before is gone in either case.
    const show = (marks, seconds, elements) => {
        clear();
        if (marks.some((mark, index) => mark.element && !(elements[index] instanceof Element && elements[index].isConnected))) return false;
        if (!marks.length) return true;
        from = view();
        shown = marks.map((mark, index) => create(mark, mark.element ? elements[index] : null));
        shown.forEach(draw);
        addEventListener("scroll", scrolled, { capture: true, passive: true });
        addEventListener("resize", soon);
        addEventListener("pagehide", clear);
        followTimer = setInterval(follow, followMs);
        fadeTimer = setTimeout(() => {
            layer.classList.add("fade");
            fadeTimer = setTimeout(clear, matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : fadeMs);
        }, seconds * 1_000);
        return true;
    };
    return { show, clear };
}
