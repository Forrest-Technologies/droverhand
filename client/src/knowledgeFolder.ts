import type { ChosenFolder } from './knowledgeHandlers'

/** Opens the device's own window to choose a folder. Undefined where a device has none. */
export const chooseFolder: (() => Promise<ChosenFolder | null>) | undefined = undefined
