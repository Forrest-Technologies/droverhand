namespace Drover.Native.Theme;

/// <summary>
/// Reads the design tokens of <c>Theme/Tokens.xaml</c> from code. A control that builds its own visuals asks here
/// for a value by its token name, in the theme of the element it is drawing, so no raw value is written anywhere
/// but the token file. A page written in XAML does not need this: it uses <c>{ThemeResource DvTextBrush}</c>.
/// </summary>
public static class Tokens
{
    #region Private Fields

    private const string DarkKey = "Default";

    private const string LightKey = "Light";

    private static readonly Dictionary<string, double> numbers = [];

    private static readonly Dictionary<string, Brush> darkBrushes = [];

    private static readonly Dictionary<string, Brush> lightBrushes = [];

    private static readonly Dictionary<string, Color> darkColors = [];

    private static readonly Dictionary<string, Color> lightColors = [];

    private static ResourceDictionary? dictionary;

    private static ResourceDictionary? darkTheme;

    private static ResourceDictionary? lightTheme;

    private static FontFamily? fontUi;

    private static FontFamily? fontMono;

    private static FontFamily? fontReading;

    private static FontFamily? fontHeading;

    #endregion

    #region Constants

    /// <summary>The ink of a focus ring and of a focused field's edge: plain text ink, never an accent.</summary>
    public const string Focus = "DvText2";

    #endregion

    #region Properties

    /// <summary>A shared transparent brush, so controls do not allocate one per instance.</summary>
    public static SolidColorBrush Transparent { get; } = new(Microsoft.UI.Colors.Transparent);

    /// <summary>The token file, loaded once and merged into the application's resources by the app.</summary>
    public static ResourceDictionary Dictionary =>
        dictionary ??= new ResourceDictionary { Source = new Uri("ms-appx:///Theme/Tokens.xaml") };

    public static FontFamily FontUi => fontUi ??= (FontFamily)Dictionary["DvFontUi"];

    public static FontFamily FontMono => fontMono ??= (FontFamily)Dictionary["DvFontMono"];

    /// <summary>The face of conversation text: the interface face unless the theme names a reading face.</summary>
    public static FontFamily FontReading => fontReading ??= (FontFamily)Dictionary["DvFontReading"];

    /// <summary>The face that sets headings: the interface face, or the machine face in a theme that says so.</summary>
    public static FontFamily FontHeading => fontHeading ??= (FontFamily)Dictionary["DvFontHeading"];

    #endregion

    #region Public Methods

    /// <summary>A length, a size, or a duration in milliseconds: <c>Tokens.Number("DvSpace4")</c>.</summary>
    public static double Number(string key)
    {
        if (!numbers.TryGetValue(key, out var value))
        {
            value = (double)Dictionary[key];
            numbers[key] = value;
        }

        return value;
    }

    /// <summary>A color token's brush in the theme <paramref name="scope"/> is shown in: <c>Tokens.Brush(this, "DvBg2")</c>.</summary>
    public static Brush Brush(FrameworkElement scope, string key)
    {
        var light = scope.ActualTheme is ElementTheme.Light;
        var cache = light ? lightBrushes : darkBrushes;
        if (!cache.TryGetValue(key, out var value))
        {
            value = (Brush)Themed(light)[$"{key}Brush"];
            cache[key] = value;
        }

        return value;
    }

    public static Color Color(FrameworkElement scope, string key)
    {
        var light = scope.ActualTheme is ElementTheme.Light;
        var cache = light ? lightColors : darkColors;
        if (!cache.TryGetValue(key, out var value))
        {
            value = (Color)Themed(light)[key];
            cache[key] = value;
        }

        return value;
    }

    public static Thickness Space(string horizontal, string vertical) => new(Number(horizontal), Number(vertical), Number(horizontal), Number(vertical));

    #endregion

    #region Internal Methods

    /// <summary>Clears cached token lookups after a theme family or black-surface switch rewrites <see cref="Dictionary"/>.</summary>
    internal static void Invalidate()
    {
        numbers.Clear();
        darkBrushes.Clear();
        lightBrushes.Clear();
        darkColors.Clear();
        lightColors.Clear();
        darkTheme = null;
        lightTheme = null;
        fontUi = null;
        fontMono = null;
        fontReading = null;
        fontHeading = null;
    }

    #endregion

    #region Private Methods

    private static ResourceDictionary Themed(bool light) =>
        light
            ? lightTheme ??= (ResourceDictionary)Dictionary.ThemeDictionaries[LightKey]
            : darkTheme ??= (ResourceDictionary)Dictionary.ThemeDictionaries[DarkKey];

    #endregion
}
