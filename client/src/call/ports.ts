// Host operations for one live call. The call module opens them. A screen does not.

export type CallHead = 'browser' | 'android' | 'apple' | 'desktop'

export type CaptureAvailability = 'ok' | 'permission' | 'missing' | 'failed'

export type CallMode = 'browser' | 'device'

/**
 * Credentials for one space, one account, and one thread.
 * `current` becomes false when the person signs out, changes server, or switches space.
 * Token refresh is not a scope change.
 */
export type CallScope = {
    origin: string
    accountId: string
    spaceId: string
    threadId: string
    mode: CallMode
    head: CallHead
    bearer(): string | null | Promise<string | null>
    cookie(): string | null
    current(): boolean
}

export type ProbeResponse = {
    status: number
    headers: { get(name: string): string | null }
    text(): Promise<string>
}

/** A GET that does not follow redirects and does not treat 426 as a failure. */
export type ProbeFetch = (
    url: string,
    init: {
        method: 'GET'
        headers: Headers
        redirect: 'manual'
        credentials: 'include' | 'omit'
        signal?: AbortSignal
    },
) => Promise<ProbeResponse>

export type ConnectedSocket = {
    send(payload: string | Uint8Array): void
    close(): void
    subscribe(listener: {
        message(data: string | Uint8Array): void | Promise<void>
        close(): void
    }): void
}

export type CallConnect = (url: string, scope: CallScope) => Promise<ConnectedSocket>

export type MicrophonePort = {
    /** Resolved before start. `open` runs only after `ready`, and only when this is `ok`. */
    availability: CaptureAvailability
    open(onPcm: (pcm: Uint8Array) => void): void | CaptureAvailability | Promise<void | CaptureAvailability>
    close(): void
}

export type SpeakerPort = {
    /** False when the device does not cancel echo. Capture is then ignored for 600 ms after playback starts. */
    cancelsEcho: boolean
    open(): void | Promise<void>
    enqueue(pcm: Uint8Array): void
    /** Drop buffered bot audio. Used when the person talks over the bot. */
    flush(): void
    /**
     * Milliseconds of bot audio that have left the loudspeaker.
     * Cumulative across the call, or reset per answer. The call reports the increase since the answer started.
     */
    playedMs(): number
    close(): void
}

export type AvatarTiming = { answer: number | null; audioMs: number | null }

export type AvatarPort = {
    reducedMotion: boolean
    narrow: boolean
    /** The bot has a face the person could turn on. Policy and reduced motion can still withhold it. */
    offersVideo: boolean
    /** False when live faces are disallowed for this deployment. The hosted preset is off. */
    policyAllowsAvatar: boolean
    showStill(): void
    showLive(jpeg: Uint8Array, timing: AvatarTiming): void
    showStalled(): void
}
