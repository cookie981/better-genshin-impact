using BetterGenshinImpact.GameTask.Common.Map;
using System;
using BetterGenshinImpact.GameTask.AutoFight.Script;
using BetterGenshinImpact.GameTask.AutoPathing.Model.Enum;
using BetterGenshinImpact.GameTask.Common.Map.Maps;

namespace BetterGenshinImpact.GameTask.AutoPathing.Model;

[Serializable]
public class WaypointForTrack : Waypoint
{
    // 原神坐标系
    public double GameX { get; set; }

    public double GameY { get; set; }

    // 全地图图像坐标系
    public double MatX { get; set; }

    public double MatY { get; set; }
    
    public string MapName { get; set; }
    
    public string MapMatchMethod { get; set; }
    
    //异常识别
    public Misidentification Misidentification { get; set; } = new();
    
    //怪物标签
    public string MonsterTag { get; set; } ="";
    //区分怪物拾取，只有为true时怪物标签才生效
    public bool EnableMonsterLootSplit{ get; set; } = false;

    public FightExtParams? AutoFight { get; set; }

    /// <summary>
    /// 存在简易策略脚本时，这个值会存在
    /// </summary>
    public CombatScript? CombatScript { get; set; }

    /// <summary>
    /// LogOutput 特有
    /// </summary>
    public string? LogInfo { get; set; }

    public WaypointForTrack(Waypoint waypoint, string mapName, string? mapMatchMethod)
    {
        Type = waypoint.Type;
        MoveMode = waypoint.MoveMode;
        Action = waypoint.Action;
        ActionParams = waypoint.ActionParams;
        // route-variant-sync-by-logical-id spec / R3：透传逻辑同步点标记，
        // 使手动模式 BuildSyncPointMapManual 能从 WaypointForTrack 读到 SyncPointId。
        SyncPointId = waypoint.SyncPointId;
        GameX = waypoint.X;
        GameY = waypoint.Y;
        MapName = mapName;
        // 坐标系转换
        mapMatchMethod ??= TaskContext.Instance().Config.PathingConditionConfig.MapMatchingMethod;
        MapMatchMethod = mapMatchMethod;
        var MatP = MapManager.GetMap(mapName, MapMatchMethod).ConvertGenshinMapCoordinatesToImageCoordinates(new OpenCvSharp.Point2f((float)waypoint.X, (float)waypoint.Y));
        MatX = MatP.X;
        MatY = MatP.Y;
        X = MatX;
        Y = MatY;
        if (ShouldParseActionParamsAsCombatScript(waypoint.Action, waypoint.ActionParams))
        {
            var actionParams = PathExecutor.ExpandSpecialFlightControlShortcutsInActionParams(waypoint.ActionParams!);
            CombatScript = CombatScriptParser.ParseContext(actionParams, false);
        }
        else if (waypoint.Action == ActionEnum.LogOutput.Code)
        {
            if (waypoint.ActionParams is not null)
            {
                LogInfo = waypoint.ActionParams;
            }
        }
        // 非必要不需要在此处新增变量解析，建议把耗时低的解析放到 Handler 中
    }

    internal static bool ShouldParseActionParamsAsCombatScript(string? action, string? actionParams)
    {
        if (string.IsNullOrWhiteSpace(actionParams))
        {
            return false;
        }

        return action == ActionEnum.CombatScript.Code
               || action == ActionEnum.ForceTp.Code
               || (action == ActionEnum.Fight.Code && !int.TryParse(actionParams, out _));
    }
}
