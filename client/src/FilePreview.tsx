import React, { useState, useEffect } from 'react'
import { ActivityIndicator, Image, ScrollView, View } from 'react-native'
import { failure, type Request, type StoredFile } from './client'
import { bytes } from './project'
import { Button, Problem, T, s } from './ui'
import { useTheme } from './theme'

type Contents = string | { text: string; cut: boolean } | null
export default function FilePreview({
    file,
    request,
    project,
    close,
    actions,
}: {
    file: StoredFile
    request: Request
    project?: string
    close: () => void
    actions?: React.ReactNode
}) {
    const c = useTheme()
    const [contents, set] = useState<Contents>(),
        [error, setError] = useState(''),
        [retry, reload] = useState(0)
    useEffect(() => {
        let active = true
        setError('')
        set(undefined)
        request<Contents>('preview', { file: file.id, project, kind: file.kind })
            .then((result) => {
                if (active) set(result)
            })
            .catch((e) => {
                if (active) setError(failure(e))
            })
        return () => {
            active = false
        }
    }, [file.id, project, retry])
    return (
        <View style={s.fill}>
            <View style={[s.bar, { borderColor: c.line }]}>
                <Button title="Close file" icon="‹" press={close} />
                <View style={s.fill}>
                    <T kind="name" one>
                        {file.name}
                    </T>
                    <T kind="sub" one>
                        {bytes(file.size)}
                    </T>
                </View>
            </View>
            <ScrollView
                contentContainerStyle={{
                    padding: 16,
                    gap: 12,
                    width: '100%',
                    maxWidth: 756,
                    alignSelf: 'center',
                }}
            >
                {actions}
                {error && project ? (
                    <T>A preview isn’t available. Download the file to open it.</T>
                ) : error ? (
                    <Problem text={error} retry={() => reload((v) => v + 1)} />
                ) : contents === undefined ? (
                    <ActivityIndicator color={c.live} />
                ) : !contents ? (
                    <T>
                        {file.kind === 'image'
                            ? 'Previews support PNG, JPEG, WebP and GIF images up to 4 MB.'
                            : 'A preview isn’t available for this file type.'}
                    </T>
                ) : typeof contents === 'string' ? (
                    <Image
                        source={{ uri: contents }}
                        resizeMode="contain"
                        accessibilityLabel={file.caption || file.name}
                        style={{
                            width: '100%',
                            aspectRatio:
                                file.width && file.height ? Math.max(0.42, file.width / file.height) : 1,
                            maxHeight: 690,
                        }}
                    />
                ) : (
                    <>
                        {contents.cut && <T kind="sub">Showing the first 32,768 characters.</T>}
                        <T select>{contents.text || 'This file is empty.'}</T>
                    </>
                )}
            </ScrollView>
        </View>
    )
}
