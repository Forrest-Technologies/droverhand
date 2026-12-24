// The engine formats dates, knows time zones and sorts with the system's ICU. The rest of its Intl
// for Linux is stubs: 1234 becomes "1234.000000", and any text in small letters becomes "lowered".
// index.linux.js loads this file first, so that the shared code gets the right answers.

type Digits = { minimumFractionDigits?: number; maximumFractionDigits?: number }

/** Writes a number as the English text of the app has it, such as 1,234.5. */
export function numberText(
    value: number,
    { minimumFractionDigits: least = 0, maximumFractionDigits: most = Math.max(least, 3) }: Digits = {},
) {
    // Above this, toFixed answers with an exponent.
    if (!Number.isFinite(value) || Math.abs(value) >= 1e21) return String(value)
    const [whole, part = ''] = value.toFixed(most).split('.')
    const digits = part.slice(0, least) + part.slice(least).replace(/0+$/, '')
    return whole.replace(/\B(?=(\d{3})+$)/g, ',') + (digits && '.' + digits)
}

Number.prototype.toLocaleString = function (_locales?: unknown, digits?: Digits) {
    return numberText(this.valueOf(), digits)
}
String.prototype.toLocaleLowerCase = String.prototype.toLowerCase
String.prototype.toLocaleUpperCase = String.prototype.toUpperCase
