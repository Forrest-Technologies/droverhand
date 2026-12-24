import { ScreenModal, useSettings } from './ScreenNavigation'
import React, { useEffect, useRef, useState } from 'react'
import { SafeAreaView, ScrollView, View } from 'react-native'
import { actions, ConfirmationBody } from './AutomationControls'
import type { BotRoutine, RoutinePage } from './botRoutines'
import type { Bot, Request } from './client'
import { useOptions } from './EditorChoices'
import { ApiError } from './http'
import { deviceZone, localTime, scheduleWords } from './routineSchedule'
import SpaceCallLimit from './SpaceCallLimit'
import { routineGroups } from './routineGroups'
import { useTheme } from './theme'
import { Button, Icon, Problem, Row, T, s } from './ui'

type Props = {
    space: string
    manage: boolean
    request: Request
    bots: Bot[]
    open: (bot?: Bot, routine?: string) => void
}

export default function SpaceRoutines(props: Props) {
    const { panel, choose: selectPanel } = useSettings()
    const [mine, choose] = useState(!props.manage)
    const own = mine || !props.manage
    return (
        <>
            <Row title="Routines" detail={props.space} press={() => selectPanel('routines')} />
            {panel === 'routines' && (
                <Panel key={String(own)} {...props} mine={own} choose={choose} close={() => selectPanel()} />
            )}
        </>
    )
}

