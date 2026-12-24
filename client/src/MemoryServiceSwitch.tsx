import React from 'react'
import { View } from 'react-native'
import type { BotDefinition } from './botDefinition'
import type { Fields } from './memoryLimitsDraft'
import { serviceWords } from './memoryService'
import { SettingSwitch, T, s } from './ui'

/** Whether this bot's conversations are sent to the server's memory service. */
export default function MemoryServiceSwitch({ bot, memoryOn, fields, edit, disabled }: {
    bot: BotDefinition
    memoryOn: boolean
    fields: Fields
    edit: (patch: Fields) => void
    disabled: boolean
}) {
    const words = serviceWords(bot.memoryService, memoryOn)
    if (!words) return null
    return (
        <View style={s.row}>
            <View style={s.fill}>
                <T kind="name">{words.label}</T>
                <T kind="sub">{words.about}</T>
                {!!words.silent && <T>{words.silent}</T>}
            </View>
            <SettingSwitch
                accessibilityLabel={words.label}
                value={fields.useMemoryService ?? bot.memorySettings.useMemoryService !== false}
                disabled={disabled}
                onValueChange={useMemoryService => edit({ useMemoryService })}
            />
        </View>
    )
}
