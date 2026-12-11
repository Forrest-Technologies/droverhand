namespace Drover.Domain.Memory;

/// <summary>Shared character costs for a recalled fact as the agent renders it.</summary>
public static class RecallTextBudget
{
    #region Public Methods

    public static int FactLineCharacters(string fact)
    {
        var flat = NoteText.Flatten(fact);
        return 4 + flat.Length + flat.Count(character => character is '\\' or '"');
    }

    #endregion
}
