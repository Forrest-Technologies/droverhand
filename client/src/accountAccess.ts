import type { Params } from './client.ts'
import { ApiError } from './http.ts'

export type RegistrationStatus = { termsVersion: string | null; requiresEmailCode: boolean }
export type Registration = {
    displayName: string
    email: string
    password: string
    acceptedTermsVersion: string | null
    verificationCode?: string
}
export type PasswordReset = { email: string; code: string; newPassword: string }
export type PasswordChange = { currentPassword: string; newPassword: string }
export const minimumPassword = 12

function version(value: unknown): string | null {
    if (value === null) return null
    if (typeof value !== 'string' || !value.trim() || [...value].length > 64) {
        throw new Error('Check the current terms before registering.')
    }
    return value
}

export function registrationStatus(value: unknown): RegistrationStatus {
    if (!value || typeof value !== 'object' || !('termsVersion' in value)) {
        throw new Error('Couldn’t check registration on this server.')
    }
    const requiresEmailCode = 'requiresEmailCode' in value ? value.requiresEmailCode : false
    if (typeof requiresEmailCode !== 'boolean') throw new Error('Couldn’t check registration on this server.')
    return { termsVersion: version(value.termsVersion), requiresEmailCode }
}

function required(value: unknown): string {
    if (typeof value !== 'string' || !value.trim()) throw new Error('Fill in all the fields.')
    return value.trim()
}

function password(value: unknown): string {
    if (typeof value !== 'string' || value.length < minimumPassword) {
        throw new Error('Use at least 12 characters for your new password.')
    }
    return value
}

export function registration(args: Params): Registration {
    return {
        displayName: required(args.displayName),
        email: required(args.email),
        password: password(args.password),
        acceptedTermsVersion: version(args.acceptedTermsVersion),
        ...(args.verificationCode === undefined ? {} : { verificationCode: required(args.verificationCode) }),
    }
}

export function passwordReset(args: Params): PasswordReset {
    return { email: required(args.email), code: required(args.code), newPassword: password(args.newPassword) }
}

export function passwordChange(args: Params): PasswordChange {
    if (typeof args.currentPassword !== 'string' || !args.currentPassword) throw new Error('Enter your current password.')
    return { currentPassword: args.currentPassword, newPassword: password(args.newPassword) }
}

// Never propagate a server title, refusal or conflict body that could echo a credential.
export function accountProblem(action: string, error: unknown): ApiError {
    const status = error instanceof ApiError ? error.status : 0
    if (status === 429) return new ApiError(status, 'Too many attempts. Wait a minute and try again.')
    const refused = status === 400 || status === 422
    if (action === 'register' || action === 'startRegistration') {
        if (status === 404) return new ApiError(status, 'Registration is closed. Ask the server operator for an account.')
        if (status === 501) return new ApiError(status,
            'This server requires a verified email but can’t send verification messages yet. Ask the operator for an account.')
        if (action === 'startRegistration') return new ApiError(status,
            'Couldn’t request a verification code. Check your email address and try again.')
        if (refused) return new ApiError(status, 'Check your name, email address and password. If you received a verification code, check it too.')
        return new ApiError(status, 'Couldn’t confirm account creation. Try signing in before creating another account.')
    }
    if (action === 'requestPasswordReset') {
        if (status === 404) return new ApiError(status, 'Ask the server operator for a reset code.')
        return new ApiError(status, 'Couldn’t request a reset code. Check your email address and try again.')
    }
    if (action === 'resetPassword') {
        if (refused) return new ApiError(status,
            'Check the email and reset code. If the code expired or was already used, ask the operator for a new one.')
        return new ApiError(status, 'Couldn’t confirm the reset. Try signing in with your new password.')
    }
    if (action === 'changePassword') {
        if (status === 401) return new ApiError(status, 'Your session ended. Sign in again to continue.')
        if (refused) return new ApiError(status, 'Check your current password and try again.')
        return new ApiError(status, 'Couldn’t confirm the change. Check your connection and try signing in with the new password.')
    }
    return new ApiError(status, 'Couldn’t check registration on this server.')
}
