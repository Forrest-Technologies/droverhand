import { ScreenModal, useSettings } from './ScreenNavigation'
import { Pending } from './Feedback'
import React, { useEffect, useRef, useState } from 'react'
import { SafeAreaView, ScrollView, TextInput, View } from 'react-native'
import { accountProblem, minimumPassword, type RegistrationStatus } from './accountAccess'
import { useBackAction } from './bridge'
import { call, type Person, type Request } from './client'
import { ServerChoice } from './ServerChoice'
import { useTheme } from './theme'
import { Button, Input, Problem, Row, SettingSwitch, T, s } from './ui'

export type AccountEntry = { server: string; action: 'register' | 'resetPassword' }

export function AccountOptions({ server, disabled, open }: {
    server: string
    disabled: boolean
    open: (entry: AccountEntry) => void
}) {
    const [available, setAvailable] = useState('')
    useEffect(() => {
        if (!server) return
        let active = true
        call<RegistrationStatus | null>('registrationStatus', { server })
            .then(status => { if (active) setAvailable(status ? server : '') })
            .catch(() => { if (active) setAvailable('') })
        return () => { active = false }
    }, [server])
    return (
        <View style={[s.row, { justifyContent: 'center', flexWrap: 'wrap' }]}>
            <Button title="Use a reset code" disabled={!server || disabled} press={() => open({ server, action: 'resetPassword' })} />
            {!!server && available === server && (
                <Button title="Create an account" disabled={disabled} press={() => open({ server, action: 'register' })} />
            )}
        </View>
    )
}

type EntryProps = AccountEntry & {
    changeServer?: () => void
    initialEmail: string
    enter: (person: Person, reset?: boolean) => void
    back: (resetEmail?: string) => void
}

export function AccountForm(props: EntryProps) {
    const { server, action, back } = props
    const [status, setStatus] = useState<RegistrationStatus | null>()
    const [failed, setFailed] = useState(false)
    const [attempt, setAttempt] = useState(0)
    useEffect(() => {
        if (action !== 'register') return
        let active = true
        call<RegistrationStatus | null>('registrationStatus', { server })
            .then(value => { if (active) setStatus(value) })
            .catch(() => { if (active) setFailed(true) })
        return () => { active = false }
    }, [action, server, attempt])
    const pending = useRef(false)
    useBackAction(true, () => { if (!pending.current) back() })
    return (
        <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={formStyle}>
            <T kind="title" center={!!props.changeServer}>{action === 'register' ? 'Create an account' : 'Set a new password'}</T>
            {action === 'register' && !status ? (
                <>
                    <ServerChoice server={server} changeServer={props.changeServer} />
                    {failed ? (
                        <Problem text="Couldn’t check registration. Check your connection and try again."
                            retry={() => { setFailed(false); setAttempt(attempt + 1) }} />
                    ) : status === null ? (
                        <T>This server is not taking new accounts. Ask the operator for an account or sign in.</T>
                    ) : <T>Checking this server…</T>}
                    <Button title="Back to sign in" press={() => back()} />
                </>
            ) : (
                <Credentials {...props} terms={status?.termsVersion ?? null} pending={pending} closed={() => setStatus(null)} />
            )}
        </ScrollView>
    )
}

const formStyle = [s.page, s.entry]
const secret = {
    secureTextEntry: true,
    autoComplete: 'off',
    importantForAutofill: 'no',
    autoCapitalize: 'none',
    autoCorrect: false,
    placeholder: '',
} as const

type ChangeProps = {
    request: Request
    account: string
    logout: (message?: string) => Promise<void>
}

export function ChangePassword({ request, account, logout }: ChangeProps) {
    const c = useTheme()
    const { panel, choose } = useSettings()
    const [notice, setNotice] = useState('')
    const pending = useRef(false)
    function close() {
        if (!pending.current) choose()
    }
    return (
        <>
            <Row title="Change password" detail={account} press={() => { setNotice(''); choose('password') }} />
            {!!notice && <View accessibilityLiveRegion="polite"><T color={c.success}>{notice}</T></View>}
            {panel === 'password' && (
                <ScreenModal visible accessibilityLabel="Change password" onRequestClose={close}>
                    <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                        <ScrollView contentContainerStyle={formStyle} keyboardShouldPersistTaps="handled">
                            <T kind="title">Change password</T>
                            <T kind="sub" one>{account}</T>
                            <T>Your other devices will be signed out.</T>
                            <Credentials action="changePassword" {...{ request, pending, logout, close }}
                                changed={(sessionOnly) => {
                                    choose()
                                    setNotice(sessionOnly
                                        ? 'Password changed. Sign in again after quitting this app.'
                                        : 'Password changed. Your other devices were signed out.')
                                }} />
                        </ScrollView>
                    </SafeAreaView>
                </ScreenModal>
            )}
        </>
    )
}

type FormProps = { pending: React.RefObject<boolean> } & (
    | (EntryProps & { terms: string | null; closed: () => void })
    | { action: 'changePassword'; request: Request; close: () => void; changed: (sessionOnly: boolean) => void; logout: ChangeProps['logout'] }
)

