// Qingxin Translator - custom installer / uninstaller UI (WinForms, .NET Framework 4.x, C# 5)
// Matches the app's light/dark theme system (pink accent, rounded cards, Windows 11 DWM corners).

using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Text;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

namespace QingxinSetup
{
    internal static class Util
    {
        public static bool HasArg(string[] args, params string[] names)
        {
            if (args == null) return false;
            for (int i = 0; i < args.Length; i++)
            {
                string a = args[i] ?? "";
                for (int j = 0; j < names.Length; j++)
                {
                    if (string.Equals(a, names[j], StringComparison.OrdinalIgnoreCase)) return true;
                    if (names[j].StartsWith("/") && a.StartsWith(names[j], StringComparison.OrdinalIgnoreCase))
                    {
                        if (a.Length == names[j].Length || a[names[j].Length] == '=') return true;
                    }
                }
            }
            return false;
        }

        public static string GetOption(string[] args, string name)
        {
            if (args == null) return null;
            for (int i = 0; i < args.Length; i++)
            {
                string a = args[i] ?? "";
                if (a.StartsWith(name + "=", StringComparison.OrdinalIgnoreCase))
                {
                    string v = a.Substring(name.Length + 1);
                    if (v.Length >= 2 && v[0] == '"' && v[v.Length - 1] == '"')
                        v = v.Substring(1, v.Length - 2);
                    return v;
                }
            }
            return null;
        }

        private static string QuoteArg(string a)
        {
            if (a == null) a = "";
            if (a.Length == 0) return "\"\"";
            bool need = a.IndexOfAny(new char[] { ' ', '\t', '"' }) >= 0;
            if (!need) return a;
            if (a[0] == '/' || a.StartsWith("--"))
            {
                int eq = a.IndexOf('=');
                if (eq > 0)
                {
                    string key = a.Substring(0, eq + 1);
                    string val = a.Substring(eq + 1).Replace("\"", "\\\"");
                    return key + "\"" + val + "\"";
                }
            }
            return "\"" + a.Replace("\"", "\\\"") + "\"";
        }

        public static string JoinArgs(string[] args)
        {
            if (args == null || args.Length == 0) return "";
            StringBuilder sb = new StringBuilder();
            for (int i = 0; i < args.Length; i++)
            {
                if (i > 0) sb.Append(' ');
                sb.Append(QuoteArg(args[i]));
            }
            return sb.ToString();
        }

        public static void KillApp()
        {
#if !TEST_BUILD
            try
            {
                ProcessStartInfo psi = new ProcessStartInfo("taskkill",
                    "/F /T /IM " + BuildInfo.ExeName);
                psi.UseShellExecute = false;
                psi.CreateNoWindow = true;
                psi.WindowStyle = ProcessWindowStyle.Hidden;
                using (Process p = Process.Start(psi))
                {
                    if (p != null) p.WaitForExit(3000);
                }
            }
            catch { }
#endif
        }
    }

    internal static class RegistryHelper
    {
        private const string KeyPath =
            @"Software\Microsoft\Windows\CurrentVersion\Uninstall\{" + BuildInfo.AppGuid + "}_is1";

        public static string ReadInstallLocation()
        {
            RegistryKey[] roots = new RegistryKey[] { Registry.CurrentUser, Registry.LocalMachine };
            for (int i = 0; i < roots.Length; i++)
            {
                try
                {
                    using (RegistryKey k = roots[i].OpenSubKey(KeyPath, false))
                    {
                        if (k == null) continue;
                        string loc = k.GetValue("InstallLocation") as string;
                        if (!string.IsNullOrEmpty(loc)) return loc.TrimEnd('\\', '/');
                    }
                }
                catch { }
            }
            return null;
        }

        public static void FixUninstallStrings(string appDir)
        {
            if (string.IsNullOrEmpty(appDir)) return;
            string dir = appDir.TrimEnd('\\', '/');
            string uninst = Path.Combine(dir, "QingxinUninstall.exe");
            string appExe = Path.Combine(dir, BuildInfo.ExeName);
            RegistryKey[] roots = new RegistryKey[] { Registry.CurrentUser, Registry.LocalMachine };
            for (int i = 0; i < roots.Length; i++)
            {
                try
                {
                    using (RegistryKey k = roots[i].OpenSubKey(KeyPath, true))
                    {
                        if (k == null) continue;
                        k.SetValue("UninstallString", "\"" + uninst + "\"", RegistryValueKind.String);
                        k.SetValue("QuietUninstallString", "\"" + uninst + "\" --silent", RegistryValueKind.String);
                        k.SetValue("DisplayIcon", "\"" + appExe + "\"", RegistryValueKind.String);
                    }
                }
                catch { }
            }
        }
    }

    internal static class Payload
    {
        private const string Magic = "QXSETUP1";

        public static string Extract(out string tempDir)
        {
            tempDir = null;
            string self = Assembly.GetExecutingAssembly().Location;
            using (FileStream fs = new FileStream(self, FileMode.Open, FileAccess.Read,
                FileShare.ReadWrite | FileShare.Delete))
            {
                if (fs.Length < 16) throw new Exception("安装包数据不完整");
                fs.Seek(-16, SeekOrigin.End);
                byte[] footer = new byte[16];
                ReadExact(fs, footer, 16);
                long len = BitConverter.ToInt64(footer, 0);
                string magic = Encoding.ASCII.GetString(footer, 8, 8);
                if (magic != Magic || len <= 0 || len > fs.Length - 16)
                    throw new Exception("安装包数据校验失败");
                tempDir = Path.Combine(Path.GetTempPath(), "QingxinSetup_" + Guid.NewGuid().ToString("N"));
                Directory.CreateDirectory(tempDir);
                string payload = Path.Combine(tempDir, "QingxinTranslator-Payload.exe");
                fs.Seek(-(16 + len), SeekOrigin.End);
                using (FileStream outFs = new FileStream(payload, FileMode.Create, FileAccess.Write, FileShare.None))
                {
                    byte[] buf = new byte[1024 * 256];
                    long left = len;
                    while (left > 0)
                    {
                        int want = (int)Math.Min((long)buf.Length, left);
                        int got = fs.Read(buf, 0, want);
                        if (got <= 0) throw new Exception("读取安装包数据失败");
                        outFs.Write(buf, 0, got);
                        left -= got;
                    }
                }
                return payload;
            }
        }

        private static void ReadExact(Stream s, byte[] buf, int count)
        {
            int off = 0;
            while (off < count)
            {
                int got = s.Read(buf, off, count - off);
                if (got <= 0) throw new Exception("读取安装包数据失败");
                off += got;
            }
        }

        public static int Run(string payloadExe, string tempDir, string arguments)
        {
            ProcessStartInfo psi = new ProcessStartInfo(payloadExe, arguments);
            psi.UseShellExecute = false;
            psi.CreateNoWindow = true;
            psi.WindowStyle = ProcessWindowStyle.Hidden;
            psi.WorkingDirectory = tempDir;
            using (Process p = Process.Start(psi))
            {
                if (p == null) return 2;
                p.WaitForExit();
                return p.ExitCode;
            }
        }

        public static void Cleanup(string tempDir)
        {
            if (string.IsNullOrEmpty(tempDir)) return;
            for (int i = 0; i < 12; i++)
            {
                try
                {
                    if (Directory.Exists(tempDir)) Directory.Delete(tempDir, true);
                    if (!Directory.Exists(tempDir)) return;
                }
                catch { }
                Thread.Sleep(200);
            }
        }
    }

    internal static class SetupEntry
    {
        public static int Run(string[] args)
        {
            bool silent = Util.HasArg(args, "/VERYSILENT", "/SILENT", "/QUIET", "--silent");
            if (silent)
            {
                string tempDir = null;
                try
                {
                    string payload = Payload.Extract(out tempDir);
                    int code = Payload.Run(payload, tempDir, Util.JoinArgs(args));
                    if (code == 0)
                    {
                        string appDir = RegistryHelper.ReadInstallLocation();
                        if (!string.IsNullOrEmpty(appDir)) RegistryHelper.FixUninstallStrings(appDir);
                    }
                    return code;
                }
                catch
                {
                    return 2;
                }
                finally
                {
                    Payload.Cleanup(tempDir);
                }
            }

            InstallerOptions opt = new InstallerOptions();
            opt.Dir = Util.GetOption(args, "/DIR");
            if (string.IsNullOrEmpty(opt.Dir)) opt.Dir = Util.GetOption(args, "--dir");
            opt.Theme = Util.GetOption(args, "--theme");
            using (InstallerForm form = new InstallerForm(opt))
            {
                Application.Run(form);
                return form.ExitCode;
            }
        }
    }

