// Contract v1 model connections: what a screen needs to add, test, re-key and remove one.
// Every answer is projected field by field, so nothing the client did not ask for, a key
// included, reaches a screen.

import { readConnections } from './botEditor.ts'
import { DefinitionProblem } from './botDefinition.ts'
import type { Connection } from './client.ts'

export class ModelConnectionProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'ModelConnectionProblem'
    }
}

export type ModelProviderKind = {
    kind: string
    displayName: string
    /** `required` or `optional`. The server takes a connection without a key, so the form holds this rule. */
    keyRule: string
    /** `required` when the person gives the server's address, `fixed` when the provider has one. */
    addressRule: string
    keyHint: string | null
    addressHint: string | null
}

export type ModelConnectionTest = {
    succeeded: boolean
    failure: string | null
    message: string
    connection: Connection
}

/** The kinds a key or an address connects. A sign-in kind cannot be created this way. */
export function readProviderKinds(value: unknown): ModelProviderKind[] {
    if (!Array.isArray(value)) throw unreadable('providers')
    return value
        .map((item) => objectOf(item, 'providers'))
        .filter((record) => record.signIn !== true)
        .map((record) => ({
            kind: text(record, 'kind'),
            displayName: text(record, 'displayName'),
            keyRule: text(record, 'keyRule'),
            addressRule: text(record, 'addressRule'),
            keyHint: optionalText(record, 'keyHint'),
            addressHint: optionalText(record, 'addressHint'),
        }))
}

export function readModelConnection(value: unknown): Connection {
    try {
        return readConnections([value])[0]
    } catch (error) {
        if (error instanceof DefinitionProblem) throw unreadable('connection')
        throw error
    }
}

export function readConnectionTest(value: unknown): ModelConnectionTest {
    const record = objectOf(value, 'connection test')
    if (typeof record.succeeded !== 'boolean') throw unreadable('connection test')
    return {
        succeeded: record.succeeded,
        failure: optionalText(record, 'failure'),
        message: text(record, 'message'),
        connection: readModelConnection(record.connection),
    }
}

function objectOf(value: unknown, what: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable(what)
    return value as Record<string, unknown>
}

function text(record: Record<string, unknown>, field: string): string {
    const value = record[field]
    if (typeof value !== 'string') throw unreadable(field)
    return value
}

function optionalText(record: Record<string, unknown>, field: string): string | null {
    const value = record[field]
    return typeof value === 'string' && value ? value : null
}

function unreadable(field: string): ModelConnectionProblem {
    return new ModelConnectionProblem(`The server’s ${field} could not be read.`)
}
