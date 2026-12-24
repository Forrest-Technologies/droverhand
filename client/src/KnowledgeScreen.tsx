import React, { useEffect, useRef, useState } from 'react'
import { FlatList, Platform, Text, View, useWindowDimensions } from 'react-native'
import { copyText, useBackAction } from './bridge'
import { addresses } from './browserHistory'
import { failure, type Bot, type Request } from './client'
import { Pending } from './Feedback'
import {
    baseChoices, changedBy, counted, foldersAbove, importedSentence, keptFolders, knowledgeGone, markedWords, openFolders,
    searchPause, treeRows, type ChangedPage, type KnowledgeBase, type KnowledgeBases, type KnowledgePage, type KnowledgeView,
    type PageFound, type PageHistory, type PageListed,
} from './knowledge'
import KnowledgeEditor from './KnowledgeEditor'
import KnowledgeHistory from './KnowledgeHistory'
import KnowledgeImport from './KnowledgeImport'
import KnowledgeLinks from './KnowledgeLinks'
import KnowledgePageView from './KnowledgePageView'
import { Empty, Heading, Menu, Outcome, Select, useOutcome, type MenuItem } from './KnowledgePieces'
import { RemoveKnowledge, ShareKnowledge } from './KnowledgeSharing'
import KnowledgeTree, { type TreeFocus } from './KnowledgeTree'
import { knowledgePath } from './screenRoutes'
import { knowledgeLayout, layout, useTheme } from './theme'
import { timestamp } from './timestamp'
import { Button, Input, Problem, T, s } from './ui'
import type { Guard } from './useEditorExit'
import { useLoaded } from './useLoaded'

/** A bot that kept nothing yet has no base, so it is named by itself. */
export type KnowledgePlace = { base?: string; page?: string; bot?: string }

type Props = {
    request: Request
    manage: boolean
    /** The address of the server, for the links that a person copies. */
    origin: string
    place: KnowledgePlace
    go: (place: KnowledgePlace, replace?: boolean) => void
    beforeLeave: Guard
    openMessage: (place: { thread: string; id?: string }) => void
    /** Left out for a person who may not create a bot. */
    createBot?: () => void
}

/** What takes the place of the page. */
type Mode = { kind: 'links' } | { kind: 'edit'; page?: KnowledgePage; path: string }
type Dialog = { kind: 'history'; page?: { id: string; title: string } } | { kind: 'import' | 'remove' | 'new' }
    | { kind: 'share'; base: KnowledgeBase }

