import React, { useEffect, useRef, useState } from 'react'
import { ActivityIndicator, FlatList, View } from 'react-native'
import { Field } from './AutomationControls'
import { failure, type Request, type Thread } from './client'
import PageView from './PageView'
import type { PageDetail, PageListed } from './pages'
import { layout, useTheme } from './theme'
import { timestamp } from './timestamp'
import { Button, Problem, Row, T } from './ui'

type Props = {
    request: Request
    origin: string
    page?: string
    open: (id?: string) => void
    openChat: (thread: Thread) => void
}

/** Find a page a bot kept and open it. */
export default function PagesScreen({ request, origin, page, open, openChat }: Props) {
    const c = useTheme()
    const [query, setQuery] = useState('')
    const [rows, setRows] = useState<PageListed[]>()
    const [detail, setDetail] = useState<PageDetail>()
    const [error, setError] = useState('')
    const [loading, setLoading] = useState(true)
    const serial = useRef(0)

    async function load() {
        const mine = ++serial.current
        setLoading(true)
        setError('')
        try {
            const next = await request<PageListed[]>('pages', { q: query.trim() || undefined })
            if (mine !== serial.current) return
            setRows(next)
        } catch (problem) {
            if (mine !== serial.current) return
            setError(failure(problem))
            setRows(undefined)
        } finally {
            if (mine === serial.current) setLoading(false)
        }
    }

    useEffect(() => {
        void load()
    }, [query, request])

    useEffect(() => {
        if (!page) {
            setDetail(undefined)
            return
        }
        const mine = ++serial.current
        setLoading(true)
        setError('')
        void request<PageDetail>('page', { page }).then(found => {
            if (mine !== serial.current) return
            setDetail(found)
        }).catch(problem => {
            if (mine !== serial.current) return
            setError(failure(problem))
            setDetail(undefined)
        }).finally(() => {
            if (mine === serial.current) setLoading(false)
        })
    }, [page, request])

    if (page && detail) {
        return (
            <PageView
                page={detail}
                request={request}
                origin={origin}
                back={() => open()}
                openChat={openChat}
                changed={setDetail}
            />
        )
    }

    const empty = !!rows && rows.length === 0
    const filtered = !!query.trim()
    return (
        <View style={{ flex: 1, padding: layout.space, gap: layout.inset }}>
            <Field label="Search pages" value={query} onChangeText={setQuery} />
            {error ? <Problem text={`DroverHand could not load the pages. ${error}`} retry={() => void load()} /> : null}
            {loading && !rows ? <><ActivityIndicator color={c.live} /><T kind="sub">Loading pages.</T></> : null}
            {empty && !filtered ? (
                <View style={{ gap: layout.gap }}>
                    <T>No pages yet</T>
                    <T kind="sub">Pages your bots keep appear here.</T>
                </View>
            ) : null}
            {empty && filtered ? (
                <View style={{ gap: layout.gap }}>
                    <T>No page matches these words.</T>
                    <Button title="Clear search" press={() => setQuery('')} />
                </View>
            ) : null}
            {rows && rows.length > 0 ? (
                <FlatList
                    data={rows}
                    keyExtractor={item => item.id}
                    renderItem={({ item }) => (
                        <View style={{ paddingVertical: layout.gap, minHeight: layout.target, borderBottomWidth: 1, borderColor: c.line }}>
                            <Row
                                title={item.title}
                                detail={[
                                    item.botName,
                                    item.kind === 'board' ? 'Board' : 'Document',
                                    timestamp(item.changedAt, Date.now()),
                                ].join(', ')}
                                press={() => open(item.id)}
                            />
                        </View>
                    )}
                />
            ) : null}
        </View>
    )
}
