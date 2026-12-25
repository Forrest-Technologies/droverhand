// Contract v1 sandbox screen: what a person needs to see a bot's screen and use it.
// Wire payloads stay in this module. No problem message here repeats typed text.

import type { WheelTurn } from './wheel.ts'
import { readSandboxStatus } from './botSandbox.ts'
import { idOf, isSecretRequest } from './waitingResponses.ts'

/** The server's sandbox screen. Every point is on this grid, whatever size it is drawn at. */
export const screenWidth = 1024
export const screenHeight = 768

const maxTypedUnits = 2000
const controlCharacter = /[\u0000-\u0008\u000b-\u001f\u007f-\u009f]/
const loneSurrogate = /[\ud800-\udfff]/u
// The sandbox types about 80 characters a second, and a screen waits 10 seconds for an answer.
const typedPiece = 200
const maxTyped = 4000
const buttons = ['left', 'right', 'middle']
const directions = ['up', 'down', 'left', 'right']
const keyNames = new Set([
    'alt', 'alt_left', 'alt_right', 'backspace', 'caps_lock', 'ctrl', 'control', 'ctrl_left',
    'ctrl_right', 'delete', 'down', 'end', 'enter', 'escape', 'esc', 'home', 'insert', 'left',
    'menu', 'page_down', 'page_up', 'right', 'shift', 'shift_left', 'shift_right', 'space',
    'super', 'tab', 'up', 'minus', 'equal', 'period', 'comma', 'slash',
    ...Array.from({ length: 12 }, (_, index) => `f${index + 1}`),
    ...'abcdefghijklmnopqrstuvwxyz0123456789',
])

export class ScreenAccessProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'ScreenAccessProblem'
    }
}

export type ScreenFrame = {
    /** A PNG data URI of the screen as it was. It can hold anything on it: show it, do not keep it. */
    screenshot: string
    width: number
    height: number
    /** Send this with input aimed at this picture. */
    view: string
}

/** A person holds the screen because a bot asked them to. No name and no conversation. */
export type ScreenHold = { run: string; forYou: boolean; since: string | null }

export type ScreenStatus = {
    screenStream?: boolean
    available: boolean
    hasSandbox: boolean
    state: string
    desktop: boolean
    desktopOffered: boolean
    botWorking: boolean
    pausedByPersonAt: string | null
    /** Null when nobody is reported to hold the screen, which does not prove nobody does. */
    hold: ScreenHold | null
}

export type ScreenInput =
    | { kind: 'click'; x: number; y: number; button?: string; twice?: boolean }
    | { kind: 'down'; x: number; y: number; button?: string }
    | { kind: 'move'; x: number; y: number }
    | { kind: 'up'; x?: number; y?: number; button?: string }
    | { kind: 'drag'; x: number; y: number; x2: number; y2: number; button?: string }
    | { kind: 'scroll'; direction: string; amount?: number; x?: number; y?: number }
    | { kind: 'type'; text: string }
    | { kind: 'key'; keys: string[] }
    | { kind: 'open_terminal' }

export function screenBotOf(args: Record<string, unknown>): string {
    return idOf(args.bot, 'Choose a bot first.').toLowerCase()
}

/** Keeps only what the action uses, and refuses what the server would refuse. */
export function screenInputOf(args: Record<string, unknown>): ScreenInput {
    const kind = args.kind
    if (kind === 'click') {
        const input: ScreenInput = { kind, ...pointOf(args.x, args.y), ...buttonOf(args) }
        if (args.twice === true) input.twice = true
        return input
    }
    if (kind === 'down') return { kind, ...pointOf(args.x, args.y), ...buttonOf(args) }
    if (kind === 'move') return { kind, ...pointOf(args.x, args.y) }
    if (kind === 'up') {
        const point = args.x === undefined && args.y === undefined ? {} : pointOf(args.x, args.y)
        return { kind, ...point, ...buttonOf(args) }
    }
    if (kind === 'drag') {
        const from = pointOf(args.x, args.y)
        const to = pointOf(args.x2, args.y2)
        return { kind, ...from, x2: to.x, y2: to.y, ...buttonOf(args) }
    }
    if (kind === 'scroll') return scrollOf(args)
    if (kind === 'type') {
        const text = args.text
        if (
            typeof text !== 'string' ||
            !text ||
            text.length > maxTypedUnits ||
            controlCharacter.test(text) ||
            loneSurrogate.test(text)
        ) {
            throw new ScreenAccessProblem('Type up to 2,000 characters.')
        }
        return { kind, text }
    }
    if (kind === 'key') {
        const keys = Array.isArray(args.keys)
            ? args.keys.map((key) => (typeof key === 'string' ? key.trim().toLowerCase() : ''))
            : []
        if (keys.length < 1 || keys.length > 5 || keys.some((key) => !keyNames.has(key))) {
            throw new ScreenAccessProblem('Choose one to five supported keys to press together.')
        }
        return { kind, keys }
    }
    if (kind === 'open_terminal') return { kind }
    throw new ScreenAccessProblem('Choose a supported screen action.')
}

export function readScreenStatus(value: unknown): ScreenStatus {
    const status = readSandboxStatus(value)
    return {
        available: status.available,
        hasSandbox: status.hasSandbox,
        state: status.state,
        screenStream: status.screenStream,
        desktop: status.desktop,
        desktopOffered: status.desktopOffered,
        botWorking: status.botWorking,
        pausedByPersonAt: status.pausedByPersonAt,
        hold: holdOf((value as Record<string, unknown>).hold),
    }
}

