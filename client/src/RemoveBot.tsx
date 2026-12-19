import React, { useState } from 'react'
import { ScrollView } from 'react-native'
import { Button, Problem, T, s } from './ui'
import { useTheme } from './theme'
import { type BeneathChoice, type CrewPlace, descendantsOf } from './botLifecycle'
import { Choices } from './EditorChoices'

export default function RemoveBot({
    places,
    bot,
    busy,
    cancel,
    remove,
    error,
}: {
    places: CrewPlace[]
    bot: CrewPlace
    busy: boolean
    cancel: () => void
    remove: (choice: BeneathChoice | null) => void
    error: string
}) {
    const c = useTheme()
    const [choice, choose] = useState<BeneathChoice | null>(null)
    const below = descendantsOf(places, bot.id)
    const manager = places.find((item) => item.id === bot.parentBotId)
    const title = choice === 'remove' ? 'Remove ' + (below.length + 1) + ' bots' : 'Confirm removal'
    return (
        <ScrollView contentContainerStyle={s.page}>
            <T kind="title">Remove {bot.name}?</T>
            <T>This removes the bot for everyone in the space. You can’t undo it here.</T>
            {!!below.length && (
                <>
                    <T>
                        {below.length === 1 ? 'One bot reports' : below.length + ' bots report'} to{' '}
                        {bot.name} directly or through another bot.
                    </T>
                    <Choices
                        title="Bots below this one"
                        value={choice ?? ''}
                        disabled={busy}
                        items={[
                            { value: 'keep', label: 'Keep them' },
                            { value: 'remove', label: 'Remove them too' },
                        ]}
                        choose={(id) => choose(id === 'keep' ? 'keep' : 'remove')}
                    />
                    {choice === 'keep' && (
                        <T>Direct reports move {manager ? 'under ' + manager.name : 'to the top level'}.</T>
                    )}
                    {choice === 'remove' && (
                        <T color={c.error}>Also removing {below.map((item) => item.name).join(', ')}.</T>
                    )}
                </>
            )}
            {!!error && <Problem text={error} />}
            <Button title="Cancel" press={cancel} disabled={busy} />
            <Button
                title={title}
                disabled={busy || !!error || (!!below.length && !choice)}
                press={() => remove(choice)}
            >
                <T kind="name" color={c.error}>
                    {title}
                </T>
            </Button>
        </ScrollView>
    )
}
