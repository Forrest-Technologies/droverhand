import React, { useEffect, useState } from 'react'
import { View } from 'react-native'
import type { BotRoutine, RoutineCheck, TimeZoneChoice } from './botRoutines'
import type { Request } from './client'
import { useOptions } from './EditorChoices'
import { actions, type EditorProps, Field, options, Pick, useDraftExit } from './AutomationControls'
import {
    cronFor,
    days,
    deviceZone,
    frequencies,
    localTime,
    readSchedule,
    replies,
    scheduleWords,
} from './routineSchedule'
import { Button, Problem, T, s } from './ui'

function useScheduleCheck(
    request: Request,
    bot: string,
    item: BotRoutine | undefined,
    cron: string,
    timeZone: string,
) {
    const [attempt, retry] = useState(0)
    const [answer, receive] = useState<{ key: string; result?: RoutineCheck }>()
    const key =
        cron && timeZone && item?.trigger !== 'call'
            ? JSON.stringify({
                  bot,
                  cron,
                  timeZone,
                  enabled: item?.enabled ?? false,
                  routine: item?.id,
              })
            : ''
    useEffect(() => {
        receive(undefined)
        if (!key) return
        let current = true
        const timer = setTimeout(() => {
            request<RoutineCheck>('checkRoutine', JSON.parse(key)).then(
                (result) => {
                    if (current) receive({ key, result })
                },
                () => {
                    if (current) receive({ key })
                },
            )
        }, 300)
        return () => {
            current = false
            clearTimeout(timer)
        }
    }, [request, key, attempt])
    const checked = answer?.key === key ? answer : undefined
    const result = checked?.result
    const next = result?.next[0]
    const notice = !key ? (
        <T>Finish choosing the schedule and time zone.</T>
    ) : !checked ? (
        <T kind="sub">Checking the schedule…</T>
    ) : !result ? (
        <Problem
            text="Couldn’t check this schedule."
            retry={() => {
                receive(undefined)
                retry((n) => n + 1)
            }}
        />
    ) : result.problem ? (
        <Problem text={result.problem} />
    ) : next ? (
        <T kind="sub">Next occurrence — {localTime(next, timeZone)}</T>
    ) : null
    return { valid: !!result && !result.problem, notice }
}

function zoneLabel({ id, offsetMinutes }: TimeZoneChoice) {
    const minutes = Math.abs(offsetMinutes)
    return (
        id +
        ' (UTC' +
        (offsetMinutes < 0 ? '−' : '+') +
        Math.floor(minutes / 60) +
        ':' +
        String(minutes % 60).padStart(2, '0') +
        ')'
    )
}

