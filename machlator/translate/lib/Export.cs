// The shader translator (dm/gfx/tools/dmsh_xlate/Program.cs, unchanged) as a native library: the same work as the program's command line, called in the process that needs it.
using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

// Console.Error while the library is used: each thread's own text, as several shaders are translated at once
sealed class ThreadErrors : TextWriter
{
    [ThreadStatic] public static StringWriter Current;
    readonly TextWriter _other;
    public ThreadErrors(TextWriter other) => _other = other;
    public override Encoding Encoding => Encoding.UTF8;
    TextWriter To => Current ?? _other;
    public override void Write(char value) => To.Write(value);
    public override void Write(string value) => To.Write(value);
    public override void Write(char[] buffer, int index, int count) => To.Write(buffer, index, count);
    public override void WriteLine(string value) => To.WriteLine(value);
}

static partial class SwshXlate
{
    [ThreadStatic] static byte[] s_errors;
    static readonly object s_consoleLock = new();
    static bool s_console;

    // dmsh_xlate <jobs.json> <output folder>: the program's exit code, 100 for an exception it did not catch itself. From any number of threads, each with files of its own
    [UnmanagedCallersOnly(EntryPoint = "nx_xlate")]
    public static int NxXlate(IntPtr jobs, IntPtr output)
    {
        lock (s_consoleLock)
            if (!s_console) { Console.SetError(new ThreadErrors(Console.Error)); s_console = true; }
        var errors = new StringWriter();
        try
        {
            ThreadErrors.Current = errors;
            return Main(new[] { Marshal.PtrToStringUTF8(jobs), Marshal.PtrToStringUTF8(output) });
        }
        catch (Exception e) { errors.WriteLine($"[RED] nx_xlate: {e.GetType().Name}: {e.Message}"); return 100; }
        finally { ThreadErrors.Current = null; s_errors = Encoding.UTF8.GetBytes(errors.ToString()); }
    }

    // What this thread's last call wrote to its error stream, cut to the buffer; its whole length
    [UnmanagedCallersOnly(EntryPoint = "nx_xlate_last_errors")]
    public static unsafe int NxLastErrors(byte* buffer, int size)
    {
        s_errors ??= Array.Empty<byte>();
        int n = Math.Min(s_errors.Length, size - 1);
        if (n < 0) return s_errors.Length;
        s_errors.AsSpan(0, n).CopyTo(new Span<byte>(buffer, n));
        buffer[n] = 0;
        return s_errors.Length;
    }
}
