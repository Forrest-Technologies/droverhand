import type { FetchLike } from './http.ts'

/** Present only when #1851 has not landed `appleFetch`. The Apple entry fails closed. */
export const appleFetch: FetchLike | undefined = undefined
