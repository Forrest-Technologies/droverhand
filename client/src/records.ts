import type { StoredFile } from './client'
export type Origin = { threadId: string; messageId: string }
export type Note = { id: string; text: string; writtenBy: string; changedAt: string; origin?: Origin }
export type Memory = { enabled: boolean; nearlyFull: boolean; notes: Note[] }
export type Exchange = Origin & {
    file: StoredFile
    fromBot: boolean
    inMainConversation: boolean
    sharedAt: string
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
