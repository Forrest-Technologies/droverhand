namespace Drover.Presentation.ViewModels.ModelPicker;

/// <summary>
/// The model picker without its drawing: every model in one continuous list grouped by connection, favorites on top,
/// instant search, and the options the highlighted model really supports. The list goes through one
/// <see cref="ListWindow{T}"/> page that grows both ways as the view reports the reader near either end, so every
/// model is reachable by scrolling alone and what is drawn stays bounded. Nothing here knows a Uno or WinUI type.
/// </summary>
public sealed class ModelPickerViewModel : ObservableObject
{
    #region Private Fields

    private const int PageSize = 40;

    private const int MostEntries = 200;

    private const int KeysPerPage = 10;

    private const string DefaultSectionKey = "default";

    private const string AddSectionKey = "add";

    private const string DefaultLabel = "Use the bot's default";

    private const string FallbackConnectionName = "Models on this connection";

    // Each group is a plain letter followed by the letters with marks that fold to it.
    private static readonly FrozenDictionary<char, char> unaccented = new[]
    {
        "aàáâãäåāăą",
        "cçćĉċč",
        "dďđ",
        "eèéêëēĕėęě",
        "gĝğġģ",
        "hĥħ",
        "iìíîïĩīĭįı",
        "jĵ",
        "kķ",
        "lĺļľŀł",
        "nñńņň",
        "oòóôõöøōŏő",
        "rŕŗř",
        "sśŝşš",
        "tţť",
        "uùúûüũūŭůűų",
        "wŵ",
        "yýÿŷ",
        "zźżž",
    }
        .SelectMany(group => group[1..].Select(letter => KeyValuePair.Create(letter, group[0])))
        .ToFrozenDictionary();

    private ModelPickerInput input = new([], [], new(null, null, null, null));

    private ModelPickerChoice current = new(null, null, null, null);

    private bool followsBot;

    private HashSet<(Guid ConnectionId, string Model)> starred = [];

    private List<ModelPickerEntry> entries = [];

    private List<ModelPickerSection> sectionList = [];

    private IReadOnlyList<ModelPickerSection> sections = [];

    private ListWindow<ModelPickerEntry> window = NewWindow();

    private ModelPickerState baseState = ModelPickerState.Loading;

    private string query = string.Empty;

    private string? highlightedKey;

    private string? sectionInView;

    #endregion

    #region Properties

    /// <summary>Raised with the whole wanted state when a choice is made. The owner sends it to the server.</summary>
    public Func<ModelPickerChoice, Task>? Chosen { get; set; }

    /// <summary>Saves a favorite for the signed-in person. A failure puts the star back.</summary>
    public Func<Guid, string, bool, Task>? SaveFavorite { get; set; }

    /// <summary>Reports a failure through the toast path.</summary>
    public Action<string, ToastKind>? Notice { get; set; }

    /// <summary>The models chosen lately on this device, newest first. Footer only: a picker without it has no Recent section.</summary>
    public Func<IReadOnlyList<ModelRef>>? RecentModels { get; set; }

    /// <summary>Where a favorite that could not be saved is logged.</summary>
    public ILogger Logger { get; set; } = Microsoft.Extensions.Logging.Abstractions.NullLogger.Instance;

    /// <summary>Loads the models again after a failure.</summary>
    public Func<Task>? OnRetry { get; set; }

    /// <summary>What the picker shows now: the list, or the one thing it has to say instead.</summary>
    public ModelPickerState State =>
        baseState is ModelPickerState.Ready && IsSearching && !HasChoosableOrUnavailable()
            ? ModelPickerState.NoMatch
            : baseState;

    /// <summary>The sentence for a state without a list, empty while there is a list.</summary>
    public string StateMessage => State switch
    {
        ModelPickerState.Loading => "Loading the models.",
        ModelPickerState.Failed => "DroverHand could not load the models.",
        ModelPickerState.Empty => "No model can answer yet.",
        ModelPickerState.NoMatch => $"No model matches \"{query}\".",
        _ => string.Empty,
    };

    /// <summary>The one action of a state without a list, or null when it has none.</summary>
    public string? StateActionLabel => State switch
    {
        ModelPickerState.Failed => "Try again",
        ModelPickerState.Empty => "Manage model connections",
        ModelPickerState.NoMatch => "Clear the search",
        _ => null,
    };

