namespace Drover.Native.Controls;

/// <summary>
/// A bot's character: a head in the bot's hue with a visor, built from the parts in <see cref="BotLook"/>. The
/// visor is the state: dark at rest, a slow breath when thinking, steady when writing, a bright bar sweeping across
/// when a tool runs, a pale red when failed. Each state is also said in words, in the avatar's name. A bot with an
/// animated look shows that instead, moving with its state, wherever the bot is shown.
/// </summary>
public sealed class Avatar : ContentControl
{
    #region Private Fields

    private const int HueSteps = 12;

    private readonly AvatarCanvas canvas = new();

    private readonly Image picture = new() { Stretch = Stretch.UniformToFill };

    private readonly Border pictureFrame = new();

    private readonly AvatarSheetCanvas sheetCanvas = new();

    private string? failedImageUrl;

    private string? loadedImageUrl;

    private string? readingImageUrl;

    private string? readingSheetUrl;

    private bool showsSheet;

    private bool pictureCutOut;

    #endregion

    #region Constructors

    public Avatar()
    {
        IsTabStop = false;
        Content = canvas;
        pictureFrame.Child = picture;
        Pill.Round(pictureFrame);
        HorizontalContentAlignment = HorizontalAlignment.Stretch;
        VerticalContentAlignment = VerticalAlignment.Stretch;
        Loaded += (_, _) => Update();
        Unloaded += (_, _) =>
        {
            // Stopped here, so the next Loaded must not be skipped as already shown.
            rendered = null;
            canvas.StopMoving();
            sheetCanvas.Stop();
        };
        ActualThemeChanged += (_, _) => Update();
        Update();
    }

    #endregion

    #region Properties

    public static readonly DependencyProperty BotNameProperty = Dp.Register<Avatar, string>(nameof(BotName), string.Empty, avatar => avatar.Update());

    public static readonly DependencyProperty HueProperty = Dp.Register<Avatar, int>(nameof(Hue), 0, avatar => avatar.Update());

    public static readonly DependencyProperty SeedProperty = Dp.Register<Avatar, uint?>(nameof(Seed), null, avatar => avatar.Update());

    public static readonly DependencyProperty SizeProperty = Dp.Register<Avatar, int>(nameof(Size), 32, avatar => avatar.Update());

    public static readonly DependencyProperty ImageUrlProperty = Dp.Register<Avatar, string?>(nameof(ImageUrl), null, avatar => avatar.Update());

    public static readonly DependencyProperty SheetUrlProperty = Dp.Register<Avatar, string?>(nameof(SheetUrl), null, avatar => avatar.Update());

    public static readonly DependencyProperty SheetProperty = Dp.Register<Avatar, SpriteSheetBody?>(nameof(Sheet), null, avatar => avatar.Update());

    public static readonly DependencyProperty StateProperty =
        Dp.Register<Avatar, AvatarState>(nameof(State), AvatarState.Rest, avatar => avatar.Update());

    /// <summary>The bot's name. It is the avatar's accessible name. Named so because every element already has a <c>Name</c>.</summary>
    public string BotName
    {
        get => (string)GetValue(BotNameProperty);
        set => SetValue(BotNameProperty, value);
    }

    /// <summary>The identity hue, one of twelve fixed steps. Any number is folded into range. The head carries it.</summary>
    public int Hue
    {
        get => (int)GetValue(HueProperty);
        set => SetValue(HueProperty, value);
    }

    /// <summary>What picks the character's parts. The same seed always gives the same character.</summary>
    public uint? Seed
    {
        get => (uint?)GetValue(SeedProperty);
        set => SetValue(SeedProperty, value);
    }

    /// <summary>The edge length in pixels: 20, 24, 32, 48, or 96.</summary>
    public int Size
    {
        get => (int)GetValue(SizeProperty);
        set => SetValue(SizeProperty, value);
    }

    /// <summary>An uploaded picture, shown in place of the character.</summary>
    public string? ImageUrl
    {
        get => (string?)GetValue(ImageUrlProperty);
        set => SetValue(ImageUrlProperty, value);
    }

    /// <summary>The animated sheet as a picture: the frames of every state of the bot's look.</summary>
    public string? SheetUrl
    {
        get => (string?)GetValue(SheetUrlProperty);
        set => SetValue(SheetUrlProperty, value);
    }

