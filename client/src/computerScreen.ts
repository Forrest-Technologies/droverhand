import { timeAgo } from './timestamp.ts'
// Contract v1 Computers screen helpers: the pairing command, code expiry, status words,
// offered capabilities, and the whole bot-access choice sent to setConnectorBots.
// The server owns validation, authorization and orchestration; these functions only render intent.

import type { Bot } from './client.ts'
import type { ConnectorComputer } from './connectors.ts'

export const connectorCommand = 'drover-connector'
export const expiredCodeSentence = 'That code has run out. Add the computer again for a new one.'

/** The release that holds the newest Android companion and browser extension. */
export const companionRelease = 'https://github.com/Forrest-Technologies/droverhand/releases/tag/companion'
export const applePhoneSentence =
    'Bots can’t control an iPhone or iPad, but you can chat with them there while they use an Android phone, computer or browser you paired.'

export type BotChoice = { onlyChosenBots: boolean; botIds: string[] }
export type BotOption = { id: string; name: string; detail?: string; missing?: boolean }
export type PermissionLabel = { key: 'routines' | 'shared'; label: string; allowed: boolean }

/** The connector CLI is not returned by the server; the client builds its line from its signed-in origin. */
export function pairingCommand(origin: string, code: string): string {
    const address = origin.trim().replace(/\/+$/, '')
    // A pasted terminal command must never contain shell syntax from a server response.
    if (!/^https?:\/\/(?:[a-z0-9.-]+|\[[0-9a-f:]+\])(?::[0-9]{1,5})?$/i.test(address)) return ''
    if (!/^[a-z0-9]{4}(?:-[a-z0-9]{4}){2}$/i.test(code.trim())) return ''
    return `${connectorCommand} ${address} ${code.trim()}`
}

/** The companion's "Paste from clipboard" fills its address and its code from this. */
export function phonePairingText(origin: string, code: string): string {
    return pairingCommand(origin, code).slice(connectorCommand.length + 1)
}

export function pairingExpired(expiresAt: string, now: number): boolean {
    const end = Date.parse(expiresAt)
    return !Number.isFinite(end) || end <= now
}

export function pairingMinutesLeft(expiresAt: string, now: number): number | null {
    const end = Date.parse(expiresAt)
    if (!Number.isFinite(end) || end <= now) return null
    return Math.max(1, Math.ceil((end - now) / 60_000))
}

export function pairingExpiryLabel(expiresAt: string, now: number): string {
    const minutes = pairingMinutesLeft(expiresAt, now)
    if (minutes === null) return expiredCodeSentence
    return minutes === 1 ? 'Code expires in 1 minute.' : `Code expires in ${minutes} minutes.`
}

export function lastSeenText(lastSeenAt: string | null, now: number): string {
    if (!lastSeenAt) return 'Not seen yet'
    const seen = Date.parse(lastSeenAt)
    if (!Number.isFinite(seen)) return 'Last seen time unknown'
    return 'Last seen ' + timeAgo(now - seen)
}

export function computerStatusText(
    computer: Pick<ConnectorComputer, 'connected' | 'lastSeenAt'>,
    now: number,
): string {
    return computer.connected ? 'Connected' : lastSeenText(computer.lastSeenAt, now)
}

export function platformLabel(platform: string): string {
    const names: Record<string, string> = {
        windows: 'Windows',
        macos: 'macOS',
        linux: 'Linux',
        chromium: 'Chromium',
        android: 'Android',
        ios: 'iOS',
    }
    const normalized = platform.trim()
    if (!normalized) return 'Unknown platform'
    return names[normalized.toLowerCase()] ?? normalized.charAt(0).toUpperCase() + normalized.slice(1)
}

export function computerDetail(computer: Pick<ConnectorComputer, 'platform' | 'version'>): string {
    const platform = platformLabel(computer.platform)
    return computer.version ? `${platform}, version ${computer.version}` : platform
}

export function permissionLabels(
    computer: Pick<ConnectorComputer, 'allowRoutines' | 'allowShared'>,
): PermissionLabel[] {
    return [
        {
            key: 'routines',
            allowed: computer.allowRoutines,
            label: computer.allowRoutines ? 'Routines allowed' : 'Routines not allowed',
        },
        {
            key: 'shared',
            allowed: computer.allowShared,
            label: computer.allowShared ? 'Shared conversations allowed' : 'Shared conversations not allowed',
        },
    ]
}

