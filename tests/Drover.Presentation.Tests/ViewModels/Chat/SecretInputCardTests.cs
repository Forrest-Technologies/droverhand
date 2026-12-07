namespace Drover.Presentation.Tests.ViewModels.Chat;

public sealed class SecretInputCardTests
{
    #region Presentation

    [Fact]
    public async Task The_secret_card_shows_the_server_read_window_title_not_bot_text()
    {
        var id = Guid.CreateVersion7();
        var model = Model(id);
        model.Takeovers = model.Takeovers with
        {
            LoadSecretInput = (_, _) => Task.FromResult(new SecretInputCard(
                id,
                "Password for the mail sign-in",
                "Mail sign-in",
                "https://mail.example.test",
                12,
                24,
                false,
                1024,
                768,
                [])),
        };

        await model.Load();

        model.Card!.WindowTitle.Should().Be("Mail sign-in");
        model.SiteTitle.Should().Be("Title set by the page: Mail sign-in");
        model.SiteTitle.Should().NotContain(model.Secret.Label);
    }

    [Fact]
    public void The_secret_field_is_cleared_after_send_and_never_saved_in_draft_state()
    {
        var native = Repository.NativeFiles(".cs").Single(file => file.Path == "Chat/SecretInputCall.cs").Text;
        var presentation = Repository.PresentationFiles(".cs")
            .Single(file => file.Path == "ViewModels/Chat/SecretInputCallViewModel.cs").Text;

        var from = native.IndexOf("private async void Send", StringComparison.Ordinal);
        var through = native.IndexOf("private static", StringComparison.Ordinal);
        var sending = native[from..through];
        var read = sending.IndexOf("var value = ReadInput();", StringComparison.Ordinal);
        var clear = sending.IndexOf("ClearInput();", StringComparison.Ordinal);
        var send = sending.IndexOf("await model.Send(value, targetX, targetY);", StringComparison.Ordinal);
        read.Should().BeGreaterThanOrEqualTo(0);
        clear.Should().BeGreaterThan(read);
        send.Should().BeGreaterThan(clear);
        native.Should().NotContain("Value = value");
        presentation.Should().NotContain("string Value");
        presentation.Should().NotContain("Password");
    }

    [Fact]
    public void The_secret_field_is_excluded_from_autofill_and_save()
    {
        var native = Repository.NativeFiles(".cs").Single(file => file.Path == "Chat/SecretInputCall.cs").Text;
        var android = Repository.NativeFiles(".cs")
            .Single(file => file.Path == "Platforms/Android/AndroidTextEditor.cs").Text;

        native.Should().Contain("editor.ExcludeFromSaveAndAutofill();");
        native.Should().Contain("PlatformFields.Name(\"Secret value\", \"new-password\")");
        native.Should().NotContain("<form");
        android.Should().Contain("ImportantForAutofill = Android.Views.ImportantForAutofill.No");
        android.Should().Contain("SaveEnabled = false");
    }

    [Fact]
    public void The_secret_field_starts_masked_and_only_the_person_can_reveal_it()
    {
        var native = Repository.NativeFiles(".cs").Single(file => file.Path == "Chat/SecretInputCall.cs").Text;
        var android = Repository.NativeFiles(".cs")
            .Single(file => file.Path == "Platforms/Android/AndroidTextEditor.cs").Text;
        var presentation = Repository.PresentationFiles(".cs")
            .Single(file => file.Path == "ViewModels/Chat/SecretInputCallViewModel.cs").Text;

        native.Should().Contain("private bool masked = true;");
        native.Should().Contain(
            "private readonly Button reveal = new() { Content = \"Show\", Kind = ButtonKind.Quiet };");
        native.Should().Contain("reveal.Click += (_, _) => ToggleReveal();");
        native.Should().Contain("box.PasswordRevealMode = masked ? PasswordRevealMode.Hidden : PasswordRevealMode.Visible;");
        native.Should().Contain("editor.SetMasked(masked);");
        native.Should().Contain("AutomationProperties.SetName(reveal, masked ? \"Show the secret value\" : \"Hide the secret value\");");
        native.Should().NotContain("masked = false;");
        android.Should().Contain("public void SetMasked(bool masked)");
        android.Should().Contain("TextVariationPassword");
        presentation.Should().NotContain("Revealed");
        presentation.Should().NotContain("Masked");
        presentation.Should().NotContain("string Value");
    }

    #endregion

    #region Card Models

    private static SecretInputCallViewModel Model(Guid id) =>
        new()
        {
            Secret = new SecretInput(id, "Password for the bot's words", 1, 2, false, SecretInputPhase.Asked),
            BotId = Guid.CreateVersion7(),
            BotName = "Helper",
            Takeovers = new ScreenTakeovers(null, ScreenAccess.Usable, null, null, null),
        };

    #endregion
}
