namespace Drover.Presentation.ViewModels;

/// <summary>One of the things speech does in a space.</summary>
public enum VoiceSlot
{
    Listen,
    Speak,
    Live,
    Cellular,
}


/// <summary>
/// One row of the Voice page: what the slot is called, the models it can use, the one chosen (or none, for
/// Automatic), what it uses now in words, and the voices of that model where it speaks.
/// </summary>
public sealed record VoiceRow(VoiceSlot Slot, string Title)
{
    #region Properties

    /// <summary>Automatic first, then every model of the space's connections that can fill the slot.</summary>
    public IReadOnlyList<ChoiceOption> Models { get; init; } = [];

    /// <summary>The value of the chosen model, or <see cref="VoiceSettingsViewModel.AutomaticValue"/>.</summary>
    public string Model { get; init; } = VoiceSettingsViewModel.AutomaticValue;

    /// <summary>What the slot uses now, or that nothing can fill it.</summary>
    public string Uses { get; init; } = VoiceWords.NothingForSlot;

    /// <summary>The voices the model in use offers. Empty for the slot that listens, and when the model lists none.</summary>
    public IReadOnlyList<ChoiceOption> Voices { get; init; } = [];

    public string Voice { get; init; } = string.Empty;

    /// <summary>True when the voice can be saved: the model in use is one of the space's own connections.</summary>
    public bool CanChooseVoice { get; init; }

    /// <summary>True where a sample of the voice can be played: a speaking slot with a selected model.</summary>
    public bool CanSample { get; init; }

    /// <summary>True when this cellular model accepts a voice ID that it does not list.</summary>
    public bool CanSetCustomVoice { get; init; }

    #endregion
}


