using BetterGenshinImpact.Core.Plugins;

// 声明插件提供的界面语言，语言文件为插件目录下的 I18n/it.json。
// 插件启用后，在“设置 → 软件UI语言”中选择。
[assembly: UiLanguage("it", "Italiano")]

// 声明插件提供的游戏语言（意大利语客户端的识别文本），文本文件为插件目录下的 GameText/it.json。
// 插件启用后，在“设置 → 原神游戏语言”中选择。两种语言相互独立，可以分别选择。
[assembly: GameLanguage("it", "Italiano")]
