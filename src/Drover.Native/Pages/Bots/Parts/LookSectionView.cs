namespace Drover.Native.Pages;

/// <summary>
/// The bot editor's still picture and the face this bot uses in live calls.
/// </summary>
public sealed class LookSectionView : EditorPart
{
    #region Private Fields

    private readonly SegmentedControl way = new() { Label = "Look", Fills = true };

    private readonly Disclosure liveAvatar = new() { Title = "Live avatar" };

    private readonly Select avatarProvider = new()
    {
        Label = "Live avatar provider",
        Options = [new("simli", "Simli"), new("talking-avatar", "Talking Avatar")],
    };

    private readonly StackPanel simliOptions;

    private readonly StackPanel talkingAvatarOptions;

    private readonly Field talkingAvatarId;

    private readonly Field simliFaceId;

    private readonly Select simliFaces = new() { Label = "Faces in your Simli account" };

    private readonly Button loadSimliFaces = new() { Content = "Load Simli faces" };

    private readonly StatusNote simliNote = new();

    private IReadOnlyList<SimliFace>? shownFaces;

    private readonly Avatar character = new() { Size = 96 };

    private readonly Avatar keptPicture = new() { Size = 96 };

    private readonly LookPicturePreview pendingPicture = new()
    {
        Width = Tokens.Number("DvAvatar96"),
        Height = Tokens.Number("DvAvatar96"),
    };

    private readonly TextBlock noPicture = Styles.Text("No picture yet", "DvTextSecondary");

    private readonly Button choose = new() { Content = "Choose a picture" };

    private readonly IconButton replace = new() { Icon = IconName.Edit, Label = "Replace picture" };

    private readonly IconButton remove = new() { Icon = IconName.Remove, Label = "Remove picture" };

    private readonly StackPanel pictureRow = new()
    {
        Orientation = Orientation.Horizontal,
        Spacing = Tokens.Number("DvSpace2"),
    };

    private readonly TextBlock notAllowed = Styles.Text(BotLookWords.GenerationNotAllowed, "DvTextSecondary");

    private readonly StackPanel missing = new() { Spacing = Tokens.Number("DvSpace1") };

    private readonly PlainButton madeWith = new()
    {
        HorizontalContentAlignment = HorizontalAlignment.Left,
        Ink = "DvText3",
        FontSize = Tokens.Number("DvText12"),
    };

    private readonly TextBlock madeWithWords = new()
    {
        TextTrimming = TextTrimming.CharacterEllipsis,
        TextWrapping = TextWrapping.NoWrap,
    };

    private readonly TextBlock madeWithOnly = Styles.Text(string.Empty, "DvTextCaption");

    private readonly Dialog modelChooser = new() { Title = "Choose an image model" };

    private readonly Select imageModels = new() { Label = "Model" };

    private readonly Field description = new() { Label = "Description" };

    private readonly Select background = new()
    {
        Label = "Background",
        Options = [new(FromDescription, "From description"), new(Transparent, "Transparent")],
    };

    private readonly TextBlock hint = Styles.Text(BotLookWords.PictureHint, "DvTextSecondary");

    private readonly Button generate = new() { Content = "Draw options" };

    private readonly TextBlock generating = Styles.Text("Drawing options.", "DvTextSecondary");

    private readonly FlowPanel options = new() { Gap = Tokens.Number("DvSpace2") };

    private readonly StatusNote pictureNote = new() { Kind = NoteKind.Info };

    private readonly Button use = new() { Content = "Use this picture", Kind = ButtonKind.Primary };

    private readonly StatusNote problem = new() { Kind = NoteKind.Danger };

    private readonly Button tryAgain = new() { Content = "Try again" };

    private readonly Dialog crop = new() { Title = "Crop the picture" };

    private readonly LookPicturePreview cropPreview = new()
    {
        Width = Tokens.Number("DvAvatar96") * 2.5,
        Height = Tokens.Number("DvAvatar96") * 2.5,
    };

    private readonly Slider zoom = new() { Minimum = 1, Maximum = 3, StepFrequency = 0.1, Value = 1 };

    private readonly Avatar animatedHead = new() { Size = 96 };

    private readonly StackPanel animationActions = new()
    {
        Orientation = Orientation.Horizontal,
        Spacing = Tokens.Number("DvSpace2"),
    };

