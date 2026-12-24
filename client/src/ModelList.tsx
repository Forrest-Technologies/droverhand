import { Pending } from './Feedback'
import React, { useEffect, useMemo, useRef, useState } from 'react'
import { FlatList, View } from 'react-native'
import { failure, type Request } from './client'
import type { ModelInfo } from './catalog'
import type { SpaceModelChoicesView } from './catalogSettings'
import { Badge } from './KnowledgePieces'
import { catalogFavorites } from './modelCatalog'
import { canChoose, favoritesFirst, findModels, noMatch, type ModelChoice } from './modelChoice'
import { useOptions } from './EditorChoices'
import { Button, Input, Problem, SettingSwitch, T, s } from './ui'
import { layout, useTheme } from './theme'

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

export function Favorite({ item, favorites }: {
    item: Pick<ModelInfo, 'model' | 'displayName'>
    favorites: Favorites
}) {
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

type Node = React.ComponentRef<typeof View>

/**
 * Focuses a field of a sheet that just opened. A frame later than autoFocus, because the sheet first notes which control
 * it was opened from, and gives the focus back to that one when it closes.
 */
export function useFirstFocus(on: boolean) {
    const field = useRef<React.ComponentRef<typeof Input>>(null)
    useEffect(() => {
        if (!on) return
        const frame = requestAnimationFrame(() => field.current?.focus())
        return () => cancelAnimationFrame(frame)
    }, [on])
    return field
}

/** The models of a list, each with what is known about it, and the search over all of it. */
export default function ModelList({
    rows,
    value,
    query,
    search,
    choose,
    picking,
    favorites,
    refreshing,
    header,
    footer,
    empty,
}: {
    rows: ModelChoice[]
    /** The key of the chosen row. */
    value?: string
    query: string
    search: (value: string) => void
    choose: (row: ModelChoice) => void
    /** The list is the whole job of its sheet: the search takes the focus and stays in view. */
    picking?: boolean
    favorites?: Favorites
    refreshing?: boolean
    header?: React.ReactNode
    footer?: React.ReactNode
    empty: React.ReactElement
}) {
    const c = useTheme()
    const field = useFirstFocus(!!picking)
    const nodes = useRef(new Map<string, Node>())
    const only = !!favorites?.only && !!favorites.values.size
    const liked = favorites?.values
    const shown = useMemo(() => {
        const found = findModels(liked ? favoritesFirst(rows, liked) : rows, query)
        return only ? found.filter(row => liked?.get(row.model)) : found
    }, [rows, query, liked, only])

    // The arrows go through the rows, and letters typed on a row go on in the search.
    function moveTo(at: number) {
        const row = shown[at]
        if (row) nodes.current.get(row.key)?.focus()
        else if (at < 0) field.current?.focus()
    }
    function press(event: Press, at: number) {
        const { key, altKey, ctrlKey, metaKey } = event.nativeEvent
        if (altKey || ctrlKey || metaKey) return
        if (key === 'ArrowDown') moveTo(at + 1)
        else if (key === 'ArrowUp') moveTo(at - 1)
        else if (key.length === 1 && key !== ' ' && field.current) {
            search(query + key)
            field.current.focus()
        } else return
        event.preventDefault()
    }

    const searching = (picking || rows.length > 1 || !!query) && (
        <Input
            ref={field}
            testID="ModelPickerSearch"
            label="Search models"
            value={query}
            onChangeText={search}
            autoCapitalize="none"
            autoCorrect={false}
            returnKeyType="search"
            submitBehavior="submit"
            clearButtonMode="while-editing"
            onKeyPress={event => {
                if (event.nativeEvent.key !== 'ArrowDown') return
                event.preventDefault()
                moveTo(0)
            }}
        />
    )
    return (
        <View style={s.fill}>
            {picking && <View style={{ paddingHorizontal: layout.space, paddingTop: layout.inset }}>{searching}</View>}
            <FlatList
                data={shown}
                contentContainerStyle={s.inset}
                keyboardShouldPersistTaps="handled"
                keyExtractor={row => row.key}
                initialNumToRender={modelRows}
                windowSize={7}
                ListHeaderComponent={
                    <View style={s.group}>
                        {header}
                        {!picking && searching}
                        {!!rows.length && favorites?.notice}
                        {!!rows.length && !!liked?.size && (
                            <View style={s.row}>
                                <View style={s.fill}>
                                    <T>Favorites only</T>
                                </View>
                                <SettingSwitch
                                    accessibilityLabel="Favorites only"
                                    value={!!favorites?.only}
                                    onValueChange={favorites!.filter}
                                />
                            </View>
                        )}
                    </View>
                }
                ListFooterComponent={footer ? <>{footer}</> : undefined}
                renderItem={({ item: row, index }) => (
                    <View testID="ModelPickerRow" onKeyDown={(event: Press) => press(event, index)}
                        style={{ borderBottomWidth: layout.line, borderColor: c.line }}>
                        <View style={[s.row, { alignItems: 'flex-start' }]}>
                            <Button
                                ref={node => {
                                    if (node) nodes.current.set(row.key, node)
                                    else nodes.current.delete(row.key)
                                }}
                                title={[row.name, ...row.facts, ...(shownId(row) ? [row.model] : [])].join(', ')}
                                active={value === undefined ? undefined : row.key === value}
                                disabled={refreshing || (picking && !canChoose(row, value))}
                                press={() => choose(row)}
                                style={[s.fill, s.row, { justifyContent: 'flex-start', paddingVertical: layout.gap,
                                    paddingHorizontal: layout.gap }]}
                            >
                                <View style={s.fill}><ModelFacts row={row} chosen={row.key === value} /></View>
                                {row.key === value && <Badge>Chosen</Badge>}
                            </Button>
                            {!refreshing && favorites && (
                                <Favorite item={{ model: row.model, displayName: row.name }} favorites={favorites} />
                            )}
                        </View>
                        {favorites?.problem?.model === row.model && <Problem text={favorites.problem.text} />}
                    </View>
                )}
                ListEmptyComponent={
                    !rows.length ? (
                        empty
                    ) : (
                        <View style={s.group}>
                            <View accessibilityLiveRegion="polite">
                                <T>{query.trim()
                                    ? noMatch(query)
                                    : 'No favorites here yet. Turn off the filter and star a model.'}
                                </T>
                            </View>
                            {query.trim() ? <Button title="Clear the search" style={s.listAction} press={() => {
                                search('')
                                field.current?.focus()
                            }} />
                                : <Button title="Show all models" style={s.listAction} press={() => favorites?.filter(false)} />}
                        </View>
                    )
                }
            />
        </View>
    )
}

type Press = {
    nativeEvent: { key: string; altKey?: boolean; ctrlKey?: boolean; metaKey?: boolean }
    preventDefault: () => void
}
const modelRows = 12

function shownId(row: ModelChoice) {
    return !!row.model && row.model !== row.name
}

/** The name, what is known about the model, and its ID. A chosen row is heavier, and says so beside this. */
function ModelFacts({ row, chosen }: { row: ModelChoice; chosen: boolean }) {
    const c = useTheme()
    return (
        <>
            <T kind={chosen ? 'name' : 'body'} color={row.unavailable ? c.sub : undefined}>{row.name}</T>
            {!!row.facts.length && <Facts facts={row.facts} />}
            {shownId(row) && <T kind="mono" color={c.sub}>{row.model}</T>}
        </>
    )
}

export function Facts({ facts }: { facts: string[] }) {
    return (
        <View style={[s.row, { flexWrap: 'wrap', columnGap: layout.inset, rowGap: 0 }]}>
            {facts.map(fact => <T kind="sub" key={fact}>{fact}</T>)}
        </View>
    )
}
