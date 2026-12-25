import React, { useState } from 'react'
import { View } from 'react-native'
import { Confirmation } from './AutomationControls'
import { failure, type Bot, type Request } from './client'
import { useServiceAction } from './ServiceScreen'
import { T, Toggle, s } from './ui'

type Props = { bot: Bot; request: Request; value: boolean; disabled: boolean; changed: () => Promise<unknown> }

/** Whether a person's other bots may see what is open in their chats with this one. */
export default function KeepPrivate({ bot, request, value, disabled, changed }: Props) {
    const [asking, ask] = useState(false)
    const [remove, choose] = useState(false)
    const action = useServiceAction()

    function send(kept: boolean, removeShared: boolean) {
        void action.run(
            'Saving…',
            async () => {
                await request('keepBotPrivate', { bot: bot.id, private: kept, removeShared })
                await changed()
            },
            () => ask(false),
            reason => {
                ask(false)
                return failure(reason)
            },
        )
    }

    return (
        <View style={s.group}>
            <Toggle label="Keep these chats private" value={value} disabled={disabled || action.busy} change={kept => {
                if (!kept) return send(false, false)
                action.report('')
                choose(false)
                ask(true)
            }} />
            <T kind="sub">
                {value ? `Your other bots don’t see what’s open in your chats with ${bot.name}.`
                    : 'Your bots share what’s open in your chats, like promises and dates.'}
            </T>
            {!asking && action.feedback}
            {asking && (
                <Confirmation title={`Keep your chats with ${bot.name} private?`}
                    summary={`Your other bots won’t see what’s open in these chats, and ${bot.name} won’t see what’s open in theirs.`}
                    action="Keep private" busy={action.busy} confirm={() => send(true, remove)} cancel={() => ask(false)}>
                    <Toggle label={`Remove what ${bot.name} already shared`} value={remove} disabled={action.busy} change={choose} />
                </Confirmation>
            )}
        </View>
    )
}