/** The pages that bots keep: read one, correct it, and take back a change. */
export default function KnowledgeScreen({ request, manage, origin, place, go, beforeLeave, openMessage, createBot }: Props) {
    const c = useTheme()
    const { fontScale } = useWindowDimensions()
    const [pixels, measure] = useState(0)
    const width = pixels / fontScale
    const split = width >= layout.phone
    const [revision, refresh] = useState(0)
    const [mode, setMode] = useState<Mode>()
    const [dialog, show] = useState<Dialog>()
    const [query, search] = useState('')
    const [saving, setSaving] = useState(false)
    const [folders, setFolders] = useState<{ base?: string; open: ReadonlySet<string> }>({ open: new Set() })
    const [asList, setAsList] = useState<boolean>()
    const [trail, setTrail] = useState<string[]>([])
    const { said, say, busy, act } = useOutcome()
    const kept = useRef<KnowledgeView>({})
    // A page that is opened from somewhere else takes the focus with it.
    const land = useRef(!!place.page)
    const tree = useRef<TreeFocus>(null)
    /** The row that takes the focus when the tree is back. */
    const row = useRef<string>(undefined)

    const start = useLoaded('knowledge', async () => {
        const [known, bots, view] = await Promise.all([
            request<KnowledgeBases>('knowledge'), request<Bot[]>('bots'), request<KnowledgeView>('knowledgeView'),
        ])
        return { known, bots, view }
    }, revision)
    const bots = start.value?.bots ?? []
    const choices = start.value ? baseChoices(start.value.known.bases, bots) : []
    const view = { ...start.value?.view, ...kept.current }
    const choice = place.base ? choices.find(item => item.id === place.base)
        : place.bot ? choices.find(item => item.bot === place.bot)
        : choices.find(item => item.base && item.id === view.base) ?? choices.find(item => item.base) ?? choices[0]
    const base = choice?.base?.id
    const list = useLoaded(base && 'pages/' + base, () => request<PageListed[]>('knowledgePages', { base }), revision)
    const pages = base ? list.value : []
    const index = pages?.find(page => page.path === 'index')?.id
    const shown = place.page ?? (split ? index : undefined)
    const at = base && shown ? base + '/' + shown : undefined
    const opened = useLoaded(at && 'page/' + at, () => request<KnowledgePage>('knowledgePage', { base, page: shown }), revision)
    const newest = useLoaded(at && 'changed/' + at,
        () => request<PageHistory>('knowledgeHistory', { base, page: shown }), revision)
    const page = opened.value && failure(opened.problem) !== knowledgeGone ? opened.value : undefined
    const covers = !split && (!!place.page || !!mode)

    function keep(next: KnowledgeView) {
        kept.current = { ...view, ...kept.current, ...next }
        // It only saves a press the next time, so a device that cannot keep it loses nothing.
        request('knowledgeView', { keep: kept.current }).catch(() => {})
    }

    // The folders above the open page are open. The others are as the person left them.
    const above = pages?.find(item => item.id === shown)?.path
    const openAbove = React.useEffectEvent(() => {
        if (!base || !pages) return
        const before = folders.base === base ? folders.open : openFolders(view.base === base ? view.open : undefined, pages)
        setFolders({ base, open: new Set([...before, ...foldersAbove(above ?? '')]) })
    })
    const listed = !!pages
    useEffect(() => openAbove(), [base, listed, above])
    useEffect(() => {
        search('')
        if (base && view.base !== base) keep({ base, open: undefined })
    }, [base])
    useEffect(() => { setMode(undefined) }, [place.base, place.page, place.bot])
    const title = page?.title ?? 'Knowledge'
    useEffect(() => { addresses?.name(title) }, [title, place])
    const covered = useRef(covers)
    useEffect(() => {
        if (covered.current && !covers && !split) tree.current?.focus(row.current)
        covered.current = covers
    }, [covers])
    // Opened again from the navigation: a bot may have written since.
    const arrived = useRef(place)
    useEffect(() => {
        if (arrived.current !== place && !place.base && !place.bot) refresh(count => count + 1)
        arrived.current = place
    }, [place])

    function leave(next: () => void) {
        if (beforeLeave.current) beforeLeave.current(next)
        else next()
    }
    function openPage(target: { base: string; page: string }, focus = true) {
        leave(() => {
            land.current = focus
            setMode(undefined)
            if (target.base === base && shown && target.page !== shown) setTrail(before => [...before, shown])
            go({ base: target.base, page: target.page })
        })
    }
    function back() {
        leave(() => {
            setMode(undefined)
            setTrail([])
            row.current = shown
            go(base ? { base } : place)
        })
    }
    useBackAction(covers || !!mode || trail.length > 0, () => {
        const previous = trail.at(-1)
        if (mode || !previous || previous === shown || !base) return back()
        leave(() => {
            setTrail(trail.slice(0, -1))
            go({ base, page: previous })
        })
    })
    function chooseBase(id: string) {
        const next = choices.find(item => item.id === id)!
        leave(() => {
            say(undefined)
            setMode(undefined)
            setTrail([])
            go(next.base ? { base: next.base.id } : { bot: next.bot })
        })
    }
    async function ownBase() {
        return base ?? (await request<KnowledgeBase>('openBotKnowledge', { bot: choice?.bot })).id
    }
    function write(path: string) {
        leave(() => {
            say(undefined)
            setMode({ kind: 'edit', path })
        })
    }
    function toggle(folder: string, open: boolean) {
        const next = new Set(folders.open)
        if (open) next.add(folder)
        else next.delete(folder)
        setFolders({ base, open: next })
        if (pages) keep({ base, open: keptFolders(next, pages) })
    }

    /** Reads everything again after a change and says what happened, with Undo while there is something to undo. */
    function changed(text: string, at: string, change: string | null, page?: string) {
        refresh(count => count + 1)
        say({ text, undo: change ? () => undo(at, change, page) : undefined })
    }
    function undo(at: string, change: string, page?: string) {
        act(() => request<ChangedPage>('undoKnowledgeChange', { base: at, change }), result => {
            land.current = true
            if (result.page) go({ base: at, page: result.page.id })
            else if (page === shown) go({ base: at })
            changed('Change undone.', at, result.changeId, result.page?.id ?? page)
        }, failure)
    }
    function approve(target: KnowledgePage) {
        act(() => request<ChangedPage>('approveKnowledgePage', { base: target.baseId, page: target.id, updatedAt: target.updatedAt }), result => {
            land.current = true
            changed('Page approved.', target.baseId, result.changeId, target.id)
        }, reason => {
            // Read it again, so that the person approves what they see.
            refresh(count => count + 1)
            return failure(reason)
        })
    }
    function remove(target: KnowledgePage) {
        const next = rows[rows.findIndex(item => item.key === target.id) + 1]?.key
        act(() => request<ChangedPage>('removeKnowledgePage', { base: target.baseId, page: target.id }), result => {
            setTrail([])
            row.current = next
            go({ base: target.baseId })
            changed('Page removed.', target.baseId, result.changeId, target.id)
            if (split) tree.current?.focus(next)
        }, failure)
    }
    async function saveCopy() {
        if (!choice || !base || saving) return
        setSaving(true)
        try {
            await request('exportKnowledge', { base, name: choice.name })
            say({ text: `Saved ${counted(pages?.length ?? 0, 'page')}.` })
        } catch (reason) {
            say({ text: 'The copy could not be saved. ' + failure(reason), problem: true })
        } finally {
            setSaving(false)
        }
    }
    async function copyLink(target: KnowledgePage) {
        const address = origin.replace(/\/$/, '') + knowledgePath({ base: target.baseId, page: target.id })
        try {
            await copyText(address)
            say({ text: 'Link copied.' })
        } catch {
            say({ text: 'The link could not be copied here. It is ' + address, problem: true })
        }
    }

    if (!start.value || !pixels) return (
        <View style={s.fill} onLayout={event => measure(event.nativeEvent.layout.width)}>
            <View style={s.page}>
                {start.problem ? <Empty title="DroverHand could not load the pages" cause={failure(start.problem)}
                    action={{ title: 'Try again', press: start.retry }} /> : <Pending>Loading knowledge.</Pending>}
            </View>
        </View>
    )
    const { known } = start.value
    const rows = treeRows(pages ?? [], folders.base === base ? folders.open : new Set())
    const linksButton = width >= knowledgeLayout.linksButton
    const showLinks = () => leave(() => setMode({ kind: 'links' }))
    const adding = mode?.kind === 'edit' && !mode.page
    const folder = above?.includes('/') ? above.slice(0, above.lastIndexOf('/') + 1) : ''
    const items: MenuItem[] = choice ? [
        ...base ? [{ title: 'History', mark: 'Refresh', press: () => show({ kind: 'history' }) } as const] : [],
        { title: 'Import pages', mark: 'Attach', press: () => leave(() => show({ kind: 'import' })) },
        ...base ? [{ title: saving ? 'Saving a copy' : 'Save a copy', mark: 'File', disabled: saving, press: () => void saveCopy() } as const] : [],
        ...base && !linksButton ? [mode?.kind === 'links'
            ? { title: 'Show pages', mark: 'File', press: () => setMode(undefined) } as const
            : { title: 'Show links', mark: 'Connections', press: showLinks } as const] : [],
        ...manage && choice.base ? [
            { title: 'Bots and name', mark: 'Crew', press: () => show({ kind: 'share', base: choice.base! }) } as const,
            { title: 'Remove knowledge base', mark: 'Trash', danger: true, press: () => show({ kind: 'remove' }) } as const,
        ] : [],
    ] : []
    const pageMenu = (target: KnowledgePage): MenuItem[] => [
        { title: 'Copy link', mark: 'Connections', press: () => void copyLink(target) },
        { title: 'History of this page', mark: 'Refresh', press: () => show({ kind: 'history', page: target }) },
        { title: 'Remove page', mark: 'Trash', danger: true, disabled: busy, press: () => remove(target) },
    ]
    const named = mode ? mode.kind === 'edit' : !!page
    const name = <Heading level={named ? 2 : 1} kind="title">Knowledge</Heading>
    const emptyBase = !!choice && !!pages && !pages.length && !place.page
    const newPage = choice && !emptyBase && !adding && <Button title="New page" mark="Plus" press={() => write(folder)} />
    const select = (choices.length > 0 || manage) && (
        <Select title="Knowledge base" value={choice?.id} choose={chooseBase} choices={choices.map(({ id, name, base }) => ({
            id, name, detail: base?.unchecked ? `${base.unchecked.toLocaleString()} not checked` : undefined,
        }))} last={manage ? { title: 'New shared knowledge base', press: () => show({ kind: 'new' }) } : undefined} />
    )
    const menu = !!items.length && <Menu title="Knowledge base actions" items={items} />

    const gone = place.base && !choice || failure(list.problem) === knowledgeGone
    const whole = !choice && start.waiting ? <View style={s.page}><Pending>Loading knowledge.</Pending></View> : gone ? (
        <Empty title="This knowledge base is not here" cause="It was removed, or you are in another space."
            action={{ title: 'Show all knowledge', press: () => {
                kept.current = {}
                go({})
                refresh(count => count + 1)
            } }} />
    ) : !choice ? (
        <Empty title="No knowledge yet" cause="A bot keeps pages here about subjects it works on. Create a bot first."
            action={createBot && { title: 'Create a bot', press: createBot }} />
    ) : list.problem && !pages ? (
        <Empty title="DroverHand could not load the pages" cause={failure(list.problem)} action={{ title: 'Try again', press: list.retry }} />
    ) : emptyBase && !mode ? (
        <Empty title="No page yet" cause={`Ask ${choice.bot ? choice.name : 'a bot'} in a conversation to keep something, or write the first page.`}
            action={{ title: 'New page', press: () => write('') }} />
    ) : undefined

    const pane = mode?.kind === 'links' && base ? (
        <KnowledgeLinks {...{ request, base, revision }} page={shown} asList={asList ?? view.asList ?? width < knowledgeLayout.drawing}
            showAsList={next => {
                setAsList(next)
                keep({ asList: next })
            }} back={split ? undefined : back} leave={() => setMode(undefined)}
            openPage={target => openPage({ base, page: target })} create={write} />
    ) : mode?.kind === 'edit' ? (
        <KnowledgeEditor key={mode.page?.id ?? 'new/' + mode.path} request={request} guard={beforeLeave} page={mode.page} path={mode.path}
            pages={pages ?? []} maxCharacters={known.maxPageCharacters} base={ownBase} close={() => setMode(undefined)}
            saved={({ page: next, changeId }, created) => {
                setMode(undefined)
                if (!next) return refresh(count => count + 1)
                land.current = true
                go({ base: next.baseId, page: next.id }, !created && next.id === place.page)
                changed(created ? 'Page created.' : 'Page saved.', next.baseId, changeId, next.id)
            }} />
    ) : page ? (
        <KnowledgePageView {...{ page, land, busy }} changed={changedWords(newest.value, page, bots)} back={split ? undefined : back}
            menu={pageMenu(page)} edit={() => {
                say(undefined)
                setMode({ kind: 'edit', page, path: page.path })
            }} approve={() => approve(page)}
            openPage={openPage} create={write} openMessage={openMessage} />
    ) : failure(opened.problem) === knowledgeGone && !list.waiting ? <>
        {!split && <Button title="Pages" icon="‹" press={back} style={{ alignSelf: 'flex-start' }} />}
        <Empty title="This page is not here" cause="It was removed or merged into another page."
            action={{ title: 'Show the history', press: () => show({ kind: 'history' }) }} />
    </> : opened.problem && !list.waiting ? (
        <Empty title="DroverHand could not load the pages" cause={failure(opened.problem)} action={{ title: 'Try again', press: opened.retry }} />
    ) : (
        <View style={s.page}>
            {shown ? <Pending>Loading the page.</Pending> : pages && <T color={c.sub}>Choose a page.</T>}
        </View>
    )

    return (
        <View style={s.fill} onLayout={event => measure(event.nativeEvent.layout.width)}>
            {!covers && (split ? (
                <View style={[s.bar, { borderColor: c.line }]}>
                    {name}
                    {!!select && <View style={{ flexShrink: 1, width: knowledgeLayout.tree }}>{select}</View>}
                    {newPage}
                    <View style={s.fill} />
                    {!!base && linksButton && <Button title={mode?.kind === 'links' ? 'Show pages' : 'Show links'} press={() =>
                        mode?.kind === 'links' ? setMode(undefined) : showLinks()} />}
                    {menu}
                </View>
            ) : (
                <View style={{ paddingHorizontal: layout.inset, paddingTop: layout.gap, gap: layout.gap }}>
                    <View style={s.row}><View style={s.fill}>{name}</View>{menu}</View>
                    {select}
                </View>
            ))}
            {whole && !(mode?.kind === 'edit') ? <View style={s.fill}>{whole}</View> : (
                <View style={[s.fill, { flexDirection: 'row' }]}>
                    {!emptyBase && <View role="navigation" accessibilityLabel="Pages" style={[
                        split ? { width: knowledgeLayout.tree, borderRightWidth: layout.line, borderColor: c.line } : s.fill,
                        covers && { display: 'none' },
                    ]}>
                        <View style={{ padding: layout.inset, paddingBottom: layout.small, gap: layout.gap, alignItems: 'stretch' }}>
                            <Input label="Search pages" value={query} onChangeText={search} autoCapitalize="none" autoCorrect={false}
                                returnKeyType="search" onKeyPress={event => {
                                    if (event.nativeEvent.key === 'Escape') search('')
                                }} />
                            {!split && <View style={{ alignSelf: 'flex-start' }}>{newPage}</View>}
                        </View>
                        {!pages && <View style={s.inset}><Pending>Loading the pages.</Pending></View>}
                        {!!query.trim() && base && <Results key={base} {...{ request, base, query, revision }} clear={() => search('')}
                            open={target => openPage({ base, page: target }, !split)} />}
                        <View style={[s.fill, !!query.trim() && { display: 'none' }]}>
                            <KnowledgeTree ref={tree} rows={rows} selected={shown} open={toggle}
                                choose={target => openPage({ base: base!, page: target }, !split)} />
                        </View>
                    </View>}
                    <View role="main" accessibilityLabel={page && !mode ? page.title : undefined}
                        style={[s.fill, !split && !covers && { display: 'none' }]}>
                        {pane}
                    </View>
                </View>
            )}
            {split && page && !mode && <View accessibilityLiveRegion="polite" style={spoken}><Text>{page.title}</Text></View>}
            {!dialog && <Outcome said={said} busy={busy} close={() => say(undefined)} />}
            {dialog?.kind === 'history' && base && <KnowledgeHistory {...{ request, base, bots }} page={dialog.page} close={() => show(undefined)}
                undone={() => refresh(count => count + 1)} openMessage={target => {
                    show(undefined)
                    openMessage(target)
                }} />}
            {dialog?.kind === 'import' && <KnowledgeImport request={request} base={ownBase} close={() => show(undefined)} kept={(result, at) => {
                show(undefined)
                if (at !== base) go({ base: at })
                changed(importedSentence(result), at, result.changeId)
            }} />}
            {(dialog?.kind === 'share' || dialog?.kind === 'new') && <ShareKnowledge request={request} bots={bots} name={choice?.name ?? ''}
                base={dialog.kind === 'share' ? dialog.base : undefined} close={() => show(undefined)} saved={result => {
                    show(undefined)
                    refresh(count => count + 1)
                    if (dialog.kind === 'new') go({ base: result.id })
                    say({ text: dialog.kind === 'new' ? 'Knowledge base created.' : 'Changes saved.' })
                }} />}
            {dialog?.kind === 'remove' && choice?.base && <RemoveKnowledge request={request} choice={{ ...choice, base: choice.base }}
                close={() => show(undefined)} removed={() => {
                    show(undefined)
                    kept.current = {}
                    go({})
                    refresh(count => count + 1)
                    say({ text: `Removed ${choice.name}.` })
                }} />}
        </View>
    )
}

