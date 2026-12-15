namespace Drover.Domain.Tests;

public sealed class PhoneNumberRulesTests
{
    #region Public Methods

    [Theory]
    [InlineData("+14159761234")]
    [InlineData("+12129761234")]
    public void Nanp_976_exchange_numbers_are_refused(string number)
    {
        PhoneNumberRules.IsEmergencyOrPremiumRate(number).Should().BeTrue();
        PhoneNumberRules.Refusal(number).Should().Be(PhoneCallerFailure.Refused);
    }

    [Fact]
    public void Nanp_976_in_the_subscriber_number_is_allowed()
    {
        const string Number = "+14155550976";
        PhoneNumberRules.IsEmergencyOrPremiumRate(Number).Should().BeFalse();
        PhoneNumberRules.Refusal(Number).Should().BeNull();
    }

    [Theory]
    [InlineData("+14155552671")]
    [InlineData("+447911123456")]
    [InlineData("+6125550123")]
    [InlineData("+4915112345678")]
    [InlineData("+1234567")]
    [InlineData("+123456789012345")]
    public void Valid_e164_numbers_are_accepted(string number)
    {
        PhoneNumberRules.IsValidE164(number).Should().BeTrue();
        PhoneNumberRules.Refusal(number).Should().BeNull();
    }

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData(" ")]
    [InlineData("+")]
    [InlineData("1")]
    [InlineData("+1")]
    [InlineData("+123456")]
    [InlineData("+1234567890123456")]
    [InlineData("+0123456789")]
    [InlineData("14155552671")]
    [InlineData("+1 415 555 2671")]
    [InlineData("+1-415-555-2671")]
    [InlineData("+1(415)5552671")]
    [InlineData("+1a415555267")]
    [InlineData("++14155552671")]
    public void Malformed_phone_numbers_are_rejected(string? number)
    {
        PhoneNumberRules.IsValidE164(number).Should().BeFalse();
    }

    [Theory]
    [InlineData("911")]
    [InlineData("112")]
    [InlineData("999")]
    [InlineData("000")]
    [InlineData("110")]
    [InlineData("+1911")]
    [InlineData("+49110")]
    [InlineData("+44112")]
    [InlineData("+61000")]
    [InlineData("+46112")]
    [InlineData("0112")]
    public void Emergency_numbers_are_refused_with_and_without_a_country_code(string number)
    {
        PhoneNumberRules.IsEmergencyOrPremiumRate(number).Should().BeTrue();
        PhoneNumberRules.Refusal(number).Should().Be(PhoneCallerFailure.Refused);
    }

    [Theory]
    [InlineData("+19005551234")]
    [InlineData("+61190012345")] // the Australian 1900 range
    [InlineData("+19765551234")]
    [InlineData("+449001234567")]
    [InlineData("+449221234567")] // a UK 0922 number stays premium
    [InlineData("+49900123456")]
    [InlineData("+33890123456")]
    [InlineData("+34806123456")]
    [InlineData("+34807123456")]
    [InlineData("+34905123456")]
    [InlineData("+39899123456")]
    [InlineData("+41900123456")]
    [InlineData("+43900123456")]
    [InlineData("+31900123456")]
    [InlineData("+45900123456")]
    [InlineData("+46900123456")]
    [InlineData("+61190555123")]
    [InlineData("+64900123456")] // New Zealand 0900
    [InlineData("+81990123456")]
    [InlineData("+82601234567")]
    [InlineData("+353155012345")]
    [InlineData("09001234567")]
    public void Premium_rate_numbers_are_refused(string number)
    {
        PhoneNumberRules.IsEmergencyOrPremiumRate(number).Should().BeTrue(number);
        PhoneNumberRules.Refusal(number).Should().Be(PhoneCallerFailure.Refused);
    }

    [Theory]
    [InlineData("+14155552671")]
    [InlineData("+442071234567")]
    [InlineData("+31612345678")] // a Dutch mobile is not the premium 0900 range
    [InlineData("+31601234567")] // a Dutch 06 mobile is not either
    [InlineData("+34612345678")]
    [InlineData("+819012345678")] // a Japanese mobile
    [InlineData("+821012345678")] // a Korean mobile
    [InlineData("+19015550123")] // a North American 901 area code is not the Australian 1900 range
    [InlineData("+19025550123")]
    [InlineData("+19075550123")]
    [InlineData("+15505550123")] // a North American 550 area code is not the Irish 1550 range
    [InlineData("+201112345678")] // an Egyptian mobile is not "112"
    [InlineData("+61115551234")] // Sydney, not the 1900 range
    public void Ordinary_numbers_are_not_refused(string number)
    {
        PhoneNumberRules.IsEmergencyOrPremiumRate(number).Should().BeFalse(number);
        PhoneNumberRules.Refusal(number).Should().BeNull();
    }

    [Fact]
    public void A_refused_number_throws_before_any_provider_is_asked()
    {
        var call = () => PhoneNumberRules.EnsureCallable("+1911");

        (call.Should().Throw<PhoneCallerException>()).Which.Failure.Should().Be(PhoneCallerFailure.Refused);
    }

    [Fact]
    public void An_invalid_number_throws_before_any_provider_is_asked()
    {
        var call = () => PhoneNumberRules.EnsureCallable("not a number");

        (call.Should().Throw<PhoneCallerException>()).Which.Failure.Should().Be(PhoneCallerFailure.InvalidNumber);
    }

    #endregion
}
