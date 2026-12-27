// Colors code by what each piece is. The rules only find comments, strings, numbers, keys and
// keywords, which is all a reader needs to scan a block, and they never change the text.

export type TokenKind = 'plain' | 'keyword' | 'string' | 'number' | 'comment' | 'property'
export type Token = { text: string; kind: TokenKind }

type Rule = [TokenKind | 'word', string]
type Grammar = { rules: Rule[]; keywords: Set<string>; flags?: string }

/** Past this many characters the rest of a block is drawn without color, so a huge block stays fast. */
export const colorLimit = 20_000

const words = (text: string) => new Set(text.split(/\s+/).filter(Boolean))

const doubleQuoted = '"(?:[^"\\\\\\n]|\\\\.)*"'
const singleQuoted = "'(?:[^'\\\\\\n]|\\\\.)*'"
const blockComment = '/\\*[\\s\\S]*?(?:\\*/|$)'
const lineComment = '//[^\\n]*'
const hashComment = '#[^\\n]*'
const decimal = '\\b\\d[\\d_]*(?:\\.\\d+)?(?:[eE][+-]?\\d+)?\\b|\\b0[xX][\\da-fA-F]+\\b'
const word = '[A-Za-z_$][\\w$]*'

const curlyKeywords = words(`
    abstract as async await base bool boolean break byte case catch chan char class const continue
    decimal default defer delete do double dynamic else enum export extends extension false final
    finally float fn for foreach from fun func function get go guard if impl implements import in
    init inout instanceof int interface internal is let lock long map match mod mut namespace new nil
    null object of operator out override package params private protected protocol pub public range
    readonly ref return sealed select self Self set short static string struct super switch this throw
    throws trait true try type typeof undefined use using val var virtual void when where while yield
`)

const curly: Grammar = {
    rules: [
        ['comment', lineComment],
        ['comment', blockComment],
        ['string', doubleQuoted],
        ['string', singleQuoted],
        ['string', '`(?:[^`\\\\]|\\\\.)*`'],
        ['number', decimal],
        ['word', word],
    ],
    keywords: curlyKeywords,
}

const json: Grammar = {
    rules: [
        ['property', doubleQuoted + '(?=\\s*:)'],
        ['string', doubleQuoted],
        ['number', '-?' + decimal],
        ['word', word],
    ],
    keywords: words('true false null'),
}

const python: Grammar = {
    rules: [
        ['comment', hashComment],
        ['string', '"""[\\s\\S]*?(?:"""|$)'],
        ['string', "'''[\\s\\S]*?(?:'''|$)"],
        ['string', doubleQuoted],
        ['string', singleQuoted],
        ['property', '@[\\w.]+'],
        ['number', decimal],
        ['word', word],
    ],
    keywords: words(`
        and as assert async await break case class continue def del elif else except False finally for
        from global if import in is lambda match None nonlocal not or pass raise return self True try
        while with yield
    `),
}

const shell: Grammar = {
    rules: [
        ['comment', hashComment],
        ['string', doubleQuoted],
        ['string', "'[^']*'"],
        ['property', '\\$\\{[^}\\n]*\\}|\\$\\w+|\\$[@#?$!*-]'],
        ['number', decimal],
        ['word', '[A-Za-z_][\\w-]*'],
    ],
    keywords: words(`
        alias case cd do done echo elif else esac exit export fi for function if in local readonly return
        set source sudo then unset until while
    `),
}

const sql: Grammar = {
    rules: [
        ['comment', '--[^\\n]*'],
        ['comment', blockComment],
        ['string', "'(?:[^']|'')*'"],
        ['property', doubleQuoted],
        ['number', decimal],
        ['word', '[A-Za-z_][\\w]*'],
    ],
    keywords: words(`
        all alter and as asc begin between by case commit create default delete desc distinct drop else
        end exists foreign from function grant group having if in index inner insert into is join key left
        like limit not null offset on or order outer primary references returning revoke right rollback
        select set table then trigger union update values view when where with
    `),
    flags: 'i',
}

const yaml: Grammar = {
    rules: [
        ['comment', hashComment],
        ['property', '[\\w.\\-]+(?=:(?:[ \\t]|$))'],
        ['string', doubleQuoted],
        ['string', singleQuoted],
        ['number', decimal],
        ['word', word],
    ],
    keywords: words('true false null yes no on off'),
    flags: 'm',
}

const markup: Grammar = {
    rules: [
        ['comment', '<!--[\\s\\S]*?(?:-->|$)'],
        ['keyword', '</?[A-Za-z][\\w:.-]*'],
        ['property', '[A-Za-z_:][\\w:.-]*(?==)'],
        ['string', doubleQuoted],
        ['string', singleQuoted],
    ],
    keywords: new Set(),
}

const css: Grammar = {
    rules: [
        ['comment', blockComment],
        ['comment', lineComment],
        ['string', doubleQuoted],
        ['string', singleQuoted],
        ['keyword', '@[\\w-]+'],
        ['number', '#[\\da-fA-F]{3,8}\\b'],
        ['property', '[\\w-]+(?=\\s*:[^:])'],
        ['number', '-?\\d*\\.?\\d+(?:px|em|rem|vh|vw|dvh|ch|fr|deg|ms|s|%)?\\b'],
    ],
    keywords: new Set(),
}