function Panel({
    space,
    bots,
    request,
    manage,
    mine,
    open,
    close,
    choose,
}: Props & {
    mine: boolean
    close: () => void
    choose: (mine: boolean) => void
}) {
    const c = useTheme()
    const zone = deviceZone()
    const [rows, list] = useState<BotRoutine[]>([])
    // Opening Settings can interrupt the initial crew load before the routine links have names.
    const missingCrew = useOptions<Bot[]>(request, 'bots', manage && rows.length && !bots.length ? {} : null)
    const crew = missingCrew.data ?? bots
    const [attempt, retry] = useState(0)
    const [loading, load] = useState(true)
    const [error, fail] = useState('')
    const [message, report] = useState('')
    const [expanded, expand] = useState(false)
    const [limit, editLimit] = useState(false)
    const guard = useRef<(() => void) | null>(null)
    const [review, ask] = useState<BotRoutine>()
    const [busy, wait] = useState(false)
    const sending = useRef(false)
    const cursors = useRef(new Set<string>())
    const after = useRef<string | null>(null)

    useEffect(() => {
        let current = true
        async function read() {
            if (mine) {
                const items = await request<BotRoutine[]>('myRoutines')
                if (current) list(items)
            } else {
                do {
                    const { schedules, next } = await request<RoutinePage>('spaceRoutines', {
                        after: after.current,
                    })
                    if (!current) return
                    if (next && cursors.current.has(next)) throw new Error('Repeated routine page.')
                    if (next) cursors.current.add(next)
                    after.current = next
                    list(previous => [...previous, ...schedules])
                } while (after.current)
            }
            if (current) load(false)
        }
        read().catch(e => {
            if (!current) return
            load(false)
            fail(
                e instanceof ApiError && e.status === 403
                    ? 'You can’t read these routines. Check your space access.'
                    : 'Couldn’t load ' +
                          (after.current ? 'more routines.' : 'routines.') +
                          ' Check your connection.',
            )
        })
        return () => {
            current = false
        }
    }, [request, mine, attempt])

    function refresh(reset: boolean) {
        if (reset) {
            list([])
            after.current = null
            cursors.current.clear()
            expand(false)
        }
        load(true)
        fail('')
        report('')
        retry(n => n + 1)
    }
    function back() {
        if (sending.current) return
        if (guard.current) guard.current()
        else if (review) ask(undefined)
        else close()
    }
    async function turnOff() {
        if (!review || sending.current) return
        sending.current = true
        wait(true)
        try {
            const saved = await request<BotRoutine>('turnOffMyRoutine', {
                routine: review.id,
                reviewed: review,
            })
            if (saved.id !== review.id || saved.enabled) throw new Error('Routine status unavailable.')
            list(rows.map(row => (row.id === saved.id ? saved : row)))
            report('Routine turned off.')
        } catch (e) {
            report('')
            fail(
                e instanceof ApiError && [404, 409].includes(e.status)
                    ? 'The routine changed. Reload to review your routines.'
                    : 'Couldn’t confirm the change. Reload to check before trying again.',
            )
        } finally {
            sending.current = false
            wait(false)
            ask(undefined)
        }
    }

    const { groups, off } = routineGroups(rows, zone)
    const ready = !loading && !error
    const heading = 'Turn off this routine?'
    const describe = (item: BotRoutine) =>
        item.trigger === 'call' ? 'Starts on an incoming call' : scheduleWords(item.cron, item.timeZone)
    const owner = (item: BotRoutine) => crew.find(bot => bot.id === item.botId)
    function row(item: BotRoutine) {
        const bot = owner(item)
        const next = item.enabled && item.trigger !== 'call' ? item.nextRunAt : null
        const body = (
            <View style={s.group}>
                {bot ? (
                    <T kind="name">{bot.name}</T>
                ) : (
                    <T one kind="mono">
                        {item.botId}
                    </T>
                )}
                <T lines={manage && bot ? 2 : undefined}>{item.prompt}</T>
                {bot?.status === 'paused' && <T kind="sub">Bot paused</T>}
                {next && bot?.status !== 'paused' && <T color={c.live}>Next run {localTime(next, zone)}</T>}
                {(item.trigger !== 'call' || !item.enabled) && <T kind="sub">{describe(item)}</T>}
                {!!item.lastOutcome && <T kind="sub">Last result — {item.lastOutcome.replaceAll('_', ' ')}</T>}
            </View>
        )
        return (
            <View key={item.id} style={[s.panel, { backgroundColor: c.panel }]}>
                {manage && bot ? (
                    <Button
                        title={'Open ' + bot.name + ' routine, ' + item.prompt}
                        style={s.row}
                        press={() => open(bot, item.id)}
                    >
                        <View style={s.fill}>{body}</View>
                        <Icon name="Next" color={c.sub} />
                    </Button>
                ) : (
                    body
                )}
                {mine && item.enabled && ready && (
                    <Button title={'Turn off ' + item.prompt} press={() => ask(item)}>
                        <T kind="name" color={c.error}>
                            Turn off
                        </T>
                    </Button>
                )}
            </View>
        )
    }
    return (
        <ScreenModal
            visible
            accessibilityLabel={limit ? 'Daily call limit' : review ? heading : 'Routines'}
            onRequestClose={back}
            supportedOrientations={['portrait', 'landscape']}
        >
            <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                {manage && !mine && limit ? (
                    <SpaceCallLimit
                        space={space}
                        bot={crew[0]?.id ?? rows[0]?.botId}
                        guard={guard}
                        request={request}
                        close={() => editLimit(false)}
                        saved={message => {
                            editLimit(false)
                            refresh(true)
                            report(message)
                        }}
                    />
                ) : review ? (
                    <ConfirmationBody
                        title={heading}
                        action="Confirm turn off"
                        danger
                        busy={busy}
                        summary={[
                            owner(review)?.name,
                            review.prompt,
                            describe(review),
                            manage
                                ? 'You can turn it on again in the bot editor.'
                                : 'Only an owner or admin who created it can turn it on again.',
                        ]
                            .filter(Boolean)
                            .join('\n\n')}
                        confirm={turnOff}
                        cancel={back}
                    />
                ) : (
                    <>
                        <View
                            style={[
                                s.bar,
                                {
                                    borderColor: c.line,
                                    width: '100%',
                                    maxWidth: c.settings?.page.maxWidth ?? s.page.maxWidth,
                                    alignSelf: 'center',
                                },
                            ]}
                        >
                            <Button title="Close routines" icon="×" press={close} />
                            <View style={s.fill}>
                                <T kind="name">Routines</T>
                                <T one kind="sub">
                                    {space}
                                </T>
                            </View>
                            {ready && <Button title="Reload routines" icon="↻" press={() => refresh(true)} />}
                        </View>
                        <ScrollView contentContainerStyle={[s.page, c.settings?.page]}>
                            {manage && (
                                <View style={actions}>
                                    <Button title="All routines" active={!mine} press={() => choose(false)} />
                                    <Button title="Mine" active={mine} press={() => choose(true)} />
                                    {!mine && <Button title="Set space call limit" press={() => editLimit(true)} />}
                                </View>
                            )}
                            {mine && <T kind="sub">Only routines that run as you are shown here.</T>}
                            {!!message && (
                                <View accessibilityLiveRegion="polite">
                                    <T>{message}</T>
                                </View>
                            )}
                            {ready && !rows.length && (
                                <>
                                    <T>
                                        {mine
                                            ? 'No routines run as you.'
                                            : 'No bots in this space have routines yet.'}
                                    </T>
                                    {manage ? (
                                        <Button primary title="Choose a bot in Crew" press={() => open()} />
                                    ) : (
                                        <T kind="sub">Ask a space admin about scheduling work.</T>
                                    )}
                                </>
                            )}
                            {missingCrew.notice}
                            {[...groups].map(([day, items]) => (
                                <View key={day} style={s.group}>
                                    <T kind="chatName">{day}</T>
                                    {items.map(row)}
                                </View>
                            ))}
                            {loading && (
                                <T kind="sub">{rows.length ? 'Loading more routines…' : 'Loading routines…'}</T>
                            )}
                            {!!error && <Problem text={error} retry={() => refresh(!after.current)} />}
                            {ready && !!off.length && (
                                <>
                                    <Button
                                        active={expanded}
                                        title={
                                            (expanded ? 'Hide' : 'Show') + ' turned off (' + off.length + ')'
                                        }
                                        press={() => expand(!expanded)}
                                    />
                                    {expanded && off.map(row)}
                                </>
                            )}
                        </ScrollView>
                    </>
                )}
            </SafeAreaView>
        </ScreenModal>
    )
}
