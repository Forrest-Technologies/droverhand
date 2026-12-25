// What a bot does on a person's own computer, in plain words, and which of its steps have a picture
// to show. The arguments are the model's, so typed text is never repeated here.

import { decode, record, validId } from './agentCards.ts'
import type { Activity } from './client.ts'

export type LiveTool = Activity['tools'][number]

export type ScreenPicture = { uri: string; width: number; height: number }

const pictured = new Set(['look', 'show', 'click', 'type', 'key', 'scroll', 'pilot', 'browser'])
const states = new Set(['completed', 'failed', 'interrupted'])
const keyNames: Record<string, string> = { page_up: 'Page Up', page_down: 'Page Down', super: 'Cmd or Win', caps_lock: 'Caps Lock' }
const chordKeys = ['alt', 'control', 'ctrl', 'super']
/** A key by its name in the tool, or one letter or digit. Anything else is not a key, and is never repeated. */
const knownKey = new RegExp(`^(?:(?:alt|ctrl|shift)(?:_left|_right)?|${[
    ...chordKeys, ...Object.keys(keyNames), 'backspace', 'comma', 'delete', 'down', 'end', 'enter', 'equal', 'esc', 'escape',
    'home', 'insert', 'left', 'menu', 'minus', 'period', 'right', 'slash', 'space', 'tab', 'up',
].join('|')}|f[1-9]|f1[0-2]|[a-z0-9])$`)
const directions = ['up', 'down', 'left', 'right']

/** How long to wait before each further read: the picture comes just after the step's own answer. */
export const pictureWaits = [400, 800, 1600, 2500] as const
export const pilotEvery = 1500
/** A plan that shows nothing new, because its computer sends no pictures or it waits, is asked less and less often. */
export const pilotSlowest = 12_000

function stepOf(toolName: string): string | undefined {
    const name = /^local[._](\w+)$/.exec(toolName)?.[1]
    return name && pictured.has(name) ? name : undefined
}

/** The step in words, or undefined for a tool that is not a step on a screen. */
export function screenStep(toolName: string, given: unknown): string | undefined {
    const step = stepOf(toolName)
    if (!step) return undefined
    const args = record(typeof given === 'string' ? decode(given) : given)
    if (step === 'browser') return browserStep(args)
    if (step === 'look') return args.window ? 'Look at a window' : 'Look at the screen'
    if (step === 'pilot') return 'Work through a plan on the computer'
    if (step === 'click' && Array.isArray(args.menu)) return 'Choose from a menu'
    if (step === 'click') return clickStep(args.toElement ?? args.toX, args.double, args.button)
    return shared(step, args) ?? 'Use the computer'
}

function browserStep(args: Record<string, unknown>): string {
    const action = args.action
    if (action === 'click') return clickStep(undefined, false, args.button)
    if (action === 'doubleClick') return 'Double-click'
    if (action === 'drag') return 'Drag'
    return (typeof action === 'string' && shared(action, args)) || 'Use the browser'
}

function clickStep(end: unknown, double: unknown, button: unknown): string {
    if (end !== undefined) return 'Drag'
    if (double === true) return 'Double-click'
    return button === 'right' ? 'Right-click' : 'Click'
}

function shared(step: string, args: Record<string, unknown>): string | undefined {
    if (step === 'type') return 'Type'
    if (step === 'scroll') return directions.includes(args.direction as string) ? `Scroll ${args.direction}` : 'Scroll'
    if (step === 'key') return keyStep(args.keys)
    if (step !== 'show') return undefined
    const marks = Array.isArray(args.marks) ? args.marks.length : 0
    if (!marks) return 'Clear the marks on the screen'
    return marks === 1 ? 'Point at something on the screen' : `Point at ${marks} things on the screen`
}

// One letter alone, or with Shift, can be part of something typed key by key, such as a password.
function keyStep(keys: unknown): string {
    if (!Array.isArray(keys) || !keys.length || keys.length > 5) return 'Press a key'
    if (!keys.every((key): key is string => typeof key === 'string' && knownKey.test(key.toLowerCase()))) return 'Press a key'
    const names = keys.map(key => key.toLowerCase())
    const chord = names.some(key => chordKeys.includes(key.split('_')[0]!))
    if (!chord && names.some(key => key.length === 1)) return 'Press a key'
    return `Press ${names.map(keyName).join('+')}`
}

function keyName(key: string): string {
    const name = key.replace(/_(?:left|right)$/, '')
    return keyNames[name] ?? name.slice(0, 1).toUpperCase() + name.slice(1)
}

/** The newest step that can have a picture: one that has ended, or a plan that is still being worked through. */
export function picturedTool(tools: LiveTool[]): LiveTool | undefined {
    return [...tools].reverse().find(tool => {
        const step = stepOf(tool.toolName)
        if (!step || !validId(tool.toolCallId)) return false
        return states.has(tool.state) || (step === 'pilot' && tool.state === 'running')
    })
}
