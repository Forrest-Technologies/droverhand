import React, { useEffect, useRef } from 'react'
import { ScrollView, Text, View } from 'react-native'
import { TextLink } from './LookupCard'
import { PageLinks, type FollowedLink } from './pageLinks'
import { pagePlace, type PagePlace } from './lookups'
import { pageBody, pageTarget, type KnowledgePage } from './knowledge'
import Reply from './Reply'
import { Badge, Heading, Menu, type MenuItem } from './KnowledgePieces'
import { layout, useTheme } from './theme'
import { Button, T, s } from './ui'

type Props = {
    page: KnowledgePage
    /** Who changed it last and when, in words. */
    changed: string
    /** Set where the page covers the tree. */
    back?: () => void
    /** The heading takes the focus when this page arrives. */
    land: React.RefObject<boolean>
    busy: boolean
    menu: MenuItem[]
    edit: () => void
    approve: () => void
    openPage: (place: PagePlace) => void
    create: (path: string) => void
    openMessage: (place: { thread: string; id?: string }) => void
}

/** One page, drawn as a reply is: Markdown as text, and nothing loaded from another address. */
export default function KnowledgePageView({
    page, changed, back, land, busy, menu, edit, approve, openPage, create, openMessage,
}: Props) {
    const c = useTheme()
    const heading = useRef<React.ComponentRef<typeof Text>>(null)
    useEffect(() => {
        if (!land.current) return
        land.current = false
        heading.current?.focus()
    }, [page, land])
    function follow(target: string): FollowedLink | undefined {
        const place = pagePlace(target)
        if (place) return { press: () => openPage(place) }
        const path = pageTarget(target)
        if (path === undefined) return
        const id = page.links.find(link => link.path === path)?.id
        return id ? { press: () => openPage({ base: page.baseId, page: id }) } : { missing: true, press: () => create(path) }
    }
    const { source } = page
    const thread = source?.threadId
    const body = pageBody(page)
    const actions = <Button title="Edit page" disabled={busy} press={edit} />
    return (
        <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{
            padding: layout.space, gap: layout.inset, width: '100%', maxWidth: layout.split + 2 * layout.space,
        }}>
            <View style={[s.row, { alignItems: 'flex-start' }]}>
                {back && <Button title="Pages" icon="‹" press={back} />}
                <View style={[s.fill, { paddingVertical: layout.gap }]}>
                    <Heading ref={heading} level={1} kind="title">{page.title}</Heading>
                </View>
                {!back && actions}
                <Menu title="Page actions" items={menu} />
            </View>
            <View>
                <T kind="sub" select>{page.path}</T>
                <T kind="sub">{changed}</T>
            </View>
            {page.tainted && <View style={s.group}>
                <Badge color={c.warning}>Not checked</Badge>
                <T>This page came from outside. Read it before a bot relies on it.</T>
            </View>}
            {(page.tainted || back) && <View style={[s.row, { flexWrap: 'wrap' }]}>
                {page.tainted && <Button title="Approve page" primary disabled={busy} press={approve} />}
                {back && actions}
            </View>}
            <PageLinks.Provider value={follow}>
                {!!body.trim() && <Reply text={body} />}
            </PageLinks.Provider>
            {!!page.linkedFrom.length && <Part title="Linked from">
                {page.linkedFrom.map(other => (
                    <TextLink key={other.id} title={other.title} press={() => openPage({ base: page.baseId, page: other.id })} />
                ))}
            </Part>}
            {(thread || source?.fileName) && <Part title="Source">
                {thread && <TextLink title="Open the conversation"
                    press={() => openMessage({ thread, id: source.messageId ?? undefined })} />}
                {!!source?.fileName && <T select>{source.fileName}</T>}
            </Part>}
        </ScrollView>
    )
}

function Part({ title, children }: { title: string; children: React.ReactNode }) {
    const c = useTheme()
    return (
        <View style={{ borderTopWidth: layout.line, borderColor: c.line, paddingTop: layout.inset }}>
            <Heading level={2} kind="name">{title}</Heading>
            {children}
        </View>
    )
}
