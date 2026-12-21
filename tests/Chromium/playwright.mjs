import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";

export async function loadPlaywright(repository) {
    const candidates = [];
    if (process.env.DROVER_PLAYWRIGHT) candidates.push(process.env.DROVER_PLAYWRIGHT);
    candidates.push(
        path.join(repository, "client/node_modules/playwright/index.mjs"),
        path.join(repository, "client/node_modules/playwright-core/index.mjs"),
        path.join(repository, "tests/Drover.Presentation.Tests/bin/Release/net11.0/.playwright/package/index.mjs"),
    );
    const nuget = path.join(os.homedir(), ".nuget/packages/microsoft.playwright");
    for (const version of (await fs.readdir(nuget).catch(() => [])).sort().reverse()) {
        candidates.push(path.join(nuget, version, ".playwright/package/index.mjs"));
    }
    for (const candidate of candidates) {
        try {
            await fs.access(candidate);
            return await import(pathToFileURL(candidate).href);
        } catch {
            // Try the next installed runtime.
        }
    }
    throw new Error("Playwright is unavailable. Set DROVER_PLAYWRIGHT to a Playwright index.mjs module.");
}

export async function chromiumExecutable(chromium) {
    if (process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE) return process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE;
    try {
        const bundled = chromium.executablePath();
        await fs.access(bundled);
        return bundled;
    } catch {
        // Look for an installed full Chromium below the Playwright cache.
    }
    const roots = [
        path.join(os.homedir(), "AppData/Local/ms-playwright"),
        path.join(os.homedir(), "Library/Caches/ms-playwright"),
        path.join(os.homedir(), ".cache/ms-playwright"),
    ];
    const suffixes = {
        win32: ["chrome-win/chrome.exe", "chrome-win64/chrome.exe", "chrome-win64/Google Chrome for Testing.exe"],
        darwin: ["chrome-mac/Chromium.app/Contents/MacOS/Chromium", "chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"],
        linux: ["chrome-linux/chrome", "chrome-linux64/chrome"],
    }[process.platform] ?? ["chrome-linux/chrome", "chrome-linux64/chrome"];
    for (const root of roots) {
        const entries = await fs.readdir(root).catch(() => []);
        const builds = entries.filter(name => /^chromium-\d+$/u.test(name))
            .sort((a, b) => Number(b.slice("chromium-".length)) - Number(a.slice("chromium-".length)));
        for (const build of builds) {
            for (const suffix of suffixes) {
                const candidate = path.join(root, build, suffix);
                try {
                    await fs.access(candidate);
                    return candidate;
                } catch {
                    // Try the next build.
                }
            }
        }
    }
    throw new Error("Chromium is unavailable. Set PLAYWRIGHT_CHROMIUM_EXECUTABLE.");
}
