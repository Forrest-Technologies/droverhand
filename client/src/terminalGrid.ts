// A display only. Escape sequences cannot send replies, create links, set titles or access the clipboard.
type Cell = { text: string; color?: number; bold?: boolean }
type Page = { lines: Cell[][]; row: number; column: number }
function page(): Page { return { lines: [[]], row: 0, column: 0 } }

export class TerminalGrid {
    columns = 80
    rows = 24
    private screen = page()
    private previous?: Page
    private state: 'text' | 'escape' | 'charset' | 'string' | 'end' | 'csi' = 'text'
    private parameters = ''
    private color?: number
    private bold = false
    private cursor = true

    resize(columns: number, rows: number) {
        this.columns = columns
        this.rows = rows
        for (const p of [this.screen, this.previous]) {
            if (!p) continue
            const offset = Math.max(0, p.row - rows + 1)
            p.lines = p.lines.slice(offset, offset + rows).map(line => line.slice(0, columns))
            p.row -= offset
            p.column = Math.min(columns - 1, p.column)
        }
    }

    private line() {
        return this.screen.lines[this.screen.row] ??= []
    }

    private next() {
        if (++this.screen.row >= this.rows) {
            this.screen.lines.shift()
            this.screen.row--
        }
    }

    write(chunk: string) {
        for (const ch of chunk) {
            if (this.state === 'string' || this.state === 'end') {
                if (ch === '\x07' || ch === '\x9c' || (this.state === 'end' && ch === '\\')) this.state = 'text'
                else this.state = ch === '\x1b' ? 'end' : 'string'
                continue
            }
            if (ch === '\x1b') { this.state = 'escape'; continue }
            if (this.state === 'escape' || ch === '\x9b') {
                this.state = ch === '[' || ch === '\x9b' ? 'csi' : ']P^_X'.includes(ch) ? 'string'
                    : '()*+'.includes(ch) ? 'charset' : 'text'
                this.parameters = ''
                continue
            }
            if (this.state === 'charset') { this.state = 'text'; continue }
            if (this.state === 'csi') {
                if (/[@-~]/.test(ch)) {
                    if (this.parameters.length <= 64) this.command(ch)
                    this.state = 'text'
                } else if (this.parameters.length <= 64) this.parameters += ch
                continue
            }
            const p = this.screen
            if (ch === '\r') p.column = 0
            else if (ch === '\n') this.next()
            else if (ch === '\b') p.column = Math.max(0, p.column - 1)
            else if (ch === '\t') p.column = Math.min(this.columns - 1, (Math.floor(p.column / 8) + 1) * 8)
            else if (/^[\x90\x98\x9d-\x9f]$/.test(ch)) this.state = 'string'
            else if (!/[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]/.test(ch)) this.put(ch)
        }
    }

    private put(ch: string) {
        const p = this.screen
        if (/\p{Mark}/u.test(ch)) {
            const last = this.line()[p.column - 1]
            if (last && last.text.length < 32) last.text += ch
            return
        }
        const wide = /[\u1100-\u115f\u2e80-\ua4cf\uac00-\ud7a3\uf900-\ufaff\uff01-\uff60\p{Emoji_Presentation}]/u.test(ch)
        if (p.column + Number(wide) >= this.columns) {
            p.column = 0
            this.next()
        }
        this.line()[p.column++] = { text: ch, color: this.color, bold: this.bold }
        if (wide) this.line()[p.column++] = { text: '' }
    }

    private command(ch: string) {
        const p = this.screen
        const set = ch === 'h'
        if (this.parameters.startsWith('?')) {
            if (ch !== 'l' && !set) return
            if (this.parameters === '?25') this.cursor = set
            if (this.parameters === '?1049' || this.parameters === '?47' || this.parameters === '?1047') {
                if (set && !this.previous) { this.previous = p; this.screen = page() }
                if (!set && this.previous) { this.screen = this.previous; this.previous = undefined }
            }
            return
        }
        if (!/^[0-9;]*$/.test(this.parameters)) return
        const args = this.parameters.split(';').map(Number)
        const n = args[0] || 1
        switch (ch) {
            case 'A': p.row -= n; break
            case 'B': p.row += n; break
            case 'C': p.column += n; break
            case 'D': p.column -= n; break
            case 'G': p.column = n - 1; break
            case 'd': p.row = n - 1; break
            case 'H': case 'f': p.row = n - 1; p.column = (args[1] || 1) - 1; break
            case 'J':
                if (args[0] === 2 || args[0] === 3) { p.lines = []; return }
                if (args[0] === 0) p.lines.length = p.row + 1
                if (args[0] === 1) for (let i = 0; i < p.row; i++) p.lines[i] = []
                this.erase(args[0])
                return
            case 'K': this.erase(args[0]); return
            case 'm':
                for (const code of args) {
                    if (!code || code === 39) this.color = undefined
                    if (!code || code === 22) this.bold = false
                    if (code === 1) this.bold = true
                    if (code >= 30 && code <= 37) this.color = code - 30
                    if (code >= 90 && code <= 97) this.color = code - 90
                }
                return
            default: return
        }
        p.row = Math.max(0, Math.min(this.rows - 1, p.row))
        p.column = Math.max(0, Math.min(this.columns - 1, p.column))
    }

    private erase(mode: number) {
        if (mode === 0) this.line().splice(this.screen.column)
        if (mode === 1) this.line().fill({ text: ' ' }, 0, this.screen.column + 1)
        if (mode === 2) this.screen.lines[this.screen.row] = []
    }

    lines() {
        const { lines, row, column } = this.screen
        return Array.from({ length: Math.max(lines.length, row + 1) }, (_, y) => {
            const cells = lines[y] ?? []
            const caret = y === row && this.cursor ? Math.min(column, this.columns - 1) : -1
            const runs: (Cell & { cursor: boolean })[] = []
            for (let x = 0; x < Math.max(cells.length, caret + 1); x++) {
                const cell = cells[x] ?? { text: ' ' }
                const last = runs.at(-1)
                if (last && !last.cursor && x !== caret && cell.bold === last.bold && cell.color === last.color) {
                    last.text += cell.text
                } else runs.push({ ...cell, cursor: x === caret })
            }
            return runs
        })
    }
}
