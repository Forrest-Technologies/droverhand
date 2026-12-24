import React from 'react'
import { View } from 'react-native'
import type { Request } from './client'
import { useOptions } from './EditorChoices'
import { Pending } from './Feedback'
import type { SearchIndex } from './knowledge'
import { TextLink } from './LookupCard'
import { T, s } from './ui'

/** Whether a bot can search past conversations by meaning, in the server's own sentence. */
export default function MemorySearch({ request, models }: { request: Request; models: () => void }) {
    const index = useOptions<SearchIndex>(request, 'memorySearch', {})
    return (
        <View style={s.group}>
            <T kind="name">Search by meaning</T>
            {index.data ? <>
                <T>{index.data.sentence}</T>
                {index.data.state === 'no_model' && <>
                    <T>To let this bot search past conversations, add a model connection that offers embeddings.</T>
                    <TextLink title="Open model connections" press={models} />
                </>}
            </> : index.loading ? <Pending>Loading the search index.</Pending> : index.notice}
        </View>
    )
}
