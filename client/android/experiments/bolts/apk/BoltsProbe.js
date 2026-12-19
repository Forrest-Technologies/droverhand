import React, { useEffect, useState } from 'react'
import { Image, Text, View } from 'react-native'

export const PROBE_URI = 'http://10.0.2.2:18765/probe.jpg'

export default function BoltsProbe() {
    const [load, setLoad] = useState('loading')
    const [cache, setCache] = useState('checking')
    const [size, setSize] = useState('')

    async function refreshCache() {
        try {
            const result = await Image.queryCache([PROBE_URI])
            const value = result[PROBE_URI] || 'miss'
            setCache(value)
            console.log('BOLTS_PROBE cache', value)
            return value
        } catch (error) {
            setCache('error')
            console.log('BOLTS_PROBE cache-error', String(error))
            return 'error'
        }
    }

    useEffect(() => {
        let alive = true
        refreshCache()
        Image.prefetch(PROBE_URI)
            .then(() => {
                if (!alive) return
                console.log('BOLTS_PROBE prefetch-ok')
                return refreshCache()
            })
            .catch((error) => {
                if (!alive) return
                console.log('BOLTS_PROBE prefetch-error', String(error))
            })
        return () => {
            alive = false
        }
    }, [])

    return (
        <View
            style={{
                flex: 1,
                backgroundColor: '#102018',
                alignItems: 'center',
                justifyContent: 'center',
                padding: 24,
                gap: 12,
            }}
        >
            <Text accessibilityLabel="Bolts probe status" style={{ color: '#f4f7f2', fontSize: 22 }}>
                {load}
            </Text>
            <Text accessibilityLabel="Bolts probe cache" style={{ color: '#f4f7f2', fontSize: 18 }}>
                cache {cache}
            </Text>
            <Image
                accessibilityLabel="Bolts experiment JPEG"
                source={{ uri: PROBE_URI }}
                style={{ width: 280, height: 280, backgroundColor: '#1c3328' }}
                resizeMode="contain"
                onLoad={(event) => {
                    const source = event.nativeEvent.source || {}
                    setLoad('loaded')
                    setSize(`${source.width || 0}x${source.height || 0}`)
                    console.log('BOLTS_PROBE loaded', source.width, source.height)
                    refreshCache()
                }}
                onError={(event) => {
                    setLoad('error')
                    console.log('BOLTS_PROBE error', event.nativeEvent.error)
                    refreshCache()
                }}
            />
            <Text accessibilityLabel="Bolts probe size" style={{ color: '#f4f7f2', fontSize: 16 }}>
                {size}
            </Text>
        </View>
    )
}
