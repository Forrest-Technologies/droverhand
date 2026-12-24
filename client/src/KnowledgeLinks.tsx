import React, { useMemo, useState } from 'react'
import { FlatList, Platform, View } from 'react-native'
import { failure, type Request } from './client'
import { Pending } from './Feedback'
import { drawnAtOnce, type KnowledgeGraph } from './knowledge'
import { linkedPages, nearPages, type PageLinks } from './knowledgeGraph'
import { Empty, Heading } from './KnowledgePieces'
import LinkDrawing from './LinkDrawing'
import { TextLink } from './LookupCard'
import { layout, useTheme } from './theme'
import { Button, T, s } from './ui'
import { useLoaded } from './useLoaded'

type Props = {
    request: Request
    base: string
    revision: number
    /** The open page, or the one that the drawing of a large base starts at. */
    page?: string
    asList: boolean
    showAsList: (list: boolean) => void
    /** Set where the links cover the tree. */
    back?: () => void
    leave: () => void
    openPage: (page: string) => void
    create: (path: string) => void
}

/** Which pages belong together and which stand alone, as a drawing or in words. Both show the same links. */
export default function KnowledgeLinks({
    request, base, revision, page, asList, showAsList, back, leave, openPage, create,
}: Props) {
    const c = useTheme()
    const [all, showAll] = useState(false)
    const { value: graph, problem, retry } = useLoaded('graph/' + base,
        () => request<KnowledgeGraph>('knowledgeGraph', { base }), revision)
    const large = !!graph && graph.pages.length > drawnAtOnce
    const start = graph?.pages.find(item => item.id === page) ?? graph?.pages.find(item => item.path === 'index') ?? graph?.pages[0]
    const drawn = useMemo(() => graph && large && !all && start ? nearPages(graph, start.id) : graph, [graph, large, all, start])
    return (
        <View style={s.fill} {...(Platform.OS === 'web' || Platform.OS === 'windows' ? {
            onKeyDown: (event: { nativeEvent: { key: string }; preventDefault: () => void }) => {
                if (event.nativeEvent.key !== 'Escape') return
                event.preventDefault()
                leave()
            },
        } : {})}>
            <View style={[s.row, { flexWrap: 'wrap', padding: layout.gap }]}>
                {back && <Button title="Pages" icon="‹" press={back} />}
                <View style={{ flexGrow: 1, flexShrink: 1, paddingHorizontal: layout.gap }}>
                    <Heading level={back ? 1 : 2} kind="chatName">Links between pages</Heading>
                </View>
                {graph && <Button title={asList ? 'Show as a drawing' : 'Show as a list'} press={() => showAsList(!asList)} />}
            </View>
            {!graph ? problem ? <Empty title="DroverHand could not load the links" cause={failure(problem)} action={{ title: 'Try again', press: retry }} />
                : <View style={s.inset}><Pending>Loading the links.</Pending></View> : <>
                {!graph.links.length && <View style={{ paddingHorizontal: layout.space }}><T>No page links to another yet.</T></View>}
                {!asList && large && start && !all && <View style={[s.row, { flexWrap: 'wrap', paddingLeft: layout.space }]}>
                    <View style={{ flexShrink: 1 }}><T kind="sub">Showing the pages near {start.title}.</T></View>
                    <Button title={`Show all ${graph.pages.length.toLocaleString()} pages`} press={() => showAll(true)} />
                </View>}
                {asList ? <LinkList graph={graph} openPage={openPage} create={create} color={c.line} />
                    : drawn && <LinkDrawing graph={drawn} selected={page} openPage={openPage} create={create} />}
            </>}
        </View>
    )
}

function LinkList({ graph, openPage, create, color }: {
    graph: KnowledgeGraph
    color: string
} & Pick<Props, 'openPage' | 'create'>) {
    const rows = useMemo(() => linkedPages(graph), [graph])
    const titles = useMemo(() => new Map(graph.pages.map(page => [page.id, page.title])), [graph])
    return (
        <FlatList data={rows} style={s.fill} keyExtractor={({ page }) => page.id} contentContainerStyle={{ padding: layout.space }}
            renderItem={({ item: { page, to, from } }: { item: PageLinks }) => (
                <View style={{ borderBottomWidth: layout.line, borderColor: color, paddingVertical: layout.gap }}>
                    <TextLink title={page.title} press={() => openPage(page.id)} />
                    {!!to.length && <View style={{ paddingLeft: layout.section }}>
                        <T kind="sub">Links to</T>
                        {to.map(({ to: id, path }) => id
                            ? <TextLink key={path} title={titles.get(id) ?? path} press={() => openPage(id)} />
                            : <Button key={path} title={path + ', no page yet'} press={() => create(path)} style={[s.listAction, { paddingHorizontal: 0 }]}>
                                <T kind="sub">{path}, no page yet</T>
                            </Button>)}
                    </View>}
                    {!!from.length && <View style={{ paddingLeft: layout.section }}>
                        <T kind="sub">Linked from</T>
                        {from.map(other => <TextLink key={other.id} title={other.title} press={() => openPage(other.id)} />)}
                    </View>}
                </View>
            )} />
    )
}
