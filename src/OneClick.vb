Imports System
Imports System.Diagnostics
Imports System.Drawing
Imports System.Globalization
Imports System.IO
Imports System.Windows.Forms
Imports System.Runtime.InteropServices
Imports System.Text
Imports System.Reflection

Module Program
    <DllImport("user32.dll")> Private Function RegisterHotKey(hWnd As IntPtr, id As Integer, modifiers As UInteger, vk As UInteger) As Boolean
    End Function
    <DllImport("user32.dll")> Private Function UnregisterHotKey(hWnd As IntPtr, id As Integer) As Boolean
    End Function
    Private Const WM_HOTKEY As Integer = &H312
    Private Const MOD_NOREPEAT As UInteger = &H4000
    Private Const VK_F8 As UInteger = &H77
    Private Const VK_F9 As UInteger = &H78
    Private Const VK_F10 As UInteger = &H79
    Private Const HOTKEY_MESSAGE As Integer = &H312
    Dim baseDir As String
    Dim DebugDirPath As String
    Dim mainForm As HotkeyForm
    Dim engineRunning As Boolean
    Dim helper As Process
    Dim statusPath As String
    Dim controlPath As String
    Dim pollTimer As System.Windows.Forms.Timer
    Dim statusLabel As Label
    Dim detailLabel As Label
    Dim speedInput As NumericUpDown
    Dim startButton As Button
    Dim stopButton As Button
    Dim lastState As String = ""
    Dim commandSeq As Integer = 100

    Sub Main()
        Try
            Application.EnableVisualStyles()
            Application.SetCompatibleTextRenderingDefault(False)
            baseDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar)
            DebugDirPath = Path.Combine(baseDir, "debug")
            statusPath = Path.Combine(baseDir, "debug", "manual_status.txt")
            controlPath = Path.Combine(baseDir, "debug", "manual_control.json")

            Dim form As New HotkeyForm()
            mainForm = form
            form.Text = "微信小程序广告加速"
            form.ClientSize = New Size(470, 320)
            form.StartPosition = FormStartPosition.CenterScreen
            form.FormBorderStyle = FormBorderStyle.FixedSingle
            form.MaximizeBox = False
            form.Font = New Font("Microsoft YaHei UI", 9)
            AddHandler form.FormClosing, AddressOf OnClosing
            AddHandler form.Shown, AddressOf OnShown
            AddHandler form.HandleCreated, AddressOf OnHandleCreated
            AddHandler form.HotkeyPressed, AddressOf OnHotkeyPressed

            Dim title As New Label()
            title.Text = "F8 开始加速  |  F9 停止加速  |  F10 退出"
            title.Left = 28
            title.Top = 20
            title.AutoSize = True
            title.Font = New Font("Microsoft YaHei UI", 11, FontStyle.Bold)
            form.Controls.Add(title)

            Dim speedTitle As New Label()
            speedTitle.Text = "倍率"
            speedTitle.Left = 30
            speedTitle.Top = 68
            speedTitle.Width = 50
            form.Controls.Add(speedTitle)

            speedInput = New NumericUpDown()
            speedInput.Left = 82
            speedInput.Top = 64
            speedInput.Width = 80
            speedInput.Minimum = 1.1D
            speedInput.Maximum = 50D
            speedInput.DecimalPlaces = 1
            speedInput.Increment = 1D
            speedInput.Value = 10D
            speedInput.Font = New Font("Microsoft YaHei UI", 11, FontStyle.Bold)
            form.Controls.Add(speedInput)

            Dim modeLabel As New Label()
            modeLabel.Text = "打开工具即注入；开始/停止只改倍率"
            modeLabel.Left = 182
            modeLabel.Top = 69
            modeLabel.Width = 260
            modeLabel.ForeColor = Color.DimGray
            form.Controls.Add(modeLabel)

            startButton = New Button()
            startButton.Text = "开始加速 (F8)"
            startButton.Left = 28
            startButton.Top = 108
            startButton.Width = 196
            startButton.Height = 60
            startButton.Font = New Font("Microsoft YaHei UI", 14, FontStyle.Bold)
            AddHandler startButton.Click, AddressOf StartSpeed
            form.Controls.Add(startButton)

            stopButton = New Button()
            stopButton.Text = "停止加速 (F9)"
            stopButton.Left = 244
            stopButton.Top = 108
            stopButton.Width = 196
            stopButton.Height = 60
            stopButton.Font = New Font("Microsoft YaHei UI", 14)
            AddHandler stopButton.Click, AddressOf StopSpeed
            form.Controls.Add(stopButton)

            statusLabel = New Label()
            statusLabel.Text = "正在启动加速引擎..."
            statusLabel.Left = 30
            statusLabel.Top = 190
            statusLabel.Width = 410
            statusLabel.Height = 28
            statusLabel.Font = New Font("Microsoft YaHei UI", 10, FontStyle.Bold)
            form.Controls.Add(statusLabel)

            detailLabel = New Label()
            detailLabel.Text = "关闭窗口会卸载 DLL，恢复原始计时器"
            detailLabel.Left = 30
            detailLabel.Top = 226
            detailLabel.Width = 410
            detailLabel.Height = 50
            detailLabel.ForeColor = Color.DimGray
            form.Controls.Add(detailLabel)

            pollTimer = New System.Windows.Forms.Timer()
            pollTimer.Interval = 500
            AddHandler pollTimer.Tick, AddressOf PollStatus
            Application.Run(form)
        Catch ex As Exception
            WriteLog("fatal " & ex.ToString())
            MessageBox.Show(ex.Message, "启动失败", MessageBoxButtons.OK, MessageBoxIcon.Error)
        End Try
    End Sub

    Sub WriteLog(text As String)
        Try
            Dim dir = Path.Combine(baseDir, "debug")
            Directory.CreateDirectory(dir)
            IO.File.AppendAllText(Path.Combine(dir, "gui.log"), DateTime.Now.ToString("s") & " " & text & Environment.NewLine)
        Catch
        End Try
    End Sub

    Function HelperRunning() As Boolean
        If helper Is Nothing Then Return False
        Try
            Return Not helper.HasExited
        Catch
            Return False
        End Try
    End Function

    Sub EnsureHelper()
        If HelperRunning() Then Return
        Dim existing = Process.GetProcessesByName("speed_engine")
        If existing.Length > 0 Then
            helper = existing(0)
            WriteLog("attached existing engine pid=" & helper.Id.ToString())
            Return
        End If
        Directory.CreateDirectory(Path.Combine(baseDir, "debug"))
        DebugDirPath = Path.Combine(baseDir, "debug")
        Dim cacheDir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "wxmini_speed")
        Directory.CreateDirectory(cacheDir)
        Dim enginePath = Path.Combine(cacheDir, "speed_engine.exe")
        Dim resource = Assembly.GetExecutingAssembly().GetManifestResourceStream("speed_engine.exe")
        If resource Is Nothing Then Throw New InvalidOperationException("缺少嵌入加速引擎")
        Try
            If File.Exists(enginePath) Then File.Delete(enginePath)
        Catch
        End Try
        Using resource
            Using output As New FileStream(enginePath, FileMode.Create, FileAccess.Write, FileShare.None)
                resource.CopyTo(output)
            End Using
        End Using
        Dim psi As New ProcessStartInfo(enginePath, "--speed " & speedInput.Value.ToString("0.0", CultureInfo.InvariantCulture))
        psi.WorkingDirectory = baseDir
        psi.UseShellExecute = False
        psi.CreateNoWindow = True
        Dim env = psi.EnvironmentVariables
        env("WXMINI_DEBUG_DIR") = DebugDirPath
        helper = Process.Start(psi)
        WriteLog("engine pid=" & helper.Id.ToString())
    End Sub

    Sub OnShown(sender As Object, e As EventArgs)
        Try
            Directory.CreateDirectory(Path.Combine(baseDir, "debug"))
            If IO.File.Exists(controlPath) Then IO.File.Delete(controlPath)
            If IO.File.Exists(statusPath) Then IO.File.Delete(statusPath)
            EnsureHelper()
        Catch ex As Exception
            statusLabel.Text = "观察辅助启动失败"
            detailLabel.Text = ex.Message
            WriteLog("helper error " & ex.ToString())
        End Try
        pollTimer.Start()
    End Sub

    Sub SendCommand(action As String)
        EnsureHelper()
        commandSeq += 1
        Dim payload = "{" &
            Chr(34) & "seq" & Chr(34) & ":" & commandSeq.ToString(CultureInfo.InvariantCulture) & "," &
            Chr(34) & "action" & Chr(34) & ":" & Chr(34) & action & Chr(34) & "," &
            Chr(34) & "speed" & Chr(34) & ":" & speedInput.Value.ToString("0.0", CultureInfo.InvariantCulture) & "}"
        Dim temp = controlPath & ".tmp"
        IO.File.WriteAllText(temp, payload, New System.Text.UTF8Encoding(False))
        If IO.File.Exists(controlPath) Then IO.File.Delete(controlPath)
        IO.File.Move(temp, controlPath)
        WriteLog("command=" & payload)
    End Sub

    Sub OnHotkeyPressed(id As Integer)
        Select Case id
            Case 1 : StartSpeed(Nothing, EventArgs.Empty)
            Case 2 : StopSpeed(Nothing, EventArgs.Empty)
            Case 3 : mainForm.Close()
        End Select
    End Sub

    Sub OnHandleCreated(sender As Object, e As EventArgs)
        Dim ok1 = RegisterHotKey(mainForm.Handle, 1, MOD_NOREPEAT, VK_F8)
        Dim ok2 = RegisterHotKey(mainForm.Handle, 2, MOD_NOREPEAT, VK_F9)
        Dim ok3 = RegisterHotKey(mainForm.Handle, 3, MOD_NOREPEAT, VK_F10)
        mainForm.KeyPreview = True
        AddHandler mainForm.KeyDown, AddressOf FormKeyDown
        WriteLog("hotkeys F8=" & ok1.ToString() & " F9=" & ok2.ToString() & " F10=" & ok3.ToString())
    End Sub

    Sub FormKeyDown(sender As Object, e As KeyEventArgs)
        If e.KeyCode = Keys.F8 Then
            e.Handled = True
            StartSpeed(Nothing, EventArgs.Empty)
        ElseIf e.KeyCode = Keys.F9 Then
            e.Handled = True
            StopSpeed(Nothing, EventArgs.Empty)
        ElseIf e.KeyCode = Keys.F10 Then
            e.Handled = True
            mainForm.Close()
        End If
    End Sub

    Sub StartSpeed(sender As Object, e As EventArgs)
        Try
            SendCommand("start")
            statusLabel.Text = "正在切换到加速倍率..."
            detailLabel.Text = "DLL 已常驻，不会重复注入"
            startButton.Enabled = False
            stopButton.Enabled = True
        Catch ex As Exception
            statusLabel.Text = "启动命令失败"
            detailLabel.Text = ex.Message
        End Try
    End Sub

    Sub StopSpeed(sender As Object, e As EventArgs)
        Try
            SendCommand("stop")
            statusLabel.Text = "正在切换到 1 倍..."
            detailLabel.Text = "DLL 保持挂载，只修改倍率"
            startButton.Enabled = True
            stopButton.Enabled = False
        Catch ex As Exception
            statusLabel.Text = "停止命令失败"
            detailLabel.Text = ex.Message
        End Try
    End Sub

    Sub PollStatus(sender As Object, e As EventArgs)
        If Not IO.File.Exists(statusPath) Then Return
        Try
            Dim text = IO.File.ReadAllText(statusPath, System.Text.Encoding.UTF8)
            Dim parts = text.Split(Chr(9))
            If parts.Length < 8 Then Return
            Dim state = parts(0)
            Dim isActive = parts(1) = "1"
            Dim speed = Double.Parse(parts(2), CultureInfo.InvariantCulture)
            Dim count = Integer.Parse(parts(3), CultureInfo.InvariantCulture)
            Dim detected = Integer.Parse(parts(4), CultureInfo.InvariantCulture)
            Dim message = parts(5)
            Dim errorText = parts(6)
                If state <> lastState Then
                    lastState = state
                    WriteLog("state=" & state & " active=" & isActive.ToString())
                End If
                statusLabel.Text = message
                If isActive Then
                    startButton.Enabled = False
                    stopButton.Enabled = True
                    detailLabel.Text = "已注入 " & count.ToString() & "/" & detected.ToString() & "；倍率 " & speed.ToString("0.0", CultureInfo.InvariantCulture)
                ElseIf state = "paused" Then
                    startButton.Enabled = True
                    stopButton.Enabled = False
                    detailLabel.Text = "已停止：DLL 保持挂载，当前 " & speed.ToString(CultureInfo.InvariantCulture) & " 倍"
                Else
                    startButton.Enabled = True
                    stopButton.Enabled = False
                    detailLabel.Text = "已停止：DLL 保持挂载，当前 1 倍"
                End If
                If Not String.IsNullOrEmpty(errorText) Then detailLabel.Text = "最近错误：" & errorText
        Catch ex As IOException
        Catch ex As Exception
            WriteLog("poll error " & ex.ToString())
        End Try
    End Sub

    Sub OnClosing(sender As Object, e As FormClosingEventArgs)
        Try
            If HelperRunning() Then
                commandSeq += 1
                Dim payload = "{" & Chr(34) & "seq" & Chr(34) & ":" & commandSeq.ToString(CultureInfo.InvariantCulture) & "," & Chr(34) & "action" & Chr(34) & ":" & Chr(34) & "shutdown" & Chr(34) & "," & Chr(34) & "speed" & Chr(34) & ":" & speedInput.Value.ToString("0.0", CultureInfo.InvariantCulture) & "}"
                IO.File.WriteAllText(controlPath, payload, New UTF8Encoding(False))
                If Not helper.WaitForExit(8000) Then helper.Kill()
            End If
        Catch
        End Try
        Try
            UnregisterHotKey(mainForm.Handle, 1)
            UnregisterHotKey(mainForm.Handle, 2)
            UnregisterHotKey(mainForm.Handle, 3)
        Catch
        End Try
    End Sub

    Private Class HotkeyForm
        Inherits Form
        Public Event HotkeyPressed(ByVal id As Integer)
        Protected Overrides Sub WndProc(ByRef m As Message)
            If m.Msg = HOTKEY_MESSAGE Then
                RaiseEvent HotkeyPressed(m.WParam.ToInt32())
                Return
            End If
            MyBase.WndProc(m)
        End Sub
    End Class
End Module
