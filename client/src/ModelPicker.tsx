import React, { useEffect, useState } from 'react'
import { ActivityIndicator, FlatList, View } from 'react-native'
import { failure, type Request } from './client'
import { filterCatalog, supported, type ModelInfo } from './catalog'
import { Button, Input, Problem, Row, T, s } from './ui'
import { useTheme } from './theme'

export default function ModelPicker({
    connection,
    model,
    request,
    choose,
    close,
}: {
    connection: string
    model: string
    request: Request
    choose: (v: string) => void
    close: () => void
}) {
    const c = useTheme()
    const [list, set] = useState<ModelInfo[]>(),
        [error, setError] = useState(''),
        [retry, reload] = useState(0)
    const [query, search] = useState('')
    useEffect(() => {
        let live = true
        setError('')
        set(undefined)
        request<ModelInfo[]>('catalog', { connection })
            .then((v) => {
                if (live) set(v)
            })
            .catch((e) => {
                if (live) setError(failure(e))
            })
        return () => {
            live = false
        }
    }, [connection, retry, request])
    return (
        <View style={[s.page, s.fill]}>
            <View style={s.row}>
                <Button title="Back to bot" icon="‹" press={close} />
                <T kind="name">Choose a model</T>
            </View>
            {error ? (
                <Problem text={error} retry={() => reload((v) => v + 1)} />
            ) : !list ? (
                <ActivityIndicator color={c.live} />
            ) : (
                <>
                    {list.length > 1 && (
                        <Input
                            label="Search models or features"
                            value={query}
                            onChangeText={search}
                            clearButtonMode="while-editing"
                        />
                    )}
                    <FlatList
                        data={filterCatalog(list, query)}
                        keyExtractor={(v) => v.model}
                        keyboardShouldPersistTaps="handled"
                        renderItem={({ item: v }) => (
                            <Row
                                title={v.displayName || v.model}
                                detail={supported(v).join(', ') || v.state}
                                active={model === v.model}
                                press={() => choose(v.model)}
                            />
                        )}
                        ListEmptyComponent={
                            <T>
                                {query
                                    ? 'No matching models.'
                                    : 'No saved models. Enter the model identifier in the bot editor or update the catalog in Connections.'}
                            </T>
                        }
                    />
                </>
            )}
        </View>
    )
}
