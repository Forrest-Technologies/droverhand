import { NativeEventEmitter, NativeModules } from 'react-native'
import type { Activity, Params, Request, Signal } from './client'

export { createApiTransport, implementedActions } from './actions.ts'
export { createDroverClient } from './api.ts'
export { memoryStore, refreshKey } from './session.ts'
export type { SecretStore } from './session.ts'

// Rollback adapter for the managed gateway. Default native bundles do not import this module.
const native = NativeModules.Drover
const events = new NativeEventEmitter(native)
function listen(receive: (data: unknown) => void) {
    const sub = events.addListener('drover', receive)
    return () => sub.remove()
}
async function post(json: string) {
    native.request(json)
}

let sequence = 0
export const pilotRequest: Request = <T>(
    action: string,
    args: Params = {},
    onEvent?: (a: Activity | Signal) => void,
) =>
    new Promise<T>((resolve, reject) => {
        const id = ++sequence
        const stop = listen((data: unknown) => {
            if (typeof data !== 'string') return
            const value = JSON.parse(data)
            if (value.id !== id) return
            if (value.eventData) {
                onEvent?.(value.eventData)
                return
            }
            stop()
            if (value.error) reject(Object.assign(new Error(value.error), { status: value.status }))
            else resolve(value.result)
        })
        post(JSON.stringify({ ...args, action, id })).catch((e) => {
            stop()
            reject(e)
        })
    })