// Read aloud, never seen.
const spoken = { position: 'absolute', width: layout.line, height: layout.line, overflow: 'hidden', opacity: 0 } as const

function changedWords(history: PageHistory | undefined, page: KnowledgePage, bots: Bot[]) {
    const newest = history?.changes[0]
    return newest ? `Changed by ${asWritten(changedBy(newest, bots), !!newest.botId)}, ${timestamp(newest.at, Date.now())}`
        : `Changed ${timestamp(page.updatedAt, Date.now())}`
}

// A bot's name is kept as it is. The other words stand inside the sentence.
function asWritten(name: string, bot: boolean) {
    return bot && name !== 'A removed bot' ? name : name[0].toLowerCase() + name.slice(1)
}

function Results({ request, base, query, revision, open, clear }: {
    request: Request
    base: string
    query: string
    revision: number
    open: (page: string) => void
    clear: () => void
}) {
    const [asked, ask] = useState('')
    const words = query.trim()
    useEffect(() => {
        const timer = setTimeout(() => ask(words), searchPause)
        return () => clearTimeout(timer)
    }, [words])
    const { value, problem, retry } = useLoaded(asked && 'search/' + asked,
        () => request<PageFound[]>('searchKnowledge', { base, query: asked }), revision)
    const found = asked === words ? value : undefined
    return (
        <View style={s.fill}>
            <View accessibilityLiveRegion="polite" style={{ paddingHorizontal: layout.inset }}>
                {found && <T kind="sub">{found.length ? `${counted(found.length, 'page')} found.` : 'No page matches these words.'}</T>}
            </View>
            {!found && (problem && asked === words ? <Problem text={failure(problem)} retry={retry} />
                : <View style={{ paddingHorizontal: layout.inset }}><Pending>Searching the pages.</Pending></View>)}
            {found && !found.length && <Button title="Clear the search" press={clear} style={s.listAction} />}
            {!!found?.length && <FlatList data={found} keyExtractor={item => item.id} keyboardShouldPersistTaps="handled"
                {...(Platform.OS === 'web' ? { role: 'list' as const } : {})} contentContainerStyle={{ padding: layout.gap }}
                renderItem={({ item }) => (
                    <View role="listitem">
                        <Button title={item.title + ', ' + item.path + (item.tainted ? ', not checked' : '')} press={() => open(item.id)}
                            style={{ alignItems: 'stretch', paddingHorizontal: layout.gap, paddingVertical: layout.gap }}>
                            <T kind="name" lines={2}>{item.title}</T>
                            <T kind="sub" one>{item.path}</T>
                            {!!item.snippet && <Snippet item={item} />}
                        </Button>
                    </View>
                )} />}
        </View>
    )
}

function Snippet({ item }: { item: PageFound }) {
    const c = useTheme()
    return (
        <Text numberOfLines={2} style={[s.sub, { color: c.ink }]}>
            {markedWords(item).map(({ text, found }, index) => <Text key={index} style={found && { fontWeight: '500' }}>{text}</Text>)}
        </Text>
    )
}