    private readonly Button makeFromPicture = new() { Content = "Animate this picture" };

    private readonly Button makeFromDescription = new() { Content = "Animate from the description" };

    private readonly TextBlock onlyMoves = Styles.Text(string.Empty, "DvTextSecondary");

    private readonly StackPanel makingPanel = new() { Spacing = Tokens.Number("DvSpace2") };

    private readonly TextBlock making = Styles.Text(string.Empty, "DvTextBody");

    private readonly TextBlock keepsGoing = Styles.Text(BotLookWords.KeepsGoing, "DvTextSecondary");

    private readonly Button stopAnimation = new() { Content = "Stop" };

    private readonly IconButton removeAnimation = new() { Icon = IconName.Remove, Label = "Remove animation" };

    private readonly StackPanel sheetInUse = new() { Spacing = Tokens.Number("DvSpace2") };

    private readonly FlowPanel stateTiles = new() { Gap = Tokens.Number("DvSpace2") };

    private readonly Disclosure states = new() { Title = "States" };

    private readonly StackPanel readyPanel = new() { Spacing = Tokens.Number("DvSpace2") };

    private readonly TextBlock readyTitle = Styles.Text("The new look is ready", "DvTextLabel");

    private readonly StatusNote readyNote = new() { Kind = NoteKind.Info };

    private readonly FlowPanel readyTiles = new() { Gap = Tokens.Number("DvSpace2") };

    private readonly Button useLook = new() { Content = "Use this look", Kind = ButtonKind.Primary };

    private readonly Button discardLook = new() { Content = "Discard" };

    private readonly Button dismiss = new() { Content = "Dismiss" };

    private readonly TextBlock reducedMotion = Styles.Text(
        "Motion is reduced on this device, so each state shows one frame.",
        "DvTextSecondary");

    private string? sheetKey;

    private string? readyKey;

    private byte[]? cropSource;

    private byte[]? cropped;

    #endregion

    #region Constants

    private const string FromDescription = "description";

    private const string Transparent = "transparent";

    #endregion

    #region Constructors

