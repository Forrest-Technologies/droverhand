import { readSharedRunStatusNative, type RunStatusNative } from './runStatus.ts'

/**
 * Shared lookup for the optional native run-status module. Node tests import this
 * file directly, so it must not load `react-native`. Native hosts expose
 * `DroverRunStatus` through the React Native module proxy.
 */
export function readRunStatusNative(): RunStatusNative | undefined {
    return readSharedRunStatusNative()
}
