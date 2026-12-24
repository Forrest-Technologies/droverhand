import { TurboModuleRegistry, type TurboModule } from 'react-native'

/** Finds a module from client/windows/app. Every Windows build ships all of them, so a missing one is a build error. */
export function windowsModule<T>(name: string): T {
    return TurboModuleRegistry.getEnforcing<TurboModule>(name) as unknown as T
}