    /// <summary>Where the action of the Empty state goes. Null for the actions that do something here.</summary>
    public string? StateActionHref => State is ModelPickerState.Empty ? Addresses.Models : null;

    /// <summary>What the person typed, trimmed. Filters instantly on every change.</summary>
    public string Query
    {
        get => query;
        set
        {
            var text = value.Trim();
            if (string.Equals(text, query, StringComparison.Ordinal))
            {
                return;
            }

            query = text;
            Rebuild(keepHighlight: true, firstResult: true);
        }
    }

    /// <summary>The entries on the page, in the list's order.</summary>
    public IReadOnlyList<ModelPickerEntry> Shown => window.Shown;

    /// <summary>How many entries the whole list holds. Only the page is ever drawn.</summary>
    public int TotalCount => entries.Count;

    /// <summary>The sections, in the list's order, for the rail.</summary>
    public IReadOnlyList<ModelPickerSection> Sections => sections;

    /// <summary>The entry the keyboard stands on, or null while there is no list.</summary>
    public ModelPickerEntry? Highlighted => highlightedKey is null ? null : entries.FirstOrDefault(entry => entry.Key == highlightedKey);

    /// <summary>
    /// The efforts of the highlighted model, the model's default first and then only the levels it takes. Empty when
    /// it takes none, so the view shows no panel for it.
    /// </summary>
    public IReadOnlyList<ModelPickerOption> EffortOptions
    {
        get
        {
            if (Highlighted is not { IsBotDefault: false, TakenEfforts.Count: > 0 } entry)
            {
                return [];
            }

            var effort = EffectiveEffort(entry);
            return
            [
                new(string.Empty, ModelPickerWords.ModelDefault, effort.Length == 0),
                .. entry.TakenEfforts.Select(level => new ModelPickerOption(level, ModelPickerWords.Effort(level), SameLevel(level, effort))),
            ];
        }
    }

    /// <summary>Off, when needed and always for the highlighted model, only when it has web search.</summary>
    public IReadOnlyList<ModelPickerOption> WebSearchOptions
    {
        get
        {
            if (Highlighted is not { IsBotDefault: false, HasWebSearch: true } entry)
            {
                return [];
            }

            var mode = EffectiveWebSearch(entry);
            return [.. ModelPickerWords.WebSearch.Select(option => new ModelPickerOption(option.Value, option.Label, option.Value == mode))];
        }
    }

    /// <summary>True when the highlighted model has any option, so the view shows the panel. False shows no panel.</summary>
    public bool HasOptions => EffortOptions.Count > 0 || WebSearchOptions.Count > 0;

    /// <summary>
    /// The model that answers now and the effort in effect when it takes one: <c>{model} · {Level}</c>. With the bot's
    /// own model and the bot's effort it shows the bot's effort.
    /// </summary>
    public string ChipLabel
    {
        get
        {
            var option = FindOption(current.ConnectionId, current.Model);
            var name = option?.Name ?? input.CurrentName ?? current.Model ?? string.Empty;
            var effort = CurrentEffort;
            return effort.Length > 0 && option?.ReasoningEfforts?.Any(level => SameLevel(level, effort)) is true
                ? $"{name} · {ModelPickerWords.Effort(effort)}"
                : name;
        }
    }

    /// <summary>The choice the picker believes is current: the model that answers with the conversation's own effort and web search.</summary>
    public ModelPickerChoice Current => current;

    private bool IsSearching => query.Length > 0;

    #endregion

    #region Public Methods

    /// <summary>Says the models are on their way.</summary>
    public void ShowLoading()
    {
        baseState = ModelPickerState.Loading;
        Changed();
    }

    /// <summary>Says the models could not be loaded, with the one action to try again.</summary>
    public void ShowFailed()
    {
        baseState = ModelPickerState.Failed;
        Changed();
    }

    /// <summary>
    /// Takes what the server offers. The search and the highlight stay when they still apply, so a list that loads
    /// again does not move the reader.
    /// </summary>
    public void Offer(ModelPickerInput offered)
    {
        input = offered;
        current = offered.Current;
        followsBot = offered.FollowsBot;
        starred = [.. offered.Models.Where(option => option.Favorite).Select(option => (option.ConnectionId ?? Guid.Empty, option.Model))];
        baseState = offered.Models.Count == 0 && offered.Unavailable.Count == 0 ? ModelPickerState.Empty : ModelPickerState.Ready;
        Rebuild(keepHighlight: true, firstResult: false);
    }

