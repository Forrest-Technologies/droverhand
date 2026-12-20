import React, { useState } from 'react'
import { View } from 'react-native'
import type { Request } from './client'
import type { ModelInfo } from './catalog'
import { Button, T, s } from './ui'
import { useOptions } from './EditorChoices'
import ModelList, { useFavorites } from './ModelList'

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
    const catalog = useOptions<ModelInfo[]>(request, 'catalog', { connection })
    const favorites = useFavorites(request, connection)
    const [query, search] = useState('')
    return (
        <View style={[s.fill, { width: '100%', maxWidth: s.page.maxWidth, alignSelf: 'center' }]}>
            <View style={[s.row, { paddingHorizontal: s.page.padding }]}>
                <Button title="Back to bot" icon="‹" press={close} />
                <T kind="name">Choose a model</T>
            </View>
            <ModelList
                key={connection}
                items={catalog.data ?? []}
                favorites={favorites}
                current={model}
                query={query}
                search={search}
                choose={(item) => choose(item.model)}
                empty={
                    catalog.notice ?? (
                        <T>
                            No saved models. Enter the model identifier in the bot editor or update the catalog in
                            Connections.
                        </T>
                    )
                }
            />
        </View>
    )
}
