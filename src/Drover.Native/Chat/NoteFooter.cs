namespace Drover.Native.Chat;

/// <summary>The source of a memory or plan entry wraps in the space left by its actions.</summary>
internal sealed class NoteFooter : Grid
{
    #region Constructors

    internal NoteFooter(TextBlock source, IconButton? edit, IconButton remove)
    {
        ColumnSpacing = Tokens.Number("DvSpace1");
        ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        source.VerticalAlignment = VerticalAlignment.Center;
        Children.Add(source);
        if (edit is not null)
        {
            ColumnDefinitions.Add(new() { Width = GridLength.Auto });
            SetColumn(edit, 1);
            Children.Add(edit);
        }

        ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        SetColumn(remove, ColumnDefinitions.Count - 1);
        remove.HoverInk = "DvDanger";
        Children.Add(remove);
    }

    #endregion
}