    /// <summary>Takes the choice that answers now, after something outside the picker changed it, such as the bot editor's draft.</summary>
    public void UpdateCurrent(ModelPickerChoice choice, bool followsBotNow = false)
    {
        current = choice;
        followsBot = followsBotNow;
        Rebuild(keepHighlight: true, firstResult: false);
    }

    /// <summary>
    /// Opens the picker: the search is cleared and the highlight goes to the current model, jumping the page to it,
    /// or to the first model when the current one is not listed.
    /// </summary>
    public void Open()
    {
        query = string.Empty;
        Rebuild(keepHighlight: false, firstResult: false);
    }

    /// <summary>Clears the search.</summary>
    public void ClearSearch() => Query = string.Empty;

    /// <summary>Tries the load again after a failure.</summary>
    public async Task Retry()
    {
        if (OnRetry is not null)
        {
            await OnRetry();
        }
    }

    /// <summary>The view reached the top of the page: shows a step more of what comes before.</summary>
    public bool ReachedStart() => Grow(window.ShowEarlier());

    /// <summary>The view reached the end of the page: shows a step more of what comes after.</summary>
    public bool ReachedEnd() => Grow(window.ShowLater());

    /// <summary>Lands on a section at once, however far down the list it is, and marks it in view.</summary>
    public void JumpTo(string sectionKey)
    {
        var header = entries.FirstOrDefault(entry => entry.Kind is ModelPickerEntryKind.Header && entry.SectionKey == sectionKey);
        if (header is null)
        {
            return;
        }

        window.Reach(header.Key);
        var first = entries.FirstOrDefault(entry => entry.CanBeChosen && entry.SectionKey == sectionKey);
        if (first is not null)
        {
            highlightedKey = first.Key;
            window.Reach(first.Key);
        }

        sectionInView = sectionKey;
        RefreshSections();
        Changed();
    }

    /// <summary>The view tells which entry is the first one visible, and that sets the section in view.</summary>
    public void ShowingFrom(string entryKey)
    {
        var entry = entries.FirstOrDefault(candidate => candidate.Key == entryKey);
        if (entry is null)
        {
            return;
        }

        var section = sectionList.Any(candidate => candidate.Key == entry.SectionKey)
            ? entry.SectionKey
            : FirstSection;
        if (section == sectionInView)
        {
            return;
        }

        sectionInView = section;
        RefreshSections();
        OnPropertyChanged(nameof(Sections));
    }

    /// <summary>Highlights the next model, extending the page when it is at the edge. False at the last.</summary>
    public bool MoveNext() => MoveBy(1);

    /// <summary>Highlights the previous model. False at the first.</summary>
    public bool MovePrevious() => MoveBy(-1);

    /// <summary>Highlights the first model of the next section that has one.</summary>
    public bool NextSection()
    {
        var at = HighlightedIndex();
        var stop = SectionStarts().Where(index => index > at).Cast<int?>().FirstOrDefault();
        return stop is int index && MoveTo(index);
    }

    /// <summary>Highlights the first model of this section, or of the section before when already there.</summary>
    public bool PreviousSection()
    {
        var at = HighlightedIndex();
        var stop = SectionStarts().Where(index => index < at).Cast<int?>().LastOrDefault();
        return stop is int index && MoveTo(index);
    }

    /// <summary>Highlights the first model.</summary>
    public bool First() => Selectable().Cast<int?>().FirstOrDefault() is int index && MoveTo(index);

    /// <summary>Highlights the last model, bringing the end of the list onto the page.</summary>
    public bool Last() => Selectable().Cast<int?>().LastOrDefault() is int index && MoveTo(index);

    /// <summary>Highlights the model about a page further on.</summary>
    public bool PageDown() => MoveBy(KeysPerPage);

    /// <summary>Highlights the model about a page back.</summary>
    public bool PageUp() => MoveBy(-KeysPerPage);

    /// <summary>Highlights an entry the reader pointed at.</summary>
    public void Highlight(ModelPickerEntry entry)
    {
        if (!entry.CanBeChosen || entry.Key == highlightedKey)
        {
            return;
        }

        highlightedKey = entry.Key;
        OptionsChanged();
    }

