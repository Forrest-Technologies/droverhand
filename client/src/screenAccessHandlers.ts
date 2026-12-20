// A person's view of a bot's sandbox screen. Nothing here retries or keeps a picture: an
// input sent twice acts twice, and a screenshot can hold anything that was on the screen.

import type { AttachmentFetchResponse, AttachmentGateway } from './attachmentHandlers.ts'
import { ApiError } from './http.ts'
import { apiUrl } from './origin.ts'
import { pictureType, pictureUri } from './picture.ts'
import {
    type ScreenFrame,
    type ScreenInput,
    ScreenAccessProblem,
    type ScreenStatus,
    readScreenStatus,
    screenBotOf,
    screenHeight,
    screenInputOf,
    screenWidth,
} from './screenAccess.ts'
import type { Session } from './session.ts'

export const screenAccessActions = ['screenStatus', 'screenFrame', 'screenInput'] as const

/** The server's own limit on a screenshot. */
const maxPictureBytes = 16 * 1024 * 1024

const sessionChanged = 'The session changed. Try again.'
const lookAgain = 'Look at the screen again before using it.'
const unreadableScreen = 'Couldn’t read the screen. Try again.'
const unknownInput = 'It is not known whether that reached the screen. Look at the screen before sending it again.'

export function createScreenAccess(session: Session, gateway: AttachmentGateway) {
    const reading = new Set<AbortController>()
    const sending = new Map<string, Promise<void>>()
    let revoked = 0

    session.onReset(() => {
        for (const controller of reading) controller.abort()
        reading.clear()
        sending.clear()
    })

    /** Input aimed at a picture taken before this is refused. */
    function revoke() {
        revoked += 1
    }

    function viewOf(bot: string): string {
        return `${bot}.${session.generation}.${revoked}`
    }

    function sandboxPath(spaceId: string, bot: string, rest = ''): string {
        return `/api/spaces/${encodeURIComponent(spaceId)}/bots/${encodeURIComponent(bot)}/sandbox${rest}`
    }

    function spaceId(): string {
        if (!session.spaceId) throw new Error('Choose a space first.')
        return session.spaceId
    }

    async function status(args: Record<string, unknown>): Promise<ScreenStatus> {
        const bot = screenBotOf(args)
        const generation = session.generation
        let value: unknown
        try {
            value = (await session.request('GET', sandboxPath(spaceId(), bot))).value
        } catch (error) {
            if (session.generation !== generation) throw new Error(sessionChanged)
            if (!(error instanceof ApiError)) throw error
            if (lostAccess(error.status)) revoke()
            throw new ApiError(error.status, refusalOf(error.status) ?? error.message)
        }
        return readScreenStatus(value)
    }

    async function frame(args: Record<string, unknown>): Promise<ScreenFrame> {
        const bot = screenBotOf(args)
        const scope = gateway.scope()
        if (!scope) throw new Error('Choose a space first.')
        const view = viewOf(bot)
        const controller = new AbortController()
        const timer = setTimeout(() => controller.abort(), gateway.timeoutMs ?? 100_000)
        reading.add(controller)
        try {
            const auth = await gateway.authorize(scope, 'POST')
            if (session.generation !== scope.generation) throw new Error(sessionChanged)
            if (!auth) throw new ApiError(401, 'Sign in before continuing.')
            const headers = new Headers({ Accept: 'image/png' })
            if (auth.bearer) headers.set('Authorization', `Bearer ${auth.bearer}`)
            else {
                if (!auth.antiforgery) throw new Error(unreadableScreen)
                headers.set('X-XSRF-TOKEN', auth.antiforgery)
                if (auth.cookie) headers.set('Cookie', auth.cookie)
            }
            // Only an explicit ask wakes a paused sandbox, so a view left open does not.
            const path = sandboxPath(scope.spaceId, bot, `/screen?wake=${args.wake === true}`)
            const response = await gateway.fetch(apiUrl(scope.origin, path), {
                method: 'POST',
                headers,
                redirect: 'manual',
                credentials: auth.credentials,
                signal: controller.signal,
            })
            if (!response.ok || response.status !== 200) throw await refusedFrame(response)
            const bytes = await response.bytes(maxPictureBytes, controller.signal)
            if (pictureType(bytes) !== 'image/png') throw new Error(unreadableScreen)
            if (session.generation !== scope.generation) throw new Error(sessionChanged)
            return {
                screenshot: pictureUri({ type: 'image/png', bytes, width: screenWidth, height: screenHeight }),
                width: screenWidth,
                height: screenHeight,
                view,
            }
        } catch (error) {
            if (session.generation !== scope.generation) throw new Error(sessionChanged)
            if (!(error instanceof ApiError)) throw new Error(unreadableScreen)
            if (lostAccess(error.status)) revoke()
            throw error
        } finally {
            clearTimeout(timer)
            // Lets go of a refused answer's body, which nothing reads.
            controller.abort()
            reading.delete(controller)
        }
    }

    async function input(args: Record<string, unknown>): Promise<void> {
        const bot = screenBotOf(args)
        const body = screenInputOf(args)
        // Letting go where the pointer is needs no picture: it only ends what was begun.
        const lift = body.kind === 'up' && body.x === undefined
        const generation = session.generation
        if (!lift && args.view !== viewOf(bot)) throw new ScreenAccessProblem(lookAgain)
        const path = sandboxPath(spaceId(), bot, '/input')
        // One input at a time keeps them in order. Only letting go waits its turn.
        while (sending.has(bot)) {
            if (body.kind !== 'up') throw new ScreenAccessProblem('The last input is still being sent.')
            await sending.get(bot)
            if (session.generation !== generation) throw new Error(sessionChanged)
            if (!lift && args.view !== viewOf(bot)) throw new ScreenAccessProblem(lookAgain)
        }
        const sent = send(path, body, generation)
        const settled = sent.then(
            () => {},
            () => {},
        )
        sending.set(bot, settled)
        try {
            await sent
        } finally {
            if (sending.get(bot) === settled) sending.delete(bot)
        }
    }

    // A server or proxy could repeat typed text in a refusal, so none is passed on for it.
    async function send(path: string, body: ScreenInput, generation: number): Promise<void> {
        try {
            const result = await session.request('POST', path, body)
            if (result.status !== 204) throw new ApiError(result.status, unknownInput)
        } catch (error) {
            const status = error instanceof ApiError && session.generation === generation ? error.status : 0
            // Whatever happened, the next input has to be aimed at a new picture.
            revoke()
            if (status === 409 && body.kind !== 'type') throw error
            throw new ApiError(status, inputFailure(status))
        }
    }

    return { status, frame, input, revoke }
}

export type ScreenAccess = ReturnType<typeof createScreenAccess>

function lostAccess(status: number): boolean {
    return status === 401 || status === 403 || status === 404
}

function refusalOf(status: number): string | null {
    if (status === 401) return 'Sign in again before using this screen.'
    if (status === 403) return 'Only owners and admins of this space can use a bot’s screen.'
    if (status === 404) return 'This bot’s screen is not here.'
    if (status === 429) return 'Too many requests. Wait before trying again.'
    return null
}

function inputFailure(status: number): string {
    if (status === 400) return 'The server refused this input.'
    if (status === 409) return 'The screen did not take this input. Look at the screen, then try again.'
    return refusalOf(status) ?? unknownInput
}

// A 409 says why there is no picture: paused, not made yet, or no screen on this server.
async function refusedFrame(response: AttachmentFetchResponse): Promise<ApiError> {
    const status = response.status
    let title: unknown
    if (status === 409) {
        try {
            title = (JSON.parse(await response.text()) as { title?: unknown } | null)?.title
        } catch {
            title = undefined
        }
    }
    const message = typeof title === 'string' && title ? title : (refusalOf(status) ?? unreadableScreen)
    return new ApiError(status, message)
}
