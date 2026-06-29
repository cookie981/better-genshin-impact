using System;
using BetterGenshinImpact.GameTask.Model.Area;
using OpenCvSharp;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using System.Text.Json;
using BetterGenshinImpact.View.Drawable;
using Compunet.YoloSharp;
using Microsoft.Extensions.Logging;
using Microsoft.ML.OnnxRuntime;

namespace BetterGenshinImpact.Core.Recognition.ONNX;

public class BgiYoloPredictor : IDisposable
{
    private readonly BgiOnnxModel _model;


    private readonly Lazy<YoloPredictor> _lazyPredictor;

    /// <summary>
    /// 使用 BgiOnnxFactory 创建这个类的实例
    /// </summary>
    /// <param name="onnxModel">模型</param>
    /// <param name="modelPath">实际要加载的模型文件的绝对路径，在使用模型缓存的场景下可能有差别</param>
    /// <param name="createSessionOptions">sessionOptions创建函数</param>
    /// <param name="createFallbackSessionOptions">fallback sessionOptions创建函数</param>
    /// <param name="logger">日志</param>
    /// <param name="providerText">当前provider文本</param>
    protected internal BgiYoloPredictor(BgiOnnxModel onnxModel, string modelPath, Func<SessionOptions> createSessionOptions,
        Func<SessionOptions>? createFallbackSessionOptions = null, ILogger? logger = null, string? providerText = null)
    {
        _model = onnxModel;
        _lazyPredictor = new Lazy<YoloPredictor>(() =>
            CreatePredictor(onnxModel, modelPath, createSessionOptions, createFallbackSessionOptions, logger, providerText));
    }

    private static YoloPredictor CreatePredictor(BgiOnnxModel onnxModel, string modelPath,
        Func<SessionOptions> createSessionOptions, Func<SessionOptions>? createFallbackSessionOptions, ILogger? logger,
        string? providerText)
    {
        SessionOptions? sessionOptions = null;
        try
        {
            sessionOptions = createSessionOptions();
            return CreatePredictor(modelPath, sessionOptions);
        }
        catch (Exception e) when (createFallbackSessionOptions != null)
        {
            sessionOptions?.Dispose();
            logger?.LogWarning(e, "[ONNX]使用 {Providers} 创建YOLO模型 {ModelName} 失败，回退到CPU", providerText, onnxModel.Name);
            return CreatePredictor(modelPath, createFallbackSessionOptions());
        }
    }

    private static YoloPredictor CreatePredictor(string modelPath, SessionOptions sessionOptions)
    {
        return new YoloPredictor(modelPath,
            new YoloPredictorOptions
            {
                SessionOptions = sessionOptions
            });
    }

    public YoloPredictor Predictor => _lazyPredictor.Value;

    /// <summary>
    /// 检测
    /// </summary>
    /// <param name="region">图像</param>
    /// <returns>类别-矩形框</returns>
    public Dictionary<string, List<Rect>> Detect(ImageRegion region)
    {
        var result = Predictor.Detect(region.CacheImage);


        var dict = new Dictionary<string, List<Rect>>();
        foreach (var box in result)
        {
            if (!dict.TryGetValue(box.Name.Name, out var value))
            {
                dict[box.Name.Name] = [new Rect(box.Bounds.X, box.Bounds.Y, box.Bounds.Width, box.Bounds.Height)];
            }
            else
            {
                value.Add(new Rect(box.Bounds.X, box.Bounds.Y, box.Bounds.Width, box.Bounds.Height));
            }
        }

        Debug.WriteLine("YOLO识别结果:" + JsonSerializer.Serialize(dict));

        var list = result
            .Select(box => new Rect(box.Bounds.X, box.Bounds.Y, box.Bounds.Width, box.Bounds.Height))
            .Select(rect => region.ToRectDrawable(rect, _model.Name)).ToList();

        VisionContext.Instance().DrawContent.PutOrRemoveRectList(_model.Name, list);

        return dict;
    }

    public void Dispose()
    {
        if (_lazyPredictor.IsValueCreated)
        {
            Predictor.Dispose();
        }
    }

    ~BgiYoloPredictor()
    {
        Dispose();
    }
}
