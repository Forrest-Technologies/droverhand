import { Pending } from './Feedback'
import React, { useMemo, useRef, useState } from 'react'
import { FlatList, View } from 'react-native'
import { failure, type Request } from './client'
import { supported, type ModelInfo } from './catalog'
import type { SpaceModelChoicesView } from './catalogSettings'
import { catalogFavorites, visibleModels } from './modelCatalog'
import { useOptions } from './EditorChoices'
import { Button, Input, Problem, Row, SettingSwitch, T, s } from './ui'
import { useTheme } from './theme'

export function useFavorites(request: Request, connection?: string) {
    const space = useOptions<SpaceModelChoicesView>(request, 'spaceModels', connection ? { connection } : null)
    const [saved, setSaved] = useState<{ source: SpaceModelChoicesView; values: Map<string, boolean> }>()
    const [failed, report] = useState<{ source: SpaceModelChoicesView; model: string; text: string }>()
    const [only, filter] = useState(false)
    const problem = failed?.source === space.data ? failed : undefined
    const [saving, setSaving] = useState('')
    const pending = useRef(false)
    const visible = space.data ?? space.previous
    const values = useMemo(
        () =>
            saved && saved.source === visible ? saved.values : catalogFavorites(visible, connection ?? ''),
        [visible, connection, saved],
    )
    const unavailable = space.data?.unavailable.find((item) => item.connectionId === connection)
    async function toggle(model: string) {
        if (pending.current || !space.data || !connection || !values.has(model)) return
        pending.current = true
        setSaving(model)
        report(undefined)
        const favorite = !values.get(model)
        try {
            await request('setModelFavorite', { connection, model, favorite })
            setSaved({ source: space.data, values: new Map(values).set(model, favorite) })
        } catch (error) {
            report({ source: space.data, model, text: 'Couldn’t save this favorite. ' + failure(error) })
        } finally {
            pending.current = false
            setSaving('')
        }
    }
    function refresh() {
        report(undefined)
        space.refresh()
    }
    const notice = space.loading ? (
        <Pending>Loading favorites…</Pending>
    ) : space.notice ? (
        <View>
            <T>Couldn’t load favorites.</T>
            {space.notice}
        </View>
    ) : unavailable ? (
        <T kind="sub">{unavailable.problem}</T>
    ) : null
    return { values, saving, toggle, refresh, problem, notice, only, filter }
}

type Favorites = ReturnType<typeof useFavorites>

export function Favorite({ item, favorites }: { item: ModelInfo; favorites: Favorites }) {
    const c = useTheme()
    const active = favorites.values.get(item.model)
    if (active === undefined) return null
    const name = item.displayName || item.model
    const saving = favorites.saving === item.model
    return (
        <Button
            title={
                saving ? 'Saving favorite…' : active ? `Remove ${name} from favorites` : `Add ${name} to favorites`
            }
            active={active}
            disabled={!!favorites.saving}
            press={() => favorites.toggle(item.model)}
        >
            <T kind="chatName" color={active ? c.intent : c.sub}>
                {saving ? '…' : active ? '★' : '☆'}
            </T>
        </Button>
    )
}

export default function ModelList({
    items,
    refreshing,
    favorites,
    header,
    query,
    search,
    choose,
    current,
    empty,
}: {
    refreshing?: boolean
    items: ModelInfo[]
    favorites: Favorites
    header?: React.ReactNode
    query: string
    search: (value: string) => void
    choose: (item: ModelInfo) => void
    current?: string
    empty: React.ReactElement
}) {
    const { only, filter } = favorites
    const duplicates = useMemo(() => {
        const seen = new Set<string>()
        const repeated = new Set<string>()
        for (const item of items) {
            if (seen.has(item.displayName)) repeated.add(item.displayName)
            seen.add(item.displayName)
        }
        return repeated
    }, [items])
    const results = visibleModels(items, query, favorites.values, only && !!favorites.values.size)
    return (
        <FlatList
            data={results}
            contentContainerStyle={s.inset}
            keyboardShouldPersistTaps="handled"
            keyExtractor={(item) => item.model}
            ListHeaderComponent={
                <View style={s.group}>
                    {header}
                    {(items.length > 1 || !!query) && (
                        <Input
                            label="Search models or features"
                            value={query}
                            onChangeText={search}
                            clearButtonMode="while-editing"
                        />
                    )}
                    {!!items.length && favorites.notice}
                    {!!items.length && !!favorites.values.size && (
                        <View style={s.row}>
                            <View style={s.fill}>
                                <T>Favorites only</T>
                            </View>
                            <SettingSwitch
                                accessibilityLabel="Favorites only"
                                value={only}
                                onValueChange={filter}
                            />
                        </View>
                    )}
                </View>
            }
            renderItem={({ item }) => (
                <View>
                    <View style={s.row}>
                        <View style={s.fill}>
                            <Row
                                wrap
                                title={item.displayName || item.model}
                                detail={
                                    duplicates.has(item.displayName)
                                        ? item.model
                                        : item.state === 'available'
                                          ? supported(item).join(', ') || 'Available'
                                          : item.state.replaceAll('_', ' ')
                                }
                                active={current === undefined ? undefined : current === item.model}
                                tag={current === item.model ? 'Selected' : undefined}
                                disabled={refreshing}
                                press={() => choose(item)}
                            />
                        </View>
                        {!refreshing && <Favorite item={item} favorites={favorites} />}
                    </View>
                    {favorites.problem?.model === item.model && <Problem text={favorites.problem.text} />}
                </View>
            )}
            ListEmptyComponent={
                !items.length ? (
                    empty
                ) : (
                    <View style={s.group}>
                        <T>{query.trim()
                            ? 'No matches. Try a different search.'
                            : 'No favorites here yet. Turn off the filter and star a model.'}
                        </T>
                        {query.trim() ? <Button title="Clear search" press={() => search('')} />
                            : <Button title="Show all models" press={() => filter(false)} />}
                    </View>
                )
            }
        />
    )
}