    /// <summary>The frame size and timing of the sheet at <see cref="SheetUrl"/>.</summary>
    public SpriteSheetBody? Sheet
    {
        get => (SpriteSheetBody?)GetValue(SheetProperty);
        set => SetValue(SheetProperty, value);
    }

    public AvatarState State
    {
        get => (AvatarState)GetValue(StateProperty);
        set => SetValue(StateProperty, value);
    }

    #endregion

    #region Public Methods

    /// <summary>Starts the state's motion again from its first key, as a preview tile's Play again does.</summary>
    public void Replay()
    {
        if (showsSheet)
        {
            sheetCanvas.Replay();
        }
    }

    #endregion

    #region Overrides

    protected override AutomationPeer OnCreateAutomationPeer() => new RolePeer(this, AutomationControlType.Image);

    #endregion

    #region Private Methods

    private void Update()
    {
        Width = Height = Tokens.Number($"DvAvatar{Size}");

        // The animated look shows once its sheet is read. Until then, and when it cannot be read, the bot keeps its
        // picture or its character: a head is never an empty space.
        showsSheet = Sheet is not null && SheetUrl is { } sheetAddress && ShowSheet(Sheet, sheetAddress);
        AutomationProperties.SetName(this, AccessibleName());
        if (showsSheet)
        {
            return;
        }

        sheetCanvas.Stop();
        if (BotLookState.CanShowPicture(ImageUrl, failedImageUrl) && ImageUrl is { } address)
        {
            ShowPicture(address);
            pictureFrame.Background = pictureCutOut ? null : Tokens.Brush(this, "DvBg2");
            var ring = BotLookState.RingToken(State);
            pictureFrame.BorderBrush = ring is null ? null : Tokens.Brush(this, ring);
            pictureFrame.BorderThickness = State is AvatarState.Rest ? new(0) : new(2);
            Content = pictureFrame;
            canvas.StopMoving();
            return;
        }

        picture.Source = null;
        loadedImageUrl = null;
        Content = canvas;
        canvas.Show(BotLook.From(Seed ?? BotLook.SeedFrom(BotName, Hue)), ((Hue % HueSteps) + HueSteps) % HueSteps, Size, State);
    }

    // True when the sheet is read and showing. A sheet not read yet is asked for, once at a time.
    private bool ShowSheet(SpriteSheetBody sheet, string address)
    {
        if (AvatarPictures.Find(address) is not { Pixels: { } pixels } read)
        {
            if (!string.Equals(readingSheetUrl, address, StringComparison.Ordinal))
            {
                readingSheetUrl = address;
                Read(address, sheet: true);
            }

            return false;
        }

        sheetCanvas.Show(sheet, pixels, read.CutOut, Size, State);
        Content = sheetCanvas;
        canvas.StopMoving();
        return true;
    }

    // The frame stays empty for the moment a picture is first read; a picture read before is shown at once.
    private void ShowPicture(string address)
    {
        if (string.Equals(loadedImageUrl, address, StringComparison.Ordinal))
        {
            return;
        }

        picture.Source = null;
        loadedImageUrl = null;
        if (AvatarPictures.Find(address) is { } read)
        {
            loadedImageUrl = address;
            picture.Source = read.Source;
            pictureCutOut = read.CutOut;
        }
        else if (!string.Equals(readingImageUrl, address, StringComparison.Ordinal))
        {
            readingImageUrl = address;
            Read(address, sheet: false);
        }
    }

    // A picture that cannot be read leaves the character, as a picture that fails to load always has. A sheet that
    // cannot be read leaves what the bot had, and is asked for again the next time the head changes; the reader
    // itself waits a while before it tries a picture it could not read again.
    private async void Read(string address, bool sheet)
    {
        var read = await AvatarPictures.Read(address, sheet);
        if (sheet)
        {
            readingSheetUrl = null;
            if (read is null)
            {
                return;
            }
        }
        else
        {
            readingImageUrl = null;
            failedImageUrl = read is null && string.Equals(ImageUrl, address, StringComparison.Ordinal) ? address : failedImageUrl;
        }

        Update();
    }

    private string AccessibleName() => showsSheet
        ? BotLookState.SheetName(BotName, State)
        : BotLookState.CanShowPicture(ImageUrl, failedImageUrl)
            ? BotLookState.PictureName(BotName, State)
            : BotLookState.CharacterName(BotName, State);

    #endregion
}