export default function RoutineEditor(props: EditorProps & { item?: BotRoutine }) {
    const { item, review, request, bot } = props
    const call = item?.trigger === 'call'
    const zones = useOptions<TimeZoneChoice[]>(request, 'timeZones', call ? null : {})
    const [schedule, set] = useState(() => readSchedule(item?.cron))
    const [initialZone] = useState(() => item?.timeZone ?? deviceZone())
    const [zone, changeZone] = useState(initialZone)
    const [prompt, write] = useState(item?.prompt ?? '')
    const [reply, chooseReply] = useState(item?.threadMode ?? 'same_thread')
    const cron = cronFor(schedule)
    const timeZone = zone.trim()
    const check = useScheduleCheck(request, bot, item, cron, timeZone)
    const changed =
        prompt !== (item?.prompt ?? '') ||
        reply !== (item?.threadMode ?? 'same_thread') ||
        (!call &&
            (zone !== initialZone || JSON.stringify(schedule) !== JSON.stringify(readSchedule(item?.cron))))
    const exit = useDraftExit(props, changed)
    const { frequency } = schedule
    const when = call ? 'Incoming call' : scheduleWords(cron, timeZone)
    const enabled = item?.enabled ?? false
    function save() {
        review({
            title: item ? 'Save routine changes?' : 'Create this routine?',
            summary: [
                prompt,
                when,
                replies[reply],
                enabled
                    ? 'Changes take effect immediately.'
                    : 'This routine will be off. You can run it once before turning it on.',
            ].join('\n\n'),
            action: item ? 'Save routine' : 'Create routine',
            save: async () => {
                const { id } = await request<BotRoutine>(item ? 'updateRoutine' : 'createRoutine', {
                    bot,
                    prompt,
                    threadMode: reply,
                    enabled,
                    ...(item && { routine: item.id, reviewed: item }),
                    ...(call ? { trigger: 'call' } : { trigger: 'time', cron, timeZone }),
                })
                props.select(id)
                return item ? 'Routine saved.' : 'Routine created. It’s off until you turn it on.'
            },
        })
    }
    return (
        <>
            <T kind="chatName">
                {item ? 'Edit routine for ' : 'New routine for '}
                {props.name}
            </T>
            <Field
                label="What should the bot do?"
                multiline
                numberOfLines={3}
                value={prompt}
                maxLength={8000}
                onChangeText={write}
            />
            {call ? (
                <T>Incoming calls keep their current address, filters and limits.</T>
            ) : (
                <>
                    <Pick
                        title="When"
                        items={options(frequencies)}
                        value={frequency}
                        choose={(frequency) =>
                            set({
                                ...schedule,
                                frequency,
                                custom: frequency === 'custom' && cron ? cron : schedule.custom,
                            })
                        }
                    />
                    {frequency === 'days' && (
                        <View style={s.group}>
                            <T kind="name">Days of the week</T>
                            <View style={actions}>
                                {days.map((label, i) => {
                                    const id = String(i)
                                    const chosen = schedule.days.includes(id)
                                    return (
                                        <Button
                                            key={id}
                                            title={label}
                                            active={chosen}
                                            press={() =>
                                                set({
                                                    ...schedule,
                                                    days: chosen
                                                        ? schedule.days.filter((d) => d !== id)
                                                        : [...schedule.days, id].sort(),
                                                })
                                            }
                                        >
                                            <T>
                                                {chosen ? '✓ ' : ''}
                                                {label}
                                            </T>
                                        </Button>
                                    )
                                })}
                            </View>
                        </View>
                    )}
                    {frequency === 'monthly' && (
                        <Field
                            label="Day of month (1–31)"
                            value={schedule.monthDay}
                            keyboardType="number-pad"
                            onChangeText={(monthDay) => set({ ...schedule, monthDay })}
                        />
                    )}
                    {frequency === 'custom' ? (
                        <>
                            <Field
                                label="Cron expression"
                                value={schedule.custom}
                                maxLength={100}
                                autoCapitalize="none"
                                onChangeText={(custom) => set({ ...schedule, custom })}
                            />
                            <T kind="sub">Minute, hour, day of month, month, day of week</T>
                        </>
                    ) : frequency === 'hours' ? (
                        <Field
                            label="Hours between runs (1–23, resets at midnight)"
                            value={schedule.interval}
                            keyboardType="number-pad"
                            onChangeText={(interval) => set({ ...schedule, interval })}
                        />
                    ) : (
                        <Field
                            label="Time (24-hour, HH:mm)"
                            value={schedule.time}
                            autoCorrect={false}
                            onChangeText={(time) => set({ ...schedule, time })}
                        />
                    )}
                    {zones.data?.length ? (
                        <Pick
                            title="Time zone"
                            value={zone}
                            choose={changeZone}
                            items={zones.data.map((row) => ({ value: row.id, label: zoneLabel(row) }))}
                        />
                    ) : zones.loading ? (
                        zones.notice
                    ) : (
                        <>
                            <T kind="sub">The zone list is unavailable. Enter an IANA time zone.</T>
                            <Field
                                label="Time zone"
                                value={zone}
                                autoCapitalize="none"
                                autoCorrect={false}
                                onChangeText={changeZone}
                            />
                        </>
                    )}
                    <View accessibilityLiveRegion="polite" style={s.group}>
                        {!!cron && !!timeZone && <T>{when}</T>}
                        {check.notice}
                    </View>
                </>
            )}
            <Pick title="Where to reply" value={reply} items={options(replies)} choose={chooseReply} />
            {reply === 'daily_review' && (
                <T kind="sub">
                    Reviews recent private chats and opens a conversation for suggestions or failures.
                </T>
            )}
            {!item && <T kind="sub">New routines start off. Run once to see the result first.</T>}
            <View style={actions}>
                <Button
                    title="Review routine"
                    primary
                    disabled={!changed || !prompt.trim() || (!call && !check.valid)}
                    press={save}
                />
                <Button title="Cancel edit" press={exit.close} />
            </View>
            {exit.prompt}
        </>
    )
}
