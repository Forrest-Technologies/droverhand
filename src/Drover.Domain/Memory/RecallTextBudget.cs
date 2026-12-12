namespace Drover.Domain.Memory;

/// <summary>Shared character costs for a recalled fact as the agent renders it.</summary>
public static class RecallTextBudget
{
    #region Public Methods

    public static IReadOnlyList<string> DistinctFacts(IEnumerable<string> facts) =>
        [.. facts.Select(fact => NoteText.Flatten(fact ?? string.Empty))
            .Where(fact => fact.Length > 0)
            .Distinct(StringComparer.Ordinal)];

    /// <summary>Includes both quotes and the escape characters in a flattened line.</summary>
    public static int QuotedCharacters(string flat) =>
        2 + flat.Length + flat.Count(character => character is '\\' or '"');

    public static int FactLineCharacters(string fact) => 2 + QuotedCharacters(NoteText.Flatten(fact));

    public static int FactsCharacters(IReadOnlyList<string> facts) =>
        facts.Select(FactLineCharacters).Sum() + Math.Max(0, facts.Count - 1);

    public static int FactsAllowance(int maxCharacters, IReadOnlyList<string> facts, int omittedFacts = 0) =>
        omittedFacts == 0 && FactsCharacters(facts) <= maxCharacters
            ? Math.Max(0, maxCharacters)
            : Math.Max(0, maxCharacters - OmittedNotice(facts.Count + omittedFacts).Length - 2);

    public static string OmittedNotice(int count) =>
        $"{count} recalled {(count == 1 ? "fact" : "facts")} did not fit.";

    #endregion
}
