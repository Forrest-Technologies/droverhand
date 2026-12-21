import React, { useEffect, useState } from 'react'
import { View } from 'react-native'
import type { BotRoutine, RoutineCheck, RoutineOptions, TimeZoneChoice } from './botRoutines'
import type { Request } from './client'
import { useOptions } from './EditorChoices'
import { actions, type EditorProps, Field, options, Pick, useDraftExit } from './AutomationControls'
import {
    cronFor,
    days,
    frequencies,
    localTime,
    readSchedule,
    replies,
    scheduleWords,
} from './routineSchedule'
import {
    calledHint,
    callsOff,
    changeDraft,
    draftDirty,
    draftProblem,
    maxPromptLength,
    saveArgs,
    startCreate,
    startEdit,
    starts,
    startsLabel,
    type RoutineActor,
} from './routineDraft'
import { callLimit } from './routineCallDetails'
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

export default function RoutineEditor(
    props: EditorProps & {
        item?: BotRoutine
        actor: RoutineActor
        settings: ReturnType<typeof useOptions<RoutineOptions>>
        reveal: (saved: BotRoutine) => string
    },
) {
    const { item, review, request, bot, actor, settings } = props
    const [draft, update] = useState(() => (item ? startEdit(item, actor) : startCreate(actor)))
    const { prompt, threadMode: reply, trigger } = draft.fields
    const call = trigger === 'call'
    const zones = useOptions<TimeZoneChoice[]>(request, 'timeZones', call ? null : {})
    const [schedule, set] = useState(() => readSchedule(item?.cron))
    const [zone, changeZone] = useState(draft.fields.timeZone)
    const cron = cronFor(schedule)
    const timeZone = zone.trim()
    const check = useScheduleCheck(request, bot, item, call ? '' : cron, timeZone)
    const [limit, changeLimit] = useState(String(item?.maxCallsPerDay ?? ''))
    const maximum = callLimit(limit)
    const current = call
        ? changeDraft(draft, {
              maxCallsPerDay: maximum,
              clearMaxCallsPerDay: maximum === null && item?.maxCallsPerDay != null ? true : undefined,
          })
        : changeDraft(draft, { cron, timeZone })
    const changed =
        draftDirty(call ? current : draft) ||
        (!call &&
            (zone !== draft.baseline.timeZone ||
                JSON.stringify(schedule) !== JSON.stringify(readSchedule(item?.cron))))
    const problem =
        call && maximum === undefined
            ? 'Enter a positive whole number or leave the field empty.'
            : draftProblem(current, settings.data)
    const exit = useDraftExit(props, changed)
    const { frequency } = schedule
    const when = call
        ? maximum == null
            ? 'Incoming calls use the space limit.'
            : `Incoming calls are limited to ${maximum} a day or the space limit, whichever is lower.`
        : scheduleWords(cron, timeZone)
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
                const saved = await request<BotRoutine>(
                    item ? 'updateRoutine' : 'createRoutine',
                    saveArgs(current, bot, settings.data),
                )
                props.select(saved.id)
                if (call && !item) return props.reveal(saved)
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
                maxLength={maxPromptLength}
                onChangeText={(prompt) => update(changeDraft(draft, { prompt }))}
            />
            {!item &&
                reply !== 'daily_review' &&
                (settings.data?.allowCalls ? (
                    <Pick
                        title={startsLabel}
                        items={[...starts]}
                        value={trigger}
                        choose={(value) =>
                            update(changeDraft(draft, { trigger: value === 'call' ? 'call' : 'time' }))
                        }
                    />
                ) : settings.data ? (
                    <T kind="sub">{callsOff}</T>
                ) : (
                    settings.notice
                ))}
            {call ? (
                <>
                    <T>
                        {item ? 'Incoming calls keep their current address and filters.' : calledHint}
                    </T>
                    <Field
                        label="Calls a day"
                        value={limit}
                        keyboardType="number-pad"
                        placeholder="Use space limit"
                        onChangeText={changeLimit}
                    />
                    <T kind="sub">Leave empty to use the space limit. A lower space limit still applies.</T>
                    {!!problem && !!prompt.trim() && <Problem text={problem} />}
                    {settings.data?.callsADayCap != null && (
                        <T kind="sub">Server limit — {settings.data.callsADayCap} calls a day</T>
                    )}
                </>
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
            <Pick
                title="Where to reply"
                value={reply}
                items={options(replies).filter(
                    (row) => !call || row.value !== 'daily_review' || reply === 'daily_review',
                )}
                choose={(threadMode) => update(changeDraft(draft, { threadMode }))}
            />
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
                    disabled={!changed || !!problem || (call ? !settings.data?.allowCalls : !check.valid)}
                    press={save}
                />
                <Button title="Cancel edit" press={exit.close} />
            </View>
            {exit.prompt}
        </>
    )
}