    /// <summary>
    /// Chooses a model, or the bot's default, and raises <see cref="Chosen"/> once with the whole state. Returns
    /// whether the picker closes: it does when nothing more is left to choose, and stays open on a model that has
    /// options so its effort is one more step. A choice that changes nothing raises no callback.
    /// </summary>
    public async Task<bool> Choose(ModelPickerEntry entry)
    {
        if (!entry.CanBeChosen)
        {
            return false;
        }

        if (entry.IsBotDefault)
        {
            ModelPickerChoice reset = new(null, null, null, null);
            if (!followsBot)
            {
                current = reset;
                followsBot = true;
                await Raise(reset);
            }

            return true;
        }

        var (effort, webSearch) = Carried(entry);
        await Commit(entry, effort, webSearch);
        return entry.TakenEfforts.Count == 0 && !entry.HasWebSearch;
    }

    /// <summary>Chooses an effort for a model, with its connection and web search, and closes the picker. Returns false when the model does not take it.</summary>
    public async Task<bool> ChooseEffort(ModelPickerEntry entry, string level)
    {
        if (!entry.CanBeChosen || entry.IsBotDefault || (level.Length > 0 && !entry.TakenEfforts.Any(taken => SameLevel(taken, level))))
        {
            return false;
        }

        await Commit(entry, level, Carried(entry).WebSearch);
        return true;
    }

    /// <summary>Chooses a web search mode for a model, with its connection and effort, and closes the picker. Returns false when the model has none.</summary>
    public async Task<bool> ChooseWebSearch(ModelPickerEntry entry, string mode)
    {
        if (!entry.CanBeChosen || entry.IsBotDefault || !entry.HasWebSearch || ModelPickerWords.WebSearch.All(option => option.Value != mode))
        {
            return false;
        }

        await Commit(entry, Carried(entry).Effort, mode);
        return true;
    }

    /// <summary>
    /// Stars or unstars a model at once, saves it, and puts it back with a toast when saving fails. The model stays
    /// in its connection's section either way.
    /// </summary>
    public async Task ToggleFavorite(ModelPickerEntry entry)
    {
        if (entry.ConnectionId is not Guid connectionId || entry.Model is not { } model || !entry.CanBeChosen || entry.IsBotDefault)
        {
            return;
        }

        var wanted = !starred.Contains((connectionId, model));
        SetStarred(connectionId, model, wanted);
        Rebuild(keepHighlight: true, firstResult: false);

        try
        {
            if (SaveFavorite is not null)
            {
                await SaveFavorite(connectionId, model, wanted);
            }
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            Logger.LogWarning(exception, "The favorite {Model} of connection {ConnectionId} could not be saved", model, connectionId);
            SetStarred(connectionId, model, !wanted);
            Rebuild(keepHighlight: true, firstResult: false);
            Notice?.Invoke("DroverHand could not save the favorite. Try again.", ToastKind.Error);
        }
    }

    #endregion

    #region Private Methods

    private static ListWindow<ModelPickerEntry> NewWindow() => new(entry => entry.Key)
    {
        Page = PageSize,
        Step = PageSize,
        Most = MostEntries,
    };

    private static bool SameLevel(string left, string right) => string.Equals(left, right, StringComparison.OrdinalIgnoreCase);

    // Lowercase, and without accents. The globalization of this app is invariant, which does not take marks off by
    // normalizing, so the common Latin letters with marks are folded by a table, and loose marks are dropped.
    private static string Fold(string text)
    {
        StringBuilder builder = new(text.Length);
        foreach (var letter in text)
        {
            if (CharUnicodeInfo.GetUnicodeCategory(letter) is UnicodeCategory.NonSpacingMark)
            {
                continue;
            }

            var lower = char.ToLowerInvariant(letter);
            builder.Append(unaccented.GetValueOrDefault(lower, lower));
        }

        return builder.ToString();
    }

    private static string? VendorOf(string model)
    {
        var slash = model.IndexOf('/');
        return slash > 0 ? model[..slash] : null;
    }

    private static string TailOf(string model) => model[(model.LastIndexOf('/') + 1)..];

    private static string KeyOf(string prefix, Guid connectionId, string model) => $"{prefix}:{connectionId:N}:{model}";

