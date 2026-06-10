using BetterGenshinImpact.GameTask.AutoPathing;
using Xunit;

namespace BetterGenshinImpact.UnitTest.GameTaskTests.AutoPathingTests;

public class PathingArtifactPickupContextTests
{
    [Theory]
    [InlineData(0, 0, false)]
    [InlineData(1, 1, false)]
    [InlineData(2, 0, true)]
    [InlineData(2, 1, true)]
    [InlineData(3, 2, false)]
    [InlineData(4, 2, true)]
    [InlineData(5, 3, false)]
    [InlineData(6, 3, true)]
    public void ShouldSkipArtifactCollectStrategy_UsesInvestigateCount(
        int artifactCount,
        int investigateCount,
        bool expected)
    {
        var actual = PathingArtifactPickupContext.ShouldSkipArtifactCollectStrategy(artifactCount, investigateCount);

        Assert.Equal(expected, actual);
    }
}
