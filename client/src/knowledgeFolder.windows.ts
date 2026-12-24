import { createWindowsFolderChoice, type WindowsPagesNative } from './windowsFiles'
import { windowsModule } from './windowsNative'

export const chooseFolder = createWindowsFolderChoice(windowsModule<WindowsPagesNative>('DroverFiles'))
