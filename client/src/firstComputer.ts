import { grantProblem, type CrewTool } from './botToolGrants.ts'
import { sandboxChoices } from './sandboxDraft.ts'
import type { Sandbox } from './SandboxAccess'

export function firstComputer({ policy, options, locks, tools }: Pick<Sandbox, 'policy' | 'options' | 'locks' | 'tools'>) {
    if (policy !== 'none') return { notice: 'Your bot already has computer settings. You can review them in Crew.' }
    if (!options.available) return { notice: 'This server has no computer provider. You can still chat.' }
    if (!locks) return { notice: 'Couldn’t check the space’s computer settings.', retry: true }
    const choices = sandboxChoices(options, locks)
    if (!choices.policies.includes('private') || !choices.networks.includes('off'))
        return { notice: 'A private computer with the network off isn’t available in this space.' }

    const run = tools.find(tool => tool.source === 'builtin' && tool.name === 'sandbox.run')
    if (!run || run.state !== 'available' || run.needsReview || grantProblem(run, 'ask'))
        return { notice: 'Your bot can’t run commands in this space. You can still chat.' }
    if (tools.some(hasComputerAccess))
        return { notice: 'Your bot already has computer permissions. Review them in Crew before turning on a computer.' }
    return { command: run.toolId }
}

function hasComputerAccess(tool: CrewTool) {
    return tool.source === 'builtin' && tool.grant !== 'off' &&
        (tool.name.startsWith('sandbox.') || tool.name.startsWith('computer.'))
}