    public LookSectionView(BotEditorViewModel editor)
        : base(editor)
    {
        simliFaceId = DraftField("Simli face ID", (draft, value) => draft.SimliFaceId = value,
            hint: "Paste a face ID or choose a face from your account. Leave it empty to turn off video for this bot.");
        simliFaces.OnChanged(Quiet, value =>
        {
            if (value.Length > 0)
            {
                Editor.Edit(draft => draft.SimliFaceId = value);
            }
        });
        loadSimliFaces.Click += async (_, _) => await Editor.LookPart.LoadSimliFaces();
        var instructions = Styles.Text("Paste a default face ID or load your own faces. Save the bot, then open a call.",
            "DvTextSecondary");
        instructions.TextWrapping = TextWrapping.Wrap;
        avatarProvider.OnChanged(Quiet, value => Editor.Edit(draft => draft.UsesTalkingAvatar = value == "talking-avatar"));
        talkingAvatarId = DraftField("Talking Avatar ID", (draft, value) => draft.TalkingAvatarId = value,
            placeholder: "ava4", hint: "Use an ID from the avatar library. Leave it empty to turn off video for this bot.");
        talkingAvatarId.MaxLength = FieldLimits.TalkingAvatarId;
        talkingAvatarOptions = PageParts.Column(
            new Link { Text = "Browse Talking Avatar faces", Address = "https://docs.talking-avatar.dev/realistic-avatars/avatars", OpensBeside = true },
            new Link { Text = "Connect Talking Avatar in Voice settings", Address = Addresses.Voice },
            talkingAvatarId);
        simliOptions = PageParts.Column(
            instructions,
            new Link
            {
                Text = "Browse default Simli faces",
                Address = "https://docs.simli.com/api-reference/preset-faces",
                OpensBeside = true,
            },
            new Link { Text = "Create an avatar in Simli", Address = "https://app.simli.com/", OpensBeside = true },
            new Link { Text = "Connect Simli in Voice settings", Address = Addresses.Voice },
            loadSimliFaces, simliFaces, simliFaceId, simliNote);
        liveAvatar.Body = PageParts.Column(avatarProvider, simliOptions, talkingAvatarOptions);
        way.OnChanged(Quiet, Editor.LookPart.ChooseMode);
        description.OnChanged(Quiet, value =>
        {
            Editor.LookPart.Description = value;
            Editor.Notify();
        });
        background.OnChanged(Quiet, value => Editor.LookPart.TransparentBackground = value == Transparent);
        choose.Click += (_, _) => _ = ChoosePicture();
        replace.Click += (_, _) => _ = ChoosePicture();
        remove.Click += (_, _) => Editor.LookPart.Remove();
        generate.Click += (_, _) => _ = Editor.LookPart.GenerateOptions();
        use.Click += (_, _) => Editor.LookPart.UseSelected();
        makeFromDescription.Click += (_, _) => _ = Editor.LookPart.StartFromDescription();
        makeFromPicture.Click += (_, _) => _ = Editor.LookPart.StartFromPicture();
        stopAnimation.Click += (_, _) => _ = Editor.LookPart.DiscardAnimation();
        useLook.Click += (_, _) => _ = Editor.LookPart.AcceptAnimation();
        discardLook.Click += (_, _) => _ = Editor.LookPart.DiscardAnimation();
        dismiss.Click += (_, _) => _ = Editor.LookPart.DiscardAnimation();
        Unloaded += (_, _) => Editor.LookPart.StopWatching();
        removeAnimation.Click += (_, _) => _ = Editor.LookPart.RemoveAnimation();
        tryAgain.Click += (_, _) => _ = Editor.LookPart.TryAgain();
        zoom.ValueChanged += (_, _) => ShowCrop();
        AutomationProperties.SetName(zoom, "Zoom");
        AutomationProperties.SetName(cropPreview, $"{Editor.ShownName}'s picture");
        missing.Children.Add(Styles.Text(BotLookWords.MissingImageModel, "DvTextSecondary"));
        madeWithOnly.TextTrimming = TextTrimming.CharacterEllipsis;
        madeWithOnly.TextWrapping = TextWrapping.NoWrap;
        madeWith.Content = madeWithWords;
        madeWith.Click += (_, _) => modelChooser.Open = true;
        imageModels.OnChanged(Quiet, value =>
        {
            if (Editor.LookPart.ImageModels.FirstOrDefault(model => ModelValue(model) == value) is { } model)
            {
                Editor.LookPart.ChooseImageModel(model);
                modelChooser.Open = false;
            }
        });
        modelChooser.Body = imageModels;

        pictureRow.Children.Add(keptPicture);
        pictureRow.Children.Add(pendingPicture);
        pictureRow.Children.Add(noPicture);
        pictureRow.Children.Add(BotParts.Column("DvSpace1", replace, remove));

        animationActions.Children.Add(makeFromPicture);
        animationActions.Children.Add(makeFromDescription);

        states.Body = stateTiles;
        states.MinWidth = Tokens.Number("DvTooltipWidth");
        sheetInUse.Children.Add(Row("DvSpace2", animatedHead, removeAnimation));
        sheetInUse.Children.Add(states);

        makingPanel.Children.Add(making);
        makingPanel.Children.Add(keepsGoing);
        makingPanel.Children.Add(stopAnimation);
        stopAnimation.HorizontalAlignment = HorizontalAlignment.Left;

        // The choice comes before the thirteen states, so a phone does not scroll past them all to reach it.
        readyPanel.Children.Add(readyTitle);
        readyPanel.Children.Add(readyNote);
        readyPanel.Children.Add(Row("DvSpace2", discardLook, useLook));
        readyPanel.Children.Add(reducedMotion);
        readyPanel.Children.Add(readyTiles);

        Parts.Add(way);
        Parts.Add(character);
        Parts.Add(pictureRow);
        Parts.Add(choose);
        Parts.Add(notAllowed);
        Parts.Add(missing);
        Parts.Add(hint);
        Parts.Add(description);
        Parts.Add(background);
        Parts.Add(madeWith);
        Parts.Add(madeWithOnly);
        Parts.Add(generate);
        Parts.Add(generating);
        Parts.Add(options);
        Parts.Add(pictureNote);
        Parts.Add(use);
        Parts.Add(problem);
        Parts.Add(tryAgain);
        Parts.Add(liveAvatar);
        Beside(CropDialog());
        Beside(modelChooser);
    }

    #endregion

    #region Protected Methods

