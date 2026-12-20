// The four computers.page actions for the #1854 smoke. The "computer" is only an identity held in
// memory: it trades a generated code over v1 and asks to refresh its credential. It offers no
// folders, agents or screen, claims no job and runs nothing. Codes and tokens are never printed,
// written or passed to check() as a value.
import { ConnectorProblem } from '../src/connectors.ts'

const computerName = 'Sample 1854 computer'
const codePattern = /^[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}$/
const unknownBot = '00000000-0000-4000-8000-000000000005'
const unknownBotRefusal = 'One of those bots is not in this space. Load the list again and choose.'

// `expire` moves one unused code's expiry into the past in the disposable database, so the smoke
// does not wait out its ten minutes. `logs` returns the server's and worker's output.
export async function exerciseConnectors({ origin, request, scope, botName, expire, logs, check, refuse }) {
    const bot = (await request('bots', scope)).find((item) => item.name === botName)
    check(Boolean(bot), 'connector sample bot listed', true)
    const listed = () => request('connectors', scope)
    const none = async (step) => {
        const computers = await listed()
        check(computers.length === 0, step, 0, computers.length)
    }
    await none('computers initially empty')

    const secrets = []
    const newCode = async () => {
        const before = Date.now()
        const pairing = await request('createConnectorPairing', scope)
        secrets.push(pairing.code, pairing.code.replaceAll('-', ''))
        check(codePattern.test(pairing.code), 'pairing code has three groups of four', true)
        const lifetime = Date.parse(pairing.expiresAt) - before
        check(lifetime > 9 * 60_000 && lifetime < 11 * 60_000, 'pairing code lasts about ten minutes', true)
        return pairing
    }
    // What a computer sends. No cookie and no member token: the code or refresh token is all it has.
    const asComputer = async (route, body) => {
        const response = await fetch(`${origin}/api/connector/${route}`, {
            method: 'POST',
            headers: { accept: 'application/json', 'content-type': 'application/json' },
            body: JSON.stringify(body),
            redirect: 'manual',
        })
        // A parse error would quote the body, which can hold tokens.
        return { status: response.status, value: await response.json().catch(() => null) }
    }
    const pair = ({ code }) => asComputer('pair', { code, name: computerName, platform: 'linux', version: null })
    const notPaired = async (pairing, step) => {
        const { status } = await pair(pairing)
        check(status === 401, step, 401, status)
    }

    const superseded = await newCode()
    await none('unused code lists no computer')
    const lapsed = await newCode()
    await notPaired(superseded, 'superseded pairing code refused')
    await expire(lapsed.connectorId)
    await notPaired(lapsed, 'expired pairing code refused')
    const pairing = await newCode()
    const paired = await pair(pairing)
    check(paired.status === 200, 'simulated computer paired', 200, paired.status)
    check(paired.value?.connectorId === pairing.connectorId, 'paired the computer the code was for', true)
    let refreshToken = paired.value.refreshToken
    check(typeof refreshToken === 'string' && refreshToken.length > 0, 'pairing issued a credential', true)
    secrets.push(paired.value.accessToken, refreshToken)
    await notPaired(pairing, 'used pairing code refused')

    const computers = await listed()
    check(computers.length === 1, 'one computer listed after three codes', 1, computers.length)
    const [computer] = computers
    check(
        computer.id === pairing.connectorId && computer.name === computerName && computer.platform === 'linux',
        'listed computer id, name and platform',
        true,
    )
    check(
        computer.folders.length === 0 && computer.agents.length === 0 && computer.screen === null,
        'computer offers no folders, agents or screen',
        true,
    )
    check(!computer.allowRoutines && !computer.allowShared, 'computer switches start off', true)
    check(computer.connected === true, 'just-paired computer reads as connected', true)
    const choice = (item, only, ids) =>
        item?.onlyChosenBots === only &&
        item.chosenBots.length === ids.length &&
        item.chosenBots.every((chosen, index) => chosen.id === ids[index] && chosen.name === botName)
    check(choice(computer, false, []), 'every bot may use a new computer', true)

    const target = { ...scope, connectorId: computer.id }
    const unconfirmed = async (action, args, step) => {
        const error = await refuse(request(action, { ...target, ...args }), step)
        check(error instanceof ConnectorProblem, `${step} by the client`, true)
    }
    const stored = async (only, ids, step) => {
        const now = await listed()
        check(now.length === 1 && choice(now[0], only, ids), step, true)
    }
    const choose = async (only, ids, step) => {
        const answer = await request('setConnectorBots', {
            ...target,
            onlyChosenBots: only,
            botIds: ids,
            confirmed: true,
        })
        check(answer.id === computer.id && choice(answer, only, ids), step, true)
        await stored(only, ids, `${step}, after reload`)
    }

    await unconfirmed('setConnectorBots', { onlyChosenBots: true, botIds: [bot.id] }, 'unconfirmed bot choice refused')
    await unconfirmed(
        'setConnectorBots',
        { onlyChosenBots: true, botIds: [bot.id], confirmed: false },
        'false-confirmed bot choice refused',
    )
    await stored(false, [], 'refused bot choices changed nothing')
    await choose(true, [bot.id], 'computer limited to the sample bot')
    const unknown = await refuse(
        request('setConnectorBots', { ...target, onlyChosenBots: true, botIds: [unknownBot], confirmed: true }),
        'unknown bot choice refused',
        { status: 400 },
    )
    check(unknown.message === unknownBotRefusal, 'unknown bot refusal sentence', true)
    await stored(true, [bot.id], 'unknown bot changed nothing')
    await choose(false, [bot.id], 'list kept with the limit off')
    await choose(true, [], 'computer limited to no bot')

    await unconfirmed('removeConnector', {}, 'unconfirmed computer removal refused')
    await unconfirmed('removeConnector', { confirmed: false }, 'false-confirmed computer removal refused')
    await stored(true, [], 'refused removals kept the computer')
    const kept = await asComputer('refresh', { refreshToken })
    check(kept.status === 200, 'credential refreshes before removal', 200, kept.status)
    refreshToken = kept.value.refreshToken
    secrets.push(kept.value.accessToken, refreshToken)

    const removed = await request('removeConnector', { ...target, confirmed: true })
    check(removed === undefined, 'removed computer result', true)
    await none('removed computer gone from the list')
    const revoked = await asComputer('refresh', { refreshToken })
    check(revoked.status === 401, 'credential refused after removal', 401, revoked.status)
    await refuse(request('removeConnector', { ...target, confirmed: true }), 'repeat computer removal refused', {
        status: 404,
    })
    await refuse(
        request('setConnectorBots', { ...target, onlyChosenBots: false, botIds: [], confirmed: true }),
        'bot choice for a removed computer refused',
        { status: 404 },
    )

    const output = await logs()
    check(output.length > 0, 'server output captured', true)
    check(
        secrets.every((value) => typeof value === 'string' && value.length > 0 && !output.includes(value)),
        'server output holds no pairing code or computer token',
        true,
    )
}
