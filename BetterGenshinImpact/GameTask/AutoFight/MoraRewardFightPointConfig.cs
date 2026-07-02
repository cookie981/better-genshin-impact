using BetterGenshinImpact.Core.Config;
using BetterGenshinImpact.GameTask.AutoPathing.Model;
using Microsoft.Extensions.Logging;
using Newtonsoft.Json;
using System;
using System.Collections.Generic;
using System.IO;

namespace BetterGenshinImpact.GameTask.AutoFight;

internal class MoraRewardFightPointConfig
{
    private const double FallbackRadius = 30;
    private static readonly ILogger Logger = App.GetLogger<MoraRewardFightPointConfig>();

    [JsonProperty("default_radius")]
    public double DefaultRadius { get; set; } = FallbackRadius;

    [JsonProperty("points")]
    public List<MoraRewardFightPoint> Points { get; set; } = [];

    public static bool IsEnabledFor(WaypointForTrack? waypoint, out string matchedPointName, out RewardEndDetectionType rewardType)
    {
        matchedPointName = "";
        rewardType = RewardEndDetectionType.Mora;
        if (waypoint is null)
        {
            return false;
        }

        var config = LoadOrCreate();
        var defaultRadius = config.DefaultRadius > 0 ? config.DefaultRadius : FallbackRadius;

        foreach (var point in config.Points)
        {
            if (!point.Enabled || string.IsNullOrWhiteSpace(point.MapName))
            {
                continue;
            }

            if (!string.Equals(point.MapName, waypoint.MapName, StringComparison.OrdinalIgnoreCase))
            {
                continue;
            }

            var radius = point.Radius > 0 ? point.Radius : defaultRadius;
            var distance = Math.Sqrt(Math.Pow(waypoint.GameX - point.X, 2) + Math.Pow(waypoint.GameY - point.Y, 2));
            if (distance > radius)
            {
                continue;
            }

            matchedPointName = string.IsNullOrWhiteSpace(point.Name)
                ? $"{point.MapName}({point.X:F1},{point.Y:F1})"
                : point.Name;
            rewardType = point.GetRewardType();
            return true;
        }

        return false;
    }

    private static MoraRewardFightPointConfig LoadOrCreate()
    {
        var path = Global.Absolute(@"User\AutoFight\mora_reward_fight_points.json");
        try
        {
            if (!File.Exists(path))
            {
                Directory.CreateDirectory(Path.GetDirectoryName(path)!);
                var defaultConfig = CreateDefaultConfig();
                File.WriteAllText(path, JsonConvert.SerializeObject(defaultConfig, Formatting.Indented));
                return defaultConfig;
            }

            var json = File.ReadAllText(path);
            return JsonConvert.DeserializeObject<MoraRewardFightPointConfig>(json) ?? new MoraRewardFightPointConfig();
        }
        catch (Exception ex)
        {
            Logger.LogWarning(ex, "读取奖励战斗点配置失败，已跳过本场奖励识别。Path={Path}", path);
            return new MoraRewardFightPointConfig();
        }
    }

    private static MoraRewardFightPointConfig CreateDefaultConfig()
    {
        return new MoraRewardFightPointConfig
        {
            Points =
            [
                new MoraRewardFightPoint
                {
                    Enabled = false,
                    Name = "示例：填入需要启用摩拉识别结束战斗的战斗点",
                    MapName = "Teyvat",
                    RewardType = "mora",
                    X = 0,
                    Y = 0,
                    Radius = FallbackRadius
                },
                new MoraRewardFightPoint
                {
                    Enabled = false,
                    Name = "示例：填入需要启用经验值识别结束战斗的战斗点",
                    MapName = "Teyvat",
                    RewardType = "experience",
                    X = 0,
                    Y = 0,
                    Radius = FallbackRadius
                }
            ]
        };
    }
}

internal class MoraRewardFightPoint
{
    [JsonProperty("enabled")]
    public bool Enabled { get; set; } = true;

    [JsonProperty("name")]
    public string Name { get; set; } = "";

    [JsonProperty("map_name")]
    public string MapName { get; set; } = "";

    [JsonProperty("reward_type")]
    public string RewardType { get; set; } = "mora";

    [JsonProperty("x")]
    public double X { get; set; }

    [JsonProperty("y")]
    public double Y { get; set; }

    [JsonProperty("radius")]
    public double Radius { get; set; }

    public RewardEndDetectionType GetRewardType()
    {
        return (RewardType ?? "").Trim().ToLowerInvariant() switch
        {
            "exp" or "experience" or "经验" or "经验值" => RewardEndDetectionType.Experience,
            _ => RewardEndDetectionType.Mora
        };
    }
}

internal enum RewardEndDetectionType
{
    Mora,
    Experience
}
