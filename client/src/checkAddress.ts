import type { Request } from './client.ts'

// Only the transport can turn an untrusted draft into a credential destination.
export async function checkAddress(request: Request, address: string): Promise<string> {
    if (!address.trim()) throw new Error('Enter the address of your DroverHand server.')
    const result = await request<{ address: string }>('checkServer', { address })
    if (!result?.address) throw new Error('Couldn’t check this server. Check the address and try again.')
    return result.address
}
