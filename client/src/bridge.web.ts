// Browser bindings. This file never loads the managed Drover gateway.

export function composerTransfers(_receive: (ticket?: number, problem?: string) => void) {
    return () => {}
}

export async function copyText(text: string): Promise<void> {
    const clipboard = (globalThis as { navigator?: { clipboard?: { writeText(value: string): Promise<void> } } }).navigator
        ?.clipboard
    if (!clipboard?.writeText) throw new Error('Clipboard is unavailable on this page.')
    await clipboard.writeText(text)
}

export function composerReturn(_send: (text: string) => void) {
    return () => {}
}

export async function openExternal(address: string) {
    if (!/^https?:\/\//.test(address)) throw new Error('Unsupported link.')
    const open = (globalThis as { open?: (url: string, target: string, features: string) => void }).open
    if (!open) throw new Error('This page cannot open that link.')
    open(address, '_blank', 'noopener,noreferrer')
}

export function guardBrowserExit() {
    const target = globalThis as {
        addEventListener?: (type: string, listener: (event: { preventDefault(): void; returnValue: string }) => void) => void
        removeEventListener?: (type: string, listener: (event: { preventDefault(): void; returnValue: string }) => void) => void
    }
    if (!target.addEventListener || !target.removeEventListener) return undefined
    const onLeave = (event: { preventDefault(): void; returnValue: string }) => {
        event.preventDefault()
        event.returnValue = ''
    }
    target.addEventListener('beforeunload', onLeave)
    return () => target.removeEventListener?.('beforeunload', onLeave)
}

export function revealComposerCaret() {}

export function useBackAction(_enabled: boolean, _onBack: () => void) {}

export function syncSystemBars(_light: boolean) {}
