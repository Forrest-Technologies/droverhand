// The engine formats dates, knows time zones and sorts with the system's ICU. The rest of its Intl
// for Linux is stubs: 1234 becomes "1234.000000", and any text in small letters becomes "lowered".
// index.linux.js loads this file first, so that the shared code gets the right answers.

type Digits = { minimumFractionDigits?: number; maximumFractionDigits?: number }

/** Writes a number as the English text of the app has it, such as 1,234.5. */
export function numberText(
    value: number,
    { minimumFractionDigits: least = 0, maximumFractionDigits: most = Math.max(least, 3) }: Digits = {},
) {
    // From here on, the text of a number has an exponent.
    if (!Number.isFinite(value) || Math.abs(value) >= 1e21) return String(value)
    // toFixed rounds what the computer stores, which for 0.0375 is a little less than that.
    const [written, zeros] = String(Math.abs(value)).split('e-')
    const [ones, rest = ''] = zeros ? ['0', '0'.repeat(+zeros - 1) + written.replace('.', '')] : written.split('.')
    const kept = BigInt(ones + rest.slice(0, most).padEnd(most, '0')) + BigInt(rest.charAt(most) >= '5' ? 1 : 0)
    const all = String(kept).padStart(most + 1, '0')
    const part = all.slice(all.length - most)
    const digits = part.slice(0, least) + part.slice(least).replace(/0+$/, '')
    return (value < 0 || Object.is(value, -0) ? '-' : '')
        + all.slice(0, all.length - most).replace(/\B(?=(\d{3})+$)/g, ',') + (digits && '.' + digits)
}

Number.prototype.toLocaleString = function (_locales?: unknown, digits?: Digits) {
    return numberText(this.valueOf(), digits)
}
String.prototype.toLocaleLowerCase = String.prototype.toLowerCase
String.prototype.toLocaleUpperCase = String.prototype.toUpperCase
