// The sample server of the skill checks, with pictures in the memory check's own directory.
import path from 'node:path'
import { skillHost } from './skillHost.mjs'

export const shots = process.env.DROVER_MEMORY_SHOTS

export async function memoryHost(page, size, answer) {
    const host = await skillHost(page, size, answer)
    const save = name => shots && page.screenshot({ path: path.join(shots, `${name}-${size.width}-${size.theme}.png`) })
    return {
        ...host,
        focused: locator => locator.evaluate(node => node === document.activeElement),
        async capture(state) {
            await host.capture(state)
            await save(state)
        },
        async failed(error) {
            await save('failed')
            return host.failed(error)
        },
    }
}
