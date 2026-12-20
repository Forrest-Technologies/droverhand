// Pilot picture and choosePortrait actions. Wire them from the shared transport.

import type { AttachmentGateway } from './attachmentHandlers.ts'
import type { HostFileOperations } from './attachmentHost.ts'
import { isUuid, type AttachmentScope } from './attachmentBounds.ts'
import { createPictureCache, openPictureScope, readSpacePicture, type PictureBytes } from './picture.ts'
import { createPortraitStage, type PortraitSave } from './portrait.ts'

export const pictureActions = ['picture', 'choosePortrait'] as const

export function createPictureHandlers(gateway: AttachmentGateway, files: HostFileOperations | undefined) {
    const cache = createPictureCache()
    const portraits = createPortraitStage(gateway, files)
    const timeoutMs = gateway.timeoutMs ?? 100_000
    const stop = gateway.onReset(() => {
        cache.clear()
    })

    return {
        actions: pictureActions,
        dispose() {
            stop()
            cache.clear()
            portraits.dispose()
        },
        forget(file: string) {
            const scope = gateway.scope()
            if (scope) cache.forget(scope, file)
        },
        async picture(args: Record<string, unknown> = {}): Promise<string | null> {
            const scope = openPictureScope(gateway, args)
            const file = typeof args.file === 'string' ? args.file : ''
            if (!isUuid(file)) throw new Error('Choose a file first.')
            return cache.read(scope, file, async () => {
                const controller = new AbortController()
                const timer = setTimeout(() => controller.abort(), timeoutMs)
                try {
                    return await readSpacePicture(gateway, scope, file, controller.signal)
                } finally {
                    clearTimeout(timer)
                }
            })
        },
        choosePortrait(args: Record<string, unknown> = {}) {
            return portraits.choose(args)
        },
        stagePortrait(scope: AttachmentScope, botId: string, picture: PictureBytes) {
            return portraits.stage(scope, botId, picture)
        },
        clearStagedBot(botId: string) {
            portraits.clearBot(botId)
        },
        prepareSave(args: Record<string, unknown>): Promise<PortraitSave> {
            return portraits.prepareSave(args)
        },
        keepSave(save: PortraitSave) {
            portraits.keepSave(save)
            if (save.previousFile) {
                const scope = gateway.scope()
                if (scope) cache.forget(scope, save.previousFile)
            }
            if (save.uploaded) cache.forget(save.uploaded.scope, save.uploaded.fileId)
        },
        rollbackSave(save: PortraitSave) {
            return portraits.rollbackSave(save)
        },
    }
}
