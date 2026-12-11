namespace Drover.Connector.Tests;

/// <summary>
/// What <see cref="ClipboardText"/> takes for a secret and what it lets through. Every sample is made here from
/// pieces, so no test holds a real credential and none is a literal a scanner would take for one.
/// </summary>
public sealed class ClipboardTextTests
{
    #region Secrets

    public static TheoryData<string> Secrets() =>
    [
        $"-----BEGIN {"RSA"} PRIVATE KEY-----\nsample\n-----END {"RSA"} PRIVATE KEY-----",
        $"{"sk"}-{new string('a', 24)}",
        $"{"ghp"}_{new string('b', 30)}",
        $"{"github_pat"}_{new string('c', 30)}",
        $"{"xoxb"}-{new string('1', 12)}-sample",
        $"{"AKIA"}{new string('A', 16)}",
        $"{"eyJ"}{new string('a', 10)}.{new string('b', 10)}.{new string('c', 10)}",
        "password: sample-value-1",
        "API_KEY=sample-value-1",
        "Authorization: Bearer sample-value-1",
        "export CLIENT_SECRET=\"sample-value-1\"",
        "Tr0ub4dor&3xample",
        $"{new string('a', 20)}{new string('7', 20)}",
    ];

    [Theory]
    [MemberData(nameof(Secrets))]
    public void Text_with_the_shape_of_a_secret_is_one(string text) => ClipboardText.LooksSecret(text).Should().BeTrue();

    [Fact]
    public void A_secret_inside_longer_text_is_found() =>
        ClipboardText.LooksSecret($"Here is the line:\npassword = sample-value-1\nThanks").Should().BeTrue();

    #endregion

    #region Ordinary Text

    [Theory]
    [InlineData("")]
    [InlineData("   ")]
    [InlineData("Milk, eggs and bread (sample)")]
    [InlineData("Meet at 10:30 in room 4B")]
    [InlineData("https://example.com/a/b?c=d&e=f")]
    [InlineData("C:\\Users\\sample\\Documents\\notes.txt")]
    [InlineData("password")]
    [InlineData("Remember to change your password next week.")]
    [InlineData("The token of our appreciation")]
    [InlineData("Hello1!")]
    [InlineData("sample@example.com")]
    public void Ordinary_text_is_not_a_secret(string text) => ClipboardText.LooksSecret(text).Should().BeFalse();

    #endregion
}
