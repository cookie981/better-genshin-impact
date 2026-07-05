using System;
using System.Collections.Generic;
using BetterGenshinImpact.GameTask;
using BetterGenshinImpact.GameTask.AutoPathing.Model;
using BetterGenshinImpact.GameTask.AutoPathing.Model.Enum;

namespace BetterGenshinImpact.GameTask.AutoPathing;

internal static class PathingArtifactPickupContext
{
    private static readonly HashSet<string> EnabledScriptFolders = new(StringComparer.OrdinalIgnoreCase)
    {
        "AAA-Artifacts-Bulk-Supply",
        "ArtifactsGroupPurchasing"
    };

    private static readonly string[] ArtifactNames = ["游医", "幸运儿", "冒险家"];
    private static readonly HashSet<string> StrategyCharacterNames = new(StringComparer.Ordinal)
    {
        "枫原万叶",
        "琴"
    };

    private static readonly object LockObject = new();
    private static readonly Dictionary<string, int> ArtifactPickupCounts = new();
    private static readonly Dictionary<string, int> InvestigateCounts = new();
    private static string? _currentWaypointKey;

    public static void Reset()
    {
        lock (LockObject)
        {
            _currentWaypointKey = null;
            ArtifactPickupCounts.Clear();
            InvestigateCounts.Clear();
        }
    }

    public static void SetCurrentWaypoint(int segmentIndex, int waypointIndex, WaypointForTrack waypoint)
    {
        if (!IsEnabledForCurrentScript())
        {
            return;
        }

        lock (LockObject)
        {
            _currentWaypointKey = BuildWaypointKey(segmentIndex, waypointIndex, waypoint);
        }
    }

    public static bool RecordPickupText(string text)
    {
        if (!IsEnabledForCurrentScript())
        {
            return false;
        }

        var containsArtifact = ContainsArtifactName(text);
        var containsInvestigate = ContainsInvestigateText(text);
        if (!containsArtifact && !containsInvestigate)
        {
            return false;
        }

        lock (LockObject)
        {
            if (_currentWaypointKey is null)
            {
                return false;
            }

            if (containsInvestigate)
            {
                InvestigateCounts.TryGetValue(_currentWaypointKey, out var investigateCount);
                InvestigateCounts[_currentWaypointKey] = investigateCount + 1;
            }

            if (containsArtifact)
            {
                ArtifactPickupCounts.TryGetValue(_currentWaypointKey, out var artifactCount);
                ArtifactPickupCounts[_currentWaypointKey] = artifactCount + 1;
            }

            return HasCurrentWaypointEnoughArtifactsLocked();
        }
    }

    public static void RecordPickupLogMessage(string? message, object?[]? args)
    {
        if (string.IsNullOrEmpty(message) || !message.Contains("交互或拾取", StringComparison.Ordinal))
        {
            return;
        }

        RecordPickupText(message);
        if (args is null)
        {
            return;
        }

        foreach (var arg in args)
        {
            var text = arg?.ToString();
            if (!string.IsNullOrEmpty(text))
            {
                RecordPickupText(text);
            }
        }
    }

    public static bool TryFilterArtifactCollectCombatScript(WaypointForTrack waypoint, out string filteredActionParams, out string removedActionParams)
    {
        filteredActionParams = waypoint.ActionParams ?? string.Empty;
        removedActionParams = string.Empty;

        if (waypoint.Action != ActionEnum.CombatScript.Code
            || !HasCurrentWaypointEnoughArtifacts()
            || string.IsNullOrWhiteSpace(waypoint.ActionParams))
        {
            return false;
        }

        var keptParts = new List<string>();
        var removedParts = new List<string>();
        foreach (var part in waypoint.ActionParams.Split(';', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries))
        {
            if (IsArtifactCollectStrategyCommand(part))
            {
                removedParts.Add(part);
            }
            else
            {
                keptParts.Add(part);
            }
        }

        if (removedParts.Count == 0)
        {
            return false;
        }

        filteredActionParams = string.Join(';', keptParts);
        removedActionParams = string.Join(';', removedParts);
        return true;
    }