    protected override void Update()
    {
        var part = Editor.LookPart;
        _ = part.Load();
        ShowLiveAvatar(part);
        way.Show(
            [
                new(LookSectionViewModel.Character, "Character"),
                new(LookSectionViewModel.Picture, "Picture"),
            ],
            part.Mode);
        character.BotName = Editor.ShownName;
        character.Hue = Editor.Hue;
        character.Visibility = Shown(part.IsCharacter);

        var showsPicture = part.IsPicture;
        var hasKept = Draft.Avatar.FileId is not null;
        keptPicture.BotName = Editor.ShownName;
        keptPicture.Hue = Editor.Hue;
        keptPicture.ImageUrl = Editor.PictureAddress;
        keptPicture.Visibility = Shown(hasKept && !part.HasPendingPicture);
        pendingPicture.Show(part.PendingPicture);
        AutomationProperties.SetName(pendingPicture, BotLookState.PictureName(Editor.ShownName, AvatarState.Rest));
        pendingPicture.Visibility = Shown(part.HasPendingPicture);
        noPicture.Visibility = Shown(!hasKept && !part.HasPendingPicture);
        replace.Visibility = Shown(hasKept || part.HasPendingPicture);
        remove.Visibility = replace.Visibility;
        pictureRow.Visibility = Shown(showsPicture);
        choose.Visibility = Shown(showsPicture && !hasKept && !part.HasPendingPicture);

        notAllowed.Visibility = Shown(part.GenerationNotAllowed);
        missing.Visibility = Shown(part.MissingImageModel);
        missing.Children.Clear();
        missing.Children.Add(Styles.Text(BotLookWords.MissingImageModel, "DvTextSecondary"));
        foreach (var provider in part.ProvidersToAdd)
        {
            missing.Children.Add(new Link
            {
                Text = provider.DisplayName,
                Address = Addresses.AddModelConnection(provider.Kind),
            });
        }

        var canGenerate = part.CanGenerate;
        var describes = canGenerate;
        hint.Visibility = Shown(showsPicture);
        madeWithWords.Text = part.MadeWith ?? string.Empty;
        AutomationProperties.SetName(madeWith, part.MadeWith ?? "Choose an image model");
        madeWith.Visibility = Shown(describes && part.CanChooseImageModel);
        madeWith.IsEnabled = !part.Generating;
        madeWithOnly.Text = part.MadeWith ?? string.Empty;
        madeWithOnly.Visibility = Shown(describes && !part.CanChooseImageModel && part.MadeWith is not null);
        // The server catalog is bounded by deployment discovery policy.
        imageModels.Options = [.. part.ImageModels.Select(model =>
            new SelectOption(ModelValue(model), BotLookWords.ModelChoice(model)))];
        imageModels.Value = part.ImageModel is { } selected ? ModelValue(selected) : string.Empty;
        description.Visibility = Shown(describes);
        description.Show(part.Description);
        background.Visibility = Shown(canGenerate);
        background.Value = part.TransparentBackground ? Transparent : FromDescription;
        background.Disabled = part.Generating;
        generate.Visibility = Shown(canGenerate);
        generate.IsEnabled = !part.Generating && part.Description.Trim().Length > 0;
        generating.Visibility = Shown(part.IsPicture && part.Generating);
        options.Visibility = Shown(part.IsPicture && part.Options.Count > 0 && !part.Generating);
        ShowOptions();
        pictureNote.Show(part.IsPicture && !part.Generating ? part.PictureNote : null);
        use.Visibility = Shown(part.IsPicture && part.SelectedOption is not null && !part.Generating);

        problem.Show(part.IsPicture ? part.Problem : null);
        tryAgain.Visibility = Shown(part.IsPicture && part.Problem is not null && !part.Generating);
    }

    #endregion

    #region Private Methods

