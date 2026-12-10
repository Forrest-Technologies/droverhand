namespace Drover.Presentation.Code;

/// <summary>
/// The family a language name belongs to: a fence's language, or a file's extension. A name it does not know, or a
/// word that names what a block is rather than its language ("Output"), belongs to none.
/// </summary>
public static class CodeLanguages
{
    #region Private Fields

    private static readonly FrozenDictionary<string, CodeFamily> families = new Dictionary<string, CodeFamily>(StringComparer.OrdinalIgnoreCase)
    {
        ["json"] = CodeFamily.Json,
        ["jsonc"] = CodeFamily.Json,
        ["bash"] = CodeFamily.Shell,
        ["sh"] = CodeFamily.Shell,
        ["shell"] = CodeFamily.Shell,
        ["zsh"] = CodeFamily.Shell,
        ["console"] = CodeFamily.Shell,
        ["cs"] = CodeFamily.CSharp,
        ["csharp"] = CodeFamily.CSharp,
        ["c#"] = CodeFamily.CSharp,
        ["js"] = CodeFamily.JavaScript,
        ["jsx"] = CodeFamily.JavaScript,
        ["mjs"] = CodeFamily.JavaScript,
        ["cjs"] = CodeFamily.JavaScript,
        ["javascript"] = CodeFamily.JavaScript,
        ["ts"] = CodeFamily.JavaScript,
        ["tsx"] = CodeFamily.JavaScript,
        ["typescript"] = CodeFamily.JavaScript,
        ["py"] = CodeFamily.Python,
        ["python"] = CodeFamily.Python,
        ["yaml"] = CodeFamily.Yaml,
        ["yml"] = CodeFamily.Yaml,
        ["xml"] = CodeFamily.Markup,
        ["html"] = CodeFamily.Markup,
        ["htm"] = CodeFamily.Markup,
        ["svg"] = CodeFamily.Markup,
        ["xaml"] = CodeFamily.Markup,
        ["csproj"] = CodeFamily.Markup,
        ["razor"] = CodeFamily.Markup,
        ["sql"] = CodeFamily.Sql,
        ["css"] = CodeFamily.Css,
        ["scss"] = CodeFamily.Css,
        ["diff"] = CodeFamily.Diff,
        ["patch"] = CodeFamily.Diff,
        ["csv"] = CodeFamily.Table,
        ["tsv"] = CodeFamily.Table,
    }.ToFrozenDictionary(StringComparer.OrdinalIgnoreCase);

    // How a language is written for a person to read, whatever short name the fence gave it.
    private static readonly FrozenDictionary<string, string> names = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase)
    {
        ["json"] = "JSON",
        ["jsonc"] = "JSON",
        ["bash"] = "Bash",
        ["sh"] = "Shell",
        ["shell"] = "Shell",
        ["zsh"] = "Zsh",
        ["console"] = "Console",
        ["cs"] = "C#",
        ["csharp"] = "C#",
        ["c#"] = "C#",
        ["js"] = "JavaScript",
        ["jsx"] = "JSX",
        ["mjs"] = "JavaScript",
        ["cjs"] = "JavaScript",
        ["javascript"] = "JavaScript",
        ["ts"] = "TypeScript",
        ["tsx"] = "TSX",
        ["typescript"] = "TypeScript",
        ["py"] = "Python",
        ["python"] = "Python",
        ["yaml"] = "YAML",
        ["yml"] = "YAML",
        ["xml"] = "XML",
        ["html"] = "HTML",
        ["htm"] = "HTML",
        ["svg"] = "SVG",
        ["xaml"] = "XAML",
        ["csproj"] = "MSBuild",
        ["razor"] = "Razor",
        ["sql"] = "SQL",
        ["css"] = "CSS",
        ["scss"] = "SCSS",
        ["diff"] = "Diff",
        ["patch"] = "Diff",
        ["csv"] = "CSV",
        ["tsv"] = "TSV",
        ["c"] = "C",
        ["h"] = "C",
        ["cpp"] = "C++",
        ["c++"] = "C++",
        ["cc"] = "C++",
        ["go"] = "Go",
        ["golang"] = "Go",
        ["rust"] = "Rust",
        ["rs"] = "Rust",
        ["java"] = "Java",
        ["kotlin"] = "Kotlin",
        ["kt"] = "Kotlin",
        ["swift"] = "Swift",
        ["ruby"] = "Ruby",
        ["rb"] = "Ruby",
        ["php"] = "PHP",
        ["lua"] = "Lua",
        ["r"] = "R",
        ["dart"] = "Dart",
        ["fsharp"] = "F#",
        ["f#"] = "F#",
        ["fs"] = "F#",
        ["vb"] = "Visual Basic",
        ["powershell"] = "PowerShell",
        ["ps1"] = "PowerShell",
        ["pwsh"] = "PowerShell",
        ["bat"] = "Batch",
        ["cmd"] = "Batch",
        ["dockerfile"] = "Dockerfile",
        ["docker"] = "Dockerfile",
        ["makefile"] = "Makefile",
        ["make"] = "Makefile",
        ["toml"] = "TOML",
        ["ini"] = "INI",
        ["md"] = "Markdown",
        ["markdown"] = "Markdown",
        ["graphql"] = "GraphQL",
        ["proto"] = "Protobuf",
        ["tex"] = "LaTeX",
        ["latex"] = "LaTeX",
        ["text"] = "Text",
        ["txt"] = "Text",
        ["plaintext"] = "Text",
        ["http"] = "HTTP",
        ["nginx"] = "Nginx",
        ["hcl"] = "HCL",
        ["terraform"] = "Terraform",
        ["tf"] = "Terraform",
    }.ToFrozenDictionary(StringComparer.OrdinalIgnoreCase);

    #endregion

    #region Public Methods

    /// <summary>The family of a language name, or <see cref="CodeFamily.None"/> for a name it does not know.</summary>
    public static CodeFamily FamilyOf(string? language) =>
        language is { Length: > 0 } named && families.TryGetValue(named.Trim(), out var family) ? family : CodeFamily.None;

    /// <summary>
    /// The name a block's label shows for a fence's language: "Python" for <c>py</c>, "C#" for <c>cs</c>. A word it does
    /// not know is shown as it was written, since it may name what the block is ("Output") rather than a language.
    /// </summary>
    public static string NameOf(string language) => names.TryGetValue(language.Trim(), out var name) ? name : language.Trim();

    #endregion
}
