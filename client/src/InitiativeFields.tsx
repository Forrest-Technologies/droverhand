import React, { useState } from 'react'
import { View } from 'react-native'
import { actions, Field, Pick } from './AutomationControls'
import { useOptions } from './EditorChoices'
import type { BotInitiative, InitiativeLevel, InitiativeSource } from './botInitiative'
import type { TimeZoneChoice } from './botRoutines'
import type { Request } from './client'
import { lists, type EntryDraft, type SettingsDraft } from './initiativeDraft'
import { deviceZone } from './routineSchedule'
import { useTheme } from './theme'
import { Button, SettingSwitch, T, s } from './ui'

export const levels: Record<InitiativeLevel, string> = {
    off: 'Off',
    suggest: 'Suggest',
    draft: 'Draft',
    act: 'Act',
}
const levelDetail = {
    off: 'Stop planning and reaching out on your behalf.',
    suggest: 'Read, update the plan and suggest next steps.',
    draft: 'Prepare drafts. Connected tools can still act within their grants.',
    act: 'Take action on your behalf within your lead’s permissions and rules.',
}
const sources: Record<InitiativeSource, string> = {
    change_feeds: 'Change feeds',
    conversations: 'Conversations',
    notes: 'Notes',
    tool_reads: 'Tool reads',
}
const kinds = { headsUp: 'Heads-up messages', morningBrief: 'Morning brief', readyDraft: 'Ready drafts' }

function Select<T extends string>({
    title,
    labels,
    value,
    choose,
}: {
    title: string
    labels: Record<T, string>
    value: T
    choose: (choice: T) => void
}) {
    const c = useTheme()
    return (
        <View style={s.group}>
            <T kind="name">{title}</T>
            <View style={actions}>
                {(Object.keys(labels) as T[]).map(key => (
                    <Button
                        key={key}
                        title={title + ', ' + labels[key]}
                        active={key === value}
                        style={{ backgroundColor: key === value ? c.over : c.panel }}
                        press={() => choose(key)}
                    >
                        <T kind="name" color={key === value ? c.live : c.sub}>
                            {key === value ? '✓ ' : ''}
                            {labels[key]}
                        </T>
                    </Button>
                ))}
            </View>
        </View>
    )
}

function Toggle({
    label,
    value,
    change,
    identifier,
}: {
    label: string
    value: boolean
    change: (next: boolean) => void
    identifier?: string
}) {
    return (
        <View style={s.row}>
            <View style={s.fill}>
                <T>{label}</T>
                {!!identifier && (
                    <T one kind="mono">
                        {identifier}
                    </T>
                )}
            </View>
            <SettingSwitch
                accessibilityLabel={identifier ? label + ', ' + identifier : label}
                value={value}
                onValueChange={change}
            />
        </View>
    )
}

function toggle<T>(items: T[], item: T) {
    return items.includes(item) ? items.filter(value => value !== item) : [...items, item]
}

