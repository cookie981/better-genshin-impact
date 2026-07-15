using System.Runtime.InteropServices;
using System.Threading.Tasks;
using BetterGenshinImpact.Core.Config;
using BetterGenshinImpact.GameTask;
using BetterGenshinImpact.GameTask.AutoPathing;
using BetterGenshinImpact.GameTask.AutoPathing.Model;
using BetterGenshinImpact.GameTask.AutoPathing.Model.Enum;
using BetterGenshinImpact.GameTask.Common;
using BetterGenshinImpact.GameTask.Common.BgiVision;
 using BetterGenshinImpact.GameTask.Common.Job;
using BetterGenshinImpact.Service;
using Serilog.Core;

namespace BetterGenshinImpact.Core.Script.WebView;

/// <summary>
/// 给 WebView 提供的桥接类
/// 用于调用 C# 方法
/// </summary>
[ClassInterface(ClassInterfaceType.AutoDual)]
[ComVisible(true)]
public class MapEditorWebBridge
{
    public void ChangeMapName(string mapName)
    {
        TaskContext.Instance().Config.DevConfig.RecordMapName = mapName;
    }

    public async Task RunPathing(string json)
    {
        await ScriptService.StartGameTask(waitForMainUi: false);
        SystemControl.ActivateWindow();
        await new TaskRunner().RunThreadAsync(async () =>
        {
            var task = PathingTask.BuildFromJson(json);
            var ct = CancellationContext.Instance.Cts.Token;
            var teleportFirstWaypointBeforeInitialization = false;
            if (task.Positions.Count > 0)
            {
                bool isInBigMap;
                using (var screen = TaskControl.CaptureToRectArea())
                {
                    isInBigMap = Bv.IsInBigMapUi(screen);
                }

                if (isInBigMap)
                {
                    if (task.Positions[0].Type == WaypointType.Teleport.Code)
                    {
                        teleportFirstWaypointBeforeInitialization = true;
                    }
                    else
                    {
                        await new ReturnMainUiTask().Start(ct);
                    }
                }
            }

            var pathExecutor = new PathExecutor(ct);
            pathExecutor.PartyConfig = new PathingPartyConfig { AutoFightEnabled = false };
            pathExecutor.TeleportFirstWaypointBeforeInitialization = teleportFirstWaypointBeforeInitialization;
            await pathExecutor.Pathing(task);
        });
    }
}
