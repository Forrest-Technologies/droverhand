import React, { useState } from 'react'
import { type Request, failure } from './client'
import type { BotRule, RuleCondition } from './botRules'
import type { BotRoutine } from './botRoutines'
import { Button, Problem, T } from './ui'
import { Choices, useOptions } from './EditorChoices'

type Item = BotRoutine | BotRule

function words(value: string) {
    return value.charAt(0).toUpperCase() + value.slice(1).replaceAll('_', ' ')
}

function describe(condition: RuleCondition) {
    const { kind, ...fields } = condition
    if (kind === 'tool_is' && fields.tools?.length) return 'Tool — ' + fields.tools.join(', ')
    if (kind === 'tool_kind' && fields.toolKinds?.length) return 'Tool type — ' + fields.toolKinds.join(', ')
    const details = Object.entries(fields)
        .filter(([, value]) => value != null)
        .map(
            ([key, value]) =>
                words(key.replace(/[A-Z]/g, (letter) => ' ' + letter.toLowerCase())) +
                ' — ' +
                (Array.isArray(value) ? value.join(', ') : String(value)),
        )
    return [words(kind), ...details].join('\n')
}

function state(item: Item) {
    return item.enabled && !('offHere' in item && item.offHere) ? 'On' : 'Off'
}

function detail(item: Item) {
    if ('trigger' in item)
        return item.trigger === 'call' ? 'Incoming call' : item.cron + ' in ' + item.timeZone
    return item.allBots
        ? item.locked
            ? 'Space rule, locked'
            : 'Space rule'
        : item.inherited
          ? 'Inherited from ' + item.botName
          : 'This bot'
}

export default function BotAutomation({
    request,
    bot,
    section,
    dirty,
    busy,
    lock,
}: {
    request: Request
    bot: string
    section: 'rules' | 'routines'
    dirty: boolean
    busy: boolean
    lock: (value: boolean) => void
}) {
    const { data, refresh, notice } = useOptions<Item[]>(request, section, { bot })
    const [selection, select] = useState('')
    const [reviewed, review] = useState<Item>()
    const [error, fail] = useState('')
    const item = data?.find((entry) => entry.id === selection)
    const canChange =
        item &&
        ('trigger' in item
            ? item.trigger === 'time' || item.enabled
            : item.allBots
              ? item.enabled && !item.locked
              : !item.inherited && !item.locked)
    const turnOn = item && state(item) === 'Off'
    const verb = turnOn ? 'Turn on' : 'Turn off'
    async function confirm() {
        if (!reviewed || !canChange || dirty || busy || reviewed !== item) return
        lock(true)
        try {
            if ('trigger' in reviewed)
                await request(turnOn ? 'updateRoutine' : 'disableRoutine', {
                    bot,
                    routine: reviewed.id,
                    enabled: turnOn,
                    reviewed,
                })
            else if (reviewed.allBots)
                await request('setSpaceRuleForBot', { bot, rule: reviewed.id, on: turnOn, reviewed })
            else await request('enableRule', { bot, rule: reviewed.id, enabled: turnOn, reviewed })
            refresh()
        } catch (e) {
            fail(failure(e))
        } finally {
            review(undefined)
            lock(false)
        }
    }
    if (!data) return notice
    if (!data.length) return <T>No {section} for this bot.</T>
    return (
        <>
            <Choices
                title={section === 'rules' ? 'Checks' : 'Scheduled and incoming work'}
                items={data.map((item) => ({
                    value: item.id,
                    label: 'trigger' in item ? item.prompt : item.name,
                    detail: state(item) + ' — ' + detail(item),
                }))}
                value={selection}
                disabled={busy}
                choose={(id) => {
                    select(id)
                    review(undefined)
                }}
            />
            {!!error && (
                <Problem
                    text={error}
                    retry={() => {
                        fail('')
                        refresh()
                    }}
                />
            )}
            {item && (
                <>
                    {'trigger' in item ? (
                        <>
                            <T select>{item.prompt}</T>
                            <T>{detail(item)}</T>
                            {!!item.nextRunAt && <T kind="sub">Next run — {item.nextRunAt}</T>}
                            {!!item.lastOutcome && <T kind="sub">Last result — {item.lastOutcome}</T>}
                        </>
                    ) : (
                        <>
                            <T kind="name">{item.name}</T>
                            <T>
                                {words(item.effect)} — {item.checkpoint.replaceAll('_', ' ')}
                            </T>
                            {!!item.conditions.length && (
                                <T select>{item.conditions.map(describe).join('\n\n')}</T>
                            )}
                            {!!item.notes?.length && <T kind="sub">{item.notes.join('\n')}</T>}
                        </>
                    )}
                    {canChange &&
                        !error &&
                        (dirty ? (
                            <T>Save or discard the bot draft before changing {section}.</T>
                        ) : reviewed === item ? (
                            <>
                                <T>This change takes effect immediately for this bot.</T>
                                <Button
                                    title={'Confirm ' + verb.toLowerCase()}
                                    primary
                                    disabled={busy}
                                    press={confirm}
                                />
                                <Button title="Cancel" disabled={busy} press={() => review(undefined)} />
                            </>
                        ) : (
                            <Button
                                title={verb + ' for this bot'}
                                disabled={busy}
                                press={() => review(item)}
                            />
                        ))}
                </>
            )}
        </>
    )
}