    private void ShowLiveAvatar(LookSectionViewModel part)
    {
        avatarProvider.Value = Draft.UsesTalkingAvatar ? "talking-avatar" : "simli";
        simliOptions.Visibility = Shown(!Draft.UsesTalkingAvatar);
        talkingAvatarOptions.Visibility = Shown(Draft.UsesTalkingAvatar);
        talkingAvatarId.Show(Draft.TalkingAvatarId);
        var selected = Draft.UsesTalkingAvatar ? Draft.TalkingAvatarId : Draft.SimliFaceId;
        liveAvatar.Summary = string.IsNullOrWhiteSpace(selected) ? "Choose a face" : "Face ID selected";
        simliFaceId.Show(Draft.SimliFaceId);
        if (!ReferenceEquals(shownFaces, part.SimliFaces))
        {
            shownFaces = part.SimliFaces;
            // Simli discovery returns at most 100 faces. A face ID may also be entered directly.
            simliFaces.Options = [new(string.Empty, "Choose a face"),
                .. (shownFaces ?? []).Select(face => new SelectOption(face.Id.ToString(), face.Name))];
        }

        simliFaces.Visibility = Shown(shownFaces is { Count: > 0 });
        simliFaces.Value = shownFaces?.Any(face => face.Id.ToString() == Draft.SimliFaceId) is true
            ? Draft.SimliFaceId
            : string.Empty;
        loadSimliFaces.IsEnabled = !part.LoadingSimliFaces;
        simliNote.Show(part.SimliProblem ?? (part.LoadingSimliFaces ? "Loading Simli faces."
            : shownFaces is { Count: 0 } ? "Your account has no faces. Paste a default face ID to use a preset." : null));
    }

    private void ShowLegacyAnimation(LookSectionViewModel part)
    {
        var canAnimate = part.CanAnimate && !part.MakingAnimation && !part.LookReady;
        animationActions.Visibility = Shown(canAnimate);
        makeFromPicture.Visibility = Shown(part.HasPicture);
        makeFromPicture.IsEnabled = part.CanStartFromPicture;
        makeFromDescription.IsEnabled = part.CanStartFromDescription;
        onlyMoves.Text = part.PictureOnlyMoves ?? string.Empty;
        onlyMoves.Visibility = Shown(canAnimate && part.PictureOnlyMoves is not null);

        making.Text = part.MakingStep is { } step
            ? $"{step}. Step {part.MakingStepNumber} of {LookSectionViewModel.MakingStepCount}."
            : string.Empty;
        makingPanel.Visibility = Shown(part.IsAnimated && part.MakingAnimation);

        animatedHead.BotName = Editor.ShownName;
        animatedHead.Hue = Editor.Hue;
        animatedHead.Sheet = part.AnimationSheet;
        animatedHead.SheetUrl = part.AnimationSheetAddress;
        animatedHead.State = AvatarState.Rest;
        sheetInUse.Visibility = Shown(part.IsAnimated && part.HasAnimation && !part.LookReady);
        ShowTiles(stateTiles, part.HasAnimation ? part.AnimationSheet : null, part.AnimationSheetAddress, BotLookStates.Run, ref sheetKey);

        readyPanel.Visibility = Shown(part.IsAnimated && part.LookReady);
        readyNote.Show(part.ReadyNote);
        reducedMotion.Visibility = Shown(Motion.IsReduced);
        ShowTiles(readyTiles, part.ReadySheet, part.ReadySheetAddress, BotLookStates.All, ref readyKey);

        dismiss.Visibility = Shown(part.IsAnimated && part.LookFailed);
    }

    private async Task ChoosePicture()
    {
        var part = Editor.LookPart;
        if (part.Offer is not { } offer)
        {
            await part.Load();
            offer = part.Offer;
        }

        var picked = await PickedFiles.ChoosePicture();
        if (picked is null)
        {
            return;
        }

        var maxBytes = checked((int)(offer?.MaxFileBytes ?? 25 * 1024 * 1024));
        if (picked.Size > maxBytes)
        {
            part.Fail(FileWords.TooLarge(picked.Size, maxBytes));
            return;
        }

        await using var stream = await picked.OpenRead(maxBytes, CancellationToken.None);
        var source = await PastedPicture.Read(stream, picked.Size, maxBytes, CancellationToken.None);
        if (source is null)
        {
            part.Fail(FileWords.TooLarge(null, maxBytes));
            return;
        }

        cropSource = source;
        zoom.Value = 1;
        ShowCrop();
        crop.Open = cropped is not null;
        if (cropped is null)
        {
            part.Fail("Choose a PNG, JPEG, or WebP picture that can be read.");
        }
    }