    internal sealed class InstallerOptions
    {
        public string Dir;
        public string Theme;
    }

    internal static class UninstallEntry
    {
        public static int Run(string[] args)
        {
            bool silent = Util.HasArg(args, "/VERYSILENT", "/SILENT", "--silent");
            bool fromTemp = Util.HasArg(args, "--from-temp");
            string appArg = Util.GetOption(args, "--app");
            string self = Assembly.GetExecutingAssembly().Location;
            string appDir = appArg;
            if (string.IsNullOrEmpty(appDir))
                appDir = Path.GetDirectoryName(self);
            try { appDir = Path.GetFullPath(appDir); } catch { }

            if (!fromTemp)
            {
                try
                {
                    string tempExe = Path.Combine(Path.GetTempPath(),
                        "QingxinUninstall_" + Guid.NewGuid().ToString("N") + ".exe");
                    File.Copy(self, tempExe, true);
                    StringBuilder a = new StringBuilder();
                    a.Append("--from-temp --app=\"");
                    a.Append(appDir);
                    a.Append("\"");
                    if (silent) a.Append(" --silent");
                    string forwardedTheme = Util.GetOption(args, "--theme");
                    if (!string.IsNullOrEmpty(forwardedTheme))
                        a.Append(" --theme=" + forwardedTheme);
                    ProcessStartInfo psi = new ProcessStartInfo(tempExe, a.ToString());
                    psi.UseShellExecute = false;
                    psi.WorkingDirectory = Path.GetDirectoryName(tempExe);
                    Process.Start(psi);
                    return 0;
                }
                catch
                {
                    return 2;
                }
            }

            if (silent)
            {
                string err;
                int code = UninstallWorker.Run(appDir, false, out err);
                ScheduleSelfDelete();
                return code;
            }

            string themeArg = Util.GetOption(args, "--theme");
            using (UninstallerForm form = new UninstallerForm(appDir, themeArg))
            {
                Application.Run(form);
                return form.ExitCode;
            }
        }

        public static void ScheduleSelfDelete()
        {
            try
            {
                string exe = Assembly.GetExecutingAssembly().Location;
                string cmd = "/c ping -n 2 127.0.0.1 >nul & del /f /q \"" + exe + "\"";
                ProcessStartInfo psi = new ProcessStartInfo("cmd.exe", cmd);
                psi.UseShellExecute = false;
                psi.CreateNoWindow = true;
                psi.WindowStyle = ProcessWindowStyle.Hidden;
                Process.Start(psi);
            }
            catch { }
        }
    }

