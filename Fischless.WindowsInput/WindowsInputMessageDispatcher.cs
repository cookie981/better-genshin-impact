using System.Runtime.InteropServices;
using System.Diagnostics;
using Vanara.PInvoke;

namespace Fischless.WindowsInput;

internal class WindowsInputMessageDispatcher : IInputMessageDispatcher
{
    private static readonly TimeSpan RetryInterval = TimeSpan.FromSeconds(30);
    private static readonly TimeSpan RetryTimeout = TimeSpan.FromMinutes(10);

    public void DispatchInput(User32.INPUT[] inputs)
    {
        if (inputs == null)
        {
            throw new ArgumentNullException(nameof(inputs));
        }

        if (inputs.Length == 0)
        {
            throw new ArgumentException("The input array was empty", nameof(inputs));
        }

        uint num = User32.SendInput((uint)inputs.Length, inputs, Marshal.SizeOf(typeof(User32.INPUT)));

        if (num != (ulong)(long)inputs.Length)
        {
            var stopwatch = Stopwatch.StartNew();
            var probeInput = new InputBuilder().AddRelativeMouseMovement(0, 0).ToArray();

            do
            {
                Thread.Sleep(RetryInterval);
                num = User32.SendInput((uint)probeInput.Length, probeInput, Marshal.SizeOf(typeof(User32.INPUT)));
            } while (num != (ulong)(long)probeInput.Length && stopwatch.Elapsed < RetryTimeout);

            if (num != (ulong)(long)probeInput.Length)
            {
                InputSimulator.InputDispatchRetryTimeoutHandler?.Invoke();
                throw new Exception("模拟键鼠消息发送失败！已暂停任务并每隔30秒检测10分钟，现已关闭原神且不再重试。常见原因：1.你未以管理员权限运行程序；2.存在安全软件拦截（比如360）");
            }
        }
    }
}
