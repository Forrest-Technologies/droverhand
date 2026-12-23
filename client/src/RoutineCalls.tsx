import { Inspector } from './ScreenNavigation'
import React, { useEffect, useState } from 'react'
import { SafeAreaView, View } from 'react-native'
import type { BotRoutine, RoutineDelivery, RoutineDeliveryCursor, RoutineDeliveryPage } from './botRoutines'
import type { Request } from './client'
import { actions, type Review } from './AutomationControls'
import { copyText } from './bridge'
import { ApiError } from './http'
import { callUsage, deliveryOutcome } from './routineCallDetails'
import { deviceZone, localTime } from './routineSchedule'
import { RunDetail } from './Runs'
import { useTheme } from './theme'
import { Button, Problem, SettingSwitch, T, s } from './ui'

type Props = {
    routine: BotRoutine
    request: Request
    review: (change: Review) => void
    creator: boolean
    disabled: boolean
}

export default function RoutineCalls({ routine, request, review, creator, disabled }: Props) {
    const c = useTheme()
    const [open, expand] = useState(false)
    const usage = callUsage(routine)
    const accepting = routine.acceptingCalls
    function change(acceptingCalls: boolean) {
        const action = acceptingCalls ? 'Resume calls' : 'Stop calls'
        review({
            title: action + '?',
            summary:
                routine.prompt +
                '\n\n' +
                (acceptingCalls
                    ? 'New calls can start runs when this routine and its bot are on.'
                    : 'New calls will be refused. The address, secret and delivery log stay in place.'),
            action,
            save: async () => {
                await request('setRoutineAcceptingCalls', {
                    bot: routine.botId,
                    routineId: routine.id,
                    acceptingCalls,
                    confirmed: true,
                })
                return acceptingCalls ? 'Calls resumed.' : 'Calls stopped.'
            },
        })
    }
    return (
        <View style={[s.panel, { backgroundColor: c.panel }]}>
            <View style={s.row}>
                <View style={[s.fill, s.group]}>
                    <T kind="name">Accept calls</T>
                    {accepting === false && (
                        <T color={c.warning}>
                            {creator ? 'Stopped' : 'Stopped. Only the creator can resume calls.'}
                        </T>
                    )}
                    {usage && <T kind="sub">{usage.label}</T>}
                </View>
                {accepting != null && (
                    <SettingSwitch
                        accessibilityLabel="Accept calls"
                        value={accepting}
                        disabled={disabled || (!accepting && !creator)}
                        onValueChange={change}
                    />
                )}
            </View>
            {usage?.reached && (
                <T color={c.warning}>
                    {accepting
                        ? 'Daily limit reached. Calls are ignored until midnight UTC.'
                        : 'Daily limit reached. The count resets at midnight UTC.'}
                </T>
            )}
            <Button
                title="Delivery log"
                expanded={open}
                press={() => expand(!open)}
                style={[s.row, { backgroundColor: c.card }]}
            >
                <View style={s.fill}>
                    <T kind="name">Delivery log</T>
                </View>
                <T kind="sub">{open ? 'Hide' : 'Show'}</T>
            </Button>
            {open && <DeliveryLog request={request} bot={routine.botId} routineId={routine.id} />}
        </View>
    )
}

type LogProps = { request: Request; bot: string; routineId: string }
type Page = RoutineDeliveryPage & { cursors: RoutineDeliveryCursor[] }

