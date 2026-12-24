import { Platform } from 'react-native'

/** The Linux app reports this platform. React Native’s types list only the platforms it ships. */
export const linux = (Platform.OS as string) === 'linux'