    private string? FirstSection => sectionList.Count > 0 ? sectionList[0].Key : null;

    private string CurrentEffort => current.ReasoningEffort ?? input.BotReasoningEffort ?? string.Empty;

    private string CurrentWebSearch => current.WebSearch ?? input.BotWebSearch;

    private bool Grow(bool grew)
    {
        if (grew)
        {
            OnPropertyChanged(nameof(Shown));
        }

        return grew;
    }

    private void Changed() => OnPropertyChanged(string.Empty);

    private void OptionsChanged()
    {
        OnPropertyChanged(nameof(Highlighted));
        OnPropertyChanged(nameof(EffortOptions));
        OnPropertyChanged(nameof(WebSearchOptions));
        OnPropertyChanged(nameof(HasOptions));
    }

    private void SetStarred(Guid connectionId, string model, bool wanted)
    {
        if (wanted)
        {
            starred.Add((connectionId, model));
        }
        else
        {
            starred.Remove((connectionId, model));
        }
    }

    private ConversationModelOption? FindOption(Guid? connectionId, string? model) =>
        model is null
            ? null
            : input.Models.FirstOrDefault(option => option.Model == model && (connectionId is null || option.ConnectionId is null || option.ConnectionId == connectionId));

    private bool IsCurrent(Guid? connectionId, string? model) =>
        model is not null && current.Model == model && (current.ConnectionId is null || connectionId is null || current.ConnectionId == connectionId);

    private bool HasChoosableOrUnavailable() =>
        entries.Any(entry => entry.Kind is ModelPickerEntryKind.Model or ModelPickerEntryKind.Unavailable);

    // Whether this model, as an effort, is taken: the model's default always is.
    private static bool Takes(ModelPickerEntry entry, string level) =>
        level.Length == 0 || entry.TakenEfforts.Any(taken => SameLevel(taken, level));

    // The checked effort: the current choice's for the current model; otherwise the current one carried over when
    // the model takes it, else the bot's when it takes that, else the model's default.
    private string EffectiveEffort(ModelPickerEntry entry)
    {
        if (IsCurrent(entry.ConnectionId, entry.Model))
        {
            return Takes(entry, CurrentEffort) ? CurrentEffort : string.Empty;
        }

        if (Takes(entry, CurrentEffort))
        {
            return CurrentEffort;
        }

        var bot = input.BotReasoningEffort ?? string.Empty;
        return Takes(entry, bot) ? bot : string.Empty;
    }

    private string EffectiveWebSearch(ModelPickerEntry entry)
    {
        if (!entry.HasWebSearch)
        {
            return "off";
        }

        return CurrentWebSearch;
    }

    // What a choice of this model sends. A family the model lacks is null, and a value that is only what following
    // the bot already gives stays null, so the conversation keeps following the bot.
    private (string? Effort, string? WebSearch) Carried(ModelPickerEntry entry)
    {
        var effort = entry.TakenEfforts.Count > 0 ? EffectiveEffort(entry) : null;
        var webSearch = entry.HasWebSearch ? EffectiveWebSearch(entry) : null;

        if (effort is not null && current.ReasoningEffort is null && SameLevel(effort, input.BotReasoningEffort ?? string.Empty))
        {
            effort = null;
        }

        if (webSearch is not null && current.WebSearch is null && webSearch == input.BotWebSearch)
        {
            webSearch = null;
        }

        return (effort, webSearch);
    }

    private async Task Commit(ModelPickerEntry entry, string? effort, string? webSearch)
    {
        ModelPickerChoice choice = new(entry.ConnectionId, entry.Model, effort, webSearch);
        var unchanged = IsCurrent(entry.ConnectionId, entry.Model)
            && current.ReasoningEffort == effort
            && current.WebSearch == webSearch;

        highlightedKey = entry.Key;
        if (!unchanged)
        {
            current = choice;
            followsBot = false;
        }

        Rebuild(keepHighlight: true, firstResult: false);
        if (!unchanged)
        {
            await Raise(choice);
        }
    }

    private async Task Raise(ModelPickerChoice choice)
    {
        if (Chosen is not null)
        {
            await Chosen(choice);
        }
    }