export function screenText(screen: ConnectorComputer['screen']): string {
    if (!screen) return 'Does not offer its screen right now.'
    return `Offers its screen to bots: ${screen.width} × ${screen.height} on ${platformLabel(screen.platform)}.`
}

export function nameList(names: string[]): string {
    const shown = names.slice(0, 3)
    if (!shown.length) return ''
    if (names.length > shown.length) return `${shown.join(', ')} and ${names.length - shown.length} more`
    if (shown.length === 1) return shown[0]
    return `${shown.slice(0, -1).join(', ')} and ${shown[shown.length - 1]}`
}

export function botAccessText(computer: Pick<ConnectorComputer, 'onlyChosenBots' | 'chosenBots'>): string {
    if (!computer.onlyChosenBots) return 'Every bot can use it.'
    if (!computer.chosenBots.length) return 'No bot can use it until you choose one.'
    return `Only ${nameList(computer.chosenBots.map((bot) => bot.name))} can use it.`
}

export function initialBotChoice(computer: Pick<ConnectorComputer, 'onlyChosenBots' | 'chosenBots'>): BotChoice {
    return {
        onlyChosenBots: computer.onlyChosenBots,
        botIds: computer.chosenBots.map((bot) => bot.id),
    }
}

export function toggleBotChoice(choice: BotChoice, botId: string): BotChoice {
    const chosen = choice.botIds.includes(botId)
    return {
        ...choice,
        botIds: chosen ? choice.botIds.filter((id) => id !== botId) : [...choice.botIds, botId],
    }
}

export function botChoiceChanged(
    computer: Pick<ConnectorComputer, 'onlyChosenBots' | 'chosenBots'>,
    choice: BotChoice,
): boolean {
    const saved = initialBotChoice(computer)
    if (choice.onlyChosenBots !== saved.onlyChosenBots) return true
    if (choice.botIds.length !== saved.botIds.length) return true
    return choice.botIds.some((id) => !saved.botIds.includes(id))
}

/** The server replaces the whole list, so the current list is sent even while the limit is off. */
export function connectorBotArgs(
    connectorId: string,
    choice: BotChoice,
): { connectorId: string; onlyChosenBots: boolean; botIds: string[]; confirmed: true } {
    return {
        connectorId,
        onlyChosenBots: choice.onlyChosenBots,
        botIds: [...choice.botIds],
        confirmed: true,
    }
}

export function botOptions(
    computer: Pick<ConnectorComputer, 'chosenBots'>,
    crew: Pick<Bot, 'id' | 'name' | 'handle' | 'purpose'>[],
): BotOption[] {
    const options: BotOption[] = crew.map((bot) => ({
        id: bot.id,
        name: bot.name,
        ...(bot.purpose ? { detail: bot.purpose } : bot.handle ? { detail: bot.handle } : {}),
    }))
    for (const chosen of computer.chosenBots) {
        if (!options.some((option) => option.id === chosen.id)) {
            options.push({ id: chosen.id, name: chosen.name, detail: 'Not in the current bot list.', missing: true })
        }
    }
    return options.sort((left, right) =>
        left.name.localeCompare(right.name, undefined, { sensitivity: 'base' }),
    )
}

export function filterBotOptions(options: BotOption[], query: string): BotOption[] {
    const term = query.trim().toLowerCase()
    if (!term) return options
    return options.filter((option) =>
        [option.name, option.detail ?? ''].join(' ').toLowerCase().includes(term),
    )
}

export function botChoiceConfirmation(
    computerName: string,
    choice: BotChoice,
    options: BotOption[],
): string {
    if (!choice.onlyChosenBots) {
        return `Let every bot use ${computerName}? Bots allowed by their tools can then use its folders.`
    }
    if (!choice.botIds.length) {
        return `Save ${computerName} with no chosen bots? No bot will be able to use it until you choose one.`
    }
    const names = choice.botIds.map(
        (id) => options.find((option) => option.id === id)?.name ?? 'A chosen bot',
    )
    return `Only ${nameList(names)} can use ${computerName}. Other bots will lose access, and work already using this computer may stop.`
}

export function removeConfirmation(computerName: string): string {
    return `Remove ${computerName}? Bots lose access to this device and its shared resources. Work waiting for it stops.`
}