function DeliveryLog({ request, bot, routineId }: LogProps) {
    const c = useTheme()
    const [page, show] = useState<Page>()
    const [target, load] = useState<RoutineDeliveryCursor[]>([])
    const [loading, wait] = useState(true)
    const [error, fail] = useState('')
    const [run, inspect] = useState<string>()
    useEffect(() => {
        let current = true
        const after = target.at(-1)
        wait(true)
        fail('')
        request<RoutineDeliveryPage>('routineDeliveries', { bot, routineId, ...(after && { after }) })
            .then((result) => {
                if (!current) return
                if (result.next && target.some((cursor) => cursor.id === result.next?.id)) {
                    throw new Error('Repeated delivery page.')
                }
                show({ ...result, cursors: target })
            })
            .catch((e) => {
                if (!current) return
                if (e instanceof ApiError && [403, 404].includes(e.status)) {
                    show(undefined)
                    fail('Delivery log unavailable. Check your access or reload the routine.')
                } else {
                    fail('Couldn’t load the delivery log. Check your connection and try again.')
                }
            })
            .finally(() => {
                if (current) wait(false)
            })
        return () => {
            current = false
        }
    }, [request, bot, routineId, target])
    const days = page?.retentionDays === 1 ? '1 day' : page?.retentionDays + ' days'
    const zone = deviceZone()
    return (
        <View style={s.group}>
            {page && (
                <View style={s.row}>
                    <View style={s.fill}>
                        <T kind="sub">Kept for {days}.</T>
                    </View>
                    <Button
                        title="Refresh the delivery log"
                        icon="↻"
                        disabled={loading}
                        press={() => load([])}
                    />
                </View>
            )}
            {loading && (
                <View accessibilityLiveRegion="polite">
                    <T kind="sub">Loading the delivery log.</T>
                </View>
            )}
            {!!error && <Problem text={error} retry={() => load([...target])} />}
            {page && !page.deliveries.length && (
                <T>
                    {page.cursors.length
                        ? 'No older calls.'
                        : page.retentionDays === 1
                          ? 'No calls in the last day.'
                          : `No calls in the last ${days}.`}
                </T>
            )}
            {page && (!!page.next || !!page.cursors.length) && (
                <View style={actions}>
                    {!!page.cursors.length && (
                        <Button
                            title="Newer calls"
                            disabled={loading}
                            press={() => load(page.cursors.slice(0, -1))}
                        />
                    )}
                    {page.next && (
                        <Button
                            title="Older calls"
                            disabled={loading}
                            press={() => page.next && load([...page.cursors, page.next])}
                        />
                    )}
                </View>
            )}
            {page?.deliveries.map((row) => (
                <Delivery key={row.id} row={row} zone={zone} inspect={inspect} />
            ))}
            {run && (
                <Inspector visible accessibilityLabel="Run details" onRequestClose={() => inspect(undefined)}>
                    <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                        <RunDetail id={run} request={request} close={() => inspect(undefined)} />
                    </SafeAreaView>
                </Inspector>
            )}
        </View>
    )
}

function Delivery({
    row,
    zone,
    inspect,
}: {
    row: RoutineDelivery
    zone: string
    inspect: (id: string) => void
}) {
    const c = useTheme()
    const [more, expand] = useState(false)
    const [copied, report] = useState<boolean>()
    const time = localTime(row.receivedAt, zone)
    const { outcome, runId, deliveryId } = row
    async function copy() {
        if (!deliveryId) return
        try {
            await copyText(deliveryId)
            report(true)
        } catch {
            report(false)
        }
    }
    return (
        <View
            style={[
                s.group,
                { borderTopWidth: s.bar.borderBottomWidth, borderTopColor: c.line, paddingTop: s.group.gap },
            ]}
        >
            <View style={s.row}>
                <View style={s.fill}>
                    <T kind="name" color={outcome === 'refused' ? c.error : undefined}>
                        {deliveryOutcome(outcome, runId)}
                    </T>
                    <T kind="sub">
                        {time} — {row.bodyBytes} {row.bodyBytes === 1 ? 'byte' : 'bytes'}
                    </T>
                </View>
                {!!deliveryId && (
                    <Button
                        title={'More for the call at ' + time}
                        icon="…"
                        expanded={more}
                        press={() => expand(!more)}
                    />
                )}
            </View>
            {!!row.eventKind && (
                <T kind="mono" one select>
                    {row.eventKind}
                </T>
            )}
            {!!row.reason && <T select>{row.reason}</T>}
            {row.repeatCount > 0 && (
                <T kind="sub">
                    Repeated {row.repeatCount} {row.repeatCount === 1 ? 'time' : 'times'}
                    {row.lastRepeatedAt ? ', most recently ' + localTime(row.lastRepeatedAt, zone) : ''}
                </T>
            )}
            {more && deliveryId && (
                <>
                    <T kind="mono" select one={copied !== false}>
                        {deliveryId}
                    </T>
                    <Button title="Copy delivery ID" press={copy} />
                    {copied != null && (
                        <T kind="sub">
                            {copied
                                ? 'Delivery ID copied.'
                                : 'Select the delivery ID above and copy it manually.'}
                        </T>
                    )}
                </>
            )}
            {outcome === 'started' && runId && <Button title="Open run" press={() => inspect(runId)} />}
        </View>
    )
}
