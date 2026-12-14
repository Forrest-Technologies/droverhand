namespace Drover.Connector.Tests;

public sealed class CellularGuideTests
{
    #region Tests

    [Fact]
    public void DefaultDoesNotOfferCalling()
    {
        default(CellularCheck).Should().Be(CellularCheck.Disabled);
        CellularGuide.Describe(default).Should().Contain("No calls");
    }

    [Theory]
    [InlineData(false, false, false, null, false, CellularCheck.UnsupportedOS)]
    [InlineData(true, false, false, null, false, CellularCheck.UnsupportedHardware)]
    [InlineData(true, true, true, null, false, CellularCheck.AirplaneMode)]
    [InlineData(true, true, false, null, false, CellularCheck.Degraded)]
    [InlineData(true, true, false, false, false, CellularCheck.SimUnavailable)]
    [InlineData(true, true, false, true, false, CellularCheck.DependencyNotVisible)]
    [InlineData(true, true, false, true, true, CellularCheck.VerificationRequired)]
    public void LocalEvidenceNeverGrantsAccess(bool supported, bool calling, bool airplane, bool? sim, bool visible, CellularCheck expected)
    {
        var check = CellularGuide.Check(supported, calling, airplane, sim, visible);

        check.Should().Be(expected);
        CellularGuide.Describe(check).Should().NotBeNullOrWhiteSpace();
    }

    [Fact]
    public async Task ReentryCannotStartASecondAndroidQuery()
    {
        var query = new CellularQuery();
        var nested = Task.FromResult(CellularCheck.Disabled);

        var first = await query.Run(() =>
        {
            nested = query.Run(() => throw new InvalidOperationException());
            return CellularCheck.VerificationRequired;
        });

        first.Should().Be(CellularCheck.VerificationRequired);
        (await nested).Should().Be(CellularCheck.Degraded);
        (await query.Run(() => CellularCheck.AirplaneMode)).Should().Be(CellularCheck.AirplaneMode);
    }

    #endregion
}
