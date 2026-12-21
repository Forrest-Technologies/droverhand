import type { BotDefinition, DefinitionLocks } from './botDefinition.ts'
import {
    type SandboxOptions,
    type SandboxEdit,
    offeredNetworks,
    sandboxEditsFromAction,
    sandboxDirty,
    hostProblem,
    validateSandbox,
    SandboxProblem,
} from './botSandbox.ts'

export const policies: Record<string, string> = {
    none: 'No sandbox',
    private: 'Private',
    subtree: 'Share with team',
    named: 'Choose bots',
}
export const networks: Record<string, string> = { off: 'Off', allowlist: 'Named hosts', open: 'Open internet' }

export type SandboxFields = Pick<SandboxEdit, 'sandboxPolicy' | 'sandboxSharedWith' | 'network' | 'desktop'> & {
    size?: string
    cpu?: string
    memoryMb?: string
    allowedHosts?: string
    idleTimeoutMinutes?: string
}

export function offersMemory(options: SandboxOptions) {
    // Empty presets can also mean that the memory ceiling is below the smallest preset.
    return !options.sizes?.length || options.sizes.some(item => item.memoryMb != null)
}

export function sandboxChoices(options: SandboxOptions, locks?: DefinitionLocks) {
    const locked = locks && !locks.sandboxChangeable
    const within = (labels: Record<string, string>, ceiling?: string) => {
        const values = Object.keys(labels)
        return locked ? values.slice(0, values.indexOf(ceiling ?? '') + 1) : values
    }
    const offered = offeredNetworks(options, 'off')
    return {
        policies: within(policies, locks?.sandboxPolicy),
        networks: within(networks, locks?.sandboxNetwork).filter(
            (value) => offered.includes(value) && (value !== 'open' || options.openNetwork),
        ),
        desktop: options.desktop && (!locked || locks.sandboxDesktop),
    }
}

// Keep incomplete input in the profile. Only send fields that still apply to the chosen policy.
export function sandboxDraft(
    saved: BotDefinition,
    fields: SandboxFields,
    options?: SandboxOptions,
    locks?: DefinitionLocks,
) {
    const policy = fields.sandboxPolicy ?? saved.sandboxPolicy
    const settings = saved.sandboxSettings
    const network = fields.network ?? settings.network
    const desktop = fields.desktop ?? settings.desktop
    const shared = fields.sandboxSharedWith ?? saved.sandboxSharedWith
    const action: SandboxFields = {}
    if (policy !== saved.sandboxPolicy) action.sandboxPolicy = policy
    if (policy === 'named' && fields.sandboxSharedWith) action.sandboxSharedWith = shared
    if (policy !== 'none') {
        const size = fields.size ?? settings.size
        if (size !== settings.size || (size === 'custom' && (fields.cpu !== undefined || fields.memoryMb !== undefined))) {
            action.size = size ?? ''
            if (size === 'custom') {
                action.cpu = fields.cpu ?? String(settings.cpu ?? '')
                action.memoryMb = options && !offersMemory(options) ? '' : fields.memoryMb ?? String(settings.memoryMb ?? '')
            }
        }
        if (network !== settings.network) action.network = network
        if (desktop !== settings.desktop) action.desktop = desktop
        if (network === 'allowlist' && fields.allowedHosts !== undefined) action.allowedHosts = fields.allowedHosts
        if (fields.idleTimeoutMinutes !== undefined) action.idleTimeoutMinutes = fields.idleTimeoutMinutes
    }
    const values = { policy, network, shared, desktop }
    const unchanged = { ...values, action: undefined, problem: null }
    if (!Object.keys(action).length) return unchanged
    try {
        const edits = sandboxEditsFromAction(action, saved)
        if (!sandboxDirty(saved, edits, {})) return unchanged
        const problem = edits.sandboxSettings?.allowedHosts?.some(hostProblem)
            ? 'Enter host names without a scheme, port or path.'
            : options
              ? validateSandbox(saved, edits, locks, options)
              : null
        return { ...values, action, problem }
    } catch (error) {
        if (!(error instanceof SandboxProblem)) throw error
        return { ...values, action: undefined, problem: error.message }
    }
}
