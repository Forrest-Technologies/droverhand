import { useTheme } from './theme'
import React, { useRef, useState } from 'react'
import { ScrollView, View } from 'react-native'
import { actions, ConfirmationBody, Field } from './AutomationControls'
import type { RoutineOptions } from './botRoutines'
import type { Request } from './client'
import { useOptions } from './EditorChoices'
import { callLimit } from './routineCallDetails'
import { Button, Problem, T, s } from './ui'
import { guardBrowserExit } from './bridge'

type Props = {
    space: string
    bot?: string
    guard: React.RefObject<(() => void) | null>
    request: Request
    close: () => void
    saved: (message: string) => void
}

export default function SpaceCallLimit({ space, bot, guard, request, close, saved }: Props) {
    const c = useTheme()
    const options = useOptions<RoutineOptions>(request, 'routineOptions', bot ? { bot } : null)
    const [value, change] = useState('')
    const [review, ask] = useState<number | null>()
    const [discarding, warn] = useState(false)
    const [error, fail] = useState('')
    const [busy, wait] = useState(false)
    const sending = useRef(false)
    const dirty = !!value
    React.useEffect(() => (dirty || busy ? guardBrowserExit() : undefined), [dirty, busy])
    const limit = callLimit(value)
    const cap = options.data?.callsADayCap
    const reset = review === null
    function cancel() {
        ask(undefined)
        fail('')
    }
    function leave() {
        if (sending.current) return
        if (review !== undefined) cancel()
        else if (discarding) warn(false)
        else if (dirty) warn(true)
        else close()
    }
    React.useImperativeHandle(guard, () => leave)
    async function save() {
        if (sending.current || review === undefined) return
        sending.current = true
        wait(true)
        fail('')
        try {
            await request('setRoutineCallLimit', { callsADay: review, confirmed: true })
            saved(
                reset
                    ? 'Space now uses the server limit.'
                    : `Space limit saved at ${review} calls a day per routine.`,
            )
        } catch {
            fail('Couldn’t save the space limit. Check your access and connection, then try again.')
        } finally {
            sending.current = false
            wait(false)
        }
    }
    if (review !== undefined) {
        return (
            <ConfirmationBody
                title={reset ? 'Use the server limit?' : 'Set the space limit?'}
                summary={[
                    reset
                        ? `Remove the daily limit set for ${space}.`
                        : `Allow up to ${review} calls a day per routine in ${space}.`,
                    'This affects all bots immediately. Lower routine limits still apply.',
                ].join('\n\n')}
                action={reset ? 'Reset space limit' : 'Save space limit'}
                busy={busy}
                error={error}
                cancel={cancel}
                confirm={save}
            />
        )
    }
    if (discarding) {
        return (
            <ConfirmationBody
                title="Discard this draft?"
                summary="The space limit hasn’t changed."
                action="Discard draft"
                danger
                busy={false}
                cancel={() => warn(false)}
                confirm={close}
            />
        )
    }
    return (
        <ScrollView contentContainerStyle={[s.page, c.settings?.page]} keyboardShouldPersistTaps="handled">
            <T kind="title">Daily call limit</T>
            <T>
                Limit how many calls each routine in {space} can accept per day. Counts reset at midnight UTC.
            </T>
            {options.notice}
            {options.data?.allowCalls === false ? (
                <T>Incoming calls are off on this server.</T>
            ) : (
                <>
                    {cap != null && <T kind="sub">Server limit — {cap} calls a day</T>}
                    <Field
                        label="Calls a day per routine"
                        keyboardType="number-pad"
                        value={value}
                        onChangeText={change}
                    />
                    {limit === undefined && <Problem text="Enter a positive whole number." />}
                    {cap != null && limit != null && limit > cap && (
                        <Problem text="Enter a number no higher than the server limit." />
                    )}
                    <View style={actions}>
                        <Button
                            title="Review space limit"
                            primary
                            disabled={
                                limit == null || (cap != null && limit > cap) || (!!bot && !options.data)
                            }
                            press={() => ask(limit)}
                        />
                        {!value && (
                            <Button
                                title="Use server limit"
                                disabled={!!bot && !options.data}
                                press={() => ask(null)}
                            />
                        )}
                    </View>
                </>
            )}
            <Button title="Cancel edit" press={leave} />
        </ScrollView>
    )
}
