namespace Drover.Presentation.ViewModels;

/// <summary>
/// The searchable catalog of one provider. Paging moves over complete batches, so the last few models never
/// bring back rows from the page just read. A changed filter starts from the first match.
/// </summary>
public sealed class ModelCatalogWindow
{
    #region Private Fields

    private readonly ListWindow<ModelCatalogResponse[]> pages = new(batch => batch[0].Model)
    {
        StartAtBeginning = true,
        Page = 1,
        Step = 1,
        Most = 1,
    };

    private IReadOnlyList<ModelCatalogResponse> catalog = [];

    private string filter = string.Empty;

    private int count;

    #endregion

    #region Constants

    private const int PageSize = 10;

    #endregion

    #region Properties

    public IReadOnlyList<ModelCatalogResponse> Shown => pages.Shown.Count == 0 ? [] : pages.Shown[0];

    public bool HasSearch => catalog.Count > PageSize || filter.Length > 0;

    public bool HasPrevious => pages.Earlier > 0;

    public bool HasNext => pages.Later > 0;

    public string Range
    {
        get
        {
            var start = pages.Earlier * PageSize;
            return count == 0 ? string.Empty : $"{start + 1}–{start + Shown.Count} of {count}";
        }
    }

    #endregion

    #region Public Methods

    /// <summary>A model update keeps the reader on the same page if it still exists.</summary>
    public void Show(IReadOnlyList<ModelCatalogResponse> entries)
    {
        catalog = entries;
        Apply();
    }

    public void Find(string query)
    {
        filter = query.Trim();
        pages.Show([]);
        Apply();
    }

    public bool Previous() => pages.ShowEarlier();

    public bool Next() => pages.ShowLater();

    #endregion

    #region Private Methods

    private void Apply()
    {
        var matches = filter.Length == 0 ? catalog : catalog.Where(entry =>
            entry.DisplayName.Contains(filter, StringComparison.OrdinalIgnoreCase)
            || entry.Model.Contains(filter, StringComparison.OrdinalIgnoreCase));
        ModelCatalogResponse[][] batches = [.. matches.Chunk(PageSize)];
        count = batches.Sum(batch => batch.Length);
        pages.Show(batches);
    }

    #endregion
}
