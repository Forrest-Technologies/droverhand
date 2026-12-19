export type Level = { value: string; title: string; detail: string; allowed: boolean }
export type Policy = {
    level: string
    inForce: string
    locked: boolean
    levels: Level[]
    floor?: string
    job: string
    lockLabel: string
    lockAbout: string
    unchanged: string
    memberNote: string
}
export type Choice = { level: string; locked: boolean }

export function initial(policy: Policy): Choice {
    return {
        level: policy.levels.some((l) => l.value === policy.level && l.allowed)
            ? policy.level
            : policy.inForce,
        locked: policy.locked,
    }
}

export function editable(policy: Policy, choice: Choice, manage: boolean) {
    return (
        manage &&
        policy.levels.some((l) => l.value === choice.level && l.allowed) &&
        (choice.level !== policy.level || choice.locked !== policy.locked)
    )
}

export function botLevels(policy: Policy) {
    // The presentation layer orders the choices from most to least restrictive.
    const last = policy.levels.findIndex((l) => l.value === policy.inForce)
    return policy.levels.filter((l, i) => l.allowed && (!policy.locked || i <= last))
}