    internal static class UninstallWorker
    {
        public static int Run(string appDir, bool deleteUserData, out string error)
        {
            error = null;
            Util.KillApp();
            Thread.Sleep(250);
            string unins = Path.Combine(appDir, "unins000.exe");
            if (!File.Exists(unins))
            {
                error = "未找到卸载程序 unins000.exe，可能已经卸载或安装目录不正确。";
                return 2;
            }
            int code;
            try
            {
                ProcessStartInfo psi = new ProcessStartInfo(unins,
                    "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SP-");
                psi.UseShellExecute = false;
                psi.CreateNoWindow = true;
                psi.WindowStyle = ProcessWindowStyle.Hidden;
                psi.WorkingDirectory = appDir;
                using (Process p = Process.Start(psi))
                {
                    if (p == null)
                    {
                        error = "无法启动卸载程序。";
                        return 2;
                    }
                    p.WaitForExit();
                    code = p.ExitCode;
                }
            }
            catch (Exception ex)
            {
                error = "启动卸载程序失败：" + ex.Message;
                return 2;
            }
            if (code != 0)
            {
                error = "卸载程序返回错误码 " + code + "。";
                return code;
            }
            if (deleteUserData)
            {
                try
                {
                    string appdata = Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData);
                    string dataDir = Path.Combine(appdata, "Qingxin Translator");
                    for (int i = 0; i < 12; i++)
                    {
                        try
                        {
                            if (Directory.Exists(dataDir)) Directory.Delete(dataDir, true);
                            if (!Directory.Exists(dataDir)) break;
                        }
                        catch { }
                        Thread.Sleep(300);
                    }
                }
                catch { }
            }
            return 0;
        }
    }

    internal sealed class Theme
    {
        public Color Bg, Surface, Elevated, Border, BorderSubtle, BorderStrong;
        public Color Accent, AccentHover, AccentText, PinkLight, SurfaceHover;
        public Color Text, TextSecondary, TextTertiary, Danger, DangerHover, Success, SuccessBg;
        public Color Track, InputBg, CloseHover, ProgressStart, ProgressEnd;

        private static Color Hex(string hex)
        {
            return Color.FromArgb(
                Convert.ToInt32(hex.Substring(1, 2), 16),
                Convert.ToInt32(hex.Substring(3, 2), 16),
                Convert.ToInt32(hex.Substring(5, 2), 16));
        }

        private static bool IsWindowsDark()
        {
            try
            {
                using (RegistryKey k = Registry.CurrentUser.OpenSubKey(
                    @"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", false))
                {
                    if (k != null)
                    {
                        object v = k.GetValue("AppsUseLightTheme");
                        if (v is int) return (int)v == 0;
                    }
                }
            }
            catch { }
            return false;
        }

        private static string ReadConfiguredAppTheme()
        {
            try
            {
                string path;
#if TEST_BUILD
                string overridePath = Environment.GetEnvironmentVariable("QINGXIN_UI_TEST_CONFIG");
                if (!string.IsNullOrEmpty(overridePath))
                {
                    path = overridePath;
                }
                else
#endif
                {
                    string appdata = Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData);
                    path = Path.Combine(appdata, "Qingxin Translator", "data", "config.json");
                }
                if (!File.Exists(path)) return null;
                string text = File.ReadAllText(path, Encoding.UTF8);
                Match m = Regex.Match(text, "\"theme\"\\s*:\\s*\"(system|light|dark)\"", RegexOptions.IgnoreCase);
                if (m.Success) return m.Groups[1].Value.ToLowerInvariant();
            }
            catch { }
            return null;
        }

        public static Theme Load(string forced, bool existingInstall)
        {
            bool dark = false;
            string mode = (forced ?? "").Trim().ToLowerInvariant();
            if (mode == "dark") dark = true;
            else if (mode == "light") dark = false;
            else if (mode == "system") dark = IsWindowsDark();
            else if (existingInstall)
            {
                string appMode = ReadConfiguredAppTheme();
                if (appMode == "dark") dark = true;
                else if (appMode == "system") dark = IsWindowsDark();
                else dark = false;
            }
            else
            {
                // 首次安装默认浅色主题
                dark = false;
            }
            Theme t = new Theme();
            if (!dark)
            {
                t.Bg = Hex("#FFFCFC");
                t.Surface = Hex("#F7F2F3");
                t.Elevated = Hex("#FFFFFF");
                t.Border = Hex("#EBDADD");
                t.BorderSubtle = Hex("#F3E7E9");
                t.BorderStrong = Hex("#D9A6AF");
                t.Accent = Hex("#A33F4F");
                t.AccentHover = Hex("#8C3443");
                t.AccentText = Hex("#FFFFFF");
                t.PinkLight = Hex("#FCEFF1");
                t.SurfaceHover = Hex("#FBF0F2");
                t.Text = Hex("#2B2224");
                t.TextSecondary = Hex("#5C5053");
                t.TextTertiary = Hex("#746568");
                t.Danger = Hex("#B42318");
                t.DangerHover = Hex("#9A1D14");
                t.Success = Hex("#1F7A4D");
                t.SuccessBg = Hex("#E9F5EE");
                t.Track = Hex("#F3E7E9");
                t.InputBg = Hex("#FFFFFF");
                t.CloseHover = Hex("#F7F2F3");
                t.ProgressStart = Hex("#D97384");
                t.ProgressEnd = Hex("#A33F4F");
            }
            else
            {
                t.Bg = Hex("#1C191A");
                t.Surface = Hex("#252122");
                t.Elevated = Hex("#2D2829");
                t.Border = Hex("#3E3436");
                t.BorderSubtle = Hex("#322A2C");
                t.BorderStrong = Hex("#8F5E68");
                t.Accent = Hex("#F0A6B0");
                t.AccentHover = Hex("#FFBDC6");
                t.AccentText = Hex("#2B1B1E");
                t.PinkLight = Hex("#35272B");
                t.SurfaceHover = Hex("#352D2F");
                t.Text = Hex("#F3ECED");
                t.TextSecondary = Hex("#CEC4C5");
                t.TextTertiary = Hex("#A99C9E");
                t.Danger = Hex("#C24B43");
                t.DangerHover = Hex("#D65C54");
                t.Success = Hex("#7ED3A6");
                t.SuccessBg = Hex("#233A30");
                t.Track = Hex("#3E3436");
                t.InputBg = Hex("#211D1E");
                t.CloseHover = Hex("#352D2F");
                t.ProgressStart = Hex("#FFC0C9");
                t.ProgressEnd = Hex("#F0A6B0");
            }
            return t;
        }
    }

    internal abstract class QtForm : Form
    {
        protected const float W = 600f;
        protected const float H = 360f;
        protected Theme T;
        protected Image Logo;
        protected float S = 1f;
        protected bool busy;
        protected string hoverId;
        protected readonly RectangleF closeRect = new RectangleF(554f, 18f, 32f, 32f);

        protected Font fBrand, fTitle, fBody, fSmall, fSmallBold, fButton, fPercent;
        private string familyName;
        private const int WM_DPICHANGED = 0x02E0;
        private const uint SWP_NOSIZE = 0x0001;
        private const uint SWP_NOMOVE = 0x0002;
        private const uint SWP_NOZORDER = 0x0004;
        private const uint SWP_NOACTIVATE = 0x0010;

        [StructLayout(LayoutKind.Sequential)]
        private struct RECT
        {
            public int Left;
            public int Top;
            public int Right;
            public int Bottom;
        }

        [DllImport("dwmapi.dll")]
        private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int value, int size);

        [DllImport("user32.dll")]
        private static extern bool ReleaseCapture();

        [DllImport("user32.dll")]
        private static extern IntPtr SendMessage(IntPtr hwnd, int msg, IntPtr wParam, IntPtr lParam);

        [DllImport("user32.dll")]
        private static extern uint GetDpiForWindow(IntPtr hwnd);

        [DllImport("user32.dll")]
        private static extern bool SetWindowPos(IntPtr hwnd, IntPtr after, int x, int y, int cx, int cy, uint flags);

        protected virtual bool ShowTagline { get { return true; } }

        protected QtForm(string title, string themeOverride, bool existingInstall)
        {
            T = Theme.Load(themeOverride, existingInstall);
            Text = title;
            FormBorderStyle = FormBorderStyle.None;
            MaximizeBox = false;
            MinimizeBox = false;
            ShowInTaskbar = true;
            StartPosition = FormStartPosition.CenterScreen;
            AutoScaleMode = AutoScaleMode.None;
            KeyPreview = true;
            BackColor = T.Bg;
            DoubleBuffered = true;
            SetStyle(ControlStyles.OptimizedDoubleBuffer | ControlStyles.AllPaintingInWmPaint |
                     ControlStyles.UserPaint | ControlStyles.ResizeRedraw, true);
            try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch { }
            LoadLogo();
            familyName = ResolveFontFamily();
            CreateFonts();
        }

        private static string ResolveFontFamily()
        {
            string[] wanted = new string[] { "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI" };
            try
            {
                InstalledFontCollection coll = new InstalledFontCollection();
                FontFamily[] fams = coll.Families;
                for (int w = 0; w < wanted.Length; w++)
                {
                    for (int i = 0; i < fams.Length; i++)
                    {
                        if (string.Equals(fams[i].Name, wanted[w], StringComparison.OrdinalIgnoreCase))
                            return wanted[w];
                    }
                }
            }
            catch { }
            return "Microsoft YaHei UI";
        }

        protected string FontFamilyName { get { return familyName; } }

        private void CreateFonts()
        {
            DisposeFonts();
            fBrand = new Font(familyName, 17f * S, FontStyle.Bold, GraphicsUnit.Pixel);
            fTitle = new Font(familyName, 21f * S, FontStyle.Bold, GraphicsUnit.Pixel);
            fBody = new Font(familyName, 13f * S, FontStyle.Regular, GraphicsUnit.Pixel);
            fSmall = new Font(familyName, 12f * S, FontStyle.Regular, GraphicsUnit.Pixel);
            fSmallBold = new Font(familyName, 12f * S, FontStyle.Bold, GraphicsUnit.Pixel);
            fButton = new Font(familyName, 13f * S, FontStyle.Regular, GraphicsUnit.Pixel);
            fPercent = new Font(familyName, 12f * S, FontStyle.Regular, GraphicsUnit.Pixel);
        }

        private void DisposeFonts()
        {
            try { if (fBrand != null) fBrand.Dispose(); } catch { }
            try { if (fTitle != null) fTitle.Dispose(); } catch { }
            try { if (fBody != null) fBody.Dispose(); } catch { }
            try { if (fSmall != null) fSmall.Dispose(); } catch { }
            try { if (fSmallBold != null) fSmallBold.Dispose(); } catch { }
            try { if (fButton != null) fButton.Dispose(); } catch { }
            try { if (fPercent != null) fPercent.Dispose(); } catch { }
            fBrand = fTitle = fBody = fSmall = fSmallBold = fButton = fPercent = null;
        }

        private int EffectiveDpi()
        {
            try
            {
                uint d = GetDpiForWindow(Handle);
                if (d > 0) return (int)d;
            }
            catch { }
            try { return DeviceDpi; } catch { return 96; }
        }

        private bool fallbackRegion;

        private void UpdateFallbackRegion()
        {
            if (!fallbackRegion) return;
            if (ClientSize.Width <= 0 || ClientSize.Height <= 0) return;
            try
            {
                using (GraphicsPath gp = RoundRect(new RectangleF(0, 0, ClientSize.Width, ClientSize.Height), 12f * S))
                {
                    Region old = Region;
                    Region = new Region(gp);
                    if (old != null) old.Dispose();
                }
            }
            catch { }
        }

        private void LoadLogo()
        {
            try
            {
                using (Stream st = Assembly.GetExecutingAssembly().GetManifestResourceStream("QingxinSetup.logo.png"))
                {
                    if (st != null) Logo = Image.FromStream(st);
                }
            }
            catch { }
        }

        protected override void OnHandleCreated(EventArgs e)
        {
            base.OnHandleCreated(e);
            int pref = 2;
            int hr = 0;
            try { hr = DwmSetWindowAttribute(Handle, 33, ref pref, 4); } catch { hr = -1; }
            if (hr != 0)
            {
                fallbackRegion = true;
                UpdateFallbackRegion();
            }
        }

        protected void SetLogicalDpi(int dpi, int? left, int? top)
        {
            if (dpi <= 0) dpi = 96;
            float ns = dpi / 96f;
            if (ns <= 0.1f) ns = 1f;
            bool scaleChanged = Math.Abs(ns - S) > 0.001f;
            S = ns;
            if (scaleChanged) CreateFonts();
            int cw = (int)Math.Round(W * S);
            int ch = (int)Math.Round(H * S);
            if (left.HasValue && top.HasValue && IsHandleCreated)
            {
                SetWindowPos(Handle, IntPtr.Zero, left.Value, top.Value, cw, ch,
                    SWP_NOZORDER | SWP_NOACTIVATE);
            }
            else
            {
                ClientSize = new Size(cw, ch);
            }
            UpdateFallbackRegion();
            ApplyScale();
            Invalidate();
        }

        protected override void WndProc(ref Message m)
        {
            if (m.Msg == WM_DPICHANGED)
            {
                int newDpi = (int)(m.WParam.ToInt64() & 0xFFFF);
                if (newDpi <= 0) newDpi = EffectiveDpi();
                int? left = null;
                int? top = null;
                if (m.LParam != IntPtr.Zero)
                {
                    RECT rc = (RECT)Marshal.PtrToStructure(m.LParam, typeof(RECT));
                    left = rc.Left;
                    top = rc.Top;
                }
                SetLogicalDpi(newDpi, left, top);
                m.Result = IntPtr.Zero;
                return;
            }
            base.WndProc(ref m);
        }

        protected override void OnDpiChanged(DpiChangedEventArgs e)
        {
            base.OnDpiChanged(e);
            SetLogicalDpi(e.DeviceDpiNew, null, null);
        }

        protected override void OnLoad(EventArgs e)
        {
            base.OnLoad(e);
            S = EffectiveDpi() / 96f;
            if (S <= 0.1f) S = 1f;
            CreateFonts();
            ClientSize = new Size((int)Math.Round(W * S), (int)Math.Round(H * S));
            UpdateFallbackRegion();
            ApplyScale();
            Invalidate();
        }

        protected override void OnShown(EventArgs e)
        {
            base.OnShown(e);
            int dpi = EffectiveDpi();
            int cw = (int)Math.Round(W * (dpi / 96f));
            int ch = (int)Math.Round(H * (dpi / 96f));
            if (Math.Abs(dpi / 96f - S) > 0.001f)
            {
                SetLogicalDpi(dpi, null, null);
            }
            else if (ClientSize.Width != cw || ClientSize.Height != ch)
            {
                ClientSize = new Size(cw, ch);
                UpdateFallbackRegion();
                ApplyScale();
                Invalidate();
            }
        }

        protected virtual void ApplyScale() { }

        protected PointF ToLogical(Point p)
        {
            return new PointF(p.X / S, p.Y / S);
        }

        protected Rectangle ToPixels(RectangleF r)
        {
            return new Rectangle((int)Math.Round(r.X * S), (int)Math.Round(r.Y * S),
                (int)Math.Round(r.Width * S), (int)Math.Round(r.Height * S));
        }

        protected static GraphicsPath RoundRect(RectangleF r, float radius)
        {
            float d = Math.Min(radius * 2f, Math.Min(r.Width, r.Height));
            GraphicsPath p = new GraphicsPath();
            if (d <= 0.5f)
            {
                p.AddRectangle(r);
                return p;
            }
            p.AddArc(r.X, r.Y, d, d, 180f, 90f);
            p.AddArc(r.Right - d, r.Y, d, d, 270f, 90f);
            p.AddArc(r.Right - d, r.Bottom - d, d, d, 0f, 90f);
            p.AddArc(r.X, r.Bottom - d, d, d, 90f, 90f);
            p.CloseFigure();
            return p;
        }

        protected void FillRound(Graphics g, Color color, RectangleF r, float radius)
        {
            using (GraphicsPath p = RoundRect(r, radius))
            using (SolidBrush b = new SolidBrush(color))
                g.FillPath(b, p);
        }

        protected void StrokeRound(Graphics g, Color color, RectangleF r, float radius, float width)
        {
            using (GraphicsPath p = RoundRect(r, radius))
            using (Pen pen = new Pen(color, width))
                g.DrawPath(pen, p);
        }

        protected float MeasureTextWidth(Graphics g, string text, Font font)
        {
            GraphicsState st = g.Save();
            g.ResetTransform();
            float width;
            if (font.Bold)
            {
                using (StringFormat fmt = new StringFormat(StringFormat.GenericTypographic))
                {
                    fmt.FormatFlags |= StringFormatFlags.NoWrap;
                    width = g.MeasureString(text ?? "", font, new PointF(0, 0), fmt).Width;
                }
            }
            else
            {
                Size sz = TextRenderer.MeasureText(g, text ?? "", font, new Size(10000, 1000),
                    TextFormatFlags.NoPadding | TextFormatFlags.NoPrefix | TextFormatFlags.SingleLine);
                width = sz.Width;
            }
            g.Restore(st);
            return width / S;
        }

        protected void DrawText(Graphics g, string text, Font font, Color color, RectangleF r,
            StringAlignment hAlign, StringAlignment vAlign, bool wrap, bool ellipsisPath)
        {
            Rectangle pr = ToPixels(r);
            if (pr.Width < 1) pr.Width = 1;
            if (pr.Height < 1) pr.Height = 1;
            GraphicsState st = g.Save();
            g.ResetTransform();
            if (font.Bold && !wrap)
            {
                // GDI TextRenderer snaps CJK strokes unevenly at bold 17px (some glyphs
                // look noticeably lighter). GDI+ ClearType preserves outline weight.
                using (StringFormat fmt = new StringFormat(StringFormat.GenericTypographic))
                using (SolidBrush brush = new SolidBrush(color))
                {
                    fmt.FormatFlags |= StringFormatFlags.NoWrap | StringFormatFlags.NoClip;
                    fmt.Alignment = hAlign;
                    fmt.LineAlignment = vAlign;
                    fmt.Trimming = ellipsisPath ? StringTrimming.EllipsisPath : StringTrimming.EllipsisCharacter;
                    g.DrawString(text ?? "", font, brush, pr, fmt);
                }
            }
            else
            {
                TextFormatFlags flags = TextFormatFlags.NoPadding | TextFormatFlags.NoPrefix;
                if (wrap)
                {
                    flags |= TextFormatFlags.WordBreak;
                }
                else
                {
                    flags |= TextFormatFlags.SingleLine;
                    flags |= ellipsisPath ? TextFormatFlags.PathEllipsis : TextFormatFlags.EndEllipsis;
                }
                if (hAlign == StringAlignment.Center) flags |= TextFormatFlags.HorizontalCenter;
                else if (hAlign == StringAlignment.Far) flags |= TextFormatFlags.Right;
                if (vAlign == StringAlignment.Center && !wrap) flags |= TextFormatFlags.VerticalCenter;
                TextRenderer.DrawText(g, text ?? "", font, pr, color, flags);
            }
            g.Restore(st);
        }

        protected void DrawTextLeft(Graphics g, string text, Font font, Color color, RectangleF r, bool wrap)
        {
            DrawText(g, text, font, color, r, StringAlignment.Near, StringAlignment.Near, wrap, false);
        }

        protected void DrawTextCenter(Graphics g, string text, Font font, Color color, RectangleF r)
        {
            DrawText(g, text, font, color, r, StringAlignment.Center, StringAlignment.Center, false, false);
        }

        protected void DrawButton(Graphics g, RectangleF r, string text, bool primary, bool danger,
            bool hover, bool enabled)
        {
            Color fill, border, textColor;
            if (primary)
            {
                fill = danger ? T.Danger : T.Accent;
                if (hover && enabled) fill = danger ? T.DangerHover : T.AccentHover;
                border = fill;
                textColor = danger ? Color.White : T.AccentText;
            }
            else
            {
                fill = (hover && enabled) ? T.SurfaceHover : T.Elevated;
                border = (hover && enabled) ? T.BorderStrong : T.Border;
                textColor = T.Text;
            }
            if (!enabled)
            {
                fill = T.Surface;
                border = T.BorderSubtle;
                textColor = T.TextTertiary;
            }
            FillRound(g, fill, r, 9f);
            if (!primary)
            {
                using (GraphicsPath p = RoundRect(r, 9f))
                using (Pen pen = new Pen(border, 1f))
                    g.DrawPath(pen, p);
            }
            DrawTextCenter(g, text, fButton, textColor, r);
        }

        protected void DrawCheckboxRow(Graphics g, RectangleF row, bool checkedState, bool hover, string text)
        {
            RectangleF box = new RectangleF(row.X, row.Y + (row.Height - 18f) / 2f, 18f, 18f);
            Color fill = checkedState ? T.Accent : T.InputBg;
            Color stroke = checkedState ? T.Accent : (hover ? T.Accent : T.BorderStrong);
            FillRound(g, fill, box, 5f);
            using (GraphicsPath p = RoundRect(box, 5f))
            using (Pen pen = new Pen(stroke, 1.2f))
                g.DrawPath(pen, p);
            if (checkedState)
            {
                using (Pen check = new Pen(Color.White, 2f))
                {
                    check.StartCap = LineCap.Round;
                    check.EndCap = LineCap.Round;
                    check.LineJoin = LineJoin.Round;
                    g.DrawLines(check, new PointF[]
                    {
                        new PointF(box.X + 4.4f, box.Y + 9.2f),
                        new PointF(box.X + 7.7f, box.Y + 12.4f),
                        new PointF(box.X + 13.6f, box.Y + 5.8f)
                    });
                }
            }
            DrawText(g, text, fBody, T.Text,
                new RectangleF(row.X + 28f, row.Y, row.Width - 28f, row.Height),
                StringAlignment.Near, StringAlignment.Center, false, false);
        }

        protected void DrawProgressBar(Graphics g, RectangleF r, double pct)
        {
            FillRound(g, T.Track, r, r.Height / 2f);
            double p = Math.Max(0.0, Math.Min(100.0, pct));
            float w = (float)(r.Width * p / 100.0);
            if (w > 0.5f)
            {
                if (w < r.Height) w = r.Height;
                if (w > r.Width) w = r.Width;
                RectangleF fr = new RectangleF(r.X, r.Y, w, r.Height);
                using (GraphicsPath fp = RoundRect(fr, r.Height / 2f))
                using (LinearGradientBrush lb = new LinearGradientBrush(
                    new RectangleF(r.X, r.Y, Math.Max(r.Width, 1f), r.Height),
                    T.ProgressStart, T.ProgressEnd, LinearGradientMode.Horizontal))
                {
                    g.FillPath(lb, fp);
                }
            }
        }

        protected void DrawSuccessBadge(Graphics g, RectangleF r)
        {
            using (SolidBrush bg = new SolidBrush(T.SuccessBg)) g.FillEllipse(bg, r);
            RectangleF inner = RectangleF.Inflate(r, -5f, -5f);
            using (SolidBrush fg = new SolidBrush(T.Success)) g.FillEllipse(fg, inner);
            using (Pen check = new Pen(Color.White, 2.4f))
            {
                check.StartCap = LineCap.Round;
                check.EndCap = LineCap.Round;
                check.LineJoin = LineJoin.Round;
                float cx = r.X + r.Width / 2f;
                float cy = r.Y + r.Height / 2f;
                g.DrawLines(check, new PointF[]
                {
                    new PointF(cx - 7.5f, cy + 0.5f),
                    new PointF(cx - 2.0f, cy + 6.0f),
                    new PointF(cx + 8.5f, cy - 5.5f)
                });
            }
        }

        protected void DrawErrorBadge(Graphics g, RectangleF r)
        {
            using (SolidBrush bg = new SolidBrush(Color.FromArgb(253, 232, 230))) g.FillEllipse(bg, r);
            RectangleF inner = RectangleF.Inflate(r, -5f, -5f);
            using (SolidBrush fg = new SolidBrush(T.Danger)) g.FillEllipse(fg, inner);
            using (Pen pen = new Pen(Color.White, 2.4f))
            {
                pen.StartCap = LineCap.Round;
                pen.EndCap = LineCap.Round;
                float cx = r.X + r.Width / 2f;
                float cy = r.Y + r.Height / 2f;
                g.DrawLine(pen, cx, cy - 7f, cx, cy + 2f);
                g.DrawLine(pen, cx, cy + 7f, cx, cy + 7.3f);
            }
        }

        protected void DrawPathCard(Graphics g, RectangleF r, string label, string path)
        {
            FillRound(g, T.Surface, r, 10f);
            StrokeRound(g, T.BorderSubtle, r, 10f, 1f);
            if (!string.IsNullOrEmpty(label))
            {
                DrawText(g, label, fSmall, T.TextTertiary,
                    new RectangleF(r.X + 14f, r.Y + 7f, r.Width - 28f, 16f),
                    StringAlignment.Near, StringAlignment.Near, false, false);
                DrawText(g, path, fBody, T.Text,
                    new RectangleF(r.X + 14f, r.Y + 25f, r.Width - 28f, 20f),
                    StringAlignment.Near, StringAlignment.Near, false, true);
            }
            else
            {
                DrawText(g, path, fBody, T.TextSecondary,
                    new RectangleF(r.X + 14f, r.Y, r.Width - 28f, r.Height),
                    StringAlignment.Near, StringAlignment.Center, false, true);
            }
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.InterpolationMode = InterpolationMode.HighQualityBicubic;
            g.PixelOffsetMode = PixelOffsetMode.HighQuality;
            g.TextRenderingHint = TextRenderingHint.ClearTypeGridFit;
            g.Clear(T.Bg);
            g.ScaleTransform(S, S);
            PaintChrome(g);
            PaintContent(g);
        }

        private void PaintChrome(Graphics g)
        {
            if (Logo != null)
            {
                g.DrawImage(Logo, new RectangleF(28f, 18f, 44f, 44f));
            }
            float brandWidth = MeasureTextWidth(g, BuildInfo.AppName, fBrand);
            DrawText(g, BuildInfo.AppName, fBrand,
                T.Text, new RectangleF(84f, 14f, brandWidth + 4f, 24f),
                StringAlignment.Near, StringAlignment.Center, false, false);
            if (ShowTagline)
            {
                float taglineX = 84f + brandWidth + 12f;
                DrawText(g, "轻量、专注的划词与剪贴板翻译工具", fSmall, T.TextSecondary,
                    new RectangleF(taglineX, 14f, 540f - taglineX, 24f),
                    StringAlignment.Near, StringAlignment.Center, false, false);
            }
            DrawText(g, "Qingxin Translator  ·  v" + BuildInfo.Version, fSmall, T.TextTertiary,
                new RectangleF(84f, 39f, 360f, 18f),
                StringAlignment.Near, StringAlignment.Center, false, false);

            if (hoverId == "close")
                FillRound(g, T.CloseHover, closeRect, 8f);
            using (Pen pen = new Pen(T.TextSecondary, 1.6f))
            {
                pen.StartCap = LineCap.Round;
                pen.EndCap = LineCap.Round;
                float cx = closeRect.X + closeRect.Width / 2f;
                float cy = closeRect.Y + closeRect.Height / 2f;
                g.DrawLine(pen, cx - 5f, cy - 5f, cx + 5f, cy + 5f);
                g.DrawLine(pen, cx + 5f, cy - 5f, cx - 5f, cy + 5f);
            }
            using (Pen line = new Pen(T.BorderSubtle, 1f))
                g.DrawLine(line, 0f, 75.5f, W, 75.5f);
        }

        protected abstract void PaintContent(Graphics g);

        protected virtual string HitTestContent(PointF p)
        {
            return null;
        }

        protected virtual void OnClickContent(PointF p)
        {
        }

        protected virtual void OnEscapeKey()
        {
            if (!busy) Close();
        }

        protected virtual void OnEnterKey()
        {
        }

        protected override void OnMouseMove(MouseEventArgs e)
        {
            base.OnMouseMove(e);
            PointF p = ToLogical(e.Location);
            string h = null;
            if (closeRect.Contains(p)) h = "close";
            else h = HitTestContent(p);
            if (h != hoverId)
            {
                hoverId = h;
                Cursor = (h != null) ? Cursors.Hand : Cursors.Default;
                Invalidate();
            }
        }

        protected override void OnMouseLeave(EventArgs e)
        {
            base.OnMouseLeave(e);
            if (hoverId != null)
            {
                hoverId = null;
                Cursor = Cursors.Default;
                Invalidate();
            }
        }

        protected override void OnMouseDown(MouseEventArgs e)
        {
            base.OnMouseDown(e);
            if (e.Button != MouseButtons.Left) return;
            PointF p = ToLogical(e.Location);
            if (closeRect.Contains(p))
            {
                if (!busy) Close();
                return;
            }
            if (p.Y < 74f && p.X < 550f)
            {
                ReleaseCapture();
                SendMessage(Handle, 0xA1, (IntPtr)2, IntPtr.Zero);
                return;
            }
            OnClickContent(p);
        }

        protected override void OnKeyDown(KeyEventArgs e)
        {
            base.OnKeyDown(e);
            if (e.KeyCode == Keys.Escape)
            {
                OnEscapeKey();
                e.Handled = true;
            }
            else if (e.KeyCode == Keys.Enter)
            {
                OnEnterKey();
                e.Handled = true;
            }
        }

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            if (busy && e.CloseReason == CloseReason.UserClosing)
            {
                e.Cancel = true;
            }
            base.OnFormClosing(e);
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                try { if (Logo != null) Logo.Dispose(); } catch { }
                DisposeFonts();
            }
            base.Dispose(disposing);
        }
    }

    internal sealed class InstallerForm : QtForm
    {
        private enum UiState { Confirm, Installing, Done, Error }

        private readonly InstallerOptions options;
        private UiState state = UiState.Confirm;
        private TextBox pathBox;
        private bool chkDesktop;
        private bool chkStartup;
        private bool chkLaunch = true;
        private string inlineError = "";
        private string installDir = "";
        private string errorMessage = "";
        private string statusMessage = "正在准备安装…";
        private string stageMessage = "";
        private double progress;
        private int startTick;
        private bool workerDone;
        private volatile string workerError;
        private bool completionStampSet;
        private int completionStamp;
        private double progressTau = 4.2;
        private readonly System.Windows.Forms.Timer timer;
        private bool existingInstall;
        private Font pathBoxFont;
        private readonly List<Font> pathBoxFonts = new List<Font>();

        private readonly RectangleF inputRect = new RectangleF(32f, 116f, 436f, 40f);
        private readonly RectangleF browseRect = new RectangleF(480f, 116f, 88f, 40f);
        private readonly RectangleF rowDesktop = new RectangleF(32f, 170f, 238f, 30f);
        private readonly RectangleF rowStartup = new RectangleF(286f, 170f, 282f, 30f);
        private readonly RectangleF rowLaunch = new RectangleF(32f, 242f, 536f, 30f);
        private readonly RectangleF cancelRect = new RectangleF(362f, 306f, 88f, 36f);
        private readonly RectangleF primaryRect = new RectangleF(462f, 306f, 106f, 36f);
        private readonly RectangleF finishRect = new RectangleF(450f, 306f, 118f, 36f);
        private readonly RectangleF errorCloseRect = new RectangleF(462f, 306f, 106f, 36f);
        private readonly RectangleF progressBarRect = new RectangleF(32f, 164f, 536f, 10f);

        public int ExitCode;

        private static string ExistingInstallDir()
        {
            string existing = RegistryHelper.ReadInstallLocation();
            if (string.IsNullOrEmpty(existing) || !Directory.Exists(existing)) return null;
            return existing;
        }

        public InstallerForm(InstallerOptions opt)
            : base("青欣翻译 安装程序", opt != null ? opt.Theme : null, ExistingInstallDir() != null)
        {
            options = opt ?? new InstallerOptions();
            string existing = ExistingInstallDir();
            existingInstall = existing != null;
            string defaultDir;
            if (!string.IsNullOrEmpty(options.Dir)) defaultDir = options.Dir;
            else if (existingInstall) defaultDir = existing;
            else defaultDir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "Programs", "Qingxin Translator");
            installDir = defaultDir;

            pathBox = new TextBox();
            pathBox.BorderStyle = BorderStyle.None;
            pathBox.AutoSize = false;
            pathBox.TabStop = false;
            pathBox.BackColor = T.InputBg;
            pathBox.ForeColor = T.Text;
            pathBox.Text = defaultDir;
            pathBox.Enter += delegate { Invalidate(); };
            pathBox.Leave += delegate { Invalidate(); };
            pathBox.TextChanged += delegate
            {
                if (inlineError.Length > 0) { inlineError = ""; Invalidate(); }
            };
            Controls.Add(pathBox);

            timer = new System.Windows.Forms.Timer();
            timer.Interval = 30;
            timer.Tick += delegate { OnTimerTick(); };
            ApplyThemeToPathBox();
        }

        protected override void OnShown(EventArgs e)
        {
            base.OnShown(e);
            ActiveControl = null;
        }

        protected override void ApplyScale()
        {
            base.ApplyScale();
            if (pathBox != null)
            {
                Rectangle r = ToPixels(new RectangleF(inputRect.X + 12f, inputRect.Y + 10f,
                    inputRect.Width - 24f, 20f));
                pathBox.Bounds = r;
                ApplyThemeToPathBox();
            }
        }

        private void ApplyThemeToPathBox()
        {
            if (pathBox == null) return;
            float target = 9.75f * S;
            if (pathBoxFont == null || Math.Abs(pathBoxFont.Size - target) > 0.05f)
            {
                pathBoxFont = new Font(FontFamilyName, target, FontStyle.Regular, GraphicsUnit.Point);
                pathBoxFonts.Add(pathBoxFont);
                pathBox.Font = pathBoxFont;
            }
            pathBox.BackColor = T.InputBg;
            pathBox.ForeColor = T.Text;
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                for (int i = 0; i < pathBoxFonts.Count; i++)
                {
                    try { pathBoxFonts[i].Dispose(); } catch { }
                }
                pathBoxFonts.Clear();
            }
            base.Dispose(disposing);
        }

        protected override void OnFormClosed(FormClosedEventArgs e)
        {
            timer.Stop();
            timer.Dispose();
            base.OnFormClosed(e);
        }

        protected override void PaintContent(Graphics g)
        {
            if (state == UiState.Confirm) PaintConfirm(g);
            else if (state == UiState.Installing) PaintProgress(g);
            else if (state == UiState.Done) PaintDone(g);
            else PaintError(g);
        }

        private void PaintConfirm(Graphics g)
        {
            DrawTextLeft(g, "安装位置", fSmall, T.TextSecondary, new RectangleF(32f, 94f, 120f, 18f), false);
            if (inlineError.Length > 0)
            {
                DrawText(g, inlineError, fSmall, T.Danger, new RectangleF(200f, 94f, 368f, 18f),
                    StringAlignment.Far, StringAlignment.Near, false, false);
            }
            FillRound(g, T.InputBg, inputRect, 9f);
            using (GraphicsPath p = RoundRect(inputRect, 9f))
            using (Pen pen = new Pen(pathBox.Focused ? T.Accent : T.Border, pathBox.Focused ? 1.4f : 1f))
                g.DrawPath(pen, p);
            DrawButton(g, browseRect, "浏览…", false, false, hoverId == "browse", true);
            DrawCheckboxRow(g, rowDesktop, chkDesktop, hoverId == "chkDesktop", "创建桌面快捷方式");
            if (!existingInstall)
                DrawCheckboxRow(g, rowStartup, chkStartup, hoverId == "chkStartup", "开机后自动启动");

            RectangleF info = new RectangleF(32f, 218f, 536f, 48f);
            FillRound(g, T.Surface, info, 10f);
            StrokeRound(g, T.BorderSubtle, info, 10f, 1f);
            string infoText = existingInstall
                ? "检测到已安装的青欣翻译，将在原位置覆盖升级，并保留现有配置、历史记录和开机自启动设置。"
                : "安装完成后可在设置中填写 API Key，即可开始翻译。";
            DrawText(g, infoText, fSmall, T.TextSecondary,
                new RectangleF(info.X + 14f, info.Y, info.Width - 28f, info.Height),
                StringAlignment.Near, StringAlignment.Center, false, true);

            DrawButton(g, cancelRect, "取消", false, false, hoverId == "cancel", true);
            DrawButton(g, primaryRect, "开始安装", true, false, hoverId == "primary", true);
        }

        private void PaintProgress(Graphics g)
        {
            DrawTextLeft(g, "正在安装青欣翻译", fTitle, T.Text, new RectangleF(32f, 96f, 536f, 30f), false);
            DrawTextLeft(g, "请稍候，正在将青欣翻译安装到您的电脑", fBody, T.TextSecondary,
                new RectangleF(32f, 132f, 536f, 20f), false);
            DrawProgressBar(g, progressBarRect, progress);
            DrawTextLeft(g, stageMessage, fSmall, T.TextTertiary,
                new RectangleF(32f, 184f, 430f, 18f), false);
            string pct = ((int)Math.Round(progress)).ToString() + "%";
            DrawText(g, pct, fPercent, T.TextTertiary, new RectangleF(468f, 184f, 100f, 18f),
                StringAlignment.Far, StringAlignment.Near, false, false);

            RectangleF card = new RectangleF(32f, 218f, 536f, 54f);
            FillRound(g, T.Surface, card, 10f);
            StrokeRound(g, T.BorderSubtle, card, 10f, 1f);
            DrawText(g, "安装位置", fSmall, T.TextTertiary,
                new RectangleF(card.X + 14f, card.Y + 8f, card.Width - 28f, 16f),
                StringAlignment.Near, StringAlignment.Near, false, false);
            DrawText(g, installDir, fBody, T.Text,
                new RectangleF(card.X + 14f, card.Y + 26f, card.Width - 28f, 20f),
                StringAlignment.Near, StringAlignment.Near, false, true);
            DrawText(g, "安装期间请勿关闭本窗口", fSmall, T.TextTertiary,
                new RectangleF(32f, 306f, 536f, 36f),
                StringAlignment.Near, StringAlignment.Center, false, false);
        }

        private void PaintDone(Graphics g)
        {
            DrawSuccessBadge(g, new RectangleF(32f, 96f, 52f, 52f));
            DrawText(g, "安装完成", fTitle, T.Text, new RectangleF(100f, 96f, 460f, 30f),
                StringAlignment.Near, StringAlignment.Near, false, false);
            DrawTextLeft(g, "青欣翻译已成功安装到您的电脑。", fBody, T.TextSecondary,
                new RectangleF(100f, 132f, 460f, 20f), false);
            DrawPathCard(g, new RectangleF(32f, 170f, 536f, 54f), "安装位置", installDir);
            DrawCheckboxRow(g, rowLaunch, chkLaunch, hoverId == "chkLaunch", "立即运行青欣翻译");
            DrawButton(g, finishRect, "完成", true, false, hoverId == "finish", true);
        }

        private void PaintError(Graphics g)
        {
            DrawErrorBadge(g, new RectangleF(32f, 96f, 48f, 48f));
            DrawText(g, "安装失败", fTitle, T.Text, new RectangleF(96f, 97f, 460f, 30f),
                StringAlignment.Near, StringAlignment.Near, false, false);
            DrawText(g, errorMessage, fBody, T.TextSecondary,
                new RectangleF(32f, 164f, 536f, 120f),
                StringAlignment.Near, StringAlignment.Near, true, false);
            DrawButton(g, errorCloseRect, "关闭", true, false, hoverId == "closeError", true);
        }

        protected override string HitTestContent(PointF p)
        {
            if (state == UiState.Confirm)
            {
                if (browseRect.Contains(p)) return "browse";
                if (rowDesktop.Contains(p)) return "chkDesktop";
                if (!existingInstall && rowStartup.Contains(p)) return "chkStartup";
                if (cancelRect.Contains(p)) return "cancel";
                if (primaryRect.Contains(p)) return "primary";
            }
            else if (state == UiState.Done)
            {
                if (rowLaunch.Contains(p)) return "chkLaunch";
                if (finishRect.Contains(p)) return "finish";
            }
            else if (state == UiState.Error)
            {
                if (errorCloseRect.Contains(p)) return "closeError";
            }
            return null;
        }

        protected override void OnClickContent(PointF p)
        {
            if (state == UiState.Confirm)
            {
                if (browseRect.Contains(p))
                {
                    BrowseFolder();
                    return;
                }
                if (rowDesktop.Contains(p)) { chkDesktop = !chkDesktop; Invalidate(); return; }
                if (!existingInstall && rowStartup.Contains(p)) { chkStartup = !chkStartup; Invalidate(); return; }
                if (cancelRect.Contains(p)) { Close(); return; }
                if (primaryRect.Contains(p)) { StartInstall(); return; }
            }
            else if (state == UiState.Done)
            {
                if (rowLaunch.Contains(p)) { chkLaunch = !chkLaunch; Invalidate(); return; }
                if (finishRect.Contains(p)) { Finish(); return; }
            }
            else if (state == UiState.Error)
            {
                if (errorCloseRect.Contains(p)) { Close(); return; }
            }
        }

        protected override void OnEnterKey()
        {
            if (state == UiState.Confirm) StartInstall();
            else if (state == UiState.Done) Finish();
            else if (state == UiState.Error) Close();
        }

        protected override void OnEscapeKey()
        {
            if (busy) return;
            if (state == UiState.Error) Close();
            else if (state == UiState.Confirm || state == UiState.Done) Close();
        }

        private void BrowseFolder()
        {
            using (FolderBrowserDialog dlg = new FolderBrowserDialog())
            {
                dlg.Description = "选择青欣翻译的安装位置";
                dlg.ShowNewFolderButton = true;
                string cur = pathBox.Text.Trim();
                if (cur.Length > 0 && Directory.Exists(cur)) dlg.SelectedPath = cur;
                if (dlg.ShowDialog(this) == DialogResult.OK)
                {
                    pathBox.Text = dlg.SelectedPath;
                }
            }
        }

        private void StartInstall()
        {
            if (state != UiState.Confirm) return;
            string raw = pathBox.Text.Trim().Trim('"');
            if (raw.Length == 0)
            {
                inlineError = "请输入安装位置";
                Invalidate();
                return;
            }
            string full;
            try
            {
                full = Path.GetFullPath(Environment.ExpandEnvironmentVariables(raw));
            }
            catch
            {
                inlineError = "安装路径无效";
                Invalidate();
                return;
            }
            if (!Path.IsPathRooted(full) || string.Equals(full.TrimEnd('\\', '/'), Path.GetPathRoot(full).TrimEnd('\\', '/'),
                StringComparison.OrdinalIgnoreCase))
            {
                inlineError = "请选择有效的文件夹";
                Invalidate();
                return;
            }
            inlineError = "";
            installDir = full.TrimEnd('\\', '/');
            if (!string.Equals(pathBox.Text, installDir, StringComparison.Ordinal))
                pathBox.Text = installDir;

            string tasks = "";
            if (chkDesktop) tasks = "desktopicon";
            if (!existingInstall && chkStartup) tasks += (tasks.Length > 0 ? "," : "") + "startupicon";

            state = UiState.Installing;
            busy = true;
            pathBox.Visible = false;
            hoverId = null;
            Cursor = Cursors.Default;
            progress = 0.0;
            progressTau = 4.2;
            stageMessage = "正在准备安装文件…";
            statusMessage = "正在准备安装…";
            startTick = Environment.TickCount;
            workerDone = false;
            workerError = null;
            completionStampSet = false;
            timer.Start();
            InstallRequest req = new InstallRequest();
            req.Dir = installDir;
            req.Tasks = tasks;
            Thread t = new Thread(new ParameterizedThreadStart(InstallWorker));
            t.IsBackground = true;
            t.Start(req);
            Invalidate();
        }

        private sealed class InstallRequest
        {
            public string Dir;
            public string Tasks;
        }

        private void InstallWorker(object stateObj)
        {
            InstallRequest req = (InstallRequest)stateObj;
            string tempDir = null;
            try
            {
                string payload = Payload.Extract(out tempDir);
                string log = Path.Combine(tempDir, "install.log");
                string args = "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SP- /NOCANCEL" +
                    " /LOG=\"" + log + "\"" +
                    " /DIR=\"" + req.Dir + "\"" +
                    " /TASKS=\"" + req.Tasks + "\"";
                int code = Payload.Run(payload, tempDir, args);
                if (code != 0)
                    throw new Exception("安装程序返回错误码 " + code + "，请关闭正在运行的程序后重试。");
                RegistryHelper.FixUninstallStrings(req.Dir);
                workerError = null;
            }
            catch (Exception ex)
            {
                workerError = ex.Message;
            }
            finally
            {
                Payload.Cleanup(tempDir);
                workerDone = true;
            }
        }

        private void OnTimerTick()
        {
            if (state != UiState.Installing)
            {
                timer.Stop();
                return;
            }
            if (workerDone)
            {
                if (!completionStampSet)
                {
                    completionStampSet = true;
                    completionStamp = Environment.TickCount;
                    progress = 100.0;
                    stageMessage = "安装完成";
                }
                if (unchecked(Environment.TickCount - completionStamp) >= 320)
                {
                    timer.Stop();
                    busy = false;
                    if (workerError != null)
                    {
                        errorMessage = workerError;
                        state = UiState.Error;
                    }
                    else
                    {
                        state = UiState.Done;
                    }
                }
                Invalidate();
                return;
            }
            double elapsed = unchecked(Environment.TickCount - startTick) / 1000.0;
            if (elapsed < 0) elapsed = 0;
            double target = 92.0 * (1.0 - Math.Exp(-elapsed / progressTau));
            if (target > progress) progress += (target - progress) * 0.22;
            if (progress < 1.0 && elapsed > 0.15) progress = 1.0;
            if (progress > 92.0) progress = 92.0;
            if (progress < 28.0) stageMessage = "正在准备安装文件…";
            else if (progress < 68.0) stageMessage = "正在复制程序文件…";
            else if (progress < 86.0) stageMessage = "正在创建快捷方式与卸载信息…";
            else stageMessage = "正在完成安装…";
            Invalidate();
        }

        private void Finish()
        {
            if (chkLaunch)
            {
                try
                {
                    string exe = Path.Combine(installDir, BuildInfo.ExeName);
                    if (File.Exists(exe))
                    {
                        ProcessStartInfo psi = new ProcessStartInfo(exe);
                        psi.UseShellExecute = true;
                        psi.WorkingDirectory = installDir;
                        Process.Start(psi);
                    }
                }
                catch { }
            }
            ExitCode = 0;
            Close();
        }
    }

    internal sealed class UninstallerForm : QtForm
    {
        private enum UiState { Confirm, Uninstalling, Done, Error }

        private readonly string appDir;
        private UiState state = UiState.Confirm;
        private bool chkDeleteData;
        private bool dataDeleted;
        private string statusMessage = "";
        private string stageMessage = "";
        private string errorMessage = "";
        private double progress;
        private int startTick;
        private bool workerDone;
        private volatile string workerError;
        private bool completionStampSet;
        private int completionStamp;
        private readonly System.Windows.Forms.Timer timer;
        public int ExitCode;

        private readonly RectangleF rowDelete = new RectangleF(32f, 252f, 536f, 30f);
        private readonly RectangleF cancelRect = new RectangleF(340f, 306f, 88f, 36f);
        private readonly RectangleF uninstallRect = new RectangleF(440f, 306f, 128f, 36f);
        private readonly RectangleF finishRect = new RectangleF(450f, 306f, 118f, 36f);
        private readonly RectangleF progressBarRect = new RectangleF(32f, 164f, 536f, 10f);

        protected override bool ShowTagline { get { return false; } }

        public UninstallerForm(string installedDir, string themeOverride)
            : base("卸载青欣翻译", themeOverride, true)
        {
            appDir = string.IsNullOrEmpty(installedDir) ? "" : installedDir.TrimEnd('\\', '/');
            timer = new System.Windows.Forms.Timer();
            timer.Interval = 30;
            timer.Tick += delegate { OnTimerTick(); };
        }

        protected override void OnFormClosed(FormClosedEventArgs e)
        {
            timer.Stop();
            timer.Dispose();
            UninstallEntry.ScheduleSelfDelete();
            base.OnFormClosed(e);
        }

        protected override void PaintContent(Graphics g)
        {
            if (state == UiState.Confirm) PaintConfirm(g);
            else if (state == UiState.Uninstalling) PaintProgress(g);
            else if (state == UiState.Done) PaintDone(g);
            else PaintError(g);
        }

        private void PaintConfirm(Graphics g)
        {
            DrawTextLeft(g, "卸载青欣翻译", fTitle, T.Text, new RectangleF(32f, 86f, 536f, 30f), false);
            DrawTextLeft(g, "确定要从您的电脑中移除此应用吗？", fBody, T.TextSecondary,
                new RectangleF(32f, 120f, 536f, 20f), false);

            DrawPathCard(g, new RectangleF(32f, 150f, 536f, 54f), "当前安装位置", appDir);

            string item1 = "将移除程序文件、开始菜单与桌面快捷方式";
            string item2 = "将移除开机自动启动项（如已开启）";
            float w1 = MeasureTextWidth(g, item1, fBody);
            float dot2X = 50f + w1 + 14f;
            float text2X = dot2X + 16f;
            using (SolidBrush dot = new SolidBrush(T.Accent))
            {
                g.FillEllipse(dot, 34f, 223f, 5f, 5f);
                g.FillEllipse(dot, dot2X, 223f, 5f, 5f);
            }
            DrawTextLeft(g, item1, fBody, T.Text,
                new RectangleF(50f, 216f, w1 + 4f, 20f), false);
            DrawTextLeft(g, item2, fBody, T.Text,
                new RectangleF(text2X, 216f, 540f - text2X, 20f), false);

            DrawCheckboxRow(g, rowDelete, chkDeleteData, hoverId == "chkDelete", "同时删除我的配置和历史记录");
            DrawTextLeft(g, "不勾选将保留配置、历史记录与登录凭证，重新安装后可继续使用。", fSmall, T.TextTertiary,
                new RectangleF(60f, 284f, 508f, 16f), false);

            DrawButton(g, cancelRect, "取消", false, false, hoverId == "cancel", true);
            DrawButton(g, uninstallRect, "卸载", true, true, hoverId == "uninstall", true);
        }

        private void PaintProgress(Graphics g)
        {
            DrawTextLeft(g, "正在卸载青欣翻译", fTitle, T.Text, new RectangleF(32f, 96f, 536f, 30f), false);
            DrawTextLeft(g, "请稍候，正在移除青欣翻译的程序文件与快捷方式", fBody, T.TextSecondary,
                new RectangleF(32f, 132f, 536f, 20f), false);
            DrawProgressBar(g, progressBarRect, progress);
            DrawTextLeft(g, stageMessage, fSmall, T.TextTertiary,
                new RectangleF(32f, 184f, 430f, 18f), false);
            DrawText(g, ((int)Math.Round(progress)).ToString() + "%", fPercent, T.TextTertiary,
                new RectangleF(468f, 184f, 100f, 18f), StringAlignment.Far, StringAlignment.Near, false, false);
            DrawPathCard(g, new RectangleF(32f, 218f, 536f, 54f), "安装位置", appDir);
            DrawText(g, "卸载期间请勿关闭本窗口", fSmall, T.TextTertiary,
                new RectangleF(32f, 306f, 536f, 36f),
                StringAlignment.Near, StringAlignment.Center, false, false);
        }

        private void PaintDone(Graphics g)
        {
            DrawSuccessBadge(g, new RectangleF(32f, 96f, 52f, 52f));
            DrawText(g, "卸载完成", fTitle, T.Text, new RectangleF(100f, 96f, 460f, 30f),
                StringAlignment.Near, StringAlignment.Near, false, false);
            DrawTextLeft(g, "青欣翻译已从您的电脑中移除。", fBody, T.TextSecondary,
                new RectangleF(100f, 132f, 460f, 20f), false);
            DrawPathCard(g, new RectangleF(32f, 170f, 536f, 54f), "原安装位置", appDir);
            string dataLine = dataDeleted
                ? "您的配置与历史记录已一并删除。"
                : "已保留您的配置与历史记录，重新安装后可继续使用。";
            DrawTextLeft(g, dataLine, fSmall, T.TextTertiary,
                new RectangleF(32f, 242f, 536f, 18f), false);
            DrawButton(g, finishRect, "完成", true, false, hoverId == "finish", true);
        }

        private void PaintError(Graphics g)
        {
            DrawErrorBadge(g, new RectangleF(32f, 96f, 48f, 48f));
            DrawText(g, "卸载失败", fTitle, T.Text, new RectangleF(96f, 97f, 460f, 30f),
                StringAlignment.Near, StringAlignment.Near, false, false);
            DrawText(g, errorMessage, fBody, T.TextSecondary,
                new RectangleF(32f, 164f, 536f, 120f),
                StringAlignment.Near, StringAlignment.Near, true, false);
            DrawButton(g, finishRect, "关闭", true, false, hoverId == "finish", true);
        }

        protected override string HitTestContent(PointF p)
        {
            if (state == UiState.Confirm)
            {
                if (rowDelete.Contains(p)) return "chkDelete";
                if (cancelRect.Contains(p)) return "cancel";
                if (uninstallRect.Contains(p)) return "uninstall";
            }
            else if (state == UiState.Done || state == UiState.Error)
            {
                if (finishRect.Contains(p)) return "finish";
            }
            return null;
        }

        protected override void OnClickContent(PointF p)
        {
            if (state == UiState.Confirm)
            {
                if (rowDelete.Contains(p)) { chkDeleteData = !chkDeleteData; Invalidate(); return; }
                if (cancelRect.Contains(p)) { Close(); return; }
                if (uninstallRect.Contains(p)) { StartUninstall(); return; }
            }
            else if (state == UiState.Done || state == UiState.Error)
            {
                if (finishRect.Contains(p)) { Close(); return; }
            }
        }

        protected override void OnEnterKey()
        {
            if (state == UiState.Confirm) StartUninstall();
            else if (state == UiState.Done || state == UiState.Error) Close();
        }

        protected override void OnEscapeKey()
        {
            if (busy) return;
            if (state == UiState.Confirm || state == UiState.Done || state == UiState.Error) Close();
        }

        private void StartUninstall()
        {
            if (state != UiState.Confirm) return;
            state = UiState.Uninstalling;
            busy = true;
            hoverId = null;
            Cursor = Cursors.Default;
            progress = 0.0;
            stageMessage = "正在关闭青欣翻译…";
            startTick = Environment.TickCount;
            workerDone = false;
            workerError = null;
            completionStampSet = false;
            timer.Start();
            bool deleteData = chkDeleteData;
            Thread t = new Thread(delegate ()
            {
                string err;
                int code = UninstallWorker.Run(appDir, deleteData, out err);
                dataDeleted = deleteData && code == 0;
                workerError = (code == 0) ? null : (err ?? "卸载失败");
                workerDone = true;
            });
            t.IsBackground = true;
            t.Start();
            Invalidate();
        }

        private void OnTimerTick()
        {
            if (state != UiState.Uninstalling)
            {
                timer.Stop();
                return;
            }
            if (workerDone)
            {
                if (!completionStampSet)
                {
                    completionStampSet = true;
                    completionStamp = Environment.TickCount;
                    progress = 100.0;
                    stageMessage = "卸载完成";
                }
                if (unchecked(Environment.TickCount - completionStamp) >= 320)
                {
                    timer.Stop();
                    busy = false;
                    if (workerError != null)
                    {
                        errorMessage = workerError;
                        state = UiState.Error;
                    }
                    else
                    {
                        state = UiState.Done;
                    }
                }
                Invalidate();
                return;
            }
            double elapsed = unchecked(Environment.TickCount - startTick) / 1000.0;
            if (elapsed < 0) elapsed = 0;
            double target = 90.0 * (1.0 - Math.Exp(-elapsed / 1.8));
            if (target > progress) progress += (target - progress) * 0.24;
            if (progress < 1.0 && elapsed > 0.12) progress = 1.0;
            if (progress > 90.0) progress = 90.0;
            if (progress < 20.0) stageMessage = "正在关闭相关进程…";
            else if (progress < 55.0) stageMessage = "正在移除程序文件…";
            else if (progress < 82.0) stageMessage = "正在清理快捷方式与注册表…";
            else stageMessage = "正在完成卸载…";
            Invalidate();
        }
    }

    internal static class Program
    {
        private static void LogFatal(Exception ex)
        {
            try
            {
                string path = Path.Combine(Path.GetTempPath(), "QingxinSetup_error.log");
                File.AppendAllText(path, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + "\r\n" + ex + "\r\n\r\n");
            }
            catch { }
        }

        [STAThread]
        private static int Main(string[] args)
        {
            try
            {
                Application.ThreadException += delegate (object s, ThreadExceptionEventArgs e) { LogFatal(e.Exception); };
                AppDomain.CurrentDomain.UnhandledException += delegate (object s, UnhandledExceptionEventArgs e)
                {
                    LogFatal(e.ExceptionObject as Exception);
                };
                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
#if UNINSTALL_MODE
                return UninstallEntry.Run(args);
#else
                return SetupEntry.Run(args);
#endif
            }
            catch (Exception ex)
            {
                LogFatal(ex);
                return 1;
            }
        }
    }
}
