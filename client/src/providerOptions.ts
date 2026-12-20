import { ModelConnectionProblem, readProviderKinds } from './modelConnections.ts'
import type { ProviderKind } from './modelConnectionForm.ts'

export type ProviderOption = ProviderKind & {
    preset?: string
    address?: string
    blank?: string
    local?: boolean
    signIn?: boolean
}

export type SignInStart = {
    attemptId: string
    address: string
    wait: 'paste' | 'poll' | 'return'
    code?: string
}

export function readProviderOptions(value: unknown): ProviderOption[] {
    const choices: ProviderOption[] = []
    if (!Array.isArray(value)) throw new ModelConnectionProblem('Couldn’t read providers.')
    for (const item of value) {
        if (item?.signIn === true) {
            if (typeof item.displayName === 'string' && typeof item.kind === 'string' && item.kind.endsWith('_signin')) {
                choices.push({
                    kind: item.kind, displayName: item.displayName, signIn: true,
                    keyRule: 'none', addressRule: 'fixed', keyHint: null, addressHint: null,
                })
            }
            continue
        }
        const [base] = readProviderKinds([item])
        if (!base || base.kind.endsWith('_signin')) continue
        const { keyRule, addressRule } = base
        if (keyRule !== 'required' && keyRule !== 'optional') continue
        if (addressRule !== 'fixed' && addressRule !== 'required') continue
        const provider: ProviderKind = { ...base, keyRule, addressRule }
        if (base.kind === 'openai_compatible' && Array.isArray(item.namedProviders)) {
            for (const preset of item.namedProviders) {
                if (!preset || typeof preset.id !== 'string' || typeof preset.address !== 'string'
                    || typeof preset.displayName !== 'string' || !['required', 'optional', 'none'].includes(preset.keyRule)
                    || (preset.address.includes('{blank}') && typeof preset.addressBlank?.label !== 'string')) continue
                choices.push({
                    ...provider, displayName: preset.displayName, preset: preset.id, address: preset.address,
                    blank: preset.addressBlank?.label, local: preset.local === true, keyRule: preset.keyRule,
                    keyHint: null, addressHint: null,
                })
            }
        }
        choices.push(provider)
    }
    return choices
}

// Do not evaluate regular expressions from the provider descriptor.
export function presetAddress(provider: ProviderOption, input: string) {
    if (!provider.blank) return provider.address ?? ''
    const value = input.trim()
    if (!value || value.length > 253) return ''
    const valid = {
        alibaba: /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/i,
        bedrock: /^[a-z]{2}(?:-[a-z]+)+-[0-9]{1,2}$/,
        'cloudflare-workers-ai': /^[a-f0-9]{32}$/i,
        databricks: /^[a-z0-9-]+(?:\.[a-z0-9-]+)+$/i,
        snowflake: /^[a-z0-9-]+(?:\.[a-z0-9-]+)*$/i,
    } as Record<string, RegExp>
    const pattern = valid[provider.preset ?? '']
    if (!(pattern instanceof RegExp) || !pattern.test(value)) return ''
    return provider.address?.replace('{blank}', value) ?? ''
}

export function providerMethod(option: ProviderOption) {
    if (option.signIn) return 'Sign in'
    if (option.local) return 'Local server'
    if (option.addressRule === 'required' && !option.preset) return 'Custom address'
    return option.keyRule === 'optional' ? 'Optional key' : 'API key'
}
