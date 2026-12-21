// Browser-only APIs are absent from the shared React Native type library.
type Bitmap = { width: number; height: number; close(): void }
type Browser = {
    Blob: new (parts: Uint8Array[], options: { type: string }) => Blob
    createImageBitmap(blob: Blob): Promise<Bitmap>
}
export type AvatarCanvas = {
    width: number
    height: number
    hidden: boolean
    getContext(kind: '2d'): { drawImage(bitmap: Bitmap, x: number, y: number): void } | null
}
export type PictureState = 'loading' | 'live' | 'failed'

// One decode in flight and only the latest waiting picture. A clear invalidates
// both so a late decode cannot repaint a hidden, stalled or ended call.
export function avatarCanvas(canvas: AvatarCanvas, changed: (state: PictureState) => void) {
    const browser = globalThis as unknown as Browser
    let generation = 0
    let busy = false
    let waiting: Uint8Array | null = null
    let state: PictureState = 'loading'
    canvas.hidden = true

    function display(next: PictureState) {
        if (state === next) return
        state = next
        canvas.hidden = next !== 'live'
        if (canvas.hidden) canvas.width = 0
        changed(next)
    }

    async function draw(jpeg: Uint8Array) {
        busy = true
        const current = generation
        let bitmap: Bitmap | undefined
        try {
            bitmap = await browser.createImageBitmap(new browser.Blob([jpeg], { type: 'image/jpeg' }))
            if (generation !== current) return
            const context = canvas.getContext('2d')
            if (!context) {
                display('failed')
                return
            }
            if (canvas.width !== bitmap.width) canvas.width = bitmap.width
            if (canvas.height !== bitmap.height) canvas.height = bitmap.height
            context.drawImage(bitmap, 0, 0)
            display('live')
        } catch {
            if (generation === current) display('failed')
        } finally {
            bitmap?.close()
            busy = false
            if (waiting) {
                const latest = waiting
                waiting = null
                void draw(latest)
            }
        }
    }

    return (jpeg: Uint8Array | null) => {
        if (jpeg === null) {
            generation++
            waiting = null
            display('loading')
        } else if (busy) waiting = jpeg
        else void draw(jpeg)
    }
}
