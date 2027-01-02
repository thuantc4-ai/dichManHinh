using System;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Text;
using System.Threading;
using System.Windows.Forms;

namespace DichManHinhLauncher
{
    internal sealed class SubStream : Stream
    {
        private readonly Stream _baseStream;
        private readonly long _offset;
        private readonly long _length;
        private long _position;

        public SubStream(Stream baseStream, long offset, long length)
        {
            _baseStream = baseStream;
            _offset = offset;
            _length = length;
            _position = 0;
            _baseStream.Seek(_offset, SeekOrigin.Begin);
        }

        public override bool CanRead { get { return true; } }
        public override bool CanSeek { get { return true; } }
        public override bool CanWrite { get { return false; } }
        public override long Length { get { return _length; } }

        public override long Position
        {
            get { return _position; }
            set { Seek(value, SeekOrigin.Begin); }
        }

        public override int Read(byte[] buffer, int offset, int count)
        {
            long remaining = _length - _position;
            if (remaining <= 0) return 0;
            if (count > remaining) count = (int)remaining;
            if (_baseStream.Position != _offset + _position)
                _baseStream.Seek(_offset + _position, SeekOrigin.Begin);
            int read = _baseStream.Read(buffer, offset, count);
            _position += read;
            return read;
        }

        public override long Seek(long offset, SeekOrigin origin)
        {
            long next;
            if (origin == SeekOrigin.Begin) next = offset;
            else if (origin == SeekOrigin.Current) next = _position + offset;
            else next = _length + offset;
            if (next < 0) next = 0;
            if (next > _length) next = _length;
            _position = next;
            _baseStream.Seek(_offset + _position, SeekOrigin.Begin);
            return _position;
        }

        public override void Flush() { }
        public override void SetLength(long value) { throw new NotSupportedException(); }
        public override void Write(byte[] buffer, int offset, int count) { throw new NotSupportedException(); }
    }

    internal static class Program
    {
        private const int FooterSize = 48;
        private static readonly byte[] Magic = Encoding.ASCII.GetBytes("DMH_FAST_RT_V1\0\0");

        [STAThread]
        private static int Main(string[] args)
        {
            try
            {
                string selfPath = Path.GetFullPath(Assembly.GetExecutingAssembly().Location);
                string buildId;
                long payloadOffset;
                long payloadLength;

                if (!ReadFooter(selfPath, out buildId, out payloadOffset, out payloadLength))
                {
                    MessageBox.Show(
                        "File ứng dụng bị lỗi hoặc thiếu dữ liệu chạy.",
                        "Dịch Màn Hình",
                        MessageBoxButtons.OK,
                        MessageBoxIcon.Error);
                    return 1;
                }

                string customRoot = Environment.GetEnvironmentVariable("DICHMANHINH_RUNTIME_ROOT");
                string runtimeRoot = !string.IsNullOrEmpty(customRoot)
                    ? customRoot
                    : Path.Combine(
                        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                        "DichManHinh",
                        "runtime");
                string targetDir = Path.Combine(runtimeRoot, buildId);
                string targetExe = Path.Combine(targetDir, "DichManHinh.exe");
                string readyFile = Path.Combine(targetDir, ".ready");

                bool extractOnly = false;
                var forwardArgs = new StringBuilder();
                foreach (string a in args)
                {
                    if (string.Equals(a, "--extract-only", StringComparison.OrdinalIgnoreCase))
                    {
                        extractOnly = true;
                        continue;
                    }
                    if (forwardArgs.Length > 0) forwardArgs.Append(' ');
                    forwardArgs.Append(QuoteArg(a));
                }

                if (!File.Exists(readyFile) || !File.Exists(targetExe))
                {
                    Directory.CreateDirectory(runtimeRoot);
                    using (var mutex = new Mutex(false, "Local\\DichManHinh_Extract_" + buildId))
                    {
                        bool locked = false;
                        try
                        {
                            try { locked = mutex.WaitOne(60000); }
                            catch (AbandonedMutexException) { locked = true; }

                            if (!File.Exists(readyFile) || !File.Exists(targetExe))
                            {
                                ExtractPayload(selfPath, payloadOffset, payloadLength, runtimeRoot, targetDir, readyFile);
                                CleanupOldRuntimes(runtimeRoot, buildId);
                            }
                        }
                        finally
                        {
                            if (locked)
                            {
                                try { mutex.ReleaseMutex(); } catch { }
                            }
                        }
                    }
                }

                SaveLauncherPathIfPermanent(targetDir, selfPath);

                if (extractOnly)
                    return 0;

                var psi = new ProcessStartInfo
                {
                    FileName = targetExe,
                    Arguments = forwardArgs.ToString(),
                    WorkingDirectory = targetDir,
                    UseShellExecute = false
                };
                psi.EnvironmentVariables["DICHMANHINH_LAUNCHER_EXE"] = selfPath;
                Process.Start(psi);
                return 0;
            }
            catch (Exception ex)
            {
                bool quiet = false;
                if (args != null)
                {
                    foreach (string a in args)
                    {
                        if (string.Equals(a, "--extract-only", StringComparison.OrdinalIgnoreCase))
                            quiet = true;
                    }
                }
                if (quiet)
                {
                    Console.Error.WriteLine(ex.ToString());
                }
                else
                {
                    MessageBox.Show(
                        "Không thể khởi chạy Dịch Màn Hình:\n" + ex.Message,
                        "Dịch Màn Hình",
                        MessageBoxButtons.OK,
                        MessageBoxIcon.Error);
                }
                return 1;
            }
        }