    private int HighlightedIndex()
    {
        for (var index = 0; index < entries.Count; index++)
        {
            if (entries[index].Key == highlightedKey)
            {
                return index;
            }
        }

        return -1;
    }

    private IEnumerable<int> Selectable()
    {
        for (var index = 0; index < entries.Count; index++)
        {
            if (entries[index].CanBeChosen)
            {
                yield return index;
            }
        }
    }

    // The first model of each run of models in one section, in order.
    private IEnumerable<int> SectionStarts()
    {
        string? previous = null;
        foreach (var index in Selectable())
        {
            if (entries[index].SectionKey != previous)
            {
                previous = entries[index].SectionKey;
                yield return index;
            }
        }
    }

    private bool MoveBy(int models)
    {
        var selectable = Selectable().ToList();
        if (selectable.Count == 0)
        {
            return false;
        }

        var at = selectable.IndexOf(HighlightedIndex());
        if (at < 0)
        {
            return MoveTo(selectable[models >= 0 ? 0 : selectable.Count - 1]);
        }

        var target = Math.Clamp(at + models, 0, selectable.Count - 1);
        return target != at && MoveTo(selectable[target]);
    }

    private bool MoveTo(int index)
    {
        if (index < 0 || index >= entries.Count || !entries[index].CanBeChosen)
        {
            return false;
        }

        highlightedKey = entries[index].Key;
        window.Reach(highlightedKey);
        sectionInView = SectionOf(entries[index]);
        RefreshSections();
        OnPropertyChanged(nameof(Shown));
        OptionsChanged();
        OnPropertyChanged(nameof(Sections));
        return true;
    }

    private string? SectionOf(ModelPickerEntry entry) =>
        sectionList.Any(section => section.Key == entry.SectionKey) ? entry.SectionKey : FirstSection;

    private void RefreshSections() =>
        sections = [.. sectionList.Select(section => section with { InView = section.Key == sectionInView })];

    private void Rebuild(bool keepHighlight, bool firstResult)
    {
        (entries, sectionList) = Build();

        var kept = keepHighlight && highlightedKey is not null && entries.Any(entry => entry.Key == highlightedKey && entry.CanBeChosen);
        if (!kept)
        {
            // The model that answers, even while the bot's default row stands for it, so its options are the ones shown.
            highlightedKey = (firstResult && IsSearching
                ? null
                : entries.FirstOrDefault(entry => entry.CanBeChosen && !entry.IsBotDefault && IsCurrent(entry.ConnectionId, entry.Model))?.Key)
                ?? entries.FirstOrDefault(entry => entry.CanBeChosen)?.Key;
        }

        // A fresh window stands at the end of its input, and one kept would hold rows that may be gone: start fresh
        // and open it on the highlighted entry.
        window = NewWindow();
        window.Show(entries);
        if (highlightedKey is not null)
        {
            window.Reach(highlightedKey);
        }

        var highlighted = highlightedKey is null ? null : entries.FirstOrDefault(entry => entry.Key == highlightedKey);
        sectionInView = highlighted is null ? FirstSection : SectionOf(highlighted);
        RefreshSections();
        Changed();
    }

    private bool Matches(string[] words, params string?[] fields)
    {
        var folded = fields.Where(field => !string.IsNullOrEmpty(field)).Select(field => Fold(field!)).ToList();
        return words.All(word => folded.Any(field => field.Contains(word, StringComparison.Ordinal)));
    }

