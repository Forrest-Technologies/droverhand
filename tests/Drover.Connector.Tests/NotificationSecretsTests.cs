namespace Drover.Connector.Tests;

/// <summary>
/// What <see cref="NotificationSecrets"/> hides of a phone notification and what it lets through. Every code and link
/// is made here from pieces, so no test holds a real credential.
/// </summary>
public sealed class NotificationSecretsTests
{
    #region Hidden

    public static TheoryData<string?, string?> Hidden() =>
    [
        (null, $"{"G"}-{new string('1', 6)} is your {"Sample"} verification code"),
        ("Sample bank", $"Your one-time passcode is {new string('2', 6)}. Do not share it."),
        ($"{new string('3', 4)} is your login code", null),
        ("Code", $"{new string('4', 3)} {new string('5', 3)}"),
        ("Security alert", $"Use {new string('6', 8)} to sign in"),
        ("Reset your password", $"Tap https://{"example.test"}/account/reset/{new string('a', 24)} to continue"),
        (null, $"Sign in: https://{"example.test"}/link?{"token"}={new string('b', 20)}"),
        ("Sample", $"password: {"sample-value-1"}"),
        (null, $"{"ghp"}_{new string('c', 30)}"),
    ];

    [Theory]
    [MemberData(nameof(Hidden))]
    public void A_code_a_secret_or_a_sign_in_link_is_hidden(string? title, string? text) =>
        NotificationSecrets.LooksSecret(title, text).Should().BeTrue();

    #endregion

    #region Ordinary Text

    public static TheoryData<string?, string?> Ordinary() =>
    [
        (null, null),
        ("Sam (sample)", "Lunch at one? (sample)"),
        ("Reminder", "Meet at 10:30 in room 4B"),
        ("Delivery", "Your parcel arrives on 2026-12-11"),
        ("Photos", "12 new photos"),
        ("Update", "Your password was changed. If this was not you, open the app."),
        ("News", "https://example.test/story/a-long-title-of-a-story"),
        ("Order 1234", "Thanks for your order"),
    ];

    [Theory]
    [MemberData(nameof(Ordinary))]
    public void Ordinary_text_is_not_hidden(string? title, string? text) => NotificationSecrets.LooksSecret(title, text).Should().BeFalse();

    #endregion
}
