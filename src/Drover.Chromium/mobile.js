// Some Chromium builds expose scripting but omit the debugger. Never switch drivers after a debugger refusal.
export function supportsDebugger() {
    return typeof globalThis.chrome?.debugger?.attach === "function"
        && typeof globalThis.chrome?.debugger?.sendCommand === "function";
}

async function inject(tabId, func, args, world = "ISOLATED") {
    const [frame] = await chrome.scripting.executeScript({ target: { tabId }, world, func, args });
    if (!frame || frame.frameId !== 0 || !frame.result || frame.result.error) {
        throw new Error(frame?.result?.error || "This browser could not access the shared page. Check site access.");
    }
    return frame.result;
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

    const { action, element, x, y, toX, toY, text, keys, button, amount, direction, find, offset } = request;
    const input = Object.fromEntries(Object.entries({
        action, element, x, y, toX, toY, text, keys, button, amount, direction, find, offset,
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
    try {
        if (privateEntry) {
            await inject(tab.id, pageConsole, [origin, "pause"], "MAIN");
        }
        signal?.throwIfAborted();
        const result = await inject(tab.id, webPage, [origin, owner.bot, input]);
        signal?.throwIfAborted();
        if (privateEntry && result.userEntered === true) {
            await inject(tab.id, pageConsole, [origin, "resume"], "MAIN");
        }
        return { ...result, tab: tab.id };
    } catch (error) {
        if (privateEntry) {
            await inject(tab.id, pageConsole, ["", "stop"], "MAIN").catch(() => undefined);
        }
        throw error;
    } finally {
        signal?.removeEventListener("abort", stop);
    }
}

export async function releaseMobile(tabId) {
    await Promise.allSettled([
        inject(tabId, webPage, ["", "", { action: "stop" }]),
        inject(tabId, pageConsole, ["", "stop"], "MAIN"),
    ]);
}

// Runs in the page's own world. Export only bounded diagnostic text. Never pass identity or commands here.
function pageConsole(origin, action) {
    const key = Symbol.for("droverhand.console");
    if (action === "stop") {
        window[key]?.remove?.();
        return { done: true };
    }
    if (location.origin !== origin) return { error: "The page changed. Read it again." };
    if (action === "resume" && !window[key]) return { done: true };
    if (!window[key]) {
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
        window[key].entries.length = 0;
        window[key].paused = true;
        return { done: true };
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
        shadow.append(actions, status, cursor);
        document.documentElement.append(host);
        guard.observe(document.documentElement, { childList: true });
        guard.observe(host, { attributes: true, attributeFilter: ["style", "hidden"] });
        state = globalThis.__droverHandTab = {
            host, cursor, refs: new Map(), counter: 0,
            handoff() {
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
                    }, 5 * 60 * 1_000);
                });
            },
            remove() {
                finishHandoff?.(false);
                clearTimeout(handoffTimer);
                guard.disconnect();
                window.removeEventListener("keydown", stop, true);
                host.remove();
                delete globalThis.__droverHandTab;
            },
        };
    }

    const sensitive = node => node?.matches('input[type="password"], input[type="file"], [autocomplete^="cc-"],'
        + '[autocomplete*="password"], [autocomplete="one-time-code"]')
        || /\bauth(?:entication|orization)?\b|credential|one.?time|otp|passcode|password|secret|token|api.?key|verification.?code|credit.?card|card.?number|security.?code|\bcvv\b/iu
            .test([node?.id, node?.name, node?.getAttribute("aria-label"), node?.placeholder,
                node?.labels?.[0]?.innerText].join(" "));
    const done = { done: true };
    if (input.action === "watch") return done;
    if (input.action === "read") {
        const elements = [];
        const find = (input.find ?? "").toLowerCase();
        const offset = input.offset ?? 0;
        const selector = 'a[href],button,input,textarea,select,[role],[contenteditable=true]';
        state.refs.clear();
        let count = 0;
        for (const node of document.querySelectorAll(selector)) {
            if (node.hidden || node.disabled || !node.getClientRects().length || sensitive(node)) continue;
            const name = (node.getAttribute("aria-label") || node.labels?.[0]?.innerText || node.innerText
                || node.placeholder || node.title || "").trim().slice(0, 512);
            const role = node.getAttribute("role") || ({ A: "link", SELECT: "combobox", BUTTON: "button",
                INPUT: ["checkbox", "radio"].includes(node.type) ? node.type
                    : node.type === "number" ? "spinbutton" : "textbox" })[node.tagName] || "textbox";
            if (find && !`${role} ${name}`.toLowerCase().includes(find)) continue;
            if (count++ < offset) continue;
            if (elements.length >= 100) continue;
            const ref = `m${++state.counter}`;
            state.refs.set(ref, node);
            elements.push({ ref, role, name });
        }
        const lines = (document.body?.innerText ?? "").split("\n");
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
        const candidates = [...document.querySelectorAll("input,textarea")].filter(item => sensitive(item));
        const field = candidates.find(item => [item.getAttribute("aria-label"), item.labels?.[0]?.innerText,
            item.placeholder, item.name, item.id].join(" ").toLowerCase().includes(find));
        if (!find || !field) return fail("No matching sensitive field is visible. Give part of its label in find.");
        field.scrollIntoView({ block: "center", inline: "nearest" });
        field.focus();
        if (document.activeElement !== field || !field.isConnected || location.origin !== origin) {
            return fail("The sensitive field could not be focused.");
        }
        const box = field.getBoundingClientRect();
        state.cursor.style.display = "block";
        state.cursor.style.transform = `translate(${box.left + box.width / 2 - 2}px,${box.top + box.height / 2 - 2}px)`;
        const continued = await state.handoff();
        return continued ? { done: true, userEntered: true } : fail("Sensitive input handoff was stopped.");
    }

    const node = input.element ? state.refs.get(input.element) : null;
    if (input.element && !node?.isConnected) return fail("Read this page again for current element references.");
    if (node) node.scrollIntoView({ block: "nearest", inline: "nearest" });
    const box = node?.getBoundingClientRect();
    const x = box ? box.left + box.width / 2 : input.x ?? innerWidth / 2;
    const y = box ? box.top + box.height / 2 : input.y ?? innerHeight / 2;
    const target = node ?? (input.action === "key" ? document.activeElement : document.elementFromPoint(x, y));
    if (!target || target === state.host || sensitive(target)) return fail("That target is protected or unavailable.");
    const move = async (left, top) => {
        const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
        state.cursor.style.display = "block";
        state.cursor.style.transition = reduced ? "none" : "transform 160ms ease-out";
        state.cursor.style.transform = `translate(${left - 2}px,${top - 2}px)`;
        if (!reduced) await new Promise(resolve => setTimeout(resolve, 165));
    };
    await move(x, y);
    const live = () => state.host.isConnected && target.isConnected && location.origin === origin && !sensitive(target)
        && !target.disabled && !target.readOnly;
    if (!live()) return fail("Browser access stopped or the page changed.");
    const mouse = (kind, left, top, buttons = 0) => target.dispatchEvent(new MouseEvent(kind, {
        bubbles: true, cancelable: true, clientX: left, clientY: top, buttons,
        button: ({ left: 0, middle: 1, right: 2 })[input.button] ?? 0,
    }));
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
            await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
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
                if (!live() || document.activeElement !== node) return fail("That field changed.");
                const before = new InputEvent("beforeinput", { bubbles: true, cancelable: true, inputType: "insertText", data: input.text });
                if (!node.dispatchEvent(before)) return fail("The page did not accept text in that field.");
                if (!live() || document.activeElement !== node) return fail("That field changed.");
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
                    if (!live() || document.activeElement !== target) return fail("That field changed.");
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
