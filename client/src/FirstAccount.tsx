import { Pending } from './Feedback'
import React, { useRef, useState } from 'react'
import { ScrollView, TextInput, View } from 'react-native'
import { ServerChoice } from './ServerChoice'
import { useBackAction } from './bridge'
import { call, type Person } from './client'
import { Button, Input, Problem, T, s } from './ui'

type Props = {
    server: string
    requiresCode: boolean
    changeServer?: () => void
    enter: (person: Person) => void
    signIn: (closed: boolean) => void
}

export default function FirstAccount({ server, requiresCode, changeServer, enter, signIn }: Props) {
    const [name, setName] = useState('')
    const [email, setEmail] = useState('')
    const [password, setPassword] = useState('')
    const [code, setCode] = useState('')
    const [error, setError] = useState('')
    const [busy, setBusy] = useState(false)
    const pending = useRef(false)
    const form = useRef<React.ComponentRef<typeof ScrollView>>(null)
    const emailInput = useRef<React.ComponentRef<typeof TextInput>>(null)
    const codeInput = useRef<React.ComponentRef<typeof TextInput>>(null)
    const passwordInput = useRef<React.ComponentRef<typeof TextInput>>(null)
    const valid = name.trim() && email.trim() && (!requiresCode || code.trim()) && password.length >= 12
    useBackAction(true, () => {
        if (!pending.current) signIn(false)
    })

    function revealSubmit() {
        if (passwordInput.current?.isFocused()) form.current?.scrollToEnd({ animated: false })
    }

    async function create() {
        if (!valid || pending.current) return
        pending.current = true
        setBusy(true)
        setError('')
        setCode('')
        setPassword('')
        try {
            enter(await call<Person>('createFirstAccount', {
                server,
                displayName: name.trim(),
                email: email.trim(),
                password,
                setupCode: requiresCode ? code.trim() : null,
            }))
        } catch (error) {
            // A proxy can repeat the submitted credentials in its error response.
            const status = error instanceof Error && 'status' in error ? error.status : undefined
            if (status === 404) signIn(true)
            else if (status === 403 && requiresCode)
                setError('Check the latest setup code in the server log and enter your password again.')
            else if (status === 400 || status === 422)
                setError('Check your name and email address, then fill in the cleared fields again.')
            else if (status === 429) setError('Too many attempts. Wait a minute and try again.')
            else setError('Couldn’t confirm account creation. Try signing in before creating the account again.')
        } finally {
            pending.current = false
            setBusy(false)
        }
    }

    return (
        <ScrollView
            ref={form}
            onLayout={revealSubmit}
            keyboardShouldPersistTaps="handled"
            contentContainerStyle={[s.page, { maxWidth: s.dialog.maxWidth, flexGrow: 1, justifyContent: 'center' }]}
        >
            <T kind="title" center={!!changeServer}>Create your account</T>
            <ServerChoice server={server} changeServer={changeServer} disabled={busy} />
            <T>You’ll own this server’s first space. Next, connect a model and create your first bot.</T>
            <View style={s.group}>
                <T kind="name">Display name</T>
                <Input
                    label="Display name"
                    placeholder=""
                    autoCapitalize="words"
                    value={name}
                    onChangeText={setName}
                    editable={!busy}
                    returnKeyType="next"
                    submitBehavior="submit"
                    onSubmitEditing={() => emailInput.current?.focus()}
                />
            </View>
            <View style={s.group}>
                <T kind="name">Email address</T>
                <Input
                    ref={emailInput}
                    label="Email address"
                    placeholder=""
                    keyboardType="email-address"
                    autoCapitalize="none"
                    autoCorrect={false}
                    value={email}
                    onChangeText={setEmail}
                    editable={!busy}
                    returnKeyType="next"
                    submitBehavior="submit"
                    onSubmitEditing={() => (requiresCode ? codeInput : passwordInput).current?.focus()}
                />
            </View>
            {requiresCode && (
                <View style={s.group}>
                    <T kind="name">Setup code</T>
                    <T kind="sub">Use the code from the latest server startup log.</T>
                    <Input
                        ref={codeInput}
                        label="Setup code"
                        placeholder=""
                        secureTextEntry
                        autoComplete="off"
                        importantForAutofill="no"
                        autoCapitalize="none"
                        autoCorrect={false}
                        value={code}
                        onChangeText={setCode}
                        editable={!busy}
                        returnKeyType="next"
                        submitBehavior="submit"
                        onSubmitEditing={() => passwordInput.current?.focus()}
                    />
                </View>
            )}
            <View style={s.group}>
                <T kind="name">Password</T>
                <T kind="sub">Use at least 12 characters.</T>
                <Input
                    ref={passwordInput}
                    onFocus={revealSubmit}
                    label="Password"
                    placeholder=""
                    secureTextEntry
                    autoComplete="off"
                    importantForAutofill="no"
                    autoCapitalize="none"
                    autoCorrect={false}
                    value={password}
                    onChangeText={(value) => {
                        setPassword(value)
                        setError('')
                    }}
                    editable={!busy}
                    returnKeyType="go"
                    onSubmitEditing={create}
                />
            </View>
            {!!error && <Problem text={error} />}
            {busy && <Pending />}
            <Button primary title={busy ? 'Creating account…' : 'Create account'} disabled={busy || !valid} press={create} />
            <Button title="Sign in instead" disabled={busy} press={() => signIn(false)} />
        </ScrollView>
    )
}
