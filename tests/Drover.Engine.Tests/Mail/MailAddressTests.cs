namespace Drover.Engine.Tests.Mail;

/// <summary>
/// Reading one bare address and deciding whether its sender is listed. Only one address without a display name counts,
/// so a field that names a second address or a domain after the first cannot reach a list.
/// </summary>
public sealed class MailAddressTests
{
    #region Tests

    [Theory]
    [InlineData("  sender@example.test  ", "sender", "example.test")]
    [InlineData("SENDER@Example.Test", "sender", "example.test")]
    [InlineData("first.last+tag@sub.example.test", "first.last+tag", "sub.example.test")]
    public void One_bare_address_is_read_after_trimming_once(string address, string localPart, string domain)
    {
        MailAddress.LocalPartOf(address).Should().Be(localPart);
        MailAddress.DomainOf(address).Should().Be(domain);
    }

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData("   ")]
    [InlineData("no-at-sign")]
    [InlineData("@example.test")]
    [InlineData("sender@")]
    [InlineData("a@b@example.test")]
    [InlineData("attacker@evil.test, legit@example.test")]
    [InlineData("attacker@evil.test @example.test")]
    [InlineData("Name <sender@example.test>")]
    [InlineData("\"sender@example.test\"")]
    [InlineData("sender@exa mple.test")]
    [InlineData("sender@exam\u0000ple.test")]
    [InlineData("sender@localhost")]
    [InlineData("sender@.example.test")]
    [InlineData("sender@example.test.")]
    public void Anything_that_is_not_one_bare_address_is_none(string? address)
    {
        MailAddress.LocalPartOf(address).Should().BeNull();
        MailAddress.DomainOf(address).Should().BeNull();
    }

    [Theory]
    [InlineData("attacker@evil.test, legit@example.test", false)]
    [InlineData("attacker@evil.test @example.test", false)]
    [InlineData("Name <legit@example.test>", false)]
    [InlineData("legit@example.test", true)]
    [InlineData("LEGIT@EXAMPLE.TEST", true)]
    [InlineData("someone@example.test", true)]
    [InlineData("someone@sub.example.test", false)]
    public void A_domain_list_is_decided_by_one_bare_sender_address(string from, bool allowed)
    {
        MailAddress.Allows(["example.test"], from).Should().Be(allowed);
    }

    [Fact]
    public void An_address_list_matches_only_that_address_and_a_leading_at_matches_the_domain()
    {
        MailAddress.Allows(["legit@example.test"], "legit@example.test").Should().BeTrue();
        MailAddress.Allows(["legit@example.test"], "other@example.test").Should().BeFalse();
        MailAddress.Allows(["@example.test"], "anyone@example.test").Should().BeTrue();
        MailAddress.Allows(["@example.test"], "anyone@elsewhere.test").Should().BeFalse();
    }

    [Theory]
    [InlineData("example.test", true)]
    [InlineData("@example.test", true)]
    [InlineData("person@example.test", true)]
    [InlineData("person@example", false)]
    [InlineData("two@example.test,three@example.test", false)]
    [InlineData("Name <person@example.test>", false)]
    [InlineData("", false)]
    public void A_saved_sender_list_is_either_a_domain_or_one_address(string entry, bool valid)
    {
        (MailAddress.ValidateSenders([entry]) is null).Should().Be(valid);
    }

    [Fact]
    public void The_whole_address_is_the_local_part_at_the_domain()
    {
        MailAddress.Full("abc", "mail.example.test").Should().Be("abc@mail.example.test");
    }

    #endregion
}
