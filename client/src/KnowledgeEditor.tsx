import React, { useEffect, useRef, useState } from 'react'
import { FlatList, Platform, ScrollView, TextInput, View } from 'react-native'
import { Confirmation, Field } from './AutomationControls'
import { failure, type Request } from './client'
import {
    knowledgeGone, linkTo, pageBody, pageChanged, refusedField,
    type ChangedPage, type KnowledgePage, type PageListed,
} from './knowledge'
import { Heading, Sheet } from './KnowledgePieces'
import Reply from './Reply'
import { useServiceAction } from './ServiceScreen'
import { knowledgeLayout, layout, useTheme } from './theme'
import { sendGesture } from './typing'
import { Button, Input, Problem, T, s } from './ui'
import { useEditorExit, type Guard } from './useEditorExit'

type Draft = { title: string; path: string; text: string }
type Props = {
    request: Request
    guard: Guard
    /** The page to change. Left out for a new one, which starts at `path`. */
    page?: KnowledgePage
    path: string
    pages: PageListed[]
    maxCharacters: number | null
    /** The base to write in. A bot that kept nothing yet gets one now. */
    base: () => Promise<string>
    close: () => void
    saved: (change: ChangedPage, created: boolean) => void
}

/** The form that takes the place of the page. The words of a person are never thrown away without a question. */
export default function KnowledgeEditor({ request, guard, page, path, pages, maxCharacters, base, close, saved }: Props) {
    const c = useTheme()
    const [first] = useState<Draft>({ title: page?.title ?? '', path: page?.path ?? path, text: page?.text ?? '' })
    const [draft, set] = useState(first)
    const [asking, ask] = useState(false)
    const [linking, link] = useState(false)
    const [refused, refuse] = useState('')
    /** The page as another person saved it, or null when it was removed. */
    const [other, meet] = useState<KnowledgePage | null>()
    const [shown, show] = useState(false)
    const [height, grow] = useState(0)
    const { busy, run } = useServiceAction()
    const dirty = draft.title !== first.title || draft.path !== first.path || draft.text !== first.text
    const { leave, discard } = useEditorExit(guard, dirty, busy, () => {
        ask(false)
        close()
    }, () => ask(true))
    const title = useRef<React.ComponentRef<typeof TextInput>>(null)
    const text = useRef<React.ComponentRef<typeof TextInput>>(null)
    const cursor = useRef({ start: first.text.length, end: first.text.length })
    const caret = useRef<number>(undefined)
    const escaping = useRef(false)
    // What the next save replaces. It moves on only when a person chose to keep their own text.
    const seen = useRef(page?.updatedAt)
    useEffect(() => { title.current?.focus() }, [])
    // After the list of pages has given the focus back.
    useEffect(() => {
        const at = caret.current
        if (at === undefined) return
        caret.current = undefined
        const field = text.current as unknown as {
            focus: () => void
            setSelection?: (start: number, end: number) => void
            setSelectionRange?: (start: number, end: number) => void
        } | null
        field?.focus()
        if (field?.setSelectionRange) field.setSelectionRange(at, at)
        else field?.setSelection?.(at, at)
    }, [draft.text])

    const gone = other === null
    const adding = !page || gone
    function save() {
        if (busy) return
        refuse('')
        void run('Saving', async () => {
            const at = await base()
            if (adding) return await request<ChangedPage>('createKnowledgePage', { base: at, ...draft })
            try {
                return await request<ChangedPage>('changeKnowledgePage', { base: at, page: page.id, updatedAt: seen.current, ...draft })
            } catch (reason) {
                const words = failure(reason)
                if (words === pageChanged) meet(await latest(at, page.id))
                else if (words === knowledgeGone) meet(null)
                else throw reason
            }
        }, change => { if (change) saved(change, adding) }, reason => {
            refuse(failure(reason))
            return ''
        })
    }
    async function latest(at: string, id: string) {
        try {
            return await request<KnowledgePage>('knowledgePage', { base: at, page: id })
        } catch (reason) {
            if (failure(reason) === knowledgeGone) return null
            throw reason
        }
    }
    function insert(target: PageListed) {
        const { start, end } = cursor.current
        const words = linkTo(target)
        caret.current = start + words.length
        link(false)
        set({ ...draft, text: draft.text.slice(0, start) + words + draft.text.slice(end) })
    }
    const about = refused && refusedField(refused)
    const under = (field: string) => about === field && (
        <View accessibilityRole="alert"><T color={c.error}>{refused}</T></View>
    )
    const count = draft.text.length
    const least = 2 * layout.gap + knowledgeLayout.textLines * s.mono.lineHeight
    type Press = { nativeEvent: Parameters<typeof sendGesture>[0] & { repeat?: boolean }; stopPropagation: () => void }
    const pressed = (event: Press) => {
        const escape = event.nativeEvent.key === 'Escape'
        if (!escape && !sendGesture(event.nativeEvent)) return
        event.stopPropagation()
        if (event.nativeEvent.repeat) return
        if (escape) leave()
        else save()
    }
    // A field on Windows gives up these keys, and a button passes them on.
    const keys = Platform.OS === 'windows'
        ? { onKeyDown: pressed, keyDownEvents: [{ code: 'Escape' }, { code: 'Enter', ctrlKey: true }] } : {}
    return (
        <View style={s.fill}><View style={s.fill} {...(Platform.OS === 'windows' ? { onKeyDownCapture: pressed } : {})} {...(Platform.OS === 'web' ? {
            // A text field on the web keeps its keys to itself, so they are read on their way in.
            onKeyDownCapture: (event: { nativeEvent: Parameters<typeof sendGesture>[0]; preventDefault: () => void }) => {
                const key = event.nativeEvent
                if (key.key === 'Escape') escaping.current = !key.isComposing
                else if (sendGesture(key)) {
                    event.preventDefault()
                    save()
                }
            },
            // The question closes when Escape is let go, so it comes no earlier than that and does not hear this key.
            onKeyUpCapture: (event: { nativeEvent: { key: string }; stopPropagation: () => void }) => {
                if (event.nativeEvent.key !== 'Escape' || !escaping.current) return
                escaping.current = false
                event.stopPropagation()
                leave()
            },
        } : {})}>
            <ScrollView keyboardShouldPersistTaps="handled" automaticallyAdjustKeyboardInsets
                contentContainerStyle={{ padding: layout.space, gap: layout.space, width: '100%', maxWidth: layout.split + 2 * layout.space }}>
                <Heading level={1} kind="title">{page ? 'Edit page' : 'New page'}</Heading>
                {shown && other && <View role="group" accessibilityLabel="The new page" style={[s.panel, { backgroundColor: c.panel }]}>
                    <Heading level={2} kind="chatName">{other.title}</Heading>
                    <T kind="sub" select>{other.path}</T>
                    <Reply text={pageBody(other)} />
                </View>}
                <View>
                    <Field ref={title} {...keys} label="Title" value={draft.title} editable={!busy} onChangeText={title => set({ ...draft, title })} />
                    {under('title')}
                </View>
                <View style={{ gap: layout.small }}>
                    <Field {...keys} label="Path" value={draft.path} editable={!busy} onChangeText={path => set({ ...draft, path })}
                        autoCapitalize="none" autoCorrect={false} spellCheck={false} />
                    <T kind="sub">Folder and name, such as concepts/network. Links to this page follow when you change it.</T>
                    {under('path')}
                </View>
                <View style={{ gap: layout.small }}>
                    <Field ref={text} {...keys} label="Text" value={draft.text} editable={!busy} multiline
                        onChangeText={text => set({ ...draft, text })}
                        onSelectionChange={event => { cursor.current = event.nativeEvent.selection }}
                        onContentSizeChange={event => grow(event.nativeEvent.contentSize.height + 2 * layout.line)}
                        scrollEnabled={Platform.OS === 'web'} textAlignVertical="top"
                        style={[s.mono, { minHeight: least, height: Platform.OS === 'web' ? Math.max(least, height) : undefined }]} />
                    <T kind="sub">Markdown. Link to a page as [Title](folder/name.md).</T>
                    {under('text')}
                    {!!maxCharacters && count >= maxCharacters * 0.8 && <T kind="sub" color={count > maxCharacters ? c.error : undefined}>
                        {count.toLocaleString()} of {maxCharacters.toLocaleString()} characters
                    </T>}
                    <Button title="Add a link" mark="Connections" disabled={busy || !pages.length} style={s.listAction} press={() => link(true)} />
                </View>
                {!!refused && !about && <Problem text={refused} />}
                {gone && <Problem text="This page was removed. Create it again to keep your text." />}
                {other && seen.current !== other.updatedAt && <View accessibilityRole="alert" style={[s.panel, { backgroundColor: c.panel }]}>
                    <T color={c.error}>{pageChanged}</T>
                    <View style={[s.row, { flexWrap: 'wrap' }]}>
                        <Button title="Show the new page" active={shown} press={() => show(!shown)} />
                        <Button title="Keep my text" press={() => {
                            seen.current = other.updatedAt
                            meet({ ...other })
                        }} />
                    </View>
                </View>}
                {page?.tainted && <T kind="sub">Saving also marks the page as checked.</T>}
                <View style={[s.row, { flexWrap: 'wrap' }]}>
                    <Button primary disabled={busy} press={save} title={busy ? 'Saving' : adding ? 'Create page' : 'Save page'} />
                    <Button title="Cancel" disabled={busy} press={() => leave()} />
                </View>
            </ScrollView></View>
            {linking && <ChoosePage pages={pages.filter(item => item.id !== page?.id)} choose={insert} close={() => link(false)} />}
            {asking && <Confirmation title="Leave without saving?" summary="Your changes to this page are lost." action="Discard changes"
                keep="Keep editing" danger busy={false} confirm={discard} cancel={() => ask(false)} />}
        </View>
    )
}

function ChoosePage({ pages, choose, close }: { pages: PageListed[]; choose: (page: PageListed) => void; close: () => void }) {
    const [query, search] = useState('')
    const wanted = query.trim().toLowerCase()
    const rows = pages.filter(({ title, path }) => (title + ' ' + path).toLowerCase().includes(wanted))
    return (
        <Sheet title="Add a link" close={close}>
            <View style={{ padding: layout.inset }}>
                <Input label="Search pages" value={query} onChangeText={search} autoCapitalize="none" autoCorrect={false} />
            </View>
            <FlatList data={rows} keyExtractor={page => page.id} keyboardShouldPersistTaps="handled"
                contentContainerStyle={{ paddingHorizontal: layout.inset }}
                ListEmptyComponent={<T>No page matches these words.</T>}
                renderItem={({ item }) => (
                    <Button title={item.title + ', ' + item.path} press={() => choose(item)}
                        style={[s.item, { minHeight: layout.target, justifyContent: 'flex-start' }]}>
                        <View style={s.fill}>
                            <T kind="name" one>{item.title}</T>
                            <T kind="sub" one>{item.path}</T>
                        </View>
                    </Button>
                )} />
        </Sheet>
    )
}