        private static bool ReadFooter(string selfPath, out string buildId, out long offset, out long length)
        {
            buildId = null;
            offset = 0;
            length = 0;

            using (var fs = new FileStream(selfPath, FileMode.Open, FileAccess.Read, FileShare.Read))
            {
                if (fs.Length < FooterSize) return false;
                fs.Seek(-FooterSize, SeekOrigin.End);
                byte[] footer = new byte[FooterSize];
                int read = fs.Read(footer, 0, FooterSize);
                if (read != FooterSize) return false;

                for (int i = 0; i < 16; i++)
                {
                    if (footer[32 + i] != Magic[i]) return false;
                }

                buildId = Encoding.ASCII.GetString(footer, 0, 16).Trim('\0', ' ');
                offset = BitConverter.ToInt64(footer, 16);
                length = BitConverter.ToInt64(footer, 24);
                return !string.IsNullOrEmpty(buildId)
                    && offset > 0
                    && length > 0
                    && (offset + length + FooterSize) <= fs.Length;
            }
        }

        private static void ExtractPayload(
            string selfPath,
            long payloadOffset,
            long payloadLength,
            string runtimeRoot,
            string targetDir,
            string readyFile)
        {
            string tempDir = Path.Combine(
                runtimeRoot,
                ".tmp_" + Process.GetCurrentProcess().Id + "_" + Guid.NewGuid().ToString("N").Substring(0, 8));
            Directory.CreateDirectory(tempDir);

            try
            {
                using (var fs = new FileStream(selfPath, FileMode.Open, FileAccess.Read, FileShare.Read, 131072))
                using (var sub = new SubStream(fs, payloadOffset, payloadLength))
                using (var archive = new ZipArchive(sub, ZipArchiveMode.Read, false))
                {
                    string fullTempRoot = Path.GetFullPath(tempDir);
                    if (!fullTempRoot.EndsWith(Path.DirectorySeparatorChar.ToString()))
                        fullTempRoot += Path.DirectorySeparatorChar;

                    byte[] copyBuf = new byte[131072];
                    foreach (ZipArchiveEntry entry in archive.Entries)
                    {
                        string rel = entry.FullName.Replace('/', Path.DirectorySeparatorChar);
                        string destPath = Path.GetFullPath(Path.Combine(tempDir, rel));
                        if (!destPath.StartsWith(fullTempRoot, StringComparison.OrdinalIgnoreCase))
                            continue;

                        if (string.IsNullOrEmpty(entry.Name))
                        {
                            Directory.CreateDirectory(destPath);
                            continue;
                        }

                        string parent = Path.GetDirectoryName(destPath);
                        if (!string.IsNullOrEmpty(parent))
                            Directory.CreateDirectory(parent);

                        using (Stream src = entry.Open())
                        using (var dst = new FileStream(destPath, FileMode.Create, FileAccess.Write, FileShare.None, 131072))
                        {
                            int n;
                            while ((n = src.Read(copyBuf, 0, copyBuf.Length)) > 0)
                                dst.Write(copyBuf, 0, n);
                        }
                    }
                }

                if (Directory.Exists(targetDir))
                {
                    try { Directory.Delete(targetDir, true); } catch { }
                }
                Directory.Move(tempDir, targetDir);
                File.WriteAllText(readyFile, "ok", Encoding.UTF8);
            }
            catch
            {
                try
                {
                    if (Directory.Exists(tempDir))
                        Directory.Delete(tempDir, true);
                }
                catch { }
                throw;
            }
        }

        private static void CleanupOldRuntimes(string runtimeRoot, string keepBuildId)
        {
            try
            {
                foreach (string dir in Directory.GetDirectories(runtimeRoot))
                {
                    string name = Path.GetFileName(dir);
                    if (string.Equals(name, keepBuildId, StringComparison.OrdinalIgnoreCase))
                        continue;
                    try { Directory.Delete(dir, true); } catch { }
                }
            }
            catch { }
        }

        private static void SaveLauncherPathIfPermanent(string targetDir, string selfPath)
        {
            try
            {
                string tempRoot = Path.GetFullPath(Path.GetTempPath()).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
                if (selfPath.StartsWith(tempRoot, StringComparison.OrdinalIgnoreCase))
                    return;
                File.WriteAllText(Path.Combine(targetDir, "launcher_path.txt"), selfPath, Encoding.UTF8);
            }
            catch { }
        }

        private static string QuoteArg(string arg)
        {
            if (string.IsNullOrEmpty(arg)) return "\"\"";
            if (arg.IndexOfAny(new[] { ' ', '\t', '"' }) < 0) return arg;
            return "\"" + arg.Replace("\"", "\\\"") + "\"";
        }
    }
}
