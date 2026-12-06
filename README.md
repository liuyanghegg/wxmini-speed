# 微信小程序广告加速

Windows 微信小程序 `WeChatAppEx.exe` 独立 DLL 计时加速工具。界面为 WinForms，加速引擎和 `speedhack_x64.dll` 已嵌入单文件 exe，不需要单独安装 Python。

## 使用

1. 打开微信小程序并进入广告页面。
2. 运行 `微信小程序广告加速.exe`，同意管理员权限。
3. 工具启动时会把 DLL 注入当前小程序 renderer，但默认保持 **1 倍**。
4. 按 `F8` 切换到界面设置的倍率，按 `F9` 切回 1 倍。
5. 按 `F10` 或关闭窗口退出，退出前会卸载全部 DLL 并恢复计时器。

默认倍率是 10 倍，可在界面调整为 1.1 - 50 倍。

## 行为

- 启动：检测现有 renderer，未注入时才注入；已注入的 PID 不会重复覆盖 hook。
- `F8`：只更新倍率，不重新注入。
- `F9`：只把已注入的倍率设为 1，DLL 保持挂载。
- 退出：发送 `shutdown` 命令，卸载所有本工具的 hook。
- 微信新开的 renderer 会在运行期间补注入，但不会改变当前开始/停止状态。

注意：启动后的默认状态是 1 倍。打开工具时点击“开始”或 F8，再进入或播放广告；否则广告倒计时可能已经过去一部分。点击 F9 后可以手动关闭广告页面。

## 构建

```powershell
python -m PyInstaller --onefile --name speed_engine --noconfirm --clean --distpath release --workpath debug\pyinstaller --specpath . --paths src --add-data "native\speedhack_x64.dll;native" src\speed_core.py

& "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\vbc.exe" /nologo /target:winexe /platform:anycpu /out:"微信小程序广告加速.exe" /main:Program /win32manifest:src\app.manifest /resource:release\speed_engine.exe,speed_engine.exe /reference:System.dll /reference:System.Core.dll /reference:System.Drawing.dll /reference:System.Windows.Forms.dll src\OneClick.vb
```

## 文件

- `微信小程序广告加速.exe`：最终单文件程序
- `src/OneClick.vb`：WinForms 界面、全局快捷键、嵌入引擎释放
- `src/speed_core.py`：renderer 扫描、倍率状态机、卸载恢复
- `src/upstream_speed_manager.py`：独立 manual-map DLL 注入器
- `native/speedhack_x64.dll`：参考项目的计时加速 DLL

## 说明

只针对 Windows 微信当前的小程序运行时。微信更新进程结构后可能需要重新适配。工具不修改小程序包，也不伪造广告回调。
