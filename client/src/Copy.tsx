import React, { useEffect, useState } from 'react'
import { View } from 'react-native'
import { copyText } from './bridge'
import { Button, Icon, T, s } from './ui'
import { layout, useTheme } from './theme'

export default function Copy({
    text,
    code = false,
    disabled = false,
    label,
    icon = false,
    showOnFailure,
}: {
    text: string
    label?: string
    /** Draws only the copy mark. The title stays the button's accessible name. */
    icon?: boolean
    showOnFailure?: boolean
    code?: boolean
    disabled?: boolean
}) {
    const c = useTheme()
    const [state, show] = useState<'writing' | 'copied' | 'denied'>()
    useEffect(() => {
        if (state !== 'copied') return
        const timer = setTimeout(() => show(undefined), 2200)
        return () => clearTimeout(timer)
    }, [state])
    async function copy() {
        show('writing')
        try {
            await copyText(text)
            show('copied')
        } catch {
            show('denied')
        }
    }
    const copied = state === 'copied' && (
        <View accessibilityLiveRegion="polite">
            <T kind="sub" color={c.live}>
                Copied
            </T>
        </View>
    )
    return (
        <View style={[s.row, { flexWrap: 'wrap' }, icon && { justifyContent: 'flex-end' }]}>
            {icon && copied}
            <Button
                title={label ?? (code ? 'Copy code' : 'Copy message')}
                disabled={disabled || state === 'writing'}
                press={copy}
            >
                {icon ? <Icon name="Copy" size={layout.smallIcon} color={c.sub} />
                    : label && c.desktop && <T kind="sub">{label}</T>}
            </Button>
            {!icon && copied}
            {state === 'denied' && (
                <View accessibilityRole="alert" style={{ flexShrink: 1 }}>
                    <T kind="sub" color={c.error}>
                        Can’t copy here. Select the text to copy it manually.
                    </T>
                    {showOnFailure && <T select kind="mono">{text}</T>}
                </View>
            )}
        </View>
    )
}
