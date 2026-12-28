import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { openMore } from './playwright.mjs'

// A sign-in service that takes only a loopback return: the person pastes the final address back.
export async function checkPastedToolSignIn(browser, origin, storageState, checkLayouts) {
    const context = await browser.newContext({ storageState, viewport: { width: 1280, height: 800 }, colorScheme: 'dark' })
    const page = await context.newPage()
    page.setDefaultTimeout(5000)
    const errors = []
    page.on('pageerror', error => errors.push(String(error)))
    const button = name => page.getByRole('button', { name, exact: true })
    const text = value => page.getByText(value, { exact: true })
    const address = page.getByLabel('Final page address', { exact: true })
    const returned = 'http://127.0.0.1:41765/oauth/mcp/callback?code=sample&state=sample'
    const server = {
        id: randomUUID(), name: 'Sample pasted sign-in', url: 'https://tools.example.test/mcp', kind: 'mcp',
        authKind: 'oauth', signIn: 'needs_sign_in', signInScope: 'per_user', status: 'pending',
        trust: 'untrusted', protocolMode: 'automatic', lastListedAt: null, toolCount: 0,
    }
    let space
    let finishes = 0
    await page.route('**/tool-connections**', (route) => {
        const url = new URL(route.request().url())
        space = url.pathname.split('/')[3]
        if (url.pathname.endsWith('/sign-in')) {
            return route.fulfill({ json: {
                step: 'paste', authorizationUrl: 'https://signin.example.test/authorize', problem: null,
            } })
        }
        return route.fulfill({ json: url.pathname.endsWith('/tools') ? [] : [server] })
    })
    await page.route('**/tool-catalog**', (route) => {
        if (route.request().method() === 'POST') {
            return route.fulfill({ status: 201, json: { connection: server, tools: [], problem: 'Sign in first.' } })
        }
        return route.fulfill({ json: [{
            id: 'sample-entry', name: server.name, purpose: 'Sample purpose', publisher: 'Sample publisher', auth: 'oauth',
        }] })
    })
    await page.route('**/api/tool-sign-ins/finish', (route) => {
        assert.deepEqual(route.request().postDataJSON(), { address: returned })
        if (++finishes === 1) return route.abort()
        server.signIn = 'signed_in'
        return route.fulfill({ json: { connected: true, spaceId: space, connectionId: server.id } })
    })
    await context.route('https://signin.example.test/**', route => route.fulfill({ status: 204 }))
    await page.goto(origin)
    await openMore(page)
    await button('Connections').click()
    await button('Tools').click()
    // A ready tool server from the catalog reaches the same screen as one that is already saved.
    await button('Browse').click()
    await button('Connect').click()
    await button('Continue in browser').waitFor()
    await button('Cancel').click()
    await button('Sign in').click()
    const opened = context.waitForEvent('request', request => request.url() === 'https://signin.example.test/authorize')
    await button('Continue in browser').click()
    await opened
    await checkLayouts(page, address)
    await address.fill('https://signin.example.test/authorize')
    await button('Finish sign-in').click()
    await text('Paste the full address of the final page. It starts with http://127.0.0.1.').waitFor()
    assert.equal(finishes, 0)
    await address.fill(returned)
    await button('Finish sign-in').press('Enter')
    await page.getByRole('alert').waitFor()
    assert.equal(await address.inputValue(), returned)
    await button('Finish sign-in').press('Enter')
    await text('Signed in with your account').waitFor()
    assert.equal(finishes, 2)
    assert.deepEqual(errors, [])
    await context.close()
}
