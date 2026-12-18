namespace Drover.Ui.Components;

/// <summary>The resting expression inside a character's visor.</summary>
public enum BotEyes
{
    Round,
    Smiling,
    Curious,
    Winking,
}

public enum BotFamily
{
    Beacon,
    Fox,
    Sprout,
    Orbit,
}

/// <summary>
/// Character recipe v1 on a 64 unit grid. Each family has a recognizable crown and a matching accessory.
/// Every shell meets the crown at y=16 and leaves the same clear space for the face.
/// </summary>
public sealed record BotLook(
    BotFamily Family,
    string Head,
    string Visor,
    string Top,
    int MarkIndex,
    int Tilt,
    BotEyes Eyes,
    float EyeSpacing)
{
    #region Private Fields

    private static readonly string[] heads =
    [
        "M5 34Q5 13 32 13T59 34V39Q59 54 43 54H21Q5 54 5 39Z",
        "M5 36Q5 12 32 12T59 36Q59 56 32 56T5 36Z",
        "M6 27Q6 14 20 14H44Q58 14 58 27V41Q58 54 44 54H20Q6 54 6 41Z",
        "M4 37Q6 13 32 13T60 37Q62 55 32 55T4 37Z",
        "M5 30Q4 14 32 14T59 30L56 43Q54 55 32 55T8 43Z",
        "M6 35Q6 11 32 11T58 35L60 42Q60 54 32 54T4 42Z",
    ];

    private static readonly string[] visors =
    [
        """<rect x="11" y="22" width="42" height="24" rx="9"/>""",
        """<rect x="11" y="22" width="42" height="24" rx="12"/>""",
        """<path d="M11 33Q11 20 32 20T53 33Q53 46 43 46H21Q11 46 11 33Z"/>""",
        """<path d="M11 31Q11 22 20 22H44Q53 22 53 31Q53 48 32 48T11 31Z"/>""",
        """<path d="M11 30Q11 20 32 23Q53 20 53 30L51 39Q50 46 42 46H22Q14 46 13 39Z"/>""",
        """<path d="M12 30Q13 22 21 22H43Q51 22 52 30L54 38Q54 46 42 46H22Q10 46 10 38Z"/>""",
    ];

    private static readonly string[][] crowns =
    [
        [
            """
            <path class="stem" d="M33 17L40 7"/><circle cx="40" cy="7" r="5"/>
            <circle class="shine" cx="39" cy="5.5" r="1.7"/>
            """,
            """
            <path class="stem" d="M29 17Q27 7 19 7"/><circle cx="18" cy="7" r="5"/>
            <circle class="shine" cx="17" cy="5.5" r="1.7"/>
            """,
            """
            <path class="stem" d="M32 16V7"/><rect x="24" y="2" width="16" height="8" rx="4"/>
            <path class="glint" d="M28 5H33"/>
            """,
        ],
        [
            """
            <path d="M8 27Q5 13 9 5Q12 2 27 16L37 16Q52 2 55 5Q59 13 56 27Z"/>
            <path class="shade" d="M12 20L12 9L22 16ZM52 20L52 9L42 16Z"/>
            """,
            """
            <path d="M10 28Q8 15 4 9Q12 5 26 15H38Q52 5 60 9Q56 15 54 28Z"/>
            <path class="shade" d="M13 20L10 12L21 16ZM51 20L54 12L43 16Z"/>
            """,
            """
            <path d="M12 24Q11 16 17 3Q22 2 28 16H36Q42 2 47 3Q53 16 52 24Z"/>
            <path class="shade" d="M16 18L18 8L24 15ZM48 18L46 8L40 15Z"/>
            """,
        ],
        [
            """
            <path d="M32 16Q14 18 13 4Q29 2 32 16M32 16Q34 1 50 2Q49 17 32 16"/>
            <path class="vein" d="M21 9L32 16L42 8"/>
            """,
            """
            <path d="M31 18Q24 2 46 2Q47 17 31 18M30 17Q15 19 16 9Q26 8 30 17"/>
            <path class="vein" d="M30 17L40 8"/>
            """,
            """
            <path d="M32 18Q23 10 32 1Q41 10 32 18M32 17Q15 19 14 7Q26 5 32 17M32 17Q49 19 50 7Q38 5 32 17"/>
            <path class="vein" d="M23 12L32 17L41 12"/>
            """,
        ],
        [
            """
            <path class="stem" d="M22 18L14 8M42 18L50 8"/>
            <circle cx="14" cy="8" r="4.5"/><circle cx="50" cy="8" r="4.5"/>
            <path class="glint" d="M13 7H14M49 7H50"/>
            """,
            """
            <path class="stem" d="M25 17L23 6M39 17L41 6"/>
            <circle cx="23" cy="6" r="4"/><circle cx="41" cy="6" r="4"/>
            <path class="glint" d="M22 5H23M40 5H41"/>
            """,
            """
            <path class="stem" d="M20 19L9 12M44 19L55 12"/>
            <rect x="5" y="7" width="8" height="10" rx="4"/><rect x="51" y="7" width="8" height="10" rx="4"/>
            <path class="glint" d="M8 10V12M54 10V12"/>
            """,
        ],
    ];

    private static readonly string[] marks =
    [
        """<path class="glint" d="M18 19Q23 16 31 16"/>""",
        """<path class="glint" d="M23 16L32 19L41 16"/>""",
        """<path class="glint" d="M25 18H39"/>""",
        """<path d="M28 13H36L34 20H30Z"/>""",
        """<circle cx="28" cy="17" r="1.5"/><circle cx="33" cy="17" r="1.5"/><circle cx="38" cy="17" r="1.5"/>""",
        """<path d="M20 14H24L20 21H16ZM26 14H30L26 21H22Z"/>""",
    ];

    #endregion

    #region Properties

    public string Mark => marks[MarkIndex];

    // The broad color blocking survives even when the fine forehead mark is too small.
    public bool WhiteCap => MarkIndex is 1 or 4;

    public bool WhiteChin => MarkIndex is 2 or 5;

    #endregion

    #region Public Methods

    public static BotLook From(uint seed)
    {
        var mixed = Mix(seed);
        var family = mixed % 4;
        return new(
            (BotFamily)family,
            heads[mixed / 4 % 6],
            visors[mixed / 24 % 6],
            crowns[family][mixed / 144 % 3],
            (int)(mixed / 432 % 6),
            ((int)(mixed / 2592 % 5) - 2) * 3,
            (BotEyes)(mixed / 12960 % 4),
            7 + (1.5f * (mixed / 51840 % 4)));
    }

    #endregion

    #region Private Methods

    private static uint Mix(uint value)
    {
        value ^= value >> 16;
        value *= 0x7FEB352D;
        value ^= value >> 15;
        value *= 0x846CA68B;
        return value ^ (value >> 16);
    }

    #endregion
}
