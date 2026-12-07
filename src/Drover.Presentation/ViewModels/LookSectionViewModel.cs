namespace Drover.Presentation.ViewModels;

/// <summary>
/// Makes picture changes in the bot draft and loads the space's available Simli faces.
/// </summary>
public sealed class LookSectionViewModel(
    BotEditorViewModel editor,
    DroverApi api,
    ILogger<BotEditorViewModel> logger,
    TimeProvider? time = null)
{
    #region Private Fields

    private static readonly TimeSpan checkEvery = TimeSpan.FromSeconds(2);

    private readonly TimeProvider clock = time ?? TimeProvider.System;

    private Guid? uploaded;

    private byte[]? pending;

    private byte[]? uploadedBytes;

    private BotAvatarBody? avatarBeforeUpload;

    // The animated look a person left by choosing Picture, until they save or come back to it.
    private BotAvatarBody? setAside;

    private bool loaded;

    private int simliRequest;

    private LookJobBody? job;

    // Each watch of a job carries the number it started with, and stops when the number has moved on.
    private int watch;

    private string? animationProblem;

    private bool startingAnimation;

    #endregion

    #region Constants

    private const int ChecksBeforeGivingUp = 5;

    #endregion

    #region Properties

    public const string Character = "character";

    public const string Picture = "picture";

    public const string Animated = "animated";

    public string Mode { get; private set; } = Character;

    public bool IsCharacter => Mode == Character;

    public bool IsPicture => Mode == Picture;

    public bool IsAnimated => Mode == Animated;

    private bool GenerationReady => Offer is { GenerationAllowed: true, HasImageModel: true };

    /// <summary>Whether a picture can be drawn from the description, in place of choosing a file.</summary>
    public bool CanGenerate => IsPicture && GenerationReady;

    /// <summary>Whether an animated look can be started.</summary>
    public bool CanAnimate => IsAnimated && GenerationReady;

    /// <summary>Whether the section says that no model in the space makes images.</summary>
    public bool MissingImageModel => !IsCharacter && Offer is { GenerationAllowed: true, HasImageModel: false };

    /// <summary>Whether the section says that the server does not allow generating pictures.</summary>
    public bool GenerationNotAllowed => !IsCharacter && Offer is { GenerationAllowed: false };

    public bool HasPicture => editor.Draft?.Avatar.FileId is not null || pending is not null;

    public bool HasAnimation => editor.Draft?.Avatar is { SheetFileId: not null, Sheet: not null };

    public SpriteSheetBody? AnimationSheet => editor.Draft?.Avatar.Sheet;

    public string? AnimationSheetAddress =>
        editor.Draft?.Avatar.SheetFileId is { } sheet ? api.FileAddress(editor.SpaceId, sheet) : null;

    public bool CanStartFromPicture => CanAnimate && HasPicture && !MakingAnimation;

    public bool CanStartFromDescription => CanAnimate && !MakingAnimation && !string.IsNullOrWhiteSpace(Description);

    /// <summary>Whether the server is making a look for this bot now, started from this page or an earlier visit.</summary>
    public bool MakingAnimation => startingAnimation || job is { Status: LookJobStatuses.Working };

    /// <summary>What the server is doing now, in words for the page.</summary>
    public string? MakingStep => !MakingAnimation
        ? null
        : job?.Step switch
        {
            LookJobSteps.Drawing => "Drawing the poses",
            LookJobSteps.CuttingOut => "Removing the background",
            LookJobSteps.Building => "Building the animation",
            _ => "Waiting for its turn",
        };

    /// <summary>The number of the step the server is on, counted from one, and how many there are.</summary>
    public int MakingStepNumber => job?.Step switch
    {
        LookJobSteps.Drawing => 2,
        LookJobSteps.CuttingOut => 3,
        LookJobSteps.Building => 4,
        _ => 1,
    };

    public static int MakingStepCount => LookJobSteps.All.Count;

    /// <summary>Whether a finished look waits to be kept or discarded.</summary>
    public bool LookReady => job is { Status: LookJobStatuses.Ready, Sheet: not null, SheetFileId: not null };

    public SpriteSheetBody? ReadySheet => LookReady ? job!.Sheet : null;

    public string? ReadySheetAddress =>
        LookReady && job!.SheetFileId is { } sheet ? api.FileAddress(editor.SpaceId, sheet) : null;

    /// <summary>What the person should know about the finished look, such as that it only moves the picture.</summary>
    public string? ReadyNote => LookReady ? job!.Note : null;

    /// <summary>Whether the last look could not be made and its reason is still shown.</summary>
    public bool LookFailed => job is { Status: LookJobStatuses.Failed };

    public string? AnimationProblem =>
        animationProblem ?? (job is { Status: LookJobStatuses.Failed } ? job.Problem ?? "The look could not be made." : null);

    /// <summary>
    /// Said before starting from a picture with a model that cannot copy one, so the plain result is no surprise.
    /// </summary>
    public string? PictureOnlyMoves => CanStartFromPicture && ImageModel is { KeepsPicture: false } model
        ? $"{model.DisplayName} cannot copy a picture, so it will only make this picture move."
        : null;

    public BotLookOffer? Offer { get; private set; }

    public IReadOnlyList<BotLookModel> ImageModels => Offer?.ImageModels ?? [];

    public BotLookModel? ImageModel { get; private set; }

    public string? MadeWith => ImageModel is { } model ? $"Made with {model.DisplayName}" : null;

    public bool CanChooseImageModel => (CanGenerate || CanAnimate) && ImageModels.Count > 1 && !MakingAnimation;

    public IReadOnlyList<BotLookProvider> ProvidersToAdd => MissingImageModel ? Offer?.Providers ?? [] : [];

    public string Description { get; set; } = string.Empty;

    public bool TransparentBackground { get; set; }

    public bool Generating { get; private set; }

    public string? Problem { get; private set; }

    public IReadOnlyList<GeneratedBotLookOption> Options { get; private set; } = [];

    public string? PictureNote
    {
        get
        {
            if (SelectedOption is { } index && index >= 0 && index < Options.Count)
            {
                return Options[index].Note;
            }

            var noted = Options.Count(option => option.Note is not null);
            return noted switch
            {
                0 => null,
                _ when noted == Options.Count => Options[0].Note,
                _ => BotLookWords.SomePicturesKeepTheirBackgrounds,
            };
        }
    }

    public int? SelectedOption { get; private set; }

    public bool HasPendingPicture => pending is not null;

    public byte[]? PendingPicture => pending;

    public bool Dirty => HasPendingPicture;

    public IReadOnlyList<SimliFace>? SimliFaces { get; private set; }

    public bool LoadingSimliFaces { get; private set; }

    public string? SimliProblem { get; private set; }

    public string Summary => HasPicture ? "Picture" : "Character";

    #endregion

    #region Public Methods

    public async Task Load()
    {
        if (loaded || editor.IsNew)
        {
            return;
        }

        loaded = true;
        try
        {
            Offer = await api.GetBotLookOptions(editor.SpaceId, editor.BotId);
            ImageModel = ImageModels.FirstOrDefault(model => model.KeepsPicture) ?? (ImageModels.Count > 0 ? ImageModels[0] : null);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "The bot look options could not be loaded");
            Problem = Failures.Sentence(exception, "Check that the server is running.");
        }

        editor.Notify();
    }

    public async Task LoadSimliFaces()
    {
        if (LoadingSimliFaces)
        {
            return;
        }

        var space = editor.SpaceId;
        var request = ++simliRequest;
        (LoadingSimliFaces, SimliProblem, SimliFaces) = (true, null, null);
        editor.Notify();
        try
        {
            var faces = await api.ListSimliFaces(space);
            if (request == simliRequest)
            {
                SimliFaces = faces;
            }
        }
        catch (Exception failure) when (Failures.IsReportable(failure))
        {
            logger.LogWarning("Simli faces request failed ({Reason})", failure.GetType().Name);
            if (request == simliRequest)
            {
                SimliProblem = Failures.Sentence(failure, "Try again.");
            }
        }
        finally
        {
            if (request == simliRequest)
            {
                LoadingSimliFaces = false;
                editor.Notify();
            }
        }
    }

    public void ChooseImageModel(BotLookModel model)
    {
        if (ImageModels.Contains(model) && !Generating && !MakingAnimation)
        {
            ImageModel = model;
            editor.Notify();
        }
    }

    public void Reset()
    {
        simliRequest++;
        (LoadingSimliFaces, SimliFaces, SimliProblem) = (false, null, null);
        pending = null;
        uploaded = null;
        uploadedBytes = null;
        avatarBeforeUpload = null;
        loaded = false;
        Offer = null;
        ImageModel = null;
        Options = [];
        SelectedOption = null;
        Problem = null;
        StopWatching();
        job = null;
        startingAnimation = false;
        animationProblem = null;
        setAside = null;
        Mode = HasPicture ? Picture : Character;
    }

    /// <summary>
    /// Chooses how the bot looks. The choice is the look: Character drops the picture and the animation, and Picture
    /// drops the animation and keeps its still picture, so saving leaves the bot as chosen. Going back to Animated
    /// before saving brings back the animation that was set aside.
    /// </summary>
    public void ChooseMode(string mode)
    {
        Mode = mode;
        var avatar = editor.Draft?.Avatar;
        if (mode == Character)
        {
            pending = null;
            SelectedOption = null;
            setAside = null;
            editor.Edit(draft => draft.Avatar = new BotAvatarBody(null, null));
        }
        else if (mode == Picture && avatar is { SheetFileId: not null })
        {
            setAside = avatar;
            editor.Edit(draft => draft.Avatar = avatar with { SheetFileId = null, Sheet = null });
        }
        else if (mode == Animated && setAside is { } animation && avatar is { SheetFileId: null } && avatar.FileId == animation.FileId && pending is null)
        {
            setAside = null;
            editor.Edit(draft => draft.Avatar = animation);
        }
        else
        {
            editor.Notify();
        }
    }

    public void Hold(byte[] picture)
    {
        pending = picture;
        SelectedOption = null;
        Problem = null;
        editor.Notify();
    }

    public void Remove()
    {
        pending = null;
        SelectedOption = null;
        editor.Edit(draft => draft.Avatar = new BotAvatarBody(null, null));
    }

    /// <summary>Stops asking the server about the look. The server goes on making it.</summary>
    public void StopWatching() => watch++;

    /// <summary>
    /// Reads the look again when the section comes back on screen, since the server may have finished it meanwhile.
    /// </summary>
    public async Task Refresh()
    {
        if (!loaded || editor.IsNew || startingAnimation)
        {
            return;
        }

        try
        {
            Show(await api.GetBotLookJob(editor.SpaceId, editor.BotId));
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "The bot's animated look could not be checked");
        }

        editor.Notify();
    }

    public void Fail(string sentence)
    {
        Problem = sentence;
        editor.Notify();
    }

    public async Task GenerateOptions()
    {
        if (Generating)
        {
            return;
        }

        Generating = true;
        Problem = null;
        Options = [];
        SelectedOption = null;
        editor.Notify();
        try
        {
            var count = Offer?.MaxOptions >= 4 ? 4 : Offer?.MaxOptions ?? 4;
            var generated = await api.GenerateBotLookOptions(
                editor.SpaceId,
                editor.BotId,
                new GenerateBotLookRequest(Description, count)
                {
                    ConnectionId = ImageModel?.ConnectionId,
                    Model = ImageModel?.Model,
                    TransparentBackground = TransparentBackground,
                });
            Options = generated.Options;
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "The bot look options could not be generated");
            Problem = Failures.Sentence(exception);
        }
        finally
        {
            Generating = false;
            editor.Notify();
        }
    }

    public async Task TryAgain()
    {
        if (Offer is null)
        {
            loaded = false;
            await Load();
            return;
        }

        await GenerateOptions();
    }

    public void Select(int index)
    {
        SelectedOption = index;
        editor.Notify();
    }

    public void UseSelected()
    {
        if (SelectedOption is not { } selected
            || selected < 0
            || selected >= Options.Count)
        {
            return;
        }

        Hold(Convert.FromBase64String(Options[selected].Data));
        Options = [];
        editor.Notify();
    }

    /// <summary>Asks the server to make the look from the bot picture already kept or held in the draft.</summary>
    public Task StartFromPicture() =>
        CanStartFromPicture
            ? Start(pending, pending is null ? editor.Draft?.Avatar.FileId : null)
            : Task.CompletedTask;

    /// <summary>Asks the server to make the look from the description alone.</summary>
    public Task StartFromDescription() => CanStartFromDescription ? Start(null, null) : Task.CompletedTask;

    public async Task AcceptAnimation()
    {
        if (!LookReady)
        {
            return;
        }

        try
        {
            var kept = await api.AcceptBotLookJob(editor.SpaceId, editor.BotId);
            pending = null;
            job = null;
            animationProblem = null;
            editor.TakeStoredLook(_ => kept.Avatar);
            Mode = Animated;
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "The animated look could not be kept");
            animationProblem = Failures.Sentence(exception);
        }

        editor.Notify();
    }

    /// <summary>Stops the look being made, or throws away the one that waits. The bot keeps the look it has.</summary>
    public async Task DiscardAnimation()
    {
        StopWatching();
        job = null;
        startingAnimation = false;
        animationProblem = null;
        editor.Notify();
        try
        {
            await api.DiscardBotLookJob(editor.SpaceId, editor.BotId);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "The animated look could not be discarded");
            animationProblem = Failures.Sentence(exception);
            editor.Notify();
        }
    }

    public async Task RemoveAnimation()
    {
        try
        {
            await api.RemoveBotAnimation(editor.SpaceId, editor.BotId);
            editor.TakeStoredLook(avatar => avatar with { SheetFileId = null, Sheet = null });
            animationProblem = null;
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "The animation could not be removed");
            animationProblem = Failures.Sentence(exception);
        }

        editor.Notify();
    }

    #endregion

    #region Private Methods

    private async Task Start(byte[]? picture, Guid? fileId)
    {
        StopWatching();
        job = null;
        animationProblem = null;
        startingAnimation = true;
        editor.Notify();
        try
        {
            Show(await api.StartBotLookJob(
                editor.SpaceId,
                editor.BotId,
                new StartLookJobRequest(
                    Description,
                    picture is null ? null : Convert.ToBase64String(picture),
                    fileId)
                {
                    ConnectionId = ImageModel?.ConnectionId,
                    Model = ImageModel?.Model,
                }));
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "The animated look could not be started");
            animationProblem = Failures.Sentence(exception);
        }
        finally
        {
            startingAnimation = false;
            editor.Notify();
        }
    }

    // A look someone started earlier, on this device or another, is shown as it stands, and the section opens on it.
    private void Show(LookJobBody? found)
    {
        StopWatching();
        job = found;
        if (found is null or { Status: LookJobStatuses.Failed })
        {
            return;
        }

        Mode = Animated;
        if (found.Status == LookJobStatuses.Working)
        {
            _ = Watch(watch);
        }
    }

    private async Task Watch(int mine)
    {
        var failures = 0;
        while (mine == watch && job is { Status: LookJobStatuses.Working })
        {
            await Task.Delay(checkEvery, clock);
            if (mine != watch)
            {
                return;
            }

            try
            {
                var found = await api.GetBotLookJob(editor.SpaceId, editor.BotId);
                if (mine != watch)
                {
                    return;
                }

                job = found;
                failures = 0;
            }
            catch (Exception exception) when (Failures.IsReportable(exception))
            {
                logger.LogDebug(exception, "The animated look could not be checked");
                if (++failures >= ChecksBeforeGivingUp && mine == watch)
                {
                    job = null;
                    animationProblem =
                        $"{Failures.Sentence(exception)} The server is still making the look. Open this page again to see it.";
                }
            }

            editor.Notify();
        }
    }

    public async Task PrepareSave()
    {
        if (pending is not { } bytes)
        {
            return;
        }

        await using var content = new MemoryStream(bytes, writable: false);
        var file = await api.UploadBotPicture(
            editor.SpaceId,
            editor.BotId,
            "bot-picture.png",
            content,
            bytes.Length);
        avatarBeforeUpload = editor.Draft!.Avatar;
        uploaded = file.Id;
        uploadedBytes = bytes;
        editor.Draft!.Avatar = new BotAvatarBody(null, file.Id);
        pending = null;
    }

    public void Keep()
    {
        uploaded = null;
        uploadedBytes = null;
        avatarBeforeUpload = null;
    }

    public async Task RollBack()
    {
        if (uploaded is { } fileId)
        {
            await api.RemoveUnkeptBotPicture(editor.SpaceId, editor.BotId, fileId);
            pending = uploadedBytes;
            editor.Draft!.Avatar = avatarBeforeUpload ?? editor.Draft.Avatar;
            uploaded = null;
            uploadedBytes = null;
            avatarBeforeUpload = null;
        }
    }

    #endregion
}
