import React, { useState } from 'react'
import { ScrollView, View } from 'react-native'
import { failure, type Request } from './client'
import { Pending } from './Feedback'
import { Button, Input, Problem, T, s } from './ui'
import { readApiPreview, type ApiOperation } from './openapiDocument'

export default function OpenApiAdd({
    request, cancel, saved, connection, prompt, setEdited, setSaving,
}: {
    request: Request
    prompt: React.ReactNode
    setEdited: (value: boolean) => void
    setSaving: (value: boolean) => void
    cancel: () => void
    saved: (result?: unknown) => void
    connection?: string
}) {
    const [url, setUrl] = useState('')
    const [document, setDocument] = useState('')
    const [name, setName] = useState('')
    const [baseUrl, setBaseUrl] = useState('')
    const [headerName, setHeaderName] = useState('Authorization')
    const [header, setHeader] = useState('')
    const [operations, setOperations] = useState<ApiOperation[]>()
    const [problem, setProblem] = useState('')
    const [busy, setBusy] = useState('')
    const [original, remember] = useState<ApiOperation[]>()
    const edited = connection
        ? !!operations?.some((row, i) => row.picked !== original?.[i]?.picked
            || (row.picked && row.sensitivity !== original?.[i]?.sensitivity))
        : !!(document || url || operations)
    React.useLayoutEffect(() => {
        setEdited(edited)
        return () => setEdited(false)
    }, [edited, setEdited])
    async function preview() {
        setBusy('Reading the API description.')
        setProblem('')
        try {
            const body = readApiPreview(connection
                ? await request('listApiOperations', { connection })
                : await request(
                    'previewApiDocument',
                    url.trim() ? { url: url.trim() } : { document },
                ))
            setName(body.title || 'API')
            setBaseUrl(body.servers[0] ?? '')
            setHeaderName(body.headerName || 'Authorization')
            if (connection) remember(body.operations)
            setOperations(body.operations)
        } catch (error) {
            setProblem(failure(error))
        } finally {
            setBusy('')
        }
    }
    async function save() {
        if (!operations) return
        setSaving(true)
        setBusy('Saving…')
        setProblem('')
        try {
            const picked = operations.filter((item) => item.picked && item.supported)
                .map((item) => ({ key: item.key, sensitivity: item.sensitivity }))
            if (connection) {
                saved(await request('updateApiOperations', { connection, operations: picked }))
            } else {
                saved(await request('createApiDocument', {
                    name,
                    baseUrl,
                    ...(url.trim() ? { url: url.trim() } : { document }),
                    operations: picked,
                    ...(header ? { headerName, headerValue: header } : {}),
                }))
            }
        } catch (error) {
            setProblem(failure(error))
        } finally {
            setSaving(false)
            setBusy('')
        }
    }
    React.useEffect(() => {
        if (!connection) return
        let cancelled = false
        setBusy('Reading the API description.')
        setProblem('')
        void request('listApiOperations', { connection }).then((value) => {
            if (cancelled) return
            const body = readApiPreview(value)
            setName(body.title || 'API')
            setBaseUrl(body.servers[0] ?? '')
            setHeaderName(body.headerName || 'Authorization')
            remember(body.operations)
            setOperations(body.operations)
        }).catch((error) => {
            if (!cancelled) setProblem(failure(error))
        }).finally(() => {
            if (!cancelled) setBusy('')
        })
        return () => { cancelled = true }
    }, [connection, request])
    return (
        <ScrollView contentContainerStyle={s.page} keyboardShouldPersistTaps="handled">
            {prompt}
            <View style={s.group}>
                <T kind="name">{connection ? 'Change operations' : 'Add from an API description'}</T>
                {!operations ? (
                    <>
                        <T>Give the description as an address or paste it. Nothing is saved until you add the connection.</T>
                        <View style={s.group}>
                            <T>Address</T>
                            <Input label="Address" value={url} onChangeText={setUrl} autoCapitalize="none" autoCorrect={false} />
                        </View>
                        <View style={s.group}>
                            <T>Or paste the description</T>
                            <Input label="Or paste the description" value={document} onChangeText={setDocument} multiline />
                        </View>
                        {!!busy && <Pending>{busy}</Pending>}
                        {!!problem && <Problem text={problem} />}
                        <Button title="Read description" primary disabled={!!busy} press={() => void preview()} />
                        <Button title="Cancel" press={cancel} />
                    </>
                ) : (
                    <>
                        <T>Calls go only to the host you confirm. Read operations start picked.</T>
                        {!connection && (
                            <>
                                <View style={s.group}>
                                    <T>Name</T>
                                    <Input label="Name" value={name} onChangeText={setName} />
                                </View>
                                <View style={s.group}>
                                    <T>Host calls go to</T>
                                    <Input label="Host calls go to" value={baseUrl} onChangeText={setBaseUrl}
                                        autoCapitalize="none" autoCorrect={false} />
                                </View>
                            </>
                        )}
                        {connection && !!baseUrl && <T kind="mono" select>{baseUrl}</T>}
                        {operations.map((item) => (
                            <View key={item.key} style={s.group}>
                                <T kind="mono" select>{item.method} {item.path}</T>
                                {!!item.summary && <T>{item.summary}</T>}
                                {!item.supported ? (
                                    <T>{item.problem || 'This operation is not supported.'}</T>
                                ) : (
                                    <>
                                        <Button
                                            title={item.picked ? `Leave ${item.method} ${item.path} unpicked` : `Pick ${item.method} ${item.path}`}
                                            press={() => setOperations(operations.map((row) => row.key === item.key ? { ...row, picked: !row.picked } : row))}
                                        />
                                        {item.picked && (
                                            <View style={[s.row, { flexWrap: 'wrap' }]}>
                                                <Button title={`Treat ${item.method} ${item.path} as Read`} active={item.sensitivity === 'read'}
                                                    press={() => setOperations(operations.map((row) => row.key === item.key ? { ...row, sensitivity: 'read' } : row))} />
                                                <Button title={`Treat ${item.method} ${item.path} as Write`} active={item.sensitivity === 'write'}
                                                    press={() => setOperations(operations.map((row) => row.key === item.key ? { ...row, sensitivity: 'write' } : row))} />
                                            </View>
                                        )}
                                    </>
                                )}
                            </View>
                        ))}
                        {!connection && (
                            <>
                                <View style={s.group}>
                                    <T>Header name</T>
                                    <Input label="Header name" value={headerName} onChangeText={setHeaderName}
                                        autoCapitalize="none" autoCorrect={false} />
                                </View>
                                <View style={s.group}>
                                    <T>Credential</T>
                                    <Input label="Credential" value={header} onChangeText={setHeader} secureTextEntry />
                                    <T kind="sub">This key is saved for you. Other people add their own. Leave it empty if the host needs none.</T>
                                </View>
                            </>
                        )}
                        {!!busy && <Pending>{busy}</Pending>}
                        {!!problem && <Problem text={problem} />}
                        <Button title={connection ? 'Save operations' : 'Add connection'} primary disabled={!!busy} press={() => void save()} />
                        <Button title="Cancel" press={cancel} />
                    </>
                )}
            </View>
        </ScrollView>
    )
}