function Credentials(props: FormProps) {
    const { action, pending } = props
    const register = action === 'register'
    const reset = action === 'resetPassword'
    const change = action === 'changePassword'
    const terms = register ? props.terms : null
    const [accepted, accept] = useState(false)
    const [name, setName] = useState('')
    const [email, setEmail] = useState(change ? '' : props.initialEmail)
    const [current, setCurrent] = useState('')
    const [password, setPassword] = useState('')
    const [busy, setBusy] = useState(false)
    const [error, setError] = useState('')
    const emailField = useRef<React.ComponentRef<typeof TextInput>>(null)
    const currentField = useRef<React.ComponentRef<typeof TextInput>>(null)
    const passwordField = useRef<React.ComponentRef<typeof TextInput>>(null)
    const valid = password.length >= minimumPassword && (change || email.trim()) &&
        (register ? name.trim() && (!terms || accepted) : reset ? current.trim() : current)
    const label = register ? 'Password' : 'New password'
    const previous = reset ? 'Reset code' : 'Current password'
    const title = register ? 'Create account' : reset ? 'Set password' : 'Change password'
    const working = register ? 'Creating account…' : reset ? 'Setting password…' : 'Changing password…'
    const acceptance = 'I accept the terms of service, version ' + terms

    async function submit() {
        if (!valid || pending.current) return
        pending.current = true
        setBusy(true)
        setError('')
        try {
            if (change) {
                const result = await props.request<{ sessionOnly: boolean }>('changePassword', {
                    currentPassword: current, newPassword: password,
                })
                props.changed(result.sessionOnly)
            } else if (register) {
                setPassword('')
                props.enter(await call<Person>('register', {
                    server: props.server, displayName: name.trim(), email: email.trim(), password, acceptedTermsVersion: terms,
                }))
            } else {
                const signed = await call<Person | null>('resetPassword', {
                    server: props.server, email: email.trim(), code: current.trim(), newPassword: password,
                })
                if (signed) props.enter(signed, true)
                else props.back(email.trim())
            }
        } catch (error) {
            const problem = accountProblem(action, error)
            if (register && problem.status === 404) props.closed()
            else if (change && problem.status === 401) {
                setCurrent('')
                setPassword('')
                await props.logout(problem.message)
            } else {
                setError(problem.message)
                if (change && problem.status === 400) requestAnimationFrame(() => currentField.current?.focus())
            }
        } finally {
            pending.current = false
            setBusy(false)
        }
    }

    return (
        <>
            {!change && <ServerChoice server={props.server} changeServer={props.changeServer} disabled={busy} />}
            {reset && <T>Ask the server operator for a one-time reset code for your account.</T>}
            {register && (
                <View style={s.group}>
                    <T kind="name">Display name</T>
                    <Input label="Display name" placeholder="" testID="RegisterName" autoCapitalize="words"
                        maxLength={200} value={name} onChangeText={setName} editable={!busy}
                        returnKeyType="next" submitBehavior="submit" onSubmitEditing={() => emailField.current?.focus()} />
                </View>
            )}
            {!change && (
                <View style={s.group}>
                    <T kind="name">Email address</T>
                    <Input label="Email address" placeholder="" testID={register ? 'RegisterEmail' : 'ResetEmail'}
                        ref={emailField} autoCapitalize="none" autoCorrect={false} keyboardType="email-address"
                        autoComplete="username" value={email} onChangeText={setEmail} editable={!busy}
                        returnKeyType="next" submitBehavior="submit"
                        onSubmitEditing={() => (reset ? currentField : passwordField).current?.focus()} />
                </View>
            )}
            {!register && (
                <View style={s.group}>
                    <T kind="name">{previous}</T>
                    <Input {...secret} label={previous} testID={reset ? 'ResetCode' : 'PasswordCurrent'}
                        ref={currentField} value={current} onChangeText={setCurrent} editable={!busy}
                        returnKeyType="next" submitBehavior="submit" onSubmitEditing={() => passwordField.current?.focus()} />
                </View>
            )}
            <View style={s.group}>
                <T kind="name">{label}</T>
                <T kind="sub">Use at least {minimumPassword} characters.</T>
                <Input {...secret} label={label} ref={passwordField}
                    testID={register ? 'RegisterPassword' : reset ? 'ResetNew' : 'PasswordNew'}
                    value={password} onChangeText={setPassword} editable={!busy} returnKeyType="go" onSubmitEditing={submit} />
            </View>
            {!!terms && (
                <View style={s.row}>
                    <View style={s.fill}><T>{acceptance}</T></View>
                    <SettingSwitch accessibilityLabel={acceptance} value={accepted} onValueChange={accept} disabled={busy} />
                </View>
            )}
            {!!error && <Problem text={error} />}
            {busy && <Pending />}
            <Button title={busy ? working : title} primary disabled={!valid || busy} press={submit} />
            <Button title={change ? 'Keep password' : 'Back to sign in'} disabled={busy}
                press={() => change ? props.close() : props.back()} />
        </>
    )
}
