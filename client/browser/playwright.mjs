// Shared Playwright, Chromium, and Python CSP helpers for the opt-in browser proofs.
// None of this runs in npm test, npm run check, or a shipping workflow.
import assert from 'node:assert/strict'
import fs from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import { repository } from './build.mjs'

export async function contentSecurityPolicy(repo = repository) {
    const source = await fs.readFile(path.join(repo, 'backend/drover/http.py'), 'utf8')
    const definition = source.match(/^_CSP = \(\r?\n((?: +"[^"\\\r\n]*"\r?\n)+)\)/m)
    assert.ok(definition, 'Expected the Python server CSP to be adjacent string literals')
    // No separate preview origin is configured in these loopback proofs.
    assert.ok(source.includes('self._policy = f"{_CSP}; frame-src {frames}"'))
    const base = [...definition[1].matchAll(/"([^"]*)"/g)].map((match) => match[1]).join('')
    return `${base}; frame-src 'none'`
}

export async function loadPlaywright() {
    const candidates = []
    if (process.env.DROVER_PLAYWRIGHT) candidates.push(process.env.DROVER_PLAYWRIGHT)
    const nugetRoot = path.join(os.homedir(), '.nuget/packages/microsoft.playwright')
    candidates.push(path.join(nugetRoot, '1.65.1/.playwright/package/index.mjs'))
    const versions = await fs.readdir(nugetRoot).catch(() => [])
    for (const version of versions.sort().reverse()) {
        const candidate = path.join(nugetRoot, version, '.playwright/package/index.mjs')
        if (!candidates.includes(candidate)) candidates.push(candidate)
    }
    for (const candidate of candidates) {
        try {
            await fs.access(candidate)
            return await import(candidate)
        } catch {
            // Try the next existing Playwright runtime on this machine.
        }
    }
    throw new Error('Playwright is unavailable. Set DROVER_PLAYWRIGHT to a Playwright index.mjs module.')
}

export async function chromiumPath() {
    if (process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE) return process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE
    const roots = [
        path.join(os.homedir(), 'Library/Caches/ms-playwright'),
        path.join(os.homedir(), '.cache/ms-playwright'),
    ]
    const suffixes = [
        'chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing',
        'chrome-mac/Chromium.app/Contents/MacOS/Chromium',
        'chrome-linux/chrome',
        'chrome-linux64/chrome',
    ]
    for (const root of roots) {
        const entries = await fs.readdir(root).catch(() => [])
        const builds = entries
            .filter((name) => /^chromium-\d+$/.test(name))
            .sort((a, b) => Number(b.slice('chromium-'.length)) - Number(a.slice('chromium-'.length)))
        for (const build of builds) {
            for (const suffix of suffixes) {
                const candidate = path.join(root, build, suffix)
                try {
                    await fs.access(candidate)
                    return candidate
                } catch {
                    // Keep looking for an installed Chromium binary in Playwright's cache.
                }
            }
        }
    }
    throw new Error('Chromium is unavailable. Set PLAYWRIGHT_CHROMIUM_EXECUTABLE.')
}

// Exercise the sample host's page fallback at the actual bookmark.
export async function reloadScreen(page, origin, pathname) {
    const url = origin + pathname
    await page.waitForURL(url)
    const response = await page.reload()
    assert.equal(response.status(), 200)
    assert.equal(page.url(), url)
}

/** The sidebar may already be expanded from a previous visit. A phone always opens a menu. */
export async function openMore(page, keyboard = false) {
    const more = page.getByRole('button', { name: 'More', exact: true })
    if (await more.getAttribute('aria-expanded') === 'true') return
    if (keyboard) await more.press('Enter')
    else await more.click()
}
