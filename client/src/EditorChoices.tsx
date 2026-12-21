import { Pending } from './Feedback'
import React, { useEffect, useState } from 'react'
import { View } from 'react-native'
import { failure, type Request } from './client'
import { Button, Input, Problem, T, s } from './ui'
import { useTheme } from './theme'

// Key results to their source, including during the render before the effect runs.
export function useOptions<T>(request: Request, action: string, args: Record<string, string> | null) {
    const key = args && JSON.stringify(args)
    const [attempt, retry] = useState(0)
    const [result, set] = useState<{
        key: string; request: Request; action: string; value?: T; error?: string; previous?: T
    }>()
    const match = result?.key === key && result?.action === action && result.request === request ? result : undefined
    const refresh = () => {
        set(match?.value === undefined ? undefined : { key: match.key, request, action, previous: match.value })
        retry((n) => n + 1)
    }
    useEffect(() => {
        if (!key) return
        let current = true
        request<T>(action, JSON.parse(key)).then(
            (value) => {
                if (current) set({ key, request, action, value })
            },
            (error) => {
                if (current) set({ key, request, action, error: failure(error) })
            },
        )
        return () => {
            current = false
        }
    }, [key, action, request, attempt])
    const loading = !!key && (!match || match.previous !== undefined)
    return {
        data: match?.value,
        previous: match?.previous,
        loading,
        refresh,
        invalidate() {
            set(undefined)
            retry(n => n + 1)
        },
        notice: match?.error ? (
            <Problem text={match.error} retry={refresh} />
        ) : loading ? (
            <Pending>Loading choices…</Pending>
        ) : null,
    }
}

export type Option = { value: string; label: string; detail?: string; note?: string }
export function Choices({
    title,
    items,
    value,
    choose,
    disabled,
}: {
    title: string
    items: Option[]
    value: string | string[]
    choose: (value: string) => void
    disabled: boolean
}) {
    const c = useTheme()
    const [query, search] = useState('')
    const [page, move] = useState(0)
    const selected = (id: string) => Array.isArray(value) ? value.includes(id) : value === id
    const matches = items.filter((item) =>
        [item.label, item.detail, item.note].join(' ').toLowerCase().includes(query.trim().toLowerCase()),
    )
    const size = 6
    const last = Math.max(0, Math.ceil(matches.length / size) - 1)
    const current = Math.min(page, last)
    const start = current * size
    return (
        <View style={s.group}>
            <T kind="name">{title}</T>
            {items.length > size && (
                <Input
                    label={'Filter ' + title.toLowerCase()}
                    value={query}
                    onChangeText={(text) => {
                        search(text)
                        move(0)
                    }}
                />
            )}
            {!matches.length && <T kind="sub">No matches. Try a different search.</T>}
            <View style={{ backgroundColor: c.panel, borderRadius: s.panel.borderRadius }}>
                {matches.slice(start, start + size).map((item) => (
                    <Button
                        key={item.value}
                        title={[title, item.label, item.detail, item.note].filter(Boolean).join(', ')}
                        style={[s.row, { justifyContent: 'flex-start' }]}
                        active={selected(item.value)}
                        disabled={disabled}
                        press={() => choose(item.value)}
                    >
                        <View style={s.fill}>
                            <T one>{item.label}</T>
                            {!!item.detail && (
                                <T one kind="sub">
                                    {item.detail}
                                </T>
                            )}
                            {!!item.note && <T kind="sub">{item.note}</T>}
                        </View>
                        {selected(item.value) && (
                            <T kind="sub" color={c.live}>
                                Selected
                            </T>
                        )}
                    </Button>
                ))}
            </View>
            {last > 0 && (
                <View style={[s.row, { flexWrap: 'wrap' }]}>
                    <Button title="Previous" disabled={!current} press={() => move(current - 1)} />
                    <T kind="sub">
                        {current + 1} of {last + 1}
                    </T>
                    <Button title="Next" disabled={current === last} press={() => move(current + 1)} />
                </View>
            )}
        </View>
    )
}