function holdOf(value: unknown): ScreenHold | null {
    if (value === null || value === undefined) return null
    const record = value as Record<string, unknown>
    const since = record.since ?? null
    if (
        typeof value !== 'object' ||
        typeof record.runId !== 'string' ||
        !record.runId ||
        typeof record.forYou !== 'boolean' ||
        (since !== null && typeof since !== 'string')
    ) {
        throw new ScreenAccessProblem('The server’s screen status could not be read.')
    }
    return { run: record.runId, forYou: record.forYou, since }
}

function scrollOf(args: Record<string, unknown>): ScreenInput {
    const { direction, amount } = args
    if (typeof direction !== 'string' || !directions.includes(direction)) {
        throw new ScreenAccessProblem('Scroll up, down, left or right.')
    }
    const input: ScreenInput = { kind: 'scroll', direction }
    if (amount !== undefined) {
        if (!isWhole(amount) || amount < 1 || amount > 20) throw new ScreenAccessProblem('Scroll by 1 to 20.')
        input.amount = amount
    }
    if (args.x !== undefined || args.y !== undefined) Object.assign(input, pointOf(args.x, args.y))
    return input
}

/** The parts in which a text is typed, or undefined when it can't be. */
export function typedPieces(value: string) {
    const text = value.replace(/\r\n?/g, '\n')
    if (text.length > maxTyped || controlCharacter.test(text) || loneSurrogate.test(text)) return undefined
    const pieces: string[] = []
    for (let start = 0; start < text.length;) {
        let end = start + typedPiece
        // An emoji stays in one part.
        if (end < text.length && /[\ud800-\udbff]/.test(text[end - 1]!)) end--
        pieces.push(text.slice(start, end))
        start = end
    }
    return pieces
}

function pointOf(x: unknown, y: unknown): { x: number; y: number } {
    if (!isWhole(x) || !isWhole(y) || x < 0 || y < 0 || x >= screenWidth || y >= screenHeight) {
        throw new ScreenAccessProblem('Choose a point on the screen.')
    }
    return { x, y }
}

function buttonOf(args: Record<string, unknown>): { button?: string } {
    const button = args.button
    if (button === undefined) return {}
    if (typeof button !== 'string' || !buttons.includes(button)) {
        throw new ScreenAccessProblem('Choose the left, right or middle mouse button.')
    }
    return { button }
}

function isWhole(value: unknown): value is number {
    return typeof value === 'number' && Number.isInteger(value)
}

export type ScreenPoint = { x: number; y: number }

export function screenPoint(x: number, y: number, width: number, height: number): ScreenPoint | undefined {
    if (![x, y, width, height].every(Number.isFinite) || width <= 0 || height <= 0 ||
        x < 0 || y < 0 || x > width || y > height) return
    return {
        x: Math.min(screenWidth - 1, Math.floor(x * screenWidth / width)),
        y: Math.min(screenHeight - 1, Math.floor(y * screenHeight / height)),
    }
}

export function canUseScreen(role: string): boolean {
    return role === 'owner' || role === 'admin'
}

/** A sandbox handover uses the bot's sandbox screen. Personal computer tools stay on their peer. */
export function isSandboxHandover(toolName: string): boolean {
    return toolName === 'computer.handover' || toolName === 'computer_handover'
}

/** These calls need the dedicated screen or masked field in Waiting for me. */
export function needsSandboxInput(toolName: string) {
    return isSandboxHandover(toolName) || isSecretRequest(toolName)
}

export function holdWords(hold: ScreenHold): string {
    return hold.forYou
        ? 'This bot asked you to take over this screen.'
        : 'This bot asked another member of this space to take over this screen.'
}

/** How long to wait before the next sandbox picture: faster while driving, backing off on failure. */
export function screenRefreshDelay(control: boolean, failures: number): number {
    const base = control ? 1000 : 2000
    const count = Number.isFinite(failures) ? Math.max(0, Math.min(4, Math.trunc(failures))) : 0
    return Math.min(30000, base * 2 ** count)
}

/** Pictures are fetched only for a running sandbox the person has opened and can see. */
export function screenLive(opened: boolean, visible: boolean, status?: ScreenStatus): boolean {
    return opened && visible && !!status && !screenUnavailable(status) && status.state === 'running'
}

export function screenUnavailable(status: ScreenStatus): string | undefined {
    if (!status.available) return 'This server has no sandbox provider.'
    if (!status.hasSandbox) return 'This bot has no sandbox.'
    if (!status.desktopOffered) return 'This server doesn’t offer sandbox screens.'
    if (!status.desktop) return 'The desktop is off for this sandbox.'
    if (status.state === 'running' || status.state === 'paused') return
    if (status.state === 'starting') return 'The sandbox is starting.'
    if (status.state === 'replacing') return 'The sandbox is being replaced.'
    return 'There’s no running sandbox to show.'
}

// Windows counts 120 for one notch of a wheel, which scrolls three lines.
const lineTurn = 40

/** Whole lines for a turn. A touchpad sends many small ones, so `rest` keeps what is left. */
export function wheelLinesOf(rest: WheelTurn, turn: number, sideways: boolean): number {
    if (rest.sideways !== sideways || rest.turn * turn < 0) rest.turn = 0
    rest.sideways = sideways
    rest.turn += turn
    // Adding zero turns -0 into 0.
    const lines = Math.trunc(rest.turn / lineTurn) + 0
    rest.turn -= lines * lineTurn
    return lines
}