    private Dialog CropDialog()
    {
        crop.Body = BotParts.Column(
            "DvSpace3",
            cropPreview,
            BotParts.Column("DvSpace1", Styles.Text("Zoom", "DvTextLabel"), zoom));
        var useCrop = new Button { Content = "Use picture", Kind = ButtonKind.Primary };
        useCrop.Click += (_, _) =>
        {
            if (cropped is { } picture)
            {
                Editor.LookPart.Hold(picture);
                crop.Open = false;
            }
        };
        var actions = new StackPanel
        {
            Orientation = Orientation.Horizontal,
            Spacing = Tokens.Number("DvSpace2"),
        };
        actions.Children.Add(BotParts.Action("Cancel", () => crop.Open = false));
        actions.Children.Add(useCrop);
        crop.Actions = actions;
        return crop;
    }

    private void ShowCrop()
    {
        cropped = cropSource is { } source ? BotPictureCrop.Png(source, zoom.Value) : null;
        cropPreview.Show(cropped);
    }

    // Every state of a sheet, playing, with its name. The tiles are rebuilt only when the sheet changes.
    private void ShowTiles(
        FlowPanel tiles,
        SpriteSheetBody? sheet,
        string? address,
        IReadOnlyList<string> shown,
        ref string? key)
    {
        var next = sheet is null
            ? string.Empty
            : $"{address}|{string.Join(',', shown.Select(state => Frames(sheet, state).Count))}";
        if (string.Equals(next, key, StringComparison.Ordinal))
        {
            return;
        }

        key = next;
        tiles.Children.Clear();
        if (sheet is null)
        {
            return;
        }

        foreach (var name in shown)
        {
            var head = new Avatar
            {
                Size = 96,
                BotName = Editor.ShownName,
                Hue = Editor.Hue,
                State = Enum.Parse<AvatarState>(name),
                Sheet = sheet,
                SheetUrl = address,
            };
            AutomationProperties.SetName(head, $"{name}, {BotLookState.FramesName(Frames(sheet, name).Count)}");
            var again = new IconButton { Icon = IconName.Play, Label = $"Play {name} again" };
            again.Click += (_, _) => head.Replay();
            tiles.Children.Add(BotParts.Column("DvSpace1", head, Styles.Text(name, "DvTextCaption"), again));
        }
    }

    private static IReadOnlyList<SpriteFrameBody> Frames(SpriteSheetBody sheet, string state) =>
        sheet.States.TryGetValue(BotLookStates.FallbackFor(state), out var frames) ? frames : [];

    private void ShowOptions()
    {
        var part = Editor.LookPart;
        options.Children.Clear();
        for (var index = 0; index < part.Options.Count; index++)
        {
            var current = index;
            var option = new Button
            {
                Content = new LookPicturePreview
                {
                    Width = Tokens.Number("DvAvatar96") + Tokens.Number("DvSpace4"),
                    Height = Tokens.Number("DvAvatar96") + Tokens.Number("DvSpace4"),
                }.Showing(Convert.FromBase64String(part.Options[index].Data)),
                Kind = ButtonKind.Quiet,
            };
            AutomationProperties.SetName(option, $"Option {index + 1} of {part.Options.Count}");
            option.Click += (_, _) => part.Select(current);
            options.Children.Add(option);
        }
    }

    private static string ModelValue(BotLookModel model) => $"{model.ConnectionId}/{model.Model}";

    private static StackPanel Row(string gap, params UIElement[] children)
    {
        var row = new StackPanel { Orientation = Orientation.Horizontal, Spacing = Tokens.Number(gap) };
        foreach (var child in children)
        {
            row.Children.Add(child);
        }

        return row;
    }

    private static Visibility Shown(bool shown) => shown ? Visibility.Visible : Visibility.Collapsed;

    #endregion
}

internal sealed class LookPicturePreview : SKCanvasElement
{
    #region Private Fields

    private static readonly SKSamplingOptions sampling = new(SKCubicResampler.Mitchell);

    private SKBitmap? bitmap;

    #endregion

    #region Public Methods

    public void Show(byte[]? bytes)
    {
        bitmap?.Dispose();
        bitmap = bytes is null ? null : SKBitmap.Decode(bytes);
        Invalidate();
    }

    public LookPicturePreview Showing(byte[] bytes)
    {
        Show(bytes);
        return this;
    }

    #endregion

    #region Drawing

    protected override void RenderOverride(SKCanvas canvas, Size area)
    {
        if (bitmap is not { } image)
        {
            return;
        }

        var destination = new SKRect(0, 0, (float)area.Width, (float)area.Height);
        canvas.DrawBitmap(image, destination, sampling);
    }

    #endregion
}