const grammars: Record<string, Grammar> = { curly, json, python, shell, sql, yaml, markup, css }

const languages: Record<string, { name: string; grammar?: string }> = {
    json: { name: 'JSON', grammar: 'json' },
    jsonc: { name: 'JSON', grammar: 'json' },
    javascript: { name: 'JavaScript', grammar: 'curly' },
    js: { name: 'JavaScript', grammar: 'curly' },
    jsx: { name: 'JSX', grammar: 'curly' },
    mjs: { name: 'JavaScript', grammar: 'curly' },
    typescript: { name: 'TypeScript', grammar: 'curly' },
    ts: { name: 'TypeScript', grammar: 'curly' },
    tsx: { name: 'TSX', grammar: 'curly' },
    java: { name: 'Java', grammar: 'curly' },
    kotlin: { name: 'Kotlin', grammar: 'curly' },
    kt: { name: 'Kotlin', grammar: 'curly' },
    swift: { name: 'Swift', grammar: 'curly' },
    c: { name: 'C', grammar: 'curly' },
    h: { name: 'C', grammar: 'curly' },
    cpp: { name: 'C++', grammar: 'curly' },
    'c++': { name: 'C++', grammar: 'curly' },
    csharp: { name: 'C#', grammar: 'curly' },
    cs: { name: 'C#', grammar: 'curly' },
    'c#': { name: 'C#', grammar: 'curly' },
    go: { name: 'Go', grammar: 'curly' },
    golang: { name: 'Go', grammar: 'curly' },
    rust: { name: 'Rust', grammar: 'curly' },
    rs: { name: 'Rust', grammar: 'curly' },
    php: { name: 'PHP', grammar: 'curly' },
    dart: { name: 'Dart', grammar: 'curly' },
    scala: { name: 'Scala', grammar: 'curly' },
    python: { name: 'Python', grammar: 'python' },
    py: { name: 'Python', grammar: 'python' },
    bash: { name: 'Bash', grammar: 'shell' },
    sh: { name: 'Shell', grammar: 'shell' },
    shell: { name: 'Shell', grammar: 'shell' },
    zsh: { name: 'Zsh', grammar: 'shell' },
    console: { name: 'Shell', grammar: 'shell' },
    sql: { name: 'SQL', grammar: 'sql' },
    postgresql: { name: 'SQL', grammar: 'sql' },
    yaml: { name: 'YAML', grammar: 'yaml' },
    yml: { name: 'YAML', grammar: 'yaml' },
    toml: { name: 'TOML', grammar: 'yaml' },
    html: { name: 'HTML', grammar: 'markup' },
    xml: { name: 'XML', grammar: 'markup' },
    svg: { name: 'SVG', grammar: 'markup' },
    vue: { name: 'Vue', grammar: 'markup' },
    css: { name: 'CSS', grammar: 'css' },
    scss: { name: 'SCSS', grammar: 'css' },
    less: { name: 'Less', grammar: 'css' },
    text: { name: 'Text' },
    txt: { name: 'Text' },
    plaintext: { name: 'Text' },
    markdown: { name: 'Markdown' },
    md: { name: 'Markdown' },
}

const compiled = new Map<string, RegExp>()

function pattern(id: string, grammar: Grammar) {
    let found = compiled.get(id)
    if (!found) {
        found = new RegExp(grammar.rules.map(([, source]) => `(${source})`).join('|'), 'g' + (grammar.flags ?? ''))
        compiled.set(id, found)
    }
    found.lastIndex = 0
    return found
}

/** The name a person reads for a fence's language, or the language as written when it is not known. */
export function languageName(language?: string) {
    const given = language?.trim()
    if (!given) return
    return languages[given.toLowerCase()]?.name ?? given
}

/** Splits code into pieces by kind. Joining the pieces gives back the code exactly. */
export function highlight(code: string, language?: string): Token[] {
    const id = languages[language?.trim().toLowerCase() ?? '']?.grammar
    const grammar = id && grammars[id]
    if (!id || !grammar || !code) return code ? [{ text: code, kind: 'plain' }] : []
    const colored = code.slice(0, colorLimit)
    const tokens: Token[] = []
    const push = (text: string, kind: TokenKind) => {
        const last = tokens.at(-1)
        if (last && last.kind === kind) last.text += text
        else tokens.push({ text, kind })
    }
    const search = pattern(id, grammar)
    let from = 0
    for (let match = search.exec(colored); match; match = search.exec(colored)) {
        if (!match[0]) {
            search.lastIndex++
            continue
        }
        if (match.index > from) push(colored.slice(from, match.index), 'plain')
        const rule = grammar.rules[match.slice(1).findIndex((group) => group !== undefined)]
        const kind = rule[0] === 'word'
            ? grammar.keywords.has(grammar.flags?.includes('i') ? match[0].toLowerCase() : match[0]) ? 'keyword' : 'plain'
            : rule[0]
        push(match[0], kind)
        from = match.index + match[0].length
    }
    if (from < code.length) push(code.slice(from), 'plain')
    return tokens
}