    private (List<ModelPickerEntry> Entries, List<ModelPickerSection> Sections) Build()
    {
        List<ModelPickerEntry> list = [];
        List<ModelPickerSection> found = [];
        var words = Fold(query).Split((char[]?)null, StringSplitOptions.RemoveEmptyEntries);
        var searching = words.Length > 0;

        var usable = input.Models
            .Select(option => (Option: option, Id: option.ConnectionId ?? Guid.Empty))
            .ToList();
        var names = usable
            .GroupBy(item => item.Id)
            .ToDictionary(group => group.Key, group => group.Select(item => item.Option.Provider).FirstOrDefault(name => !string.IsNullOrWhiteSpace(name))?.Trim() ?? FallbackConnectionName);

        bool Listed((ConversationModelOption Option, Guid Id) item) =>
            !searching || Matches(
                words,
                item.Option.Name,
                item.Option.Model,
                TailOf(item.Option.Model),
                VendorOf(item.Option.Model),
                names[item.Id],
                item.Option.KindName);

        ModelPickerEntry ModelEntry(string prefix, string sectionKey, (ConversationModelOption Option, Guid Id) item, string? provider) => new(
            KeyOf(prefix, item.Id, item.Option.Model),
            ModelPickerEntryKind.Model,
            sectionKey,
            item.Option.Name,
            provider,
            Favorite: starred.Contains((item.Id, item.Option.Model)),
            Current: IsCurrent(item.Option.ConnectionId, item.Option.Model) && !(input.OffersBotDefault && followsBot),
            Efforts: item.Option.ReasoningEfforts is { Count: > 0 } efforts ? ModelEffortLevels.InOrder(efforts) : [],
            HasWebSearch: item.Option.WebSearch,
            ConnectionId: item.Id,
            Model: item.Option.Model);

        void Section(string key, string name, ModelPickerSectionKind kind, IEnumerable<ModelPickerEntry> rows)
        {
            List<ModelPickerEntry> body = [.. rows];
            if (body.Count == 0)
            {
                return;
            }

            found.Add(new(key, name, kind, Available: true, InView: false));
            list.Add(new($"header:{key}", ModelPickerEntryKind.Header, key, name));
            list.AddRange(body);
        }

        if (input.OffersBotDefault && !searching)
        {
            list.Add(new(
                DefaultSectionKey,
                ModelPickerEntryKind.Model,
                DefaultSectionKey,
                DefaultLabel,
                Current: followsBot));
        }

        var ordered = usable
            .OrderBy(item => item.Option.Name, StringComparer.OrdinalIgnoreCase)
            .ThenBy(item => item.Option.Model, StringComparer.OrdinalIgnoreCase)
            .ToList();

        if (!searching)
        {
            Section(
                "favorites",
                "Favorites",
                ModelPickerSectionKind.Favorites,
                ordered
                    .Where(item => starred.Contains((item.Id, item.Option.Model)))
                    .Select(item => ModelEntry("favorite", "favorites", item, names[item.Id])));

            if (RecentModels?.Invoke() is { Count: > 0 } recent)
            {
                Section(
                    "recent",
                    "Recent models",
                    ModelPickerSectionKind.Recent,
                    recent
                        .SelectMany(model => ordered.Where(item => item.Id == model.ConnectionId && item.Option.Model == model.Model).Take(1))
                        .Select(item => ModelEntry("recent", "recent", item, names[item.Id])));
            }
        }

        foreach (var group in ordered
            .Where(Listed)
            .GroupBy(item => item.Id)
            .OrderBy(group => names[group.Key], StringComparer.OrdinalIgnoreCase)
            .ThenBy(group => group.Key))
        {
            var sectionKey = $"connection:{group.Key:N}";
            Section(
                sectionKey,
                names[group.Key],
                ModelPickerSectionKind.Connection,
                group.Select(item => ModelEntry("model", sectionKey, item, searching ? names[item.Id] : VendorOf(item.Option.Model))));
        }

        foreach (var connection in input.Unavailable.OrderBy(item => item.Name, StringComparer.OrdinalIgnoreCase).ThenBy(item => item.ConnectionId))
        {
            if (searching && !Matches(words, connection.Name, connection.KindName))
            {
                continue;
            }

            var sectionKey = $"unavailable:{connection.ConnectionId:N}";
            found.Add(new(sectionKey, connection.Name, ModelPickerSectionKind.Unavailable, Available: false, InView: false));
            list.Add(new($"header:{sectionKey}", ModelPickerEntryKind.Header, sectionKey, connection.Name));
            list.Add(new(
                sectionKey,
                ModelPickerEntryKind.Unavailable,
                sectionKey,
                connection.Name,
                ConnectionId: connection.ConnectionId,
                Problem: connection.Problem,
                ActionLabel: connection.Action == "sign-in" ? $"Sign in to {connection.Name}" : "Manage model connections",
                Action: connection.Action,
                Href: Addresses.Models));
        }

        if (input.CanAddConnections && !searching)
        {
            list.Add(new(
                AddSectionKey,
                ModelPickerEntryKind.AddConnection,
                AddSectionKey,
                "Add a model connection",
                Href: Addresses.Models));
        }

        return (list, found);
    }

    #endregion
}