/// <summary>
/// The Voice page. Its job: choose which model listens, speaks, holds live calls and speaks through a SIM, and hear
/// a voice before choosing it. Each row says Automatic until someone picks. An owner or admin changes the rows; a
/// member reads them.
/// </summary>
public sealed class VoiceSettingsViewModel(
    DroverApi api,
    SessionState session,
    SpaceVoice voice,
    ReadAloudViewModel reader,
    IAudioCapture capture,
    IAudioPlayback playback,
    ILogger<VoiceSettingsViewModel> logger) : ObservableObject
{
    #region Private Fields

    private const string SampleKey = "voice-sample";

    private const string LiveSampleKey = "live-voice-sample";

    private const string CellularSampleKey = "cellular-voice-sample";

    private readonly Dictionary<VoiceSlot, IReadOnlyList<VoiceOptionResponse>> voices = [];

    private bool loaded;

    #endregion

    #region Properties

    /// <summary>The value of the choice that leaves a slot to the server.</summary>
    public const string AutomaticValue = "";

    /// <summary>The three rows, or none while the options are not known or nothing is connected.</summary>
    public IReadOnlyList<VoiceRow> Rows { get; private set; } = [];

    public bool Loading => !loaded && LoadProblem is null;

    public string? LoadProblem { get; private set; }

    /// <summary>Why the last change was not saved, in the server's sentence.</summary>
    public string? SaveProblem { get; private set; }

    /// <summary>True when no model of the space, and no speech service of the server, can listen, speak or call.</summary>
    public bool NothingConnected => loaded
        && voice.Options is { Listen.Selected: null, Speak.Selected: null, Live.Selected: null } options
        && (options.Cellular is null || (options.Cellular.Sources.Count == 0 && options.Cellular.Selected is null));

    public AvatarConnectionViewModel Simli { get; } = new(
        session, logger,
        async space => Shared(await api.GetSimliSettings(space)),
        async (space, key) => Shared(await api.SaveSimliKey(space, key)),
        async space => Shared(await api.DeleteSimliKey(space)));

    public AvatarConnectionViewModel TalkingAvatar { get; } = new(
        session, logger,
        space => api.GetTalkingAvatarSettings(space),
        (space, key) => api.SaveTalkingAvatarKey(space, key),
        space => api.DeleteTalkingAvatarKey(space));

    public bool CanEdit => session.Space?.Role is "owner" or "admin";

    /// <summary>Said on a device whose build has no sound yet. The settings are the space's, so they still show.</summary>
    public string? DeviceNote => capture.IsAvailable && playback.IsAvailable ? null : VoiceWords.NotOnThisDevice;

    /// <summary>The limits in effect, one to a line, for the collapsed Advanced part.</summary>
    public IReadOnlyList<string> Limits => voice.Options?.Limits is { } limits
        ? [VoiceWords.RecordingLimit(limits.MaxRecordingBytes), VoiceWords.ReadAloudLimit(limits.MaxReadAloudCharacters), VoiceWords.CallLimit(limits.MaxCallMinutes)]
        : [];

    #endregion

    #region Public Methods

    public async Task Open()
    {
        reader.PropertyChanged += ReaderChanged;

        if (await session.Load() is not null)
        {
            await Load();
        }
    }

    /// <summary>The page is left: a sample still playing stops.</summary>
    public void Leave()
    {
        reader.PropertyChanged -= ReaderChanged;

        if (reader.Playing is SampleKey or LiveSampleKey or CellularSampleKey)
        {
            reader.Stop();
        }
    }

    public async Task Load()
    {
        (loaded, LoadProblem) = (false, null);
        OnPropertyChanged(string.Empty);

        if (session.Space?.Id is not { } space)
        {
            return;
        }

        try
        {
            voice.Take(await api.GetVoiceOptions(space));
        }
        catch (Exception failure) when (Failures.IsReportable(failure))
        {
            logger.LogWarning(failure, "The voice settings could not be loaded");
            LoadProblem = Failures.Sentence(failure, "Try again.");
            OnPropertyChanged(string.Empty);
            return;
        }

        await ListVoices(space);
        loaded = true;
        Build();
    }

    /// <summary>Picks the model of a slot, or Automatic. The server may refuse; the row then goes back.</summary>
    public Task ChooseModel(VoiceSlot slot, string value) =>
        Rows.FirstOrDefault(row => row.Slot == slot)?.Model == value
            ? Task.CompletedTask
            : Save(slot, value == AutomaticValue ? null : ToChoice(value, null));

    /// <summary>Picks the voice of a slot. A slot left to the server becomes a choice of the model it uses now.</summary>
    public Task ChooseVoice(VoiceSlot slot, string voiceId)
    {
        if (Rows.FirstOrDefault(row => row.Slot == slot) is not { CanChooseVoice: true } row || row.Voice == voiceId
            || Selected(slot) is not { ConnectionId: { } connection } selection)
        {
            return Task.CompletedTask;
        }

        return Save(slot, new VoiceChoiceBody(connection, selection.Model, voiceId));
    }

    /// <summary>Saves a voice ID accepted by a compatible self-hosted model even when the model lists no voices.</summary>
    public Task ChooseCustomVoice(VoiceSlot slot, string voiceId)
    {
        if (slot is not VoiceSlot.Cellular
            || string.IsNullOrWhiteSpace(voiceId)
            || Rows.FirstOrDefault(row => row.Slot == slot) is not { CanSetCustomVoice: true }
            || Selected(slot) is not { ConnectionId: { } connection } selection)
        {
            return Task.CompletedTask;
        }

        return Save(slot, new VoiceChoiceBody(connection, selection.Model, voiceId.Trim()));
    }

    public bool SamplePlaying(VoiceSlot slot) => reader.Playing == slot switch
    {
        VoiceSlot.Live => LiveSampleKey,
        VoiceSlot.Cellular => CellularSampleKey,
        _ => SampleKey,
    };

    public string SampleLabel(VoiceSlot slot) => (slot, SamplePlaying(slot)) switch
    {
        (VoiceSlot.Live, true) => VoiceWords.StopLiveSample,
        (VoiceSlot.Live, false) => VoiceWords.PlayLiveSample,
        (VoiceSlot.Cellular, true) => VoiceWords.StopCellularSample,
        (VoiceSlot.Cellular, false) => VoiceWords.PlayCellularSample,
        (_, true) => VoiceWords.StopSample,
        _ => VoiceWords.PlaySample,
    };

    /// <summary>Plays the slot's sample, or stops it.</summary>
    public Task PlaySample(VoiceSlot slot)
    {
        if (Rows.FirstOrDefault(row => row.Slot == slot) is not { CanSample: true } row)
        {
            return Task.CompletedTask;
        }

        if (slot is VoiceSlot.Cellular && Selected(slot) is { ConnectionId: { } connection } selection)
        {
            return reader.PressLiveSample(CellularSampleKey,
                new LiveSampleRequest(connection, selection.Model, row.Voice.Length > 0 ? row.Voice : null));
        }

        return slot is VoiceSlot.Live
            ? reader.PressLiveSample(LiveSampleKey)
            : reader.Press(SampleKey, new SpeakRequest(
                Text: VoiceWords.SampleText,
                Voice: row.Voice.Length > 0 ? row.Voice : null));
    }

    #endregion

    #region Private Methods

    private static LiveAvatarSettings Shared(SimliSettings settings) => new(settings.Available, settings.Connected);

    private async Task Save(VoiceSlot slot, VoiceChoiceBody? choice)
    {
        if (!CanEdit || session.Space?.Id is not { } space)
        {
            return;
        }

        var request = new VoiceSettingsRequest(
            slot is VoiceSlot.Listen ? choice : Kept(VoiceSlot.Listen),
            slot is VoiceSlot.Speak ? choice : Kept(VoiceSlot.Speak),
            slot is VoiceSlot.Live ? choice : Kept(VoiceSlot.Live));

        try
        {
            voice.Take(slot is VoiceSlot.Cellular
                ? await api.SaveCellularVoice(space, choice)
                : await api.SaveVoiceSettings(space, request));
            SaveProblem = null;
            await ListVoices(space);
        }
        catch (Exception failure) when (Failures.IsReportable(failure))
        {
            logger.LogWarning("The voice settings could not be saved ({Reason})", failure.GetType().Name);
            SaveProblem = VoiceWords.Sentence(failure);
        }

        Build();
    }

    // A slot someone chose keeps its choice when another slot is saved; a slot left to the server stays left to it.
    private VoiceChoiceBody? Kept(VoiceSlot slot) =>
        Selected(slot) is { Automatic: false, ConnectionId: { } connection } selection
            ? new(connection, selection.Model, selection.Voice)
            : null;

    private VoiceSelection? Selected(VoiceSlot slot) => SlotOf(slot)?.Selected;

    private VoiceSlotResponse? SlotOf(VoiceSlot slot) => slot switch
    {
        VoiceSlot.Listen => voice.Options?.Listen,
        VoiceSlot.Speak => voice.Options?.Speak,
        VoiceSlot.Live => voice.Options?.Live,
        _ => voice.Options?.Cellular,
    };

    // The voices of the model each speaking slot uses now. A model that lists none, or a provider that fails, leaves
    // the row without a voice picker.
    private async Task ListVoices(Guid space)
    {
        voices.Clear();

        foreach (var slot in (VoiceSlot[])[VoiceSlot.Speak, VoiceSlot.Live, VoiceSlot.Cellular])
        {
            if (Selected(slot) is not { } selection)
            {
                continue;
            }

            try
            {
                voices[slot] = await api.ListVoices(space, selection.ConnectionId, selection.Model);
            }
            catch (Exception failure) when (Failures.IsReportable(failure))
            {
                logger.LogWarning("The voices of a speech model could not be listed ({Reason})", failure.GetType().Name);
            }
        }
    }

    private void Build()
    {
        if (NothingConnected || voice.Options is null)
        {
            Rows = [];
        }
        else
        {
            Rows =
            [
                Row(VoiceSlot.Listen, VoiceWords.ListensWith),
                Row(VoiceSlot.Speak, VoiceWords.SpeaksWith),
                Row(VoiceSlot.Live, VoiceWords.LiveCallsWith),
                .. (voice.Options.Cellular is null
                    ? []
                    : (VoiceRow[])[Row(VoiceSlot.Cellular, VoiceWords.CellularCallsWith)]),
            ];
        }
        OnPropertyChanged(string.Empty);
    }

    private VoiceRow Row(VoiceSlot slot, string title)
    {
        var filled = SlotOf(slot)!;
        var selection = filled.Selected;
        var listed = voices.GetValueOrDefault(slot) ?? [];
        var chosen = selection?.Voice;
        var source = selection is null ? null : filled.Sources.FirstOrDefault(candidate =>
            candidate.ConnectionId == selection.ConnectionId && candidate.Model == selection.Model);
        IReadOnlyList<ChoiceOption> voiceOptions = [.. listed.Select(option => new ChoiceOption(option.Id, option.Name))];

        if (chosen is { Length: > 0 } && !listed.Any(option => option.Id == chosen))
        {
            voiceOptions = [new(chosen, chosen), .. voiceOptions];
        }

        return new(slot, title)
        {
            Models =
            [
                new(AutomaticValue, slot is VoiceSlot.Cellular ? VoiceWords.CellularAutomatic : VoiceWords.Automatic),
                .. filled.Sources
                    .Where(source => source.ConnectionId is not null)
                    .OrderBy(source => source.ConnectionName, StringComparer.OrdinalIgnoreCase)
                    .ThenBy(source => source.Model, StringComparer.OrdinalIgnoreCase)
                    .Select(source => new ChoiceOption(Value(source.ConnectionId!.Value, source.Model), VoiceWords.Source(source), source.ConnectionName)),
            ],
            Model = selection is { Automatic: false, ConnectionId: { } connection } ? Value(connection, selection.Model) : AutomaticValue,
            Uses = slot is VoiceSlot.Cellular && selection is null ? VoiceWords.CellularFollowsLive
                : selection is null ? VoiceWords.NothingForSlot
                : VoiceWords.Uses(selection),
            Voices = voiceOptions,
            Voice = voiceOptions is [var first, ..] ? chosen ?? first.Value : string.Empty,
            CanChooseVoice = CanEdit && selection?.ConnectionId is not null && listed.Count > 0,
            CanSample = slot is not VoiceSlot.Listen && selection is not null && playback.IsAvailable
                && (slot is VoiceSlot.Speak
                    || slot is VoiceSlot.Cellular && source is not null
                        && (listed.Count > 0 || selection.Voice is { Length: > 0 })
                    || slot is VoiceSlot.Live && (listed.Count > 0 || selection.Voice is not null)),
            CanSetCustomVoice = CanEdit && slot is VoiceSlot.Cellular && source?.AllowCustomVoice == true,
        };
    }

    private static string Value(Guid connection, string model) => $"{connection}|{model}";

    private static VoiceChoiceBody ToChoice(string value, string? voiceId)
    {
        var cut = value.IndexOf('|', StringComparison.Ordinal);
        return new(Guid.Parse(value[..cut]), value[(cut + 1)..], voiceId);
    }

    private void ReaderChanged(object? sender, System.ComponentModel.PropertyChangedEventArgs change) =>
        OnPropertyChanged(string.Empty);

    #endregion
}
