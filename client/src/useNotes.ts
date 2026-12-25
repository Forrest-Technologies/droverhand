import { useCallback, useEffect, useRef, useState } from 'react'
import { failure } from './client'
import { ApiError } from './http'
import type { Note } from './records'

/** One list of notes a person may correct. `remove` answers how to put the note back, and until when. */
export type NoteSource<T extends { notes: Note[] }> = {
    read: () => Promise<T>
    add: (text: string) => Promise<Note>
    change: (note: Note, text: string) => Promise<Note>
    remove: (note: Note) => Promise<{ restore: () => Promise<Note>; until?: number }>
}
type Draft = { note: Note | null; text: string; now?: string }

/** Reading, adding, changing and removing notes in place. Keep `source` the same between renders. */
export function useNotes<T extends { notes: Note[] }>(source: NoteSource<T>, touched?: (id: string) => void) {
    const [data, set] = useState<T>()
    const [failed, fail] = useState('')
    const [problem, report] = useState('')
    const [busy, work] = useState(false)
    const [draft, draw] = useState<Draft>()
    const [removed, offer] = useState<{ restore: () => Promise<Note>; until?: number }>()
    const reading = useRef(0)
    const pending = useRef(false)

    const load = useCallback(async () => {
        const turn = ++reading.current
        try {
            const value = await source.read()
            if (turn !== reading.current) return
            set(value)
            fail('')
            return value
        } catch (error) {
            if (turn === reading.current) fail(failure(error))
        }
    }, [source])
    useEffect(() => {
        void load()
        return () => { reading.current += 1 }
    }, [load])
    useEffect(() => {
        if (removed?.until === undefined) return
        const timer = setTimeout(() => offer(undefined), Math.max(0, removed.until - Date.now()))
        return () => clearTimeout(timer)
    }, [removed])

    async function run(task: () => Promise<void>) {
        if (pending.current) return
        pending.current = true
        work(true)
        report('')
        try {
            await task()
        } catch (error) {
            report(failure(error))
        } finally {
            pending.current = false
            work(false)
        }
    }
    const text = draft?.text.trim()
    const ready = !!text && text !== draft?.note?.text.trim()

    return {
        data, failed, problem, busy, draft, removed, ready, load, run,
        compose(note: Note | null) {
            report('')
            draw({ note, text: note?.text ?? '' })
        },
        write(value: string) {
            draw(current => current && { ...current, text: value })
        },
        cancel() {
            report('')
            draw(undefined)
        },
        save() {
            if (!draft || !text || !ready) return
            void run(async () => {
                const { note } = draft
                try {
                    const kept = note ? await source.change(note, text) : await source.add(text)
                    touched?.(kept.id)
                    draw(undefined)
                    await load()
                } catch (error) {
                    // Changed or removed somewhere else. Keep what the person wrote beside what the note says now.
                    if (note && error instanceof ApiError && [404, 409].includes(error.status)) {
                        const latest = await load()
                        const now = latest?.notes.find(item => item.id === note.id)
                        if (latest) draw(current => current && { text: current.text, note: now ?? null, now: now?.text })
                    }
                    throw error
                }
            })
        },
        remove(note: Note) {
            void run(async () => {
                offer(await source.remove(note))
                await load()
            })
        },
        restore() {
            if (!removed) return
            void run(async () => {
                const back = await removed.restore()
                touched?.(back.id)
                offer(undefined)
                await load()
            })
        },
    }
}
export type Notes<T extends { notes: Note[] } = { notes: Note[] }> = ReturnType<typeof useNotes<T>>
