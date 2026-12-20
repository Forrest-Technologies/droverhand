// A second disposable space for the #1854 smoke: extension and theme lists stay with their space,
// and requests left over from the other space are refused. Registration is the one v1 route that
// makes another space, and no v1 route adds a member to one, so the other account is a non-member.
import { randomBytes } from 'node:crypto'
import { isDeepStrictEqual } from 'node:util'
import { createApiTransport } from '../src/actions.ts'
import { createBrowserEntryTransport } from '../src/browserLiveEntry.ts'
import { ExtensionProblem } from '../src/extensions.ts'
import { readSpaceThemes } from '../src/spaceThemes.ts'
import { memoryStore } from '../src/session.ts'
import { createBrowserSession } from './browser-session.mjs'
import { sampleTheme, sampleThemeExtension } from './sample-theme.mjs'

const secondEmail = 'sample.1854.second@example.test'
const secondName = 'Sample 1854 second'
// The same package and theme ids as the first space's theme, so only the space tells them apart.
const secondTheme = { ...sampleTheme, name: 'Sample dusk second' }
const secondThemeExtension = {
    ...sampleThemeExtension,
    name: 'Sample 1854 second theme extension',
    contents: [{ kind: 'theme', theme: secondTheme }],
}
const otherSpace = 'This request belongs to another space.'