export function SettingsFields({
    saved,
    draft,
    update,
    request,
}: {
    saved: BotInitiative
    draft: SettingsDraft
    update: (change: Partial<SettingsDraft>) => void
    request: Request
}) {
    const c = useTheme()
    const zones = useOptions<TimeZoneChoice[]>(request, 'timeZones', {})
    const [device] = useState(deviceZone)
    const hours = draft.quietHours
    const card = [s.panel, { backgroundColor: c.panel }]
    return (
        <>
            <Select
                title="Initiative level"
                labels={levels}
                value={draft.level}
                choose={level => update({ level })}
            />
            <T>{levelDetail[draft.level]}</T>
            {draft.level === 'act' && (
                <Select
                    title="After reading untrusted content"
                    labels={{ ask: 'Ask first', allow: 'Allow actions' }}
                    value={draft.actAfterUntrusted}
                    choose={actAfterUntrusted => update({ actAfterUntrusted })}
                />
            )}
            <Select
                title="Daily limit"
                labels={{ none: 'No limit', cost: 'Cost', tokens: 'Tokens' }}
                value={draft.unit}
                choose={unit => {
                    if (unit !== draft.unit) update({ unit, amount: '' })
                }}
            />
            <T kind="sub">This covers background work only. Chats and routines don’t count.</T>
            {draft.unit !== 'none' && (
                <Field
                    label={draft.unit === 'cost' ? 'Daily cost in USD' : 'Tokens per day'}
                    keyboardType={draft.unit === 'cost' ? 'decimal-pad' : 'number-pad'}
                    value={draft.amount}
                    onChangeText={amount => update({ amount })}
                />
            )}
            <View style={card}>
                <T kind="chatName">Quiet hours</T>
                <T kind="sub">Hold push notifications during this time. Use a 24-hour clock.</T>
                <View style={s.row}>
                    <View style={s.fill}>
                        <Field
                            label="Start"
                            value={hours.start}
                            onChangeText={start => update({ quietHours: { ...hours, start } })}
                        />
                    </View>
                    <View style={s.fill}>
                        <Field
                            label="End"
                            value={hours.end}
                            onChangeText={end => update({ quietHours: { ...hours, end } })}
                        />
                    </View>
                </View>
                {zones.data?.length ? (
                    <Pick
                        title="Time zone"
                        value={hours.timeZone}
                        items={zones.data.map(({ id }) => ({ value: id, label: id }))}
                        choose={timeZone => update({ quietHours: { ...hours, timeZone } })}
                    />
                ) : (
                    <>
                        {zones.loading ? (
                            zones.notice
                        ) : (
                            <T kind="sub">Time zones unavailable. Enter a zone by name.</T>
                        )}
                        <Field
                            label="Time zone"
                            autoCapitalize="none"
                            autoCorrect={false}
                            value={hours.timeZone}
                            onChangeText={timeZone => update({ quietHours: { ...hours, timeZone } })}
                        />
                    </>
                )}
                {device !== hours.timeZone && (
                    <Button
                        title={'Use this device’s time zone (' + device + ')'}
                        press={() => update({ quietHours: { ...hours, timeZone: device } })}
                    />
                )}
                <Toggle
                    label={kinds.morningBrief}
                    value={draft.kinds.morningBrief}
                    change={morningBrief => update({ kinds: { ...draft.kinds, morningBrief } })}
                />
                {draft.kinds.morningBrief && (
                    <Field
                        label="Weekday brief time"
                        value={draft.briefTime}
                        onChangeText={briefTime => update({ briefTime })}
                    />
                )}
            </View>
            <View style={card}>
                <T kind="chatName">What your lead can read</T>
                {(Object.keys(sources) as InitiativeSource[]).map(key => (
                    <Toggle
                        key={key}
                        label={sources[key]}
                        value={draft.sources.includes(key)}
                        change={() => update({ sources: toggle(draft.sources, key) })}
                    />
                ))}
                {!!saved.changeFeeds.length && <T kind="name">Feeds to keep</T>}
                {saved.changeFeeds.map(feed => (
                    <Toggle
                        key={feed.toolId}
                        label={feed.name || feed.connection || 'Change feed'}
                        identifier={feed.toolId}
                        value={draft.changeFeeds.includes(feed.toolId)}
                        change={() => update({ changeFeeds: toggle(draft.changeFeeds, feed.toolId) })}
                    />
                ))}
            </View>
            <View style={card}>
                <T kind="chatName">Other messages</T>
                {(['headsUp', 'readyDraft'] as const).map(key => (
                    <Toggle
                        key={key}
                        label={kinds[key]}
                        value={draft.kinds[key]}
                        change={value => update({ kinds: { ...draft.kinds, [key]: value } })}
                    />
                ))}
                <Field
                    multiline
                    label="Muted topics, one per line"
                    value={draft.topics}
                    onChangeText={topics => update({ topics })}
                />
            </View>
            <Select
                title="Proposed memory changes"
                labels={{ review: 'Review first', auto: 'Apply automatically' }}
                value={draft.dreamApply}
                choose={dreamApply => update({ dreamApply })}
            />
            <T kind="sub">{hours.start === hours.end
                ? 'Set quiet hours to let the bot tidy its notes and plan at night.'
                : 'Once a night, after quiet hours start, the bot tidies its notes and plan if something changed. You can undo it for 7 days.'}</T>
        </>
    )
}

export function EntryFields({
    draft,
    update,
}: {
    draft: EntryDraft
    update: (change: Partial<EntryDraft>) => void
}) {
    return (
        <>
            <Field label="Plan entry" multiline value={draft.text} onChangeText={text => update({ text })} />
            <Select title="List" labels={lists} value={draft.list} choose={list => update({ list })} />
            <Field
                label="Due date and time (optional)"
                placeholder="YYYY-MM-DD HH:MM"
                value={draft.due}
                onChangeText={due => update({ due })}
            />
            <T kind="sub">Use local time in {deviceZone()}. Clear the field to remove the due date.</T>
        </>
    )
}
