import { Pending } from './Feedback'
import React, { useEffect, useState } from 'react'
import { View } from 'react-native'
import { failure, type Request } from './client'
import { Problem, T, s } from './ui'
import { useTheme } from './theme'

type Data = { text?: string; messagesCovered: number; updatedAt?: string; serverWrites: boolean }
/** What a long conversation was shortened to. It is asked for when a person opens it, and never before. */
export function Summary({ thread, request }: { thread: string; request: Request }) {
    const [data, set] = useState<Data>(),
        [error, setError] = useState(''),
        [retry, again] = useState(0)
    const c = useTheme()
    useEffect(() => {
        let live = true
        setError('')
        request<Data>('summary', { thread })
            .then((value) => {
                if (live) set(value)
            })
            .catch((e) => {
                if (live) setError(failure(e))
            })
        return () => {
            live = false
        }
    }, [thread, request, retry])
    return (
        <View style={[s.panel, { backgroundColor: c.panel }]}>
            {error ? (
                <Problem text={error} retry={() => again(retry + 1)} />
            ) : !data ? (
                <Pending>Loading summary…</Pending>
            ) : (
                <>
                    {data.text ? (
                        <>
                            <T kind="sub">Through message {data.messagesCovered}</T>
                            <T select>{data.text}</T>
                            {!!data.updatedAt && (
                                <T kind="sub">Updated {new Date(data.updatedAt).toLocaleString()}</T>
                            )}
                        </>
                    ) : data.serverWrites ? (
                        <T kind="sub">
                            No summary yet. DroverHand writes one when this conversation is long enough to need it,
                            and rewrites it as the conversation goes on.
                        </T>
                    ) : null}
                    {!data.serverWrites && <T kind="sub">This server has turned off new summaries.</T>}
                </>
            )}
        </View>
    )
}