// `reopen` restarts the API with registration open. `spare` is an inert package neither space holds.
export async function exerciseSecondSpace({ origin, first, spare, reopen, check, refuse }) {
    const closed = await fetch(`${origin}/api/register`)
    check(closed.status === 404, 'registration closed by default', 404, closed.status)
    await reopen()

    const second = { email: secondEmail, password: `Sample-1854-${randomBytes(18).toString('base64url')}` }
    const guest = createBrowserSession(origin)
    await probe(origin, guest, 'GET', '/api/antiforgery')
    const registered = await probe(origin, guest, 'POST', '/api/register', { ...second, displayName: secondName })
    check(registered.status === 201, 'second account registered', 201, registered.status)

    let sent = 0
    const request = createApiTransport({
        mode: 'device',
        store: memoryStore(),
        fetch: (url, init) => {
            sent += 1
            return fetch(url, init)
        },
    })
    const signIn = async ({ email, password }) => {
        const person = await request('login', { address: origin, email, password })
        check(person.spaces.length === 1 && person.spaces[0].role === 'owner', 'signed in to an owned space', true)
        return { account: person.account, space: person.spaces[0].id }
    }
    const switchTo = async (account) => {
        await request('logout')
        return signIn(account)
    }
    const holds = async (scope, step, ...expected) => {
        const extensions = await request('extensions', scope)
        const themes = await request('spaceThemes', scope)
        const validated = readSpaceThemes(themes)
        check(
            isDeepStrictEqual(validated.map(({ theme }) => theme.name), expected.map(([, name]) => name)),
            `${step} after client validation`,
            true,
        )
        check(
            isDeepStrictEqual(extensions.map((item) => item.id), expected.map(([id]) => id)) &&
                isDeepStrictEqual(
                    themes.map((item) => [item.name, item.source]),
                    expected.map(([, theme, source]) => [theme, source]),
                ),
            step,
            true,
        )
    }
    const preview = async (scope, pack, step) => {
        const review = await request('previewExtension', { ...scope, package: JSON.stringify(pack) })
        check(review.alreadyInstalled === false && review.canImport === true, step, true)
        return review.reviewId
    }
    const install = async (scope, pack, theme) => {
        const reviewId = await preview(scope, pack, `${pack.name} is new to this space`)
        const { id } = await request('importExtension', { ...scope, reviewId, confirmed: true })
        return [id, theme.name, pack.name]
    }
    // A request the client must stop itself: nothing may reach the server.
    const stopped = async (action, args, step, expected) => {
        const before = sent
        const error = await refuse(request(action, args), step)
        check(expected(error), `${step} for that reason`, true)
        check(sent === before, `${step} without a request`, before, sent)
    }
    const leftBehind = async (scope, id, reviewId, step) => {
        for (const [action, args] of [
            ['spaceThemes', {}],
            ['previewExtension', { package: JSON.stringify(spare) }],
            ['importExtension', { reviewId, confirmed: true }],
            ['removeExtension', { extension: id }],
        ]) {
            await stopped(action, { ...scope, ...args }, `${step} ${action}`, (error) => error.message === otherSpace)
        }
    }

    const firstScope = await signIn(first)
    await holds(firstScope, 'first space starts empty')
    const firstInstall = await install(firstScope, sampleThemeExtension, sampleTheme)
    await holds(firstScope, 'first space lists its own theme', firstInstall)
    const staleReview = await preview(firstScope, spare, 'first space reviews a spare extension')

    const secondScope = await switchTo(second)
    check(secondScope.space !== firstScope.space, 'second account has its own space', true)
    await holds(secondScope, 'second space lists nothing of the first')
    await leftBehind(firstScope, firstInstall[0], staleReview, 'first-space request refused in the second:')
    const unreviewed = (error) => error instanceof ExtensionProblem
    await stopped(
        'importExtension',
        { ...secondScope, reviewId: staleReview, confirmed: true },
        'first-space review not imported into the second',
        unreviewed,
    )
    await refuse(
        request('removeExtension', { ...secondScope, extension: firstInstall[0] }),
        'first-space extension id not removable from the second space',
        { status: 404 },
    )
    const secondInstall = await install(secondScope, secondThemeExtension, secondTheme)
    await holds(secondScope, 'second space lists only its own theme', secondInstall)
    await refusedAsStranger({ origin, session: guest, theirs: firstScope.space, id: firstInstall[0], spare, check })
    const own = await probe(origin, guest, 'GET', `/api/spaces/${secondScope.space}/extensions`)
    check(own.status === 200 && own.value[0]?.id === secondInstall[0], 'second account reads its own space', true)

    const back = await switchTo(first)
    check(back.space === firstScope.space, 'switching back returns the first space', true)
    await holds(back, 'first space unchanged after switching back', firstInstall)
    await leftBehind(secondScope, secondInstall[0], staleReview, 'second-space request refused in the first:')
    await stopped(
        'importExtension',
        { ...back, reviewId: staleReview, confirmed: true },
        'switching back does not revive the earlier review',
        unreviewed,
    )

    const browser = createBrowserSession(origin)
    const page = createBrowserEntryTransport({ pageOrigin: origin, fetch: browser.fetch, readCookie: browser.readCookie })
    await page('login', { address: origin, ...first })
    const pageThemes = await page('spaceThemes', back)
    check(
        pageThemes.length === 1 && pageThemes[0].name === sampleTheme.name,
        'browser mode lists only the first-space theme',
        true,
    )
    await refusedAsStranger({ origin, session: browser, theirs: secondScope.space, id: secondInstall[0], spare, check })

    await request('removeExtension', { ...back, extension: firstInstall[0] })
    await holds(back, 'first space empty after its removal')
    const kept = await probe(origin, guest, 'GET', `/api/spaces/${secondScope.space}/themes`)
    check(
        kept.status === 200 && kept.value.length === 1 && kept.value[0].name === secondTheme.name,
        'removal in the first space kept the second-space theme',
        true,
    )
    await request('logout')
}

// Server-side refusal of a signed-in account that is not a member. The shared client stops such a
// request itself, so these go straight to the v1 routes with that account's cookies.
async function refusedAsStranger({ origin, session, theirs, id, spare, check }) {
    const space = `/api/spaces/${theirs}`
    const body = { package: JSON.stringify(spare) }
    for (const [method, route, sending] of [
        ['GET', ''],
        ['GET', '/extensions'],
        ['GET', '/themes'],
        ['POST', '/extensions/preview', body],
        ['POST', '/extensions', body],
        ['DELETE', `/extensions/${id}`],
    ]) {
        const { status } = await probe(origin, session, method, space + route, sending)
        check(status === 404, `non-member ${method} space${route.replace(id, '{id}')} refused`, 404, status)
    }
}

async function probe(origin, session, method, path, body) {
    const headers = { accept: 'application/json' }
    if (method !== 'GET') headers['x-xsrf-token'] = session.xsrf()
    if (body) headers['content-type'] = 'application/json'
    const response = await session.fetch(`${origin}${path}`, {
        method,
        credentials: 'include',
        headers,
        body: body && JSON.stringify(body),
        redirect: 'manual',
    })
    const text = await response.text()
    return { status: response.status, value: response.ok && text ? JSON.parse(text) : null }
}