    public static bool ShouldSkipCurrentWaypointArtifactCollectStrategy()
    {
        return HasCurrentWaypointEnoughArtifacts();
    }

    public static string GetCurrentWaypointArtifactCollectSummary()
    {
        lock (LockObject)
        {
            if (_currentWaypointKey is null)
            {
                return "调查0次，目标圣遗物0次";
            }

            InvestigateCounts.TryGetValue(_currentWaypointKey, out var investigateCount);
            ArtifactPickupCounts.TryGetValue(_currentWaypointKey, out var artifactCount);
            return $"调查{investigateCount}次，目标圣遗物{artifactCount}次";
        }
    }

    public static bool IsArtifactCollectStrategyCommand(string command)
    {
        try
        {
            var alias = BetterGenshinImpact.GameTask.AutoFight.Config.DefaultAutoFightConfig.AvatarAliasToStandardName(GetCommandCharacterName(command));
            return StrategyCharacterNames.Contains(alias);
        }
        catch
        {
            return ContainsStrategyCharacterText(command);
        }
    }

    private static bool HasCurrentWaypointEnoughArtifacts()
    {
        if (!IsEnabledForCurrentScript())
        {
            return false;
        }

        lock (LockObject)
        {
            return HasCurrentWaypointEnoughArtifactsLocked();
        }
    }

    internal static bool ShouldSkipArtifactCollectStrategy(int artifactCount, int investigateCount)
    {
        if (artifactCount < 2)
        {
            return false;
        }

        return artifactCount >= Math.Max(1, investigateCount) * 2;
    }

    private static bool HasCurrentWaypointEnoughArtifactsLocked()
    {
        if (_currentWaypointKey is null)
        {
            return false;
        }

        ArtifactPickupCounts.TryGetValue(_currentWaypointKey, out var artifactCount);
        InvestigateCounts.TryGetValue(_currentWaypointKey, out var investigateCount);
        return ShouldSkipArtifactCollectStrategy(artifactCount, investigateCount);
    }

    private static bool IsEnabledForCurrentScript()
    {
        var project = TaskContext.Instance().CurrentScriptProject;
        return project?.Type == "Javascript" && EnabledScriptFolders.Contains(project.FolderName);
    }

    private static bool ContainsArtifactName(string text)
    {
        foreach (var artifactName in ArtifactNames)
        {
            if (text.Contains(artifactName, StringComparison.Ordinal))
            {
                return true;
            }
        }

        return false;
    }

    private static bool ContainsInvestigateText(string text)
    {
        return text.Contains("调查", StringComparison.Ordinal);
    }

    private static bool ContainsStrategyCharacterText(string? text)
    {
        return text?.Contains("万叶", StringComparison.OrdinalIgnoreCase) == true
               || text?.Contains("Kazuha", StringComparison.OrdinalIgnoreCase) == true
               || text?.Contains("琴", StringComparison.OrdinalIgnoreCase) == true
               || text?.Contains("Jean", StringComparison.OrdinalIgnoreCase) == true;
    }

    private static string BuildWaypointKey(int segmentIndex, int waypointIndex, WaypointForTrack waypoint)
    {
        return FormattableString.Invariant($"{segmentIndex}:{waypointIndex}:{waypoint.MapName}:{waypoint.GameX:F3}:{waypoint.GameY:F3}");
    }

    private static string GetCommandCharacterName(string command)
    {
        var trimmed = command.Trim();
        var dashIndex = trimmed.IndexOf('-');
        var spaceIndex = trimmed.IndexOf(' ');
        var endIndex = dashIndex > 0 ? dashIndex : spaceIndex;
        return endIndex > 0 ? trimmed[..endIndex] : trimmed;
    }
}
