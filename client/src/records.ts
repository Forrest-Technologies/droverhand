import type { StoredFile } from './client'
export type Origin = { threadId: string; messageId: string }
/** `given` says whether the note fits what a run is given. An answer to a write leaves it out. */
export type Note = {
    id: string; text: string; writtenBy: string; changedAt: string; origin?: Origin; given?: boolean; tainted?: boolean
}
export type Memory = { enabled: boolean; nearlyFull: boolean; notes: Note[]; allowance?: number; keptPrivate?: boolean }
export type Exchange = Origin & {
    file: StoredFile
    fromBot: boolean
    inMainConversation: boolean
    sharedAt: string
    versionCount: number
}
export type Receipt = { id: string; undo: string; undoUntil: string }
export function changeNote(note: Note | null, value: string) {
    const text = value.trim()
    if (!text || text === note?.text.trim()) return
    return { action: note ? 'changeNote' : 'addNote', note: note?.id, text }
}
export function exchangeKey(item: Exchange) {
    return item.threadId + '/' + item.messageId + '/' + item.file.id
}
