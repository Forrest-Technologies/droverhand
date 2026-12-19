import type { Params } from '../../src/client'
import { ruleBodyOf, sentenceOf, type BotRule, type BotRuleBody } from '../../src/botRules'
import { writeOf, type BotRoutine } from '../../src/botRoutines'

export type Scenario = {
    empty?: boolean
    failAutomation?: boolean
    noModel?: boolean
    longContent?: boolean
    failCheck?: boolean
    noZones?: boolean
    calls?: 'off' | 'loading' | 'failure' | 'other' | 'signed' | 'noSecret'
    loadingAutomation?: boolean
}

export function automationSample(bot: string, scenario: Scenario) {
    let sequence = 0
    const next = () => '11111111-2222-4333-8444-' + String(++sequence).padStart(12, '0')
    let fail = scenario.failAutomation
    let check = scenario.failCheck
    let failOptions = scenario.calls === 'failure'
    const reveal = (row: BotRoutine) => scenario.calls === 'noSecret' ? row : {
        ...row, callSecret: 'sample-' + next(),
    }
    const base: BotRule = {
        id: next(),
        botId: null,
        name: 'Protect the guest list',
        enabled: true,
        botName: '',
        inherited: true,
        allBots: true,
        offHere: false,
        locked: true,
        notes: [],
        position: 0,
        effect: 'block',
        checkpoint: 'before_reply',
        conditions: [{ kind: 'text_contains', entries: ['guest list'] }],
    }
    let rules: BotRule[] = scenario.empty
        ? []
        : [
              base,
              {
                  ...base,
                  id: next(),
                  name: 'Check directions',
                  locked: false,
                  checkpoint: 'before_tool',
                  effect: 'ask',
                  conditions: [{ kind: 'tool_kind', toolKinds: ['write'] }],
              },
              ...(bot === '22222222-2222-4222-8222-222222222221'
                  ? [
                        {
                            ...base,
                            id: next(),
                            allBots: false,
                            locked: false,
                            botId: '11111111-1111-4111-8111-111111111111',
                            name: 'Check club messages',
                            botName: 'Scout',
                        },
                    ]
                  : []),
              {
                  ...base,
                  id: next(),
                  botId: bot,
                  allBots: false,
                  inherited: false,
                  locked: false,
                  name: scenario.longContent
                      ? 'Check the observatory invitation before sharing an address with the astronomy club'
                      : 'Check invitations',
                  conditions: [{ kind: 'text_holds', builtin: 'email_address' }],
              },
          ]
    const moon: BotRoutine = {
        id: next(),
        botId: bot,
        ownerUserId: 'observer',
        trigger: 'time',
        threadMode: 'same_thread',
        cron: '0 17 * * *',
        timeZone: 'America/New_York',
        enabled: true,
        nextRunAt: null,
        prompt:
            'Check the moonrise' +
            (scenario.longContent ? ' and report viewing conditions for the astronomy club.'.repeat(24) : ''),
    }
    let routines: BotRoutine[] = scenario.empty
        ? []
        : [
              moon,
              {
                  ...moon,
                  id: next(),
                  ownerUserId: 'guest',
                  prompt: 'Review club invitations',
                  enabled: false,
              },
              {
                  ...moon,
                  id: next(),
                  trigger: 'call',
                  cron: '',
                  timeZone: '',
                  prompt: 'Review the weather alert',
                  ownerUserId: scenario.calls === 'other' ? 'guest' : 'observer',
                  callPath: '/api/calls/' + next(),
                  callAuth: scenario.calls === 'signed' ? { scheme: 'hmac' } : undefined,
              },
          ]
    return (action: string, args: Params) => {
        const rule = rules.find((item) => item.id === (args.ruleId ?? args.rule))
        const routine = routines.find((item) => item.id === args.routine)
        if (fail && ['createRule', 'updateRule', 'createRoutine', 'updateRoutine', 'replaceRoutineSecret'].includes(action)) {
            fail = false
            throw new Error('Sample save failed. Your draft is here. Try saving again.')
        }
        switch (action) {
            case 'rules':
                return scenario.loadingAutomation ? new Promise(() => {}) : rules
            case 'ruleOptions':
                return {
                    writtenPatterns: false,
                    sentenceRules: scenario.noModel ? 'no_decision_model' : 'available',
                }
            case 'readRuleSentence':
                return {
                    draft: {
                        name: 'Check club updates',
                        enabled: true,
                        checkpoint: 'before_tool',
                        effect: 'ask',
                        conditions: [{ kind: 'judged', statement: sentenceOf(args), minConfidence: 0.8 }],
                    },
                    note: 'Sample reading. Check the wording before saving.',
                }
            case 'tryRules': {
                const draft = args.draft as BotRuleBody | undefined
                if (draft && draft.checkpoint !== args.checkpoint) throw new Error('Wrong checkpoint.')
                if (
                    draft &&
                    rules.some((item) => item.name === draft.name) &&
                    !rules.some((item) => item.id === args.draftRuleId)
                )
                    throw new Error('Missing rule being replaced.')
                return {
                    effect: draft?.effect,
                    ruleName: draft?.name,
                    why: 'Sample result from the observatory.',
                    applied: [],
                }
            }
            case 'setSpaceRuleForBot':
            case 'enableRule':
            case 'updateRule':
            case 'createRule': {
                if (action === 'setSpaceRuleForBot' && (!rule?.allBots || rule.locked || !args.reviewed))
                    throw new Error('Review the space rule first.')
                if (action === 'enableRule' && !args.reviewed) throw new Error('Review the rule first.')
                const updated =
                    action === 'setSpaceRuleForBot'
                        ? { ...rule!, offHere: !args.on }
                        : action === 'enableRule'
                          ? { ...rule!, enabled: !!args.enabled }
                          : {
                                ...(rule ?? {
                                    ...base,
                                    id: next(),
                                    botId: bot,
                                    locked: false,
                                    inherited: false,
                                    allBots: false,
                                }),
                                ...ruleBodyOf(args),
                            }
                rules = rule ? rules.map((item) => (item === rule ? updated : item)) : [...rules, updated]
                return updated
            }
            case 'removeRule':
                rules = rules.filter((item) => item !== rule)
                return
            case 'routines':
                return scenario.loadingAutomation ? new Promise(() => {}) : routines
            case 'myRoutines':
                return routines.filter((item) => item.ownerUserId === 'observer')
            case 'routineOptions':
                if (scenario.calls === 'loading') return new Promise(() => {})
                if (failOptions) {
                    failOptions = false
                    throw new Error('Sample call settings unavailable.')
                }
                return { allowCalls: scenario.calls !== 'off', callsADayCap: 20 }
            case 'replaceRoutineSecret':
                if (!routine || routine.trigger !== 'call' || routine.ownerUserId !== 'observer')
                    throw new Error('Only the creator can replace the secret.')
                return reveal(routine)
            case 'timeZones':
                if (scenario.noZones) throw new Error('Sample zones unavailable.')
                return [
                    { id: 'America/New_York', offsetMinutes: -300 },
                    { id: 'UTC', offsetMinutes: 0 },
                ]
            case 'checkRoutine':
                if (check) {
                    check = false
                    throw new Error('Sample check failed.')
                }
                if (String(args.cron).split(' ').length !== 5)
                    return { problem: 'Use five cron fields.', next: [] }
                return {
                    problem: null,
                    next:
                        args.cron === '0 17 * * *' && args.timeZone === 'America/New_York'
                            ? ['2026-12-21T22:00:00Z']
                            : [],
                }
            case 'disableRoutine':
            case 'updateRoutine':
            case 'createRoutine': {
                if (routine && !args.reviewed) throw new Error('Review this schedule first.')
                const body = writeOf(args, routine)
                if (!routine && body.enabled) throw new Error('Start with an off routine.')
                if (body.trigger === 'call' && (body.cron || body.timeZone || scenario.calls === 'off'))
                    throw new Error('Check the incoming call settings.')
                const updated = {
                    ...(routine ?? { ...moon, id: next() }),
                    ...body,
                    ...(!routine && body.trigger === 'call' && { callPath: '/api/calls/' + next() }),
                    cron: body.cron ?? '',
                    timeZone: body.timeZone ?? '',
                }
                routines = routine
                    ? routines.map((item) => (item === routine ? updated : item))
                    : [...routines, updated]
                return !routine && body.trigger === 'call' ? reveal(updated) : updated
            }
            case 'removeRoutine':
                routines = routines.filter((item) => item !== routine)
                return
            case 'runRoutine':
                return { threadId: next(), runId: next() }
            default:
                throw new Error('Unknown sample request.')
        }
    }
}
