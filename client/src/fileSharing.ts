import { sameScope, type ScopedFileHandle, type StoredAttachment } from './attachmentBounds.ts'
import type { AttachmentGateway, createAttachmentHandlers, DownloadedAttachment } from './attachmentHandlers.ts'
import type { StoredFile } from './client.ts'

export const maxShareBytes = 32 * 1024 * 1024

type Payload = { text: string; files: ScopedFileHandle[] }
export type ShareHost = {
    listen(wake: () => void): () => void
    take(accept: boolean): Promise<Payload | null>
    cancelRead(): void
    reset(): void
    send(file: DownloadedAttachment, signal: AbortSignal): Promise<void>
}

export type IncomingShare = {
    text: string
    files: { name: string; size: number }[]
    discard(): void
    current(): boolean
    add(thread: string, count: number, progress: (status: string) => void,
        commit: (files: StoredAttachment[]) => void): Promise<void>
}
export type ShareReview = IncomingShare | { problem: string } | { reading: true; discard(): void }
export type FileSharing = ReturnType<typeof createFileSharing>

export function createFileSharing(
    host: ShareHost,
    gateway: Pick<AttachmentGateway, 'scope' | 'onReset'>,
    attachments: Pick<ReturnType<typeof createAttachmentHandlers>, 'handle' | 'download' | 'cancel'>,
) {
    let active: AbortController | undefined
    let valid = () => false

    function watch(accept: boolean, receive: (review?: ShareReview) => void) {
        const scope = gateway.scope()
        let watching = true
        let serial = 0
        let pending: IncomingShare | undefined
        const current = () => {
            const live = gateway.scope()
            return !!(watching && accept && scope && live && sameScope(scope, live))
        }
        valid = current

        async function wake() {
            const mine = ++serial
            if (pending) {
                pending.discard()
                pending = undefined
                receive()
            }
            const allowed = current()
            const waiting = setTimeout(() => {
                if (!allowed || !current() || mine !== serial) return
                receive({
                    reading: true,
                    discard() {
                        if (mine !== serial) return
                        ++serial
                        host.cancelRead()
                    },
                })
            }, 400)
            try {
                const payload = await host.take(allowed)
                if (!payload) {
                    if (watching && mine === serial) receive()
                    return
                }
                const release = () => {
                    for (const file of payload.files) void file.release()
                }
                if (!watching || serial !== mine || !allowed || !current()) {
                    release()
                    if (watching && !allowed) receive({ problem: 'Sign in, then share again from the other app.' })
                    return
                }
                let discarded = false
                let started = false
                const live = () => !discarded && mine === serial && current()
                pending = {
                    text: payload.text,
                    files: payload.files.map(({ name, size }) => ({ name, size })),
                    current: live,
                    discard() {
                        if (discarded) return
                        discarded = true
                        if (mine === serial) pending = undefined
                        for (const file of payload.files) attachments.cancel(file.localId)
                        release()
                    },
                    async add(thread, count, progress, commit) {
                        if (!live() || started) return
                        started = true
                        const uploaded: StoredAttachment[] = []
                        try {
                            for (const handle of payload.files) {
                                if (!live()) throw new Error()
                                progress(`Attaching file ${uploaded.length + 1} of ${payload.files.length}…`)
                                const result = await attachments.handle('attach', {
                                    thread, count: count + uploaded.length, handle,
                                }) as StoredAttachment | { problem: string }
                                if ('problem' in result) throw new Error(result.problem)
                                uploaded.push(result)
                            }
                            if (!live()) throw new Error()
                            commit(uploaded)
                        } catch (error) {
                            // Never issue a compensating delete in a replacement session.
                            for (const file of uploaded) {
                                if (!current()) break
                                await attachments.handle('detach', { file: file.id }).catch(() => {})
                            }
                            throw error
                        } finally {
                            release()
                        }
                    },
                }
                receive(pending)
            } catch {
                if (watching && mine === serial) receive({
                    problem: 'Couldn’t read this share. Try again with shorter text or up to 10 files, 10 MB each and 32 MB total.',
                })
            } finally {
                clearTimeout(waiting)
            }
        }
        function stop() {
            if (!watching) return
            watching = false
            unsubscribe()
            off()
            pending?.discard()
            active?.abort()
            host.reset()
            receive()
        }
        const unsubscribe = host.listen(() => void wake())
        const off = accept ? gateway.onReset(stop) : () => {}
        void wake()
        return stop
    }

    async function share(file: StoredFile, controller: AbortController) {
        const check = valid
        const { signal } = controller
        if (!check() || active || signal.aborted) throw new Error()
        active = controller
        try {
            const result = await attachments.download({ file: file.id, name: file.name, signal, maxBytes: maxShareBytes })
            if (!check() || signal.aborted || result.fileId !== file.id) throw new Error()
            await host.send({ ...result, name: result.name || file.name }, signal)
        } finally {
            active = undefined
        }
    }

    return { watch, share }
}
