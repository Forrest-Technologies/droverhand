namespace Drover.Presentation.ViewModels;

/// <summary>One choice of the Voice section: the model that fills a slot for the bot, and its voice.</summary>
public sealed record BotVoiceRow(VoiceSlot Slot, string Title, string VoiceTitle)
{
    #region Properties

    /// <summary>The space's voice first, then every model of the space's connections that can fill the slot.</summary>
    public IReadOnlyList<ChoiceOption> Models { get; init; } = [];

    /// <summary>The value of the chosen model, or <see cref="VoiceSectionViewModel.SpaceValue"/>.</summary>
    public string Model { get; init; } = VoiceSectionViewModel.SpaceValue;

    /// <summary>The voices of the bot's own model. Empty while it follows the space, and when the model lists none.</summary>
    public IReadOnlyList<ChoiceOption> Voices { get; init; } = [];

    public string Voice { get; init; } = string.Empty;

    /// <summary>True where a sample of what the row would sound like can be played on this device.</summary>
    public bool CanSample { get; init; }

    #endregion
}


/// <summary>
/// The Voice section of the bot editor. Its job: choose how this bot sounds when its replies are read aloud and on a
/// live call, or keep the space's voice. The choice is held in the draft until the editor's save; what writes down a
/// person's words stays the space's.
/// </summary>
public sealed class VoiceSectionViewModel(
    BotEditorViewModel editor,
    DroverApi api,
    ReadAloudViewModel reader,
    IAudioPlayback playback,
    ILogger<BotEditorViewModel> logger)
{
    #region Private Fields

    private const string SpeakSampleKey = "bot-voice-sample";

    private const string LiveSampleKey = "bot-live-voice-sample";

    private bool listening;

    private readonly Dictionary<(Guid Connection, string Model), IReadOnlyList<VoiceOptionResponse>> voices = [];

    #endregion

    #region Properties

    /// <summary>The value of the choice that leaves a slot to the space.</summary>
    public const string SpaceValue = "";

    /// <summary>What the space can speak with, or null until it is read and when it could not be.</summary>
    public VoiceOptionsResponse? Options { get; private set; }

    public string? LoadProblem { get; private set; }

    public bool Loading => Options is null && LoadProblem is null;

    /// <summary>True when no connection of the space has a model that reads aloud or holds live calls.</summary>
    public bool NothingToChoose => Options is { } options && !Choosable(options.Speak) && !Choosable(options.Live);

    /// <summary>A row for each slot a model of the space can fill: reading aloud, then live calls.</summary>
    public IReadOnlyList<BotVoiceRow> Rows => Options is { } options && editor.Draft is { } draft
        ?
        [
            .. Choosable(options.Speak) ? [Row(VoiceSlot.Speak, options.Speak, draft.SpeaksWith)] : (BotVoiceRow[])[],
            .. Choosable(options.Live) ? [Row(VoiceSlot.Live, options.Live, draft.CallsWith)] : (BotVoiceRow[])[],
        ]
        : [];

    #endregion

    #region Public Methods

    /// <summary>Reads what the space can speak with, and the voices of the models the bot chose. The editor works without them.</summary>
    public async Task Load()
    {
        if (!listening)
        {
            reader.PropertyChanged += ReaderChanged;
            listening = true;
        }

        (Options, LoadProblem) = (null, null);
        editor.Notify();

        try
        {
            Options = await api.GetVoiceOptions(editor.SpaceId);
        }
        catch (Exception failure) when (Failures.IsReportable(failure))
        {
            logger.LogInformation(failure, "The voice choices are left out of the {Screen} screen", nameof(BotEditorViewModel));
            LoadProblem = VoiceWords.BotVoiceNotLoaded;
        }

        if (editor.Draft is { } draft)
        {
            await ListVoices(draft.SpeaksWith);
            await ListVoices(draft.CallsWith);
        }

        editor.Notify();
    }

    /// <summary>Picks the bot's own model for a slot, or the space's voice. A model of its own starts on its first voice.</summary>
    public async Task ChooseModel(VoiceSlot slot, string value)
    {
        var chosen = value == SpaceValue ? null : Read(value);

        if (Chosen(slot) is { } current && chosen is not null && current.ConnectionId == chosen.ConnectionId && current.Model == chosen.Model)
        {
            return;
        }

        editor.Edit(draft => Keep(draft, slot, chosen));
        await ListVoices(chosen);
        editor.Notify();
    }

    public bool SamplePlaying(VoiceSlot slot) => reader.Playing == (slot is VoiceSlot.Live ? LiveSampleKey : SpeakSampleKey);

    public string SampleLabel(VoiceSlot slot) => (slot, SamplePlaying(slot)) switch
    {
        (VoiceSlot.Live, true) => VoiceWords.StopLiveSample,
        (VoiceSlot.Live, false) => VoiceWords.PlayLiveSample,
        (_, true) => VoiceWords.StopSample,
        _ => VoiceWords.PlaySample,
    };

    /// <summary>Plays what the row would sound like, the bot's own choice before it is saved or the space's, or stops it.</summary>
    public Task PlaySample(VoiceSlot slot)
    {
        if (Rows.FirstOrDefault(row => row.Slot == slot) is not { CanSample: true } row)
        {
            return Task.CompletedTask;
        }

        var chosen = Chosen(slot);
        var voice = row.Voice.Length > 0 ? row.Voice : null;
        return slot is VoiceSlot.Live
            ? reader.PressLiveSample(LiveSampleKey, chosen is { Model: { } live } ? new LiveSampleRequest(chosen.ConnectionId, live, voice) : null)
            : reader.Press(SpeakSampleKey, new SpeakRequest(
                Text: VoiceWords.SampleText,
                Voice: voice,
                ConnectionId: chosen?.ConnectionId,
                Model: chosen?.Model));
    }

    /// <summary>The editor is left: a sample still playing stops, and the player is no longer listened to.</summary>
    public void Leave()
    {
        if (listening)
        {
            reader.PropertyChanged -= ReaderChanged;
            listening = false;
        }

        if (reader.Playing is SpeakSampleKey or LiveSampleKey)
        {
            reader.Stop();
        }
    }

    public void ChooseVoice(VoiceSlot slot, string voice)
    {
        if (Chosen(slot) is { } current && current.Voice != voice)
        {
            editor.Edit(draft => Keep(draft, slot, current with { Voice = voice }));
        }
    }

    #endregion

    #region Private Methods

    private static bool Choosable(VoiceSlotResponse slot) => slot.Sources.Any(source => source.ConnectionId is not null);

    private VoiceChoiceBody? Chosen(VoiceSlot slot) => slot is VoiceSlot.Speak ? editor.Draft?.SpeaksWith : editor.Draft?.CallsWith;

    private static void Keep(BotDraft draft, VoiceSlot slot, VoiceChoiceBody? choice)
    {
        if (slot is VoiceSlot.Speak)
        {
            draft.SpeaksWith = choice;
        }
        else
        {
            draft.CallsWith = choice;
        }
    }

    // The voices of a model the bot chose. A model that lists none, or a provider that fails, leaves the row without a
    // voice picker, and the model's first voice is used.
    private async Task ListVoices(VoiceChoiceBody? choice)
    {
        if (choice is not { Model: { Length: > 0 } model } || voices.ContainsKey((choice.ConnectionId, model)))
        {
            return;
        }

        try
        {
            voices[(choice.ConnectionId, model)] = await api.ListVoices(editor.SpaceId, choice.ConnectionId, model);
        }
        catch (Exception failure) when (Failures.IsReportable(failure))
        {
            logger.LogInformation("The voices of a speech model could not be listed ({Reason})", failure.GetType().Name);
        }
    }

    private BotVoiceRow Row(VoiceSlot slot, VoiceSlotResponse filled, VoiceChoiceBody? chosen)
    {
        var listed = chosen is { Model: { } model } ? voices.GetValueOrDefault((chosen.ConnectionId, model)) ?? [] : [];
        IReadOnlyList<ChoiceOption> voiceOptions = [.. listed.Select(option => new ChoiceOption(option.Id, option.Name))];

        if (chosen?.Voice is { Length: > 0 } stored && !listed.Any(option => option.Id == stored))
        {
            voiceOptions = [new(stored, stored), .. voiceOptions];
        }

        IReadOnlyList<ChoiceOption> sources =
        [
            .. filled.Sources
                .Where(source => source.ConnectionId is not null)
                .OrderBy(source => source.ConnectionName, StringComparer.OrdinalIgnoreCase)
                .ThenBy(source => source.Model, StringComparer.OrdinalIgnoreCase)
                .Select(source => new ChoiceOption(Value(source.ConnectionId!.Value, source.Model), VoiceWords.BotChoice(source))),
        ];
        var value = chosen is { Model: { } kept } ? Value(chosen.ConnectionId, kept) : SpaceValue;

        // A model chosen before it stopped being offered is still shown as the choice, so the picker never lies.
        if (value != SpaceValue && sources.All(source => source.Value != value))
        {
            sources = [.. sources, new(value, chosen!.Model!)];
        }

        return new(
            slot,
            slot is VoiceSlot.Speak ? VoiceWords.SpeaksWith : VoiceWords.LiveCallsWith,
            slot is VoiceSlot.Speak ? VoiceWords.ReadAloudVoice : VoiceWords.LiveCallVoice)
        {
            Models = [new(SpaceValue, VoiceWords.SpaceVoice(filled.Selected)), .. sources],
            Model = value,
            Voices = chosen is null ? [] : voiceOptions,
            Voice = chosen is null ? string.Empty : chosen.Voice ?? (voiceOptions is [var first, ..] ? first.Value : string.Empty),
            CanSample = playback.IsAvailable && (chosen is not null || filled.Selected is not null),
        };
    }

    private static string Value(Guid connection, string model) => $"{connection}|{model}";

    private void ReaderChanged(object? sender, System.ComponentModel.PropertyChangedEventArgs change) => editor.Notify();

    private static VoiceChoiceBody Read(string value)
    {
        var cut = value.IndexOf('|', StringComparison.Ordinal);
        return new(Guid.Parse(value[..cut]), value[(cut + 1)..]);
    }

    #endregion
}
